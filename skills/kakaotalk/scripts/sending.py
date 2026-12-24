"""Sends messages, photos and files. window.swift works KakaoTalk's window; this file knows from KakaoTalk's own messages
which room is meant, and looks there whether everything has arrived."""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
import time

import archive
import kakao_db
import messages
from common import Problem, compiled, one_line, when
from daily import kakaotalk_runs


def window(*command, text="", seconds=90):
    """Run window.swift, which works KakaoTalk's window. Returns its exit code and what it says."""
    try:
        done = subprocess.run(
            [compiled("window.swift"), *command], input=text, capture_output=True, text=True, timeout=seconds
        )
    except subprocess.TimeoutExpired:
        return 3, "it took too long: something may lie over KakaoTalk"
    return done.returncode, done.stdout.strip() or done.stderr.strip()


def locked():
    shown = subprocess.run(["/usr/sbin/ioreg", "-n", "Root", "-d1", "-a"], capture_output=True).stdout
    return bool(shown) and bool(plistlib.loads(shown).get("IOConsoleLocked"))


def listed(most):
    code, said = window("rooms", str(most))
    if code:
        raise Problem(f"nothing was sent: {said}")
    return json.loads(said)


def open_again():
    """After a search the window can go on showing only what was found; only a new start of KakaoTalk ends that."""
    subprocess.run(["/usr/bin/osascript", "-e", 'tell application "KakaoTalk" to quit'], capture_output=True)
    for _ in range(20):
        if not kakaotalk_runs():
            break
        time.sleep(0.5)
    subprocess.run(["/usr/bin/open", "-a", "KakaoTalk"], capture_output=True)
    time.sleep(8)


def the_one(chats, name, last):
    """The row of the room in the window: by its name, and if several are called so, by its last message. The window puts a
    word for the kind of room before some names (`오픈채팅, …`), and calls a room without a name by all its members, in any
    order."""

    def called(chat):
        title = one_line(chat["title"])
        if name == kakao_db.ONESELF:  # there the user's own name follows
            return title.partition(", ")[0] == name
        return kakao_db.plain(name) in (kakao_db.plain(title), kakao_db.plain(title.partition(", ")[2]))

    def same_end(chat):
        return bool(last) and one_line(chat["last"])[:20] == last[:20]

    fits = [i for i, c in enumerate(chats) if called(c)]
    if not fits and ", " in name:
        names = set(name.split(", "))
        fits = [i for i, c in enumerate(chats) if names <= set(one_line(c["title"]).split(", ")) and same_end(c)]
    return fits if len(fits) < 2 else [i for i in fits if same_end(chats[i])]


def written(config, room, after, me):
    """What the user has sent to this room after this message: the texts, and how many photos and files."""
    with archive.open_db(config) as db:
        found = db.query(
            f"SELECT type,message text,attachment FROM NTChatMessage WHERE chatId={room.id} AND authorId={me} "
            f"AND logId>{after} AND logId<{messages.UNSENT} ORDER BY logId;"
        )
    texts = [one_line(r["text"]) for r in found if r["type"] == 1]
    files = [json.loads(r["attachment"]) for r in found if r["type"] in kakao_db.KINDS]
    return texts, sum(len(f.get("imageUrls") or [0]) for f in files)


def cmd_send(a):
    text = (sys.stdin.read() if a.text == "-" else a.text or "").strip()
    files = [os.path.abspath(os.path.expanduser(f)) for f in a.file or []]
    if not (text or files):
        raise Problem("there is nothing to send")
    for f in files:
        if not os.path.isfile(f):
            raise Problem(f"there is no file {f}: nothing was sent")
    config = archive.load()
    with archive.open_db(config) as db:
        names, me = kakao_db.people(db)
        found = kakao_db.rooms(db, names)
        room = kakao_db.pick_room(found, a.room)
        last = db.query(
            f"SELECT logId log,message text FROM NTChatMessage WHERE chatId={room.id} "
            f"AND logId<{messages.UNSENT} ORDER BY logId DESC LIMIT 1;"
        )
    if not kakaotalk_runs():
        raise Problem("KakaoTalk is not running: open it (`open -a KakaoTalk`), then send again")
    if locked():
        raise Problem("the screen of this Mac is locked, and KakaoTalk's window cannot be used then: nothing was sent")
    for most in (60, 5000):  # the first takes 5 seconds, all of them longer
        chats = listed(most)
        if len(chats) < min(5, len(found)):
            open_again()
            chats = listed(most)
        if fits := the_one(chats, room.name, one_line(last[0]["text"]) if last else ""):
            break
    if len(fits) != 1:
        raise Problem(
            f"{len(fits)} rooms in KakaoTalk's window fit {room.name}: nothing was sent. The user has to send it"
        )
    what = " and ".join([f'"{one_line(text)}"'] * bool(text) + [os.path.basename(f) for f in files])
    if a.dry_run:
        print(f"Would send to {room.name} (nothing was sent): {what}")
        return 0
    code, said = window("send", str(fits[0]), chats[fits[0]]["title"], *files, text=text, seconds=100 + 30 * len(files))
    if code == 1:
        raise Problem(f"nothing was sent: {said}")
    for _ in range(40 if files else 10):  # KakaoTalk's own messages are what counts; a file has to be uploaded first
        texts, n = written(config, room, last[0]["log"] if last else 0, me)
        if (not text or one_line(text) in texts) and n >= len(files):
            break
        time.sleep(1)
    else:
        print(
            f"NOT CONFIRMED: KakaoTalk does not have all of it in {room.name}. Do not send it again before the user looked."
        )
        print(f"It has {n} of {len(files)} photos and files, and these texts: {' | '.join(texts) or 'none'}. {said}")
        return 1
    twice = f" {texts.count(one_line(text))} TIMES, tell the user" if texts.count(one_line(text)) > 1 else ""
    print(f"Sent{twice} to {room.name}, {when(time.time())}: {what}")
    print("Its chat was opened for this, so what was unread there is marked as read.")
    return 0
