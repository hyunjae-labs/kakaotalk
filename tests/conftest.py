"""A made-up KakaoTalk: an encrypted database with invented rooms and people, and a made-up file server."""

import functools
import hashlib
import http.client
import io
import json
import os
import pathlib
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.response
from types import SimpleNamespace

import pytest

ROOT = tempfile.mkdtemp(prefix="kakaotalk-test-")
os.environ.update(
    KAKAO_DATA=ROOT + "/kakao",
    KAKAO_MACHINE_ID="00000000-1111-2222-3333-444444444444",
    KAKAOTALK_PLUGIN_HOME=ROOT + "/home",
    KAKAOTALK_PLUGIN_LABEL="com.example.kakaotalk-unit-test",
    KAKAOTALK_PLUGIN_KEEP_FREE_GB="0.001",
)
SCRIPTS = pathlib.Path(__file__).parents[1] / "skills" / "kakaotalk" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import archive  # noqa: E402
import common  # noqa: E402
import daily  # noqa: E402
import kakao_db  # noqa: E402
import kakaotalk  # noqa: E402
import reading  # noqa: E402

ACCOUNT = ME = 1234567
MINSU, YUNA = 11, 12
OTHER = 4321  # another account number; the search for the numbers comes to it first
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 500
JPG = b"\xff\xd8\xff\xe0" + b"j" * 700
MP4 = b"\0\0\0\x18ftypisom" + b"v" * 900
ROOMS = {  # id: (type, linkId, chatName, partner, members)
    101: (0, 0, "", MINSU, []),
    102: (1, 0, "가족", 0, []),
    103: (4, 9001, "", 0, []),
    104: (4, 9002, "", 0, []),
    105: (2, 0, "가짜은행", 0, []),
    106: (5, 0, "", 0, []),
    107: (1, 0, "", 0, [MINSU, YUNA]),
}
NORMAL, OPEN, CHANNEL = {101, 102, 106, 107}, {103, 104}, {105}
READER = """#!/usr/bin/env python3
# Stands in for the program that reads photos: what it finds is written in the made-up photo itself.
import json, sys
photo = open(sys.argv[1], "rb").read().decode(errors="replace")
if "BROKEN" in photo:
    sys.exit("no photo")
_, text, things = (photo + "||").split("|")[:3]
print(json.dumps({"text": text, "things": things.split()}))
"""


def photo(text="", things="", start=PNG):
    """A made-up photo that shows this text and these things."""
    return start + f"|{text}|{things}|".encode()


@functools.cache
def compiled(source, *flags):
    """The real programs, but they are not made anew for each test."""
    return shutil.copy(common.compiled(source, *flags), ROOT)


def pytest_sessionfinish():
    shutil.rmtree(ROOT, ignore_errors=True)


class Counted(io.BytesIO):
    """What the server sends; it counts what was really taken."""

    def __init__(self, server, content):
        super().__init__(content)
        self.server = server

    def read(self, size=-1):
        block = super().read(size)
        self.server.sent += len(block)
        return block


class Kakao:
    """`send` puts a message in the database; `files` is what the server gives for an address: the content, another
    address it sends on to, or an error."""

    def __init__(self):
        self.sqlcipher = shutil.which("sqlcipher") or pytest.skip("needs sqlcipher")
        self.now, self.messages, self.files, self.asked = int(time.time()), [], {}, []
        self.reactions = []  # (room, number, type, content)
        self.announces, self.sent = None, 0  # how much the server says is coming, and how much was taken from it

    def send(self, room, kind, text="", ago=60, by=MINSU, **attachment):
        log = 1000 + len(self.messages)
        self.messages.append((room, log, kind, by, self.now - ago, text, json.dumps(attachment)))
        return log

    def gap(self, room, ago=60):
        """What KakaoTalk notes in a room after it was away for days and did not get everything that was sent there."""
        return self.send(room, 1999, None, ago, by=0)

    def media(self, room, kind, content, ago=60, by=MINSU, days=3, **more):
        """A photo, video, voice message or file, with an address that works for `days` after it was sent."""
        url = f"https://talk.kakaocdn.net/{len(self.messages)}?expires={self.now - ago + int(days * 86400)}"
        self.files[url] = content
        total = hashlib.sha1(content).hexdigest().upper()
        text = more.get("name", {3: "동영상", 5: "음성메시지"}.get(kind, "사진")).encode(errors="replace").decode()
        return self.send(room, kind, text, ago, by, **{"url": url, "s": len(content), "cs": total, **more})

    def long(self, room, text, ago=60, by=MINSU, served=True, **more):
        """A long text: KakaoTalk has 4,000 letters of it, and its server the rest."""
        raw, key = text.encode(), f"a1/b2/c-{len(self.messages)}/t_d.txt"
        if served:
            self.files[archive.KEYED + key] = raw
        about = {"path": f"/talkm/{key[3:]}", "k": key, "s": len(raw), "cs": hashlib.sha1(raw).hexdigest(), "sd": True}
        return self.send(room, 1, text[:3999], ago, by, **{**about, **more})

    def react(self, room, log, *names, kind=2, **older):
        """What KakaoTalk notes of the reactions to a message: (name, how many, which one)."""
        new = {"rx": [{"k": 2, "o": o, "c": n, "a": {"ko": name}} for name, n, o in names]}
        said = json.dumps(new if kind == 2 else older["counts"], ensure_ascii=False, separators=(",", ":"))
        self.reactions = [r for r in self.reactions if r[:3] != (room, log, kind)] + [(room, log, kind, said)]

    def file(self, account=ACCOUNT):
        """Where the database of an account is."""
        return pathlib.Path(kakao_db.FILES, kakao_db.derive(account, os.environ["KAKAO_MACHINE_ID"])[0])

    def sql(self, *lines, account=ACCOUNT):
        """Change the database, with the real SQLCipher. Returns what it prints."""
        key = kakao_db.derive(account, os.environ["KAKAO_MACHINE_ID"])[1]
        done = subprocess.run(
            [self.sqlcipher, str(self.file(account))],
            input="\n".join(["PRAGMA cipher_default_compatibility=3;", f"PRAGMA key='{key}';", *lines]),
            capture_output=True,
            text=True,
        )
        assert not done.stderr, done.stderr
        return done.stdout.partition("\n")[2]  # behind the "ok" for the key

    def running(self, *lines):
        """The same while KakaoTalk is running: the changes are only in the -wal file next to the database."""
        self.sql("PRAGMA journal_mode=WAL;", ".dbconfig no_ckpt_on_close on", *lines)

    def signed_in(self, *accounts):
        """What KakaoTalk's settings keep of the accounts that were used here: a hash of each number (0 is nobody)."""
        settings = pathlib.Path(kakao_db.DATA, "Preferences", f"{kakao_db.APP}.plist")
        settings.parent.mkdir(parents=True, exist_ok=True)
        hashes = [hashlib.sha512(str(n).encode()).hexdigest() for n in (0, *accounts)]
        settings.write_bytes(plistlib.dumps({f"SOMETHINGREVISION:{h}": 1 for h in hashes}))

    def write(self, account=ACCOUNT, ago=0):
        """Make the database of an account that was used so many seconds ago."""
        self.file().parent.mkdir(parents=True, exist_ok=True)
        self.file(account).unlink(missing_ok=True)

        def row(table, values):
            shown = ["NULL" if v is None else str(v) if isinstance(v, int) else kakao_db.lit(v) for v in values]
            return f"INSERT INTO {table} VALUES({','.join(shown)});"

        def blob(members):
            return f"X'{plistlib.dumps(members, fmt=plistlib.FMT_BINARY).hex()}'" if members else "NULL"

        sql = [
            "CREATE TABLE NTChatMessage(chatId INTEGER,logId INTEGER,type INTEGER,authorId INTEGER,sentAt INTEGER,"
            "message TEXT,attachment TEXT,prevId INTEGER);",
            "CREATE INDEX by_number ON NTChatMessage(chatId,logId);",
            "CREATE INDEX by_type ON NTChatMessage(chatId,type);",
            "CREATE TABLE NTChatRoom(chatId,type,linkId,chatName,directChatMemberUserId,displayMemberIds);",
            "CREATE TABLE NTChatMeta(chatId,type,content);",
            "CREATE TABLE NTChatLogMeta(chatId INTEGER,logId INTEGER,type INTEGER,content TEXT);",
            "CREATE TABLE NTOpenLink(linkId,linkName);",
            "CREATE TABLE NTUser(userId,linkId,friendNickName,displayName,nickName);",
            row("NTUser", [ME, 0, "", "", "하나"]),
            row("NTUser", [ME, 9001, "", "등산왕", "등산왕"]),  # in that open chat
            row("NTUser", [MINSU, 0, "", "민수😀", "민수"]),
            row("NTUser", [YUNA, 0, "유나", "yuna", ""]),
            row("NTOpenLink", [9001, "등산 모임"]),
            row("NTOpenLink", [9002, "사진 교환"]),
        ]
        for room, (kind, link, title, partner, members) in ROOMS.items():
            sql.append(
                f"INSERT INTO NTChatRoom VALUES({room},{kind},{link},{kakao_db.lit(title)},{partner},{blob(members)});"
            )
        before = {}  # each message has the number of the one before it, also when that one is not here
        for room, log, kind, by, at, text, attachment in self.messages:
            if room not in before:  # a real room begins with what nobody wrote: there was more before, and who came in
                came = json.dumps(
                    {"feedType": 4, "members": [{"userId": MINSU, "nickName": "민수"}]}, ensure_ascii=False
                )
                sql.append(row("NTChatMessage", (room, 2, 1999, 0, at, None, "", 0)))
                sql.append(row("NTChatMessage", (room, 3, 0, 0, at, came, "", 1)))
            sql.append(row("NTChatMessage", (room, log, kind, by, at, text, attachment, before.get(room, 3))))
            before[room] = 1 if kind == 1999 else log
        sql += [row("NTChatLogMeta", r) for r in self.reactions]
        self.sql(*sql, account=account)
        os.utime(self.file(account), (self.now - ago,) * 2)

    def https_open(self, request):
        """The server. It takes the place of the network only: what `archive` asks it with is the real `urllib`."""
        url, headers, status = request.full_url, http.client.HTTPMessage(), 200
        self.asked.append(url)
        content, ends = self.files.get(url), re.search(r"expires=(\d+)", url)
        if isinstance(content, Exception):
            raise content
        if content is None or (ends and int(ends[1]) < time.time()):
            content, status = b"", 410
        elif isinstance(content, str):
            headers["Location"], content, status = content, b"", 302
        elif self.announces:
            headers["Content-Length"] = str(self.announces)
        answer = urllib.response.addinfourl(Counted(self, content), headers, url, status)
        answer.msg = ""
        return answer

    http_open = https_open


def ours(folder):
    """A folder these tests may empty. They delete whole folders, and if the plugin was imported before the lines above,
    these would be the real archive and KakaoTalk's own data. So anything outside ROOT ends the run."""
    if not os.path.abspath(folder).startswith(ROOT + os.sep):
        raise RuntimeError(f"{folder} does not belong to these tests: nothing was deleted, and no test is run")
    return folder


for each in (kakao_db.DATA, archive.HOME):
    ours(each)


@pytest.fixture
def kakao(monkeypatch, tmp_path):
    for folder in (kakao_db.DATA, archive.HOME):
        shutil.rmtree(ours(folder), ignore_errors=True)
    made = Kakao()
    for scheme in ("http", "https"):
        monkeypatch.setitem(archive.OPENER.handle_open, scheme, [made])
    archive.STOP.clear()  # a run that was stopped in the test before is not this one
    monkeypatch.setattr(archive.STOP, "wait", lambda seconds: False)
    monkeypatch.setattr(kakao_db, "compiled", compiled)
    monkeypatch.setattr(daily, "PLIST", str(tmp_path / "daily.plist"))
    made.launchd, made.told = [], []  # what launchctl was asked, and what the user was told
    monkeypatch.setattr(daily, "launchctl", lambda *args: made.launchd.append(args) or SimpleNamespace(returncode=113))
    monkeypatch.setattr(daily, "notify", lambda kind, n=0: made.told.append(kind) or True)
    monkeypatch.setattr(daily, "kakaotalk_runs", lambda: True)
    made.reader = tmp_path / "read_media"
    made.reader.write_text(READER)
    made.reader.chmod(0o700)
    monkeypatch.setattr(reading, "reader", lambda: str(made.reader))
    yield made
    left = [p.name for p in pathlib.Path(archive.HOME).rglob(".*") if p.name.startswith((".copy-", ".part-"))]
    assert not left, "a copy of the database or half a file was left"


@pytest.fixture
def run(monkeypatch, capsys):
    """Run a command the way Claude does. Returns (exit code, output, error output)."""

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["kakaotalk", *args])
        code = kakaotalk.main()
        shown = capsys.readouterr()
        return code, shown.out, shown.err

    return call


@pytest.fixture
def ready(kakao):
    """Set up without the search for the account number: `ready(rooms="all")` chooses the rooms and writes the database."""

    def make(rooms="all", since=None, **kinds):
        kakao.write()
        config = {"account": ACCOUNT, "kinds": {**archive.RECOMMENDED, **kinds}}
        config.update(rooms=archive.room_rule(rooms), since=since or kakao.now - 30 * 86400)
        archive.save(config)

    return make


def saved():
    """What lies in the archive: {path: content}."""
    home = pathlib.Path(archive.HOME)
    return {
        str(p.relative_to(home)): p.read_bytes()
        for folder in archive.FOLDERS.values()
        for p in sorted((home / folder).rglob("*"))
        if p.is_file() and not p.name.startswith(".part-")
    }


def items():
    return {r["log_id"]: dict(r) for r in archive.Store().all("SELECT * FROM items ORDER BY log_id,idx")}
