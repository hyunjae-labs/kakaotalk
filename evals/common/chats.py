"""Puts the KakaoTalk of chats.txt into the home folder of a case: the encrypted database, and what the servers hold."""

import datetime
import hashlib
import json
import os
import pathlib
import plistlib
import pwd
import random
import re
import struct
import sys
import zlib

import encrypted_db

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parents[1] / "skills" / "kakaotalk" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import kakao_db  # noqa: E402

ACCOUNT = ME = 7301944
SHOWN = {  # what can be read in the pictures of photos/
    "parking.jpg": "B3\n라-52",
    "receipt.jpg": "달빛 숯불구이\n모둠구이 3인 57,000\n된장찌개 8,000\n공기밥 4 4,000\n음료 3 9,000\n합계 78,000",
    "menu.jpg": "오늘의 국수\n비빔국수 9,000\n잔치국수 8,000\n들깨칼국수 10,000\n만두 6개 6,000",
}
SERVER = pathlib.Path.home() / "Library/Caches/talk.kakaocdn.net"  # outside.py answers from here
ROOM_TYPES = {"direct": 0, "group": 1, "open": 4, "channel": 2, "self": 5}
MESSAGE_TYPES = {"text": 1, "photo": 2, "album": 27, "file": 18}
DAYS = {"photo": 3, "album": 3, "file": 14}  # how long an address works
TODAY = datetime.datetime.now().replace(second=0, microsecond=0)


def seaside(number, width=480, height=360):
    """A small PNG of the sea with a sun, another one for each number."""
    pick = random.Random(number)
    sky, sea = [pick.randint(90, 250) for _ in range(3)], [pick.randint(20, 160) for _ in range(3)]
    x, y, size, coast = pick.randint(60, 420), pick.randint(40, 150), pick.randint(18, 40), pick.randint(180, 240)
    rows = b""
    for j in range(height):
        color = bytes(sky if j < coast else sea)
        half = int(max(0, size**2 - (j - y) ** 2) ** 0.5)
        left, right = (max(0, x - half), min(width, x + half)) if half and j < coast else (0, 0)
        rows += b"\0" + color * left + b"\xff\xe6\x96" * (right - left) + color * (width - right)

    def part(name, body):
        return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", head) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


def content(name):
    painted = re.fullmatch(r"sea-(\d+)\.png", name)
    return seaside(int(painted[1])) if painted else (HERE / "photos" / name).read_bytes()


def sent(name, kind, at):
    """Puts a photo or file on the server. Returns its address, size and checksum."""
    data = content(name)
    key = hashlib.md5(f"{name}{at}".encode()).hexdigest()
    (SERVER / key).write_bytes(data)
    until = int(at) + DAYS[kind] * 86400
    url = f"https://talk.kakaocdn.net/dna/{key[:6]}/{key}/i_{key[6:14]}{pathlib.Path(name).suffix}"
    return f"{url}?credential=zf3bfu&expires={until}&signature={key[14:30]}", len(data), hashlib.sha1(data).hexdigest()


def attachment(kind, names, at):
    found = [sent(name, kind, at) for name in names]
    if kind == "album":
        urls, sizes, sums = zip(*found)
        return {"imageUrls": urls, "sl": sizes, "csl": [s.upper() for s in sums]}
    url, size, total = found[0]
    more = {"name": names[0]} if kind == "file" else {}
    return {"url": url, "s": size, "cs": total.upper(), **more}


def read(text):
    """The rooms and messages of chats.txt."""
    rooms, messages, people = [], [], {"나": ME}
    for line in text.splitlines():
        if room := re.fullmatch(r"== (.+) \| (\w+)", line):
            rooms.append((len(rooms) + 201, *room.groups()))
        elif message := re.fullmatch(r"-(\d+) (\d\d):(\d\d) (.+?): (.+)", line):
            days, hour, minute, who, what = message.groups()
            at = (TODAY - datetime.timedelta(int(days))).replace(hour=int(hour), minute=int(minute)).timestamp()
            media = re.fullmatch(r"\[(photo|file) (.+)\]", what)
            names = media[2].split() if media and media[1] == "photo" else [media[2]] if media else []
            kind = "album" if len(names) > 1 else media[1] if media else "text"
            deleted = kakao_db.DELETED * what.startswith("[deleted] ")
            what = what.replace("[deleted] ", "")
            shown = {"photo": "사진", "album": f"사진 {len(names)}장", "file": "".join(names)}.get(kind, what)
            more = json.dumps(attachment(kind, names, at)) if names else ""
            people.setdefault(who, len(people) + 1)
            messages.append((rooms[-1][0], MESSAGE_TYPES[kind] + deleted, people[who], int(at), shown, more))
    return rooms, sorted(messages, key=lambda m: m[3]), people


def fill(db, rooms, messages, people):
    db.executescript(
        """CREATE TABLE NTChatMessage(chatId INTEGER, logId INTEGER, type INTEGER, authorId INTEGER, sentAt INTEGER,
             message TEXT, attachment TEXT, prevId INTEGER, PRIMARY KEY(chatId, logId));
           CREATE TABLE NTChatRoom(chatId INTEGER PRIMARY KEY, type INTEGER, linkId INTEGER, chatName TEXT,
             directChatMemberUserId INTEGER, displayMemberIds BLOB);
           CREATE TABLE NTChatMeta(chatId INTEGER, type INTEGER, content TEXT);
           CREATE TABLE NTChatLogMeta(chatId INTEGER, logId INTEGER, type INTEGER, content TEXT);
           CREATE TABLE NTOpenLink(linkId INTEGER, linkName TEXT);
           CREATE TABLE NTUser(userId INTEGER, linkId INTEGER, friendNickName TEXT, displayName TEXT, nickName TEXT);"""
    )
    db.executemany(
        "INSERT INTO NTUser VALUES(?,0,'','',?)", [(i, "하나" if i == ME else who) for who, i in people.items()]
    )
    for number, name, kind in rooms:
        link = number if kind == "open" else 0
        partner = people.get(name, 0) if kind == "direct" else 0
        members = plistlib.dumps([m for m in people.values() if m != ME][:3], fmt=plistlib.FMT_BINARY)
        title = "" if kind in ("direct", "open", "self") else name
        db.execute(
            "INSERT INTO NTChatRoom VALUES(?,?,?,?,?,?)", (number, ROOM_TYPES[kind], link, title, partner, members)
        )
        if link:
            db.execute("INSERT INTO NTOpenLink VALUES(?,?)", (link, name))
    before = {}  # the number of the message before each one in its room
    for i, (room, kind, who, at, *message) in enumerate(messages):
        if room not in before:  # KakaoTalk notes that there was more before that, and who came in
            came = json.dumps({"feedType": 4, "members": [{"userId": who, "nickName": "?"}]})
            for number, note, text in ((2 * room, 1999, None), (2 * room + 1, 0, came)):
                db.execute(
                    "INSERT INTO NTChatMessage VALUES(?,?,?,0,?,?,'',?)", (room, number, note, at, text, number - 1)
                )
            before[room] = 2 * room + 1
        db.execute(
            "INSERT INTO NTChatMessage VALUES(?,?,?,?,?,?,?,?)", (room, 5000 + i, kind, who, at, *message, before[room])
        )
        before[room] = 5000 + i


def main():
    if pathlib.Path.home().samefile(pwd.getpwuid(os.getuid()).pw_dir):
        sys.exit("This would write an invented KakaoTalk over the real one: it is only for the home folder of an eval")
    files = pathlib.Path(kakao_db.FILES)
    settings = pathlib.Path(kakao_db.DATA) / "Preferences"
    for folder in (files, settings, SERVER):
        folder.mkdir(parents=True, exist_ok=True)
    rooms, messages, people = read((HERE / "chats.txt").read_text())
    name, passphrase = kakao_db.derive(ACCOUNT, kakao_db.machine_id())
    encrypted_db.write(os.fspath(files / name), passphrase, lambda db: fill(db, rooms, messages, people))
    mark = hashlib.sha512(str(ACCOUNT).encode()).hexdigest()
    with open(settings / f"{kakao_db.APP}.plist", "wb") as f:
        plistlib.dump({f"DESIGNATEDFRIENDSREVISION:{mark}": 1}, f)
    texts = {hashlib.sha1(content(name)).hexdigest(): text for name, text in SHOWN.items()}
    (SERVER / "texts.json").write_text(json.dumps(texts, ensure_ascii=False))


main()
