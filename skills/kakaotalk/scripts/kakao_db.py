"""Reads the message database of KakaoTalk for Mac.

Read-only: every use works on a temporary copy, which is deleted at the end, and no chat window is opened, so nothing is
marked as read. The database is encrypted (SQLCipher) with a key KakaoTalk makes from the account number and this Mac's
hardware id. The key is worked out each time and is never written to disk, printed or logged, and the copy stays
encrypted: read_db.c decrypts in memory what a search needs. How the name and the key are made was first described in
https://gist.github.com/blluv/8418e3ef4f4aa86004657ea524f2de14
"""

from __future__ import annotations

import base64
import contextlib
import functools
import glob
import hashlib
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
from collections import namedtuple

from common import ISSUES, Problem, compiled, one_line

APP = "com.kakao.KakaoTalkMac"
DATA = os.environ.get("KAKAO_DATA") or os.path.expanduser(f"~/Library/Containers/{APP}/Data/Library")
FILES = os.path.join(DATA, "Application Support", APP)
KINDS = {2: "photo", 27: "photo", 3: "video", 5: "voice", 18: "file"}  # message types that only hold an address
DELETED = 16384  # added to the type of a message that was deleted; its text is often still there
# Nobody wrote these. Among the messages KakaoTalk notes who came and left and what was changed (0), and calls (51, 52),
# all as JSON, and where messages are missing (1999, see `gaps`).
NOTES = (0, 51, 52, 1999)

# kind: normal (1:1, group, my own), open, channel; gone: KakaoTalk on this Mac does not have it any more, only the archive
# (None: KakaoTalk cannot be read, so nobody knows)
Room = namedtuple("Room", "id kind name last gone", defaults=[False])


# ---- the key ---------------------------------------------------------------------------------------------------------


def machine_id():
    if os.environ.get("KAKAO_MACHINE_ID"):
        return os.environ["KAKAO_MACHINE_ID"]
    out = subprocess.run(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True)
    found = re.search(r'"IOPlatformUUID" = "([^"]+)"', out.stdout)
    if not found:
        raise Problem("this Mac's hardware id could not be read (ioreg)")
    return found[1]


@functools.cache  # it takes a moment, and one command needs it several times
def derive(account, machine):
    """The database's file name and key, made the way KakaoTalk makes them."""

    def stretch(text, salt):
        return hashlib.pbkdf2_hmac("sha256", text.encode(), salt.encode(), 100_000, 128).hex()

    raw = machine.encode()
    mixed = base64.b64encode(hashlib.sha1(raw).digest() + hashlib.sha256(raw).digest()).decode()
    name = stretch(".".join([".", "F", str(account), "A", "F", machine[::-1], ".", "|"]), mixed[::-1])[28:106]
    text = "F".join(["A", mixed, "|", "F", machine[:5], "H", str(account), "|", machine[7:]])[::-1]
    return name, stretch(text, machine[int(len(machine) * 0.3) :])


def database_files():
    """KakaoTalk's databases on this Mac (one per account that signed in), the one used last first."""
    try:
        names = [n for n in os.listdir(FILES) if re.fullmatch(r"[0-9a-f]{78}", n)]
    except FileNotFoundError:
        raise Problem("KakaoTalk for Mac has no data here: install it from the App Store and sign in") from None
    except PermissionError:
        raise Problem(NO_ACCESS) from None

    def used(name):
        """What is new goes to the -wal file, and to the database itself only later or when KakaoTalk quits."""
        parts = [os.path.join(FILES, name + part) for part in ("", "-wal")]
        return max(os.path.getmtime(p) for p in parts if os.path.exists(p))

    return sorted(names, key=used, reverse=True)


def other_account(account):
    """Whether KakaoTalk was used last with another account: then this one's messages are not getting any newer."""
    files = database_files()
    return bool(files) and files[0] != derive(account, machine_id())[0]


NO_ACCESS = (
    "macOS did not let this program read KakaoTalk's folder. Allow it when macOS asks, or turn the program on in "
    "System Settings > Privacy & Security > Full Disk Access"
)
PERMISSIONS = "/Library/Application Support/com.apple.TCC/TCC.db"  # opens only for programs with Full Disk Access


def full_access():
    """Whether macOS lets this program read everything; None if that could not be found out. If not, being allowed to
    read KakaoTalk's folder lasts only as long as the program runs. (Trying also puts the program on the Full Disk
    Access list, where the user can turn it on.)"""
    try:
        with open(PERMISSIONS, "rb"):
            return True
    except PermissionError:
        return False
    except OSError:
        return None


def signed_in():
    """What KakaoTalk's settings say about the accounts that were used on this Mac: a hash of each number."""
    found = set()
    for path in glob.glob(os.path.join(DATA, "Preferences", APP + "*.plist")):
        with contextlib.suppress(Exception):  # damaged, or something else: another file may still say it
            with open(path, "rb") as f:
                found.update(re.findall(r"REVISION:([0-9a-f]{128})$", "\n".join(plistlib.load(f)), re.M))
    return found - {hashlib.sha512(b"0").hexdigest()}  # nobody


def versions():
    """What has to be known when somebody reports that KakaoTalk's database does not fit any more."""
    try:
        with open("/Applications/KakaoTalk.app/Contents/Info.plist", "rb") as f:
            app = plistlib.load(f)["CFBundleShortVersionString"]
    except OSError:
        app = "(not in Applications)"
    system = subprocess.run(["/usr/bin/sw_vers", "-productVersion"], capture_output=True, text=True).stdout.strip()
    return f"KakaoTalk {app}, macOS {system}"


def find_account(account=None):
    """The number of the account whose database was used last; `account` is the one that is set up so far. KakaoTalk only
    keeps hashes of the numbers, so all numbers are tried."""
    files, machine = database_files(), machine_id()
    if not files:
        raise Problem("KakaoTalk has no message database yet: open KakaoTalk, sign in, and try again")

    def place(number):
        name = derive(number, machine)[0]
        return files.index(name) if name in files else len(files)

    best = place(account) if account else len(files)
    if best == 0:
        return account
    program, hashes, solved = compiled("find_account.c"), signed_in(), 0
    print("Looking for your KakaoTalk account number (once; it can take a few minutes) ...", flush=True)
    with subprocess.Popen([program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as run:
        try:
            run.stdin.write("\n".join(hashes))
            run.stdin.close()
            for line in run.stdout:
                solved += 1
                if (found := place(int(line))) < best:
                    account, best = int(line), found
                if best == 0:
                    return account
        finally:
            run.kill()
    known = f"{solved} of {len(hashes)} account numbers found, {versions()}"
    advice = (
        "Check that KakaoTalk is signed in and shows your chats, and run setup again. "
        f"If it stays like this, report this line: {ISSUES}"
    )
    if best == len(files):
        raise Problem(f"KakaoTalk's database fits no account ({known}). {advice}")
    print(f"KakaoTalk was used last with another account, which was not found ({known}). {advice}")
    return account


# ---- the database ----------------------------------------------------------------------------------------------------


def lit(text):
    """Any text as an SQL value (as hex, so nothing in it can end the string)."""
    return f"CAST(X'{text.encode().hex()}' AS TEXT)"


def ids(numbers):
    return "(" + ",".join(str(int(n)) for n in numbers) + ")"


class Db:
    """`with Db(account, folder) as db:` a copy of the database in this folder that lives as long as the block. A query can
    also ask for the tables of another database, one that is not encrypted: it is called `kept`."""

    def __init__(self, account, folder, kept=None):
        self.account, (self.name, self.key) = account, derive(account, machine_id())
        self.program, self.folder, self.dir = compiled("read_db.c", "-lsqlite3"), folder, None
        self.kept = [kept] if kept else []

    def __enter__(self):
        self.sweep()
        if self.name not in database_files():
            raise Problem(
                "this account's KakaoTalk database is gone (signed out, or another account?): run setup again"
            )
        self.dir = tempfile.mkdtemp(prefix=f".copy-{os.getpid()}-", dir=self.folder)
        copy = os.path.join(self.dir, "db")
        try:
            self._copy(os.path.join(FILES, self.name), copy)
            with open(copy, "rb") as f:
                salt = f.read(16)
        except PermissionError:
            self.__exit__()
            raise Problem(NO_ACCESS) from None
        except BaseException:
            self.__exit__()
            raise
        # from here on it is SQLCipher's way: a key for the pages, and one for their checksums
        pages = hashlib.pbkdf2_hmac("sha1", self.key.encode(), salt, 64_000, 32)
        checks = hashlib.pbkdf2_hmac("sha1", pages, bytes(b ^ 0x3A for b in salt), 2, 32)
        self.keys = (pages + checks).hex()
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.dir, ignore_errors=True)

    def sweep(self):
        """Delete copies left by a run that was killed."""
        for path in glob.glob(os.path.join(glob.escape(self.folder), ".copy-*-*")):
            pid = int(os.path.basename(path).split("-")[1])
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                shutil.rmtree(path, ignore_errors=True)
            except PermissionError:
                pass

    @staticmethod
    def _copy(source, to):
        """Copy the database and its -wal file so that they fit each other. What is new only goes to the end of the -wal
        file, and that does no harm. But now and then KakaoTalk moves all of it into the database and begins the -wal
        file anew: a copy from before that and one from after it do not fit."""

        def begun():
            with contextlib.suppress(FileNotFoundError), open(source + "-wal", "rb") as f:
                return f.read(32)  # another one each time

        for _ in range(20):
            for part in ("", "-wal"):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(to + part)  # what the try before left
            before = begun()
            for part in ("", "-wal"):
                # a clone takes no time and no space; on a disk that cannot clone, a plain copy
                cloned = subprocess.run(["/bin/cp", "-c", source + part, to + part], capture_output=True)
                if cloned.returncode and os.path.exists(source + part):  # no -wal file while KakaoTalk is not running
                    shutil.copyfile(source + part, to + part)
            if begun() == before:
                return
            time.sleep(0.1)
        raise Problem("KakaoTalk is writing too much to its database right now: try again in a few minutes")

    def query(self, sql):
        """The rows that one SQL statement gives, as dicts."""
        command, asked = [self.program, os.path.join(self.dir, "db"), *self.kept], f"{self.keys}\n{sql}".encode()
        done = subprocess.run(command, input=asked, capture_output=True)
        if done.returncode and self.kept:
            # a run may just have been killed while it was writing: only one that may write itself can put that right
            with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(*self.kept)) as db:
                db.execute("SELECT 1 FROM sqlite_master").fetchall()
            done = subprocess.run(command, input=asked, capture_output=True)
        if done.returncode:
            why = done.stderr.decode(errors="replace").strip() or f"it ended with {done.returncode}"
            raise Problem(
                f"KakaoTalk's database could not be read: {why} ({versions()}). "
                f"Try again; if it stays like this, report this line: {ISSUES}"
            )
        return json.loads(done.stdout.decode(errors="replace"))


class Nothing:
    """In place of KakaoTalk's database when that cannot be read: its tables with nothing in them, and `kept`."""

    def __init__(self, account, kept):
        self.account, self.kept = account, kept

    def __enter__(self):
        self.db = sqlite3.connect(":memory:", timeout=20)  # a run may just be writing to the archive
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """CREATE TABLE NTChatMessage(chatId, logId, type, authorId, sentAt, message, prevId);
               CREATE TABLE NTChatRoom(chatId, type, linkId, chatName, directChatMemberUserId, displayMemberIds);
               CREATE TABLE NTChatMeta(chatId, type, content);
               CREATE TABLE NTChatLogMeta(chatId, logId, type, content);
               CREATE TABLE NTOpenLink(linkId, linkName);
               CREATE TABLE NTUser(userId, linkId, friendNickName, displayName, nickName);"""
        )
        self.db.execute("ATTACH ? AS kept", (self.kept,))
        self.db.execute("PRAGMA query_only=ON")
        return self

    def __exit__(self, *_):
        self.db.close()

    def query(self, sql):
        try:
            return [dict(r) for r in self.db.execute(sql)]
        except sqlite3.Error as e:
            raise Problem(f"the archive could not be read: {e}") from None


# ---- names -----------------------------------------------------------------------------------------------------------


def newest(db):
    """When the newest message was sent. The numbers of messages grow with time; only one that could not be sent has a
    number out of line, so a look at the highest thousand will do, and takes no time."""
    top = "SELECT sentAt FROM NTChatMessage ORDER BY logId DESC LIMIT 1000"
    return db.query(f"SELECT max(sentAt) t FROM ({top});")[0]["t"] or 0


def oldest(db):
    """When the first message was sent that KakaoTalk has on this Mac. (A few have no time.)"""
    return db.query("SELECT min(sentAt) t FROM NTChatMessage WHERE sentAt>1000000000;")[0]["t"] or 0


def _members(blob):
    try:
        value = plistlib.loads(bytes.fromhex(blob or ""))
    except Exception:  # an empty or unknown format: the room simply has no member names
        return []
    if isinstance(value, dict):
        value = value.get("$objects", [])
    return [v for v in value if isinstance(v, int) and not isinstance(v, bool)]


def people(db):
    """Names by user id, and the user's own id."""
    # the user can have another name in each open chat: the one outside of them comes last, and that is the one that stays
    rows = db.query(
        "SELECT userId id,coalesce(nullif(friendNickName,''),nullif(displayName,''),nickName) name "
        "FROM NTUser ORDER BY linkId=0;"
    )
    names = {r["id"]: name for r in rows if (name := one_line(r["name"]))}
    names.setdefault(db.account, "me")
    return names, db.account


def rooms(db, names, latest=False):
    """All rooms; `latest`: with the time of the last message, the latest first. A room without a name of its own is
    called by its members."""
    last = {}
    if latest:
        for r in db.query(
            # not by the highest number: one that could not be sent has that, whenever it was written
            f"SELECT chatId id,max(sentAt) at FROM NTChatMessage WHERE type%{DELETED} NOT IN {ids(NOTES)} GROUP BY chatId;"
        ):
            last[r["id"]] = r["at"]
    title = {
        r["id"]: one_line(r["content"]) for r in db.query("SELECT chatId id,content FROM NTChatMeta WHERE type=3;")
    }
    link = {r["id"]: one_line(r["name"]) for r in db.query("SELECT linkId id,linkName name FROM NTOpenLink;")}
    found = []
    for r in db.query(
        "SELECT chatId id,type,linkId link,chatName name,directChatMemberUserId partner,hex(displayMemberIds) members "
        "FROM NTChatRoom;"
    ):
        name = one_line(r["name"]) or title.get(r["id"]) or (r["link"] and link.get(r["link"]))
        if not name and r["type"] == 5:
            name = ONESELF
        if not name:
            name = names.get(r["partner"]) or ", ".join([names[m] for m in _members(r["members"]) if m in names][:4])
        kind = "open" if r["link"] else "channel" if r["type"] == 2 else "normal"
        found.append(Room(r["id"], kind, name, last.get(r["id"]) or 0))
    return sorted(found, key=lambda r: -r.last)


ONESELF = "나와의 채팅"  # KakaoTalk's own name for the room with oneself
NUMBER = re.compile(r"#\d+|\d{12,}")  # how a room is named by its number


def seen(name):
    """A name without capitals, spaces and the signs that nobody can see: one kind of ❤ has such a sign, another has not."""
    name = unicodedata.normalize("NFC", name).casefold()
    return "".join(c for c in name if unicodedata.category(c)[0] not in "MCZ")


def plain(name):
    """A name to compare with: its letters and digits. If it has none, its emoji."""
    return "".join(c for c in seen(name) if unicodedata.category(c)[0] in "LN") or seen(name)


def in_name(text, name):
    return bool(seen(text)) and (plain(text) in plain(name) or seen(text) in seen(name))


def pick_room(all_rooms, text):
    """The one room the user means: by #id, by the whole name, or by a part of it that fits only one room."""
    if NUMBER.fullmatch(text):
        fits = [r for r in all_rooms if r.id == int(text.lstrip("#"))]
    else:
        fits = [r for r in all_rooms if in_name(text, r.name)]
        fits = [r for r in fits if plain(r.name) == plain(text)] or fits
    if len(fits) == 1:
        return fits[0]
    if not fits:
        raise Problem(f'no room is called "{text}": see `rooms`')
    shown = "\n".join(f"  #{r.id}  {r.kind}{' (gone)' if r.gone else ''}  {r.name}" for r in fits[:8])
    raise Problem(
        f'{len(fits)} rooms fit "{text}": use the number of the one that is meant, in quotes like "#{fits[0].id}" '
        f'(`rooms "{text}"` also shows when each was used last)\n{shown}'
    )
