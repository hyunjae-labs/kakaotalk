"""The archive on this Mac: which rooms and kinds are kept, and the photos, videos, files and voice messages themselves
(for the messages see messages.py).

KakaoTalk's database only holds an address and a key for these. The address stops working 3 days (photo, video) or 14 days (file,
voice) after sending, so `sync` has to run at least every other day. What was saved stays until the user deletes it.
"""

from __future__ import annotations

import contextlib
import ctypes
import fcntl
import glob
import hashlib
import http.client
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

import kakao_db
import messages
from common import HOME, Problem, folder, megabytes, one_line
from kakao_db import KINDS

DAY = 86400
SERVED = {"photo": 3 * DAY, "video": 3 * DAY, "file": 14 * DAY, "voice": 14 * DAY}  # how long the address of one works
IN_APP = 14 * DAY  # how long the KakaoTalk app can show any of them
# Where the app itself gets them, by the key in the message, without a signature that ends. This worked for all that were sent
# up to 20.8 days before, and for none from 21 days on. Nobody promised it, so it only comes after the address.
KEYED = "https://kage.talk.kakao.com/dn/"
REACH = 20 * DAY
LATE_TRIES = (
    3  # how often it is asked if it does not answer: the user has to hear of it while the app still has the photo
)
LOOK_BACK = 21 * DAY  # a little more than the longest of these
KEEP_FREE = int(float(os.environ.get("KAKAOTALK_PLUGIN_KEEP_FREE_GB") or 20) * 1e9)
MOST = 2 * 10**9  # bytes of one item: KakaoTalk itself takes 1 GB at most
LONGEST = 2 * 10**6  # bytes of one text
FOLDERS = {"photo": "photos", "video": "videos", "file": "files", "voice": "voice"}

# ---- what is kept ----------------------------------------------------------------------------------------------------

PRESETS = {
    "all": {"normal": True, "open": True, "channel": True},
    "normal": {"normal": True, "open": False, "channel": False},
    "open": {"normal": False, "open": True, "channel": False},
    "none": {"normal": False, "open": False, "channel": False},
}
RECOMMENDED = {"text": "all", "photo": "all", "file": "all", "voice": "all", "video": "except-open"}


def load():
    path = os.path.join(HOME, "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
            return {**config, "kinds": {**RECOMMENDED, **config.get("kinds", {})}}  # an older one may lack a kind
    except FileNotFoundError:
        raise Problem("not set up yet: run `setup` first") from None
    except (OSError, ValueError) as e:
        raise Problem(f"{path} cannot be read ({e}): put it right, or run `setup` and choose the rooms again") from None


def save(config):
    path = os.path.join(folder(), "config.json")
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    os.replace(path + ".new", path)


def room_rule(preset, add=(), leave_out=()):
    return {**PRESETS[preset], "add": sorted(set(add)), "except": sorted(set(leave_out))}


def changed_rule(rule, add, leave_out):
    """The same choice of rooms, but with these and without those."""
    return {
        **rule,
        "add": sorted((set(rule["add"]) | set(add)) - set(leave_out)),
        "except": sorted((set(rule["except"]) | set(leave_out)) - set(add)),
    }


def choose(config, **choice):
    """Save this choice of rooms and kinds. Returns whether it is another one."""
    before = {k: config[k] for k in ("rooms", "kinds", "since") if k in config}
    if all(config.get(k) == chosen for k, chosen in choice.items()):
        return False
    if "rooms" in before:  # what expired until now was missed or not by the choice that held then
        config["past"] = [*config.get("past", []), before]
    config.update(choice, since=int(time.time()))
    save(config)
    return True


def wants(config, room, kind=None):
    """Whether this room (and this kind of thing in it) is kept. A room named by the user counts more than the rule, and
    `except-open` only means the open chats that nobody named."""
    rule = config["rooms"]
    named = room.id in rule["add"]
    if room.id in rule["except"] or not (named or rule[room.kind]):
        return False
    how = config["kinds"][kind] if kind else "all"
    return how == "all" or (how == "except-open" and (named or room.kind != "open"))


def wanted_at(config, moment, room, kind):
    """Whether this was being kept at that time. What expired before the user chose it was not missed."""
    for choice in reversed([*config.get("past", []), config]):
        if choice["since"] <= moment:
            return wants(choice, room, kind)
    return False


def keeps_all(config):
    """Whether the messages of every room are kept."""
    rule = config.get("rooms") or room_rule("none")
    return all(rule[kind] for kind in PRESETS["all"]) and not rule["except"] and config["kinds"]["text"] == "all"


def written_in(db, config, rooms):
    """The numbers of the chats whose messages are kept. A few messages are in a room that KakaoTalk does not have any
    more, and nobody can say which one that was: they are kept if everything is, or if the user named it."""
    lost = db.query("SELECT DISTINCT chatId id FROM NTChatMessage WHERE chatId NOT IN (SELECT chatId FROM NTChatRoom);")
    named = config["rooms"]["add"] if config["kinds"]["text"] != "off" else []
    lost = {r["id"] for r in lost if r["id"] in named or keeps_all(config)}
    return lost | {r.id for r in rooms if wants(config, r, "text")}


def gaps(db, config, rooms):
    """Where messages are missing in the rooms that are kept, from the time since they are: what was sent there cannot be
    saved here, but for a while it can on the phone. Those in channels are only ads and notices."""
    kept = {r.id: r for r in rooms if r.kind != "channel" and wants(config, r)}
    found, now = messages.gaps(db, kakao_db.ids(kept)), time.time()
    return [g for g in found if g["last"] > now - IN_APP and wanted_at(config, g["last"], kept[g["chat"]], None)]


# ---- the items -------------------------------------------------------------------------------------------------------


def sensible(number, most):
    """A number out of an attachment, 0 if there is none."""
    number = int(number or 0)
    if not 0 <= number <= most:
        raise ValueError(f"{number} cannot be right")
    return number


def words(text):
    """A text out of an attachment, "" if there is none. Half an emoji in it could not be stored."""
    return (text or "").encode(errors="replace").decode()


def key_of(text):
    """The key of something at KakaoTalk's server, "" if it is not one."""
    key = words(text)
    return key if re.fullmatch(r"[\w-]+(?:/[\w-][\w.-]*){1,5}", key, re.A) else ""


def parts(message_type, attachment):
    """What a message offers for download: several photos for a bundle, the better quality for a video. An attachment
    that KakaoTalk would not make raises an error of some kind: in an open chat a stranger can send anything."""
    a = json.loads(attachment)
    if a.get("imageUrls"):
        if len(a["imageUrls"]) > 100:  # KakaoTalk puts 30 photos into one message at most
            raise ValueError("too many photos for one message")
        sizes, sums, keys = (a.get(name) or [] for name in ("sl", "csl", "kl"))
        found = [
            (
                url,
                sizes[i] if i < len(sizes) else 0,
                sums[i] if i < len(sums) else "",
                keys[i] if i < len(keys) else "",
            )
            for i, url in enumerate(a["imageUrls"])
        ]
    elif a.get("urlh"):
        found = [(a["urlh"], a.get("sh"), a.get("csh"), a.get("tkh"))]
    else:
        found = [(a["url"], a.get("s") or a.get("size"), a.get("cs"), a.get("k") or a.get("tk"))]
    if not all(from_kakao(url) for url, *_ in found):
        raise ValueError("an address that is not one of KakaoTalk's")
    return [
        {
            "idx": i,
            "url": url,
            "size": sensible(size, MOST),
            "sha1": words(total).lower(),
            "key": key_of(key),
            # some of KakaoTalk's own addresses are good until the year 2080
            "expires": sensible(urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("expires", [0])[0], 10**11),
            "name": words(a.get("name")) if message_type == 18 else "",
        }
        for i, (url, size, total, key) in enumerate(found)
    ]


def deadline(item):
    """When the address of an item stops working. Most addresses say it themselves."""
    return item["expires"] or item["sent_at"] + SERVED[item["kind"]]


def key_works(item, now):
    """Whether it is worth asking for an item by its key, when its address has expired."""
    return bool(item["key"]) and item["sent_at"] + REACH > now and item["late"] < LATE_TRIES


class Store:
    """archive.db: the messages, and one row for every item, whether it was saved or not."""

    def __init__(self):
        self.path = os.path.join(folder(), "archive.db")
        self.db = sqlite3.connect(self.path, timeout=20)
        os.chmod(self.path, 0o600)
        self.db.row_factory = sqlite3.Row
        # status: saved, failed (tried again next time), missed (its deadline passed while it was being kept),
        # before (it expired while the user did not keep it), saving (for the moment in which the file gets its name)
        # late: how often its key was tried after the address had expired; LATE_TRIES: that is of no use any more
        # told: the user has heard that it was missed; the same for each place where messages are missing
        # messages: its columns are called as in KakaoTalk's own table, so that one condition fits both
        # whole: the long texts, of which KakaoTalk keeps only the beginning. tries: how often one was not to be had
        self.db.executescript(
            """CREATE TABLE IF NOT EXISTS items(chat_id INTEGER, log_id INTEGER, idx INTEGER, kind TEXT, room TEXT,
                 room_kind TEXT, who INTEGER, sender TEXT, sent_at INTEGER, name TEXT, status TEXT, path TEXT,
                 size INTEGER, sha1 TEXT, expires INTEGER, tries INTEGER DEFAULT 0, error TEXT, told INTEGER DEFAULT 0,
                 late INTEGER DEFAULT 0, PRIMARY KEY(chat_id, log_id, idx));
               CREATE INDEX IF NOT EXISTS items_time ON items(sent_at);
               CREATE TABLE IF NOT EXISTS runs(started INTEGER, auto INTEGER, newest INTEGER, saved INTEGER,
                 failed INTEGER, missed INTEGER, note TEXT);
               CREATE TABLE IF NOT EXISTS texts(chat_id INTEGER, log_id INTEGER, idx INTEGER, text TEXT, things TEXT,
                 error TEXT, tries INTEGER, PRIMARY KEY(chat_id, log_id, idx));
               CREATE TABLE IF NOT EXISTS gaps(chat_id INTEGER, log_id INTEGER, told INTEGER DEFAULT 0,
                 PRIMARY KEY(chat_id, log_id));
               CREATE TABLE IF NOT EXISTS messages(chatId INTEGER, logId INTEGER, type INTEGER, authorId INTEGER,
                 sentAt INTEGER, message TEXT, prevId INTEGER, PRIMARY KEY(chatId, logId)) WITHOUT ROWID;
               CREATE TABLE IF NOT EXISTS whole(chatId INTEGER, logId INTEGER, text TEXT, tries INTEGER,
                 PRIMARY KEY(chatId, logId)) WITHOUT ROWID;
               CREATE TABLE IF NOT EXISTS reactions(chatId INTEGER, logId INTEGER, type INTEGER, content TEXT,
                 PRIMARY KEY(chatId, logId, type)) WITHOUT ROWID;
               CREATE TABLE IF NOT EXISTS rooms(chatId INTEGER PRIMARY KEY, kind TEXT, name TEXT);
               CREATE TABLE IF NOT EXISTS people(userId INTEGER PRIMARY KEY, name TEXT);"""
        )

        if "late" not in {r["name"] for r in self.all("PRAGMA table_info(items)")}:  # an archive from before 0.4
            with contextlib.suppress(sqlite3.OperationalError):  # another command was faster
                self.db.execute("ALTER TABLE items ADD COLUMN late INTEGER DEFAULT 0")

    def all(self, sql, *values):
        return self.db.execute(sql, values).fetchall()

    def set(self, item, **values):
        with self.db:
            self.db.execute(
                f"UPDATE items SET {','.join(k + '=?' for k in values)} WHERE chat_id=? AND log_id=? AND idx=?",
                [*values.values(), item["chat_id"], item["log_id"], item["idx"]],
            )

    def drop(self, item):
        with self.db:
            self.db.execute(
                "DELETE FROM items WHERE chat_id=? AND log_id=? AND idx=?",
                [item[k] for k in ("chat_id", "log_id", "idx")],
            )

    def forget(self, chat):
        """Delete all that is here of one room. Returns how many files and messages that were."""
        files = self.all("SELECT path FROM items WHERE chat_id=? AND status='saved'", chat)
        for r in files:
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(HOME, r["path"]))
        said = self.all(f"SELECT count(*) n FROM messages WHERE chatId=? AND {messages.WRITTEN}", chat)[0]["n"]
        self.db.execute("PRAGMA secure_delete=ON")  # or the words stay in the file until something else needs the place
        with self.db:
            for table, column in (
                ("items", "chat_id"), ("texts", "chat_id"), ("gaps", "chat_id"), ("messages", "chatId"), ("rooms", "chatId"),
                ("whole", "chatId"), ("reactions", "chatId"),
            ):  # fmt: skip
                self.db.execute(f"DELETE FROM {table} WHERE {column}=?", (chat,))
            self.db.execute("DELETE FROM people WHERE userId NOT IN (SELECT authorId FROM messages)")
        return len(files), said

    def note(self, text):
        """A run that could not even begin."""
        with self.db:
            self.db.execute(
                "INSERT INTO runs(started,auto,note) VALUES(?,1,?)", (int(time.time()), one_line(text)[:300])
            )

    def worked(self):
        """The last run that worked, automatic or by hand: when it began, and the newest message there was. A run from the
        time when the clock of this Mac was ahead does not count, or no other would be due until then: it seems to have
        begun after now, or after a later one."""
        found = self.all(
            "SELECT started,newest FROM runs r WHERE note='' AND started<=? AND started<=(SELECT min(started) FROM runs "
            "WHERE rowid>=r.rowid) ORDER BY rowid DESC LIMIT 1",
            int(time.time()),
        )
        return found[0] if found else {"started": 0, "newest": 0}

    def untold(self):
        """What the user has not heard of: how many items were missed, and in how many rooms messages are missing."""
        return {
            "missed": self.all("SELECT count(*) n FROM items WHERE status='missed' AND NOT told")[0]["n"],
            "gaps": self.all("SELECT count(DISTINCT chat_id) n FROM gaps WHERE NOT told")[0]["n"],
        }

    def told(self, *what):
        with self.db:
            if "missed" in what:
                self.db.execute("UPDATE items SET told=1 WHERE status='missed'")
            if "gaps" in what:
                self.db.execute("UPDATE gaps SET told=1")

    def recover(self):
        """After a run that was killed: no half files, and nothing half noted."""
        remove_parts()
        for r in self.all("SELECT * FROM items WHERE status='saving'"):
            whole = os.path.exists(os.path.join(HOME, r["path"]))
            self.set(
                r, **({"status": "saved"} if whole else {"status": "failed", "path": None, "error": "interrupted"})
            )

    def put(self, item, **more):
        row = {"late": 0, **item, **more}
        columns = [
            "chat_id", "log_id", "idx", "kind", "room", "room_kind", "who", "sender", "sent_at", "name", "status", "path",
            "size", "sha1", "expires", "tries", "error", "late",
        ]  # fmt: skip
        with self.db:
            self.db.execute(
                f"INSERT OR REPLACE INTO items({','.join(columns)}) VALUES({','.join('?' * len(columns))})",
                [row.get(c) for c in columns],
            )


# ---- names of files --------------------------------------------------------------------------------------------------


# These mean something in a path, or in a shell even between double quotes: anybody can call himself `$(rm -r ~)`.
SPECIAL = set('/:\\$`"')


def clean(text):
    """A room or person as part of a file name: no emoji, and nothing that means something there. 30 letters at most, and
    90 bytes: macOS takes 255 for the whole name, and some letters have 4."""
    text = unicodedata.normalize("NFC", text)
    odd = ("So", "Sk", "Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    kept = "".join(
        " " if c == "_" or c in SPECIAL or unicodedata.category(c) in odd else c
        for c in text
        if not "\ufe00" <= c <= "\ufe0f"
    )
    return " ".join(kept.split())[:30].encode()[:90].decode(errors="ignore").strip(" .") or "no name"


# These turn the direction of writing around: with one of them `fdp.command` looks like `dnammoc.pdf`.
TURNING = {chr(c) for c in (0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))}
# An AI tool takes these for orders from the user when it opens a file next to them.
ORDERS = {"claude.md", "claude.local.md", "agents.md", "gemini.md"}


def original_name(name):
    """The name a file was sent with, made safe: it can only be a plain file in the folder it is put in."""
    odd = ("Cc", "Cs", "Cn", "Zl", "Zp")  # Cn: no letter at all, macOS makes no file with one in its name
    name = "".join(
        "_" if c in SPECIAL | TURNING or unicodedata.category(c) in odd else c
        for c in unicodedata.normalize("NFC", name)
    )
    stem, dot, end = name.strip(" .").rpartition(".")
    if not dot or len(end) > 12:
        stem, end = stem + dot + end, ""
    stem = stem.encode()[:180].decode(errors="ignore").strip(" .") or "file"
    name = f"{stem}.{end}" if end else stem
    return "_" + name if name.casefold() in ORDERS else name


# How photos and videos start. What starts in another way is only saved if the message has its checksum.
STARTS = {
    b"\xff\xd8\xff": "jpg", b"\x89PNG": "png", b"GIF8": "gif", b"BM": "bmp", b"II*\0": "tiff", b"MM\0*": "tiff",
    b"\x1a\x45\xdf\xa3": "webm", b"\x30\x26\xb2\x75": "wmv", b"\0\0\x01\xba": "mpg",
}  # fmt: skip


def extension(head, kind):
    """What the content is, from its first bytes: the address and the message often say something else."""
    brand = head[8:12]
    if head[4:8] == b"ftyp":
        if brand in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
            return "heic"
        if brand == b"avif":
            return "avif"
        return "m4a" if kind == "voice" else "mov" if brand == b"qt  " else "mp4"
    if head[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip"):  # videos of older cameras
        return "mov"
    if head[:4] == b"RIFF":
        return {b"WEBP": "webp", b"AVI ": "avi"}.get(brand, "bin")
    return next((end for start, end in STARTS.items() if head.startswith(start)), "bin")


def stem_of(item):
    """`2026-12-21_1757_Room_1`; with the sender's name too when the room does not already say who it was."""
    when = time.strftime("%Y-%m-%d_%H%M", time.localtime(item["sent_at"]))
    room, sender = clean(item["room"]), clean(item["sender"])
    return "_".join([when, room] + ([] if sender == room else [sender]))


def place(store, item, head):
    """The final path (inside HOME) of an item: a name that nothing else has, or had before the user deleted it (the
    message with the deleted one would then show this one)."""
    inside = (FOLDERS[item["kind"]], time.strftime("%Y-%m", time.localtime(item["sent_at"])))
    folder(*inside)
    if item["kind"] == "file" and item["name"]:
        stem, end = os.path.splitext(original_name(item["name"]))
        names = (f"{stem}{'' if n == 1 else f' ({n})'}{end}" for n in range(1, 10000))
    else:
        first, end = item["number"], extension(head, item["kind"])
        names = (f"{stem_of(item)}_{n}.{end}" for n in range(first, first + 10000))

    def used(path):
        return os.path.exists(os.path.join(HOME, path)) or store.all(
            "SELECT 1 FROM items WHERE path=? COLLATE NOCASE", path
        )

    return next(p for p in (os.path.join(*inside, n) for n in names) if not used(p))


# ---- downloading -----------------------------------------------------------------------------------------------------


class Gone(Exception):
    """The address does not work, and will not if it is asked again right away."""


class Waits(Gone):
    """It was not asked for, because others like it did not come."""


class Full(Exception):
    """There is too little free space on this Mac, whatever comes."""


STOP = threading.Event()  # set when the program is told to end: downloads that are under way give up


def from_kakao(url):
    """KakaoTalk's own server, and its usual port: another one may never answer."""
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "https" and parsed.netloc.endswith((".kakaocdn.net", ".kakao.com"))


class OnlyKakao(urllib.request.BaseHandler):
    """Lets no request go to any other server than KakaoTalk's own, also when one of those sends us on."""

    def default_open(self, request):
        if not from_kakao(request.full_url):
            raise Gone("the address leads away from KakaoTalk's servers")


OPENER = urllib.request.build_opener(OnlyKakao)


def download(item):
    """Fetch one item and check that it is whole. Returns (size, sha1, first bytes)."""
    try:
        answer = OPENER.open(item["url"], timeout=30)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404, 410):
            raise Gone(f"HTTP {e.code}") from None
        raise
    with answer, open(item["tmp"], "wb") as f:
        os.chmod(item["tmp"], 0o600)
        announced = item["size"] or int(answer.headers.get("Content-Length") or 0)
        size, total, head = 0, hashlib.sha1(), b""
        while block := answer.read(1 << 18):
            head = head or block[:16]
            size += len(block)
            if size > (announced or MOST):
                raise ValueError(f"more than {announced or MOST} bytes came")
            if STOP.is_set():
                raise InterruptedError("told to end")
            total.update(block)
            f.write(block)
    if size < announced:
        raise ValueError(f"{size} bytes came instead of {announced}")
    if len(item["sha1"]) == 40:
        if item["sha1"] != total.hexdigest():
            raise ValueError("the content does not fit its checksum")
    elif not size or (item["kind"] in ("photo", "video") and extension(head, item["kind"]) == "bin"):
        raise ValueError(f"what came is not a {item['kind']}")
    return size, total.hexdigest(), head


def fetch(item):
    """Download one item into its temporary file. What fails is tried twice more."""
    # the disk it goes to: the user may have moved the videos to another one, with a link in their place
    free = shutil.disk_usage(folder(FOLDERS[item["kind"]])).free
    if free < KEEP_FREE:
        raise Full
    item["tries"] += 1
    if not item["url"]:
        raise Gone("what the message says about it makes no sense")
    if free - item["size"] < KEEP_FREE:  # only this one is too big
        raise ValueError(f"with its {megabytes(item['size'])}, less than {KEEP_FREE / 1e9:.0f} GB would stay free")
    for wait in (1, 4, None):
        try:
            return download(item)
        except Gone:
            raise
        except Exception:
            with contextlib.suppress(FileNotFoundError):
                os.remove(item["tmp"])
            if wait is None or STOP.wait(wait):
                raise


def mark(path):
    """The mark of what comes from the internet: macOS then asks before it runs a program that somebody sent. A file
    that cannot be marked is kept all the same."""
    value = f"0082;{int(time.time()):x};KakaoTalk;".encode()  # what the KakaoTalk app writes when it saves a file
    ctypes.CDLL(None).setxattr(os.fsencode(path), b"com.apple.quarantine", value, ctypes.c_size_t(len(value)), 0, 0)


def remove_parts():
    """What was downloaded, but did not get to its place."""
    for left in glob.glob(os.path.join(glob.escape(HOME), "*", ".part-*")):
        os.remove(left)


@contextlib.contextmanager
def only_one(patience=0):
    """Two runs at the same time would fetch everything twice. `patience`: how many seconds to wait for the other one."""
    with open(os.path.join(folder(), ".lock"), "w") as f:
        for left in range(patience, -1, -1):
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not left:
                    raise Problem("another sync is running right now") from None
                time.sleep(1)
        yield


def open_db(config, store=None):
    """KakaoTalk's database; with the archive, which it can then ask as `kept`, if there is a store."""
    return kakao_db.Db(config["account"], folder(), store and store.path)


@contextlib.contextmanager
def open_all(config, store):
    """The same, with the time of KakaoTalk's newest message, and why not if it cannot be read. Then the archive answers
    alone: what is in it can be found after the user has signed out, or without KakaoTalk."""
    with contextlib.ExitStack() as opened:
        try:
            db = opened.enter_context(open_db(config, store))
            newest, why = kakao_db.newest(db), ""
        except Problem as e:
            if not messages.ends(store):
                raise
            db, newest, why = opened.enter_context(kakao_db.Nothing(config["account"], store.path)), 0, str(e)
        yield db, newest, why


def read(db, config, store, since, names, chosen, only=None):
    """What was sent in the chosen rooms since then, or `only` these messages, chosen or not: {(chat, number)}. Returns the
    items; and for each message, the oldest first, its kind, who counts for it and whether its attachment was understood."""
    known = {(r["chat_id"], r["log_id"], r["idx"]): r for r in store.all("SELECT * FROM items WHERE sent_at>=?", since)}
    items, understood = [], []
    for m in db.query(
        "SELECT chatId chat,logId log,type,authorId who,sentAt at,attachment FROM NTChatMessage "
        f"WHERE type IN {kakao_db.ids(KINDS)} AND sentAt>={since} AND chatId IN {kakao_db.ids(chosen)} "
        "ORDER BY sentAt,logId;"
    ):
        kind, room = KINDS[m["type"]], chosen[m["chat"]]
        if (m["chat"], m["log"]) not in only if only is not None else not wants(config, room, kind):
            continue
        try:
            found = parts(m["type"], m["attachment"])
        except Exception:  # whatever is wrong with it, the other messages have to be saved
            found = []
        # a stranger in open chats counts once, however much they send: nobody alone can make it look as if nothing works
        source = m["who"] if room.kind == "open" else m["log"]
        understood.append((kind, source, bool(found)))
        if not found and room.kind != "open":  # it counts as one that cannot be fetched: so the user will hear of it
            found = [{"idx": 0, "url": "", "size": 0, "sha1": "", "key": "", "expires": 0, "name": ""}]
        for part in found:
            old = known.get((m["chat"], m["log"], part["idx"]))
            items.append({
                **part, "chat_id": m["chat"], "log_id": m["log"], "kind": kind, "room": room.name, "room_kind": room.kind,
                "who": m["who"], "sender": names.get(m["who"], ""), "sent_at": m["at"], "source": source,
                "old": old["status"] if old else "", "tries": old["tries"] if old else 0,
                "late": old["late"] if old else 0,
                "tmp": os.path.join(HOME, FOLDERS[kind], f".part-{m['chat']}-{m['log']}-{part['idx']}"),
            })  # fmt: skip
    return items, understood


def changed(understood):
    """The kinds of which none of the 5 newest messages made sense: then KakaoTalk has changed, and all are being lost."""
    newest = {}
    for kind, source, fine in reversed(understood):
        newest.setdefault(kind, {}).setdefault(source, fine)
    return [kind for kind, of in newest.items() if len(of) >= 5 and not any(list(of.values())[:5])]


def put_away(store, item, size, total, head):
    """Give a downloaded item its name and its place."""
    path = place(store, item, head)
    if item["kind"] == "file":
        mark(item["tmp"])
    os.utime(item["tmp"], (item["sent_at"], item["sent_at"]))
    store.put(item, status="saving", path=path, size=size, sha1=total)
    os.replace(item["tmp"], os.path.join(HOME, path))
    store.set(item, status="saved")


def get(db, config, store, names, rooms, wanted):
    """Fetch the photos and files of these messages now, whatever is chosen to be kept. Returns why some did not come.
    What a run was too late for can still be had by its key. The caller holds `only_one()`."""
    store.recover()
    chosen, since = {r.id: r for r in rooms}, int(time.time()) - REACH
    items, _ = read(db, config, store, since, names, chosen, wanted)
    errors = Counter()
    try:
        for item in items:
            if item["old"] == "saved":
                continue
            if deadline(item) <= time.time():
                if not item["key"]:
                    errors["its address has expired"] += 1
                    continue
                item["url"] = KEYED + item["key"]
            try:
                put_away(store, {**item, "number": 1}, *fetch(item))
            except Full:
                errors[f"less than {KEEP_FREE / 1e9:.0f} GB are free on this Mac"] += 1
            except Exception as e:
                errors[one_line(f"{type(e).__name__}: {e}")[:200]] += 1
    finally:
        remove_parts()
    # no `sync` may ever do this: without automatic saving there is none
    here = {r["chat_id"] for r in store.all("SELECT DISTINCT chat_id FROM items WHERE status='saved'")}
    messages.remember(store, [r for r in rooms if r.id in here], names)
    return errors


def get_whole(db, store, which, asked=False):
    """Save the whole of the long texts among these messages (a condition in SQL) while they can be had: KakaoTalk keeps
    only the beginning. What does not come is tried 5 times, or whenever the user has `asked`. Returns {(chat, number)}."""
    begins = "substr(w.text,1,length(m.message)-2)=substr(m.message,1,length(m.message)-2)"
    tried = "" if asked else " OR w.tries>=5"
    rows = db.query(
        f"SELECT {messages.FIELDS},attachment FROM NTChatMessage m WHERE type=1 AND sentAt>={int(time.time()) - REACH} AND "
        f"length(CAST(message AS BLOB))>={messages.CUT} AND attachment LIKE '%\"path\"%' AND {which} AND NOT EXISTS (SELECT 1 "
        f"FROM kept.whole w WHERE w.chatId=m.chatId AND w.logId=m.logId AND ({begins}{tried})) "
        "ORDER BY logId DESC LIMIT 200;"  # somebody can send thousands that do not exist
    )
    saved = set()
    with tempfile.TemporaryDirectory() as place:
        for r in rows:
            item = {"kind": "text", "tmp": os.path.join(place, "text")}
            try:
                a = json.loads(r["attachment"])
                item.update(url=KEYED + key_of(a["k"]), size=sensible(a["s"], LONGEST), sha1=words(a.get("cs")).lower())
                download(item)
                with open(item["tmp"], encoding="utf-8", newline="") as f:
                    text = f.read()
                if not text.startswith(r["message"][:-2]):
                    raise ValueError("it is another text")
            except (OSError, http.client.HTTPException):  # the network: the next run will do
                break
            except Exception:
                text = ""
            with store.db:
                store.db.execute(
                    "INSERT INTO whole VALUES(?,?,?,?) ON CONFLICT(chatId,logId) DO UPDATE SET text=excluded.text,"
                    "tries=excluded.tries+(CASE excluded.text WHEN '' THEN tries ELSE 0 END)",
                    (r["chatId"], r["logId"], text, int(not text)),
                )
                if text:  # without automatic saving nothing else keeps its message
                    store.db.execute(
                        f"INSERT OR IGNORE INTO messages({messages.FIELDS}) VALUES(:{messages.FIELDS.replace(',', ',:')})",
                        r,
                    )
                    saved.add((r["chatId"], r["logId"]))
    return saved


def sync(auto=False, say=print, workers=4, new=False):
    """Save what is not saved yet. Returns what happened, by kind. The caller holds `only_one()`. `new`: only what no run
    has seen, and this does not count as a run. Then it can be done often: what cannot be fetched is not tried each time."""
    config, now = load(), int(time.time())
    if "rooms" not in config:
        raise Problem("no rooms are chosen yet: `config` prints what to ask the user")
    store = Store()
    store.recover()
    # KakaoTalk may have received nothing for weeks, and now all of it at once
    first_choice = [*config.get("past", []), config][0]
    since = min(now, store.worked()["newest"] or first_choice["since"]) - LOOK_BACK
    with open_db(config, store) as db:
        names, _ = kakao_db.people(db)
        rooms = kakao_db.rooms(db, names)
        chosen = {r.id: r for r in rooms if wants(config, r)}
        copied, note = 0, ""
        try:
            copied = messages.keep(db, store, written_in(db, config, rooms))
            messages.remember(store, chosen.values(), names)
        except (Problem, sqlite3.Error) as e:  # the photos cannot wait until this is put right
            full = "disk is full" in str(e)
            note = "stopped: the disk is full" if full else one_line(f"the messages could not be kept: {e}")[:300]
        items, understood = read(db, config, store, since, names, chosen)
        newest, missing = kakao_db.newest(db), gaps(db, config, rooms)
        with contextlib.suppress(Problem, sqlite3.Error):  # the messages themselves are what counts
            texts = written_in(db, config, rooms)
            messages.keep_reactions(db, store, texts)
            get_whole(db, store, f"chatId IN {kakao_db.ids(texts)}")
    with store.db:
        store.db.execute("DELETE FROM gaps WHERE NOT told")  # it may have come in the meantime, or be too late
        places = [(g["chat"], g["log"]) for g in missing]
        store.db.executemany("INSERT OR IGNORE INTO gaps(chat_id,log_id) VALUES(?,?)", places)
    odd = sum(not fine for _, _, fine in understood)
    if odd:
        say(f"{odd} messages not understood: what they say about their photo or file makes no sense")
    result = {k: {"live": 0, "have": 0, "saved": 0, "failed": 0, "missed": 0} for k in FOLDERS}
    todo, numbers = [], {}

    def was_wanted(item):
        return wanted_at(config, deadline(item), chosen[item["chat_id"]], item["kind"])

    def too_late(item):
        was_kept = was_wanted(item)
        result[item["kind"]]["missed"] += was_kept
        return "missed" if was_kept else "before"

    for i in items:
        count, alive = result[i["kind"]], deadline(i) > now
        # what expired before the user chose to keep it is left alone: only `--get` asks for that
        by_key = not alive and i["old"] != "saved" and key_works(i, now) and was_wanted(i)
        count["live"] += alive or by_key
        if i["old"] == "saved":
            count["have"] += alive
        elif (alive or by_key) and not (new and i["old"]):
            same = (i["chat_id"], i["sender"], i["sent_at"] // 60)
            if same not in numbers:
                numbers[same] = store.all(
                    "SELECT count(*) n FROM items WHERE status='saved' AND kind!='file' "
                    "AND chat_id=? AND sender=? AND sent_at/60=?",
                    *same,
                )[0]["n"]
            numbers[same] += 1
            todo.append(
                {**i, "number": numbers[same], "by_key": by_key, **({"url": KEYED + i["key"]} if by_key else {})}
            )
        elif not i["old"]:
            store.put(i, status=too_late(i))

    # What expires first goes first, but strangers wait. One of them could send thousands of addresses that never answer:
    # after 5 of those, what else they sent waits for the next run, and has its turn before those 5 then.
    # What needs its key comes after those whose address still works.
    todo.sort(key=lambda i: (i["room_kind"] == "open" and 1 + i["tries"], i["by_key"], deadline(i)))
    failed, silent = defaultdict(list), []

    def work(item):
        theirs = failed[item["source"]]
        if item["room_kind"] == "open" and len(theirs) >= 5:
            raise Waits(f"not tried after 5 from the same person that failed: {theirs[-1]}")
        if item["by_key"] and len(silent) >= 5:  # its server is closed or out of reach, and each would take a minute
            raise ConnectionError(silent[-1])
        try:
            return fetch(item)
        except Full:  # not their fault
            raise
        except Exception as e:
            if item["by_key"] and isinstance(e, (OSError, http.client.HTTPException)):
                silent.append(str(e))
                raise
            theirs.append(str(e))
            raise

    def came_too_late(item, error, e):
        """Its key did not help either. That is no fault of the run: before, nobody would have tried."""
        known, late = item["old"] == "missed", item["late"]
        if not isinstance(e, Waits):
            late = LATE_TRIES if isinstance(e, Gone) else late + 1
        if known:  # the user may have heard of it
            store.set(item, late=late, error=error)
            return
        lost = late >= LATE_TRIES
        result[item["kind"]]["missed"] += lost
        store.put(item, status="missed" if lost else "failed", late=late, error=error)

    done, told, bytes_saved, errors, in_time = 0, time.time(), 0, Counter(), 0
    pool = ThreadPoolExecutor(workers)
    try:
        jobs = {pool.submit(work, item): item for item in todo}
        for job in as_completed(jobs):
            item = jobs[job]
            try:
                size, total, head = job.result()
                put_away(store, item, size, total, head)
            except Full:
                note = f"stopped: less than {KEEP_FREE / 1e9:.0f} GB are free on the disk"
                if item["old"] != "missed":
                    result[item["kind"]]["failed"] += 1
                    store.put(item, status="failed", error="no space")
            except Exception as e:
                error = one_line(f"{type(e).__name__}: {e}")[:200]
                if item["by_key"]:
                    came_too_late(item, error, e)
                    continue
                errors[error] += 1
                result[item["kind"]]["failed"] += 1
                store.put(item, status="failed", error=error)
            else:
                result[item["kind"]]["saved"] += 1
                done, bytes_saved, in_time = done + 1, bytes_saved + size, in_time + (not item["by_key"])
                if time.time() - told > 20:
                    told = time.time()
                    say(f"... {done} of {len(todo)} saved, {bytes_saved / 1e6:.0f} MB")
    except BaseException:
        STOP.set()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        remove_parts()
    messages.remember(store, chosen.values(), names)  # what was saved just now

    waiting = {(i["chat_id"], i["log_id"], i["idx"]) for i in items if key_works(i, now)}
    for r in store.all("SELECT * FROM items WHERE status='failed'"):
        if r["chat_id"] not in chosen or not wants(config, chosen[r["chat_id"]], r["kind"]):
            store.drop(r)  # the user does not keep these any more, or has left the room
        elif r["sent_at"] < since:  # not looked at any more
            store.set(r, status=too_late(r))
        elif deadline(r) <= now and (r["chat_id"], r["log_id"], r["idx"]) not in waiting:
            store.set(r, status=too_late(r))
    strange = ", ".join(changed(understood))
    if strange and not note:
        note = (
            f"KakaoTalk has probably changed how it stores these: {strange} (none of the 5 newest has an address that "
            "can be used). They cannot be saved until this plugin is updated"
        )
    if not note and not in_time and len({i["source"] for i in todo if not i["by_key"]}) >= 3:
        note = f"nothing could be fetched: {errors.most_common(1)[0][0]}"
    if not new:
        total = {k: sum(r[k] for r in result.values()) for k in ("saved", "failed", "missed")}
        with store.db:
            store.db.execute(
                "INSERT INTO runs(started,auto,newest,saved,failed,missed,note) VALUES(?,?,?,?,?,?,?)",
                (now, int(auto), newest, *total.values(), note),
            )
    return {
        "messages": copied, "kinds": result, "rooms": len(chosen), "newest": newest, "bytes": bytes_saved, "note": note,
    }  # fmt: skip
