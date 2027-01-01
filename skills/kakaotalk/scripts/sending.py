"""Sends messages, photos and files. window.swift works KakaoTalk's window; this file knows from KakaoTalk's own messages
which room is meant, and looks there whether everything has arrived."""

from __future__ import annotations

import contextlib
import json
import os
import plistlib
import subprocess
import sys
import threading
import time

import archive
import kakao_db
import messages
from common import Problem, compiled, one_line, when
from daily import kakaotalk_runs


def window(*command, text="", seconds=90, arrived=None):
    """Run window.swift, which works KakaoTalk's window. Returns its exit code and what it says. `arrived` is asked once
    KakaoTalk has taken everything, and waits until it has been sent: only if it has, the chat is closed."""
    with subprocess.Popen(
        [compiled("window.swift"), *command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as runs:
        slow = threading.Timer(seconds, runs.kill)
        slow.start()
        try:
            body = text.encode()
            with contextlib.suppress(BrokenPipeError):  # it has ended already, and says why
                runs.stdin.write(b"%d\n" % len(body) + body)
                runs.stdin.flush()
            said = runs.stdout.readline().decode()
            if said.strip() == "sent" and arrived:
                slow.cancel()
                close = arrived()
                slow = threading.Timer(150, runs.kill)
                slow.start()
                said = ""
                if close:
                    with contextlib.suppress(BrokenPipeError):
                        runs.stdin.write(b"close\n")
                        runs.stdin.flush()
            rest, errors = runs.communicate()
        finally:
            slow.cancel()
    if runs.returncode < 0:
        return 3, "it took too long: something may lie over KakaoTalk"
    return runs.returncode, (said + rest.decode()).strip() or errors.decode().strip()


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


OPEN = "오픈채팅"  # the word that the window puts before the name of an open chat, when KakaoTalk is in Korean
TEAM = "팀채팅"  # and before the name of a team chat, which the database keeps as a normal room


def short(room, title, people, rival=False):
    """What follows the word before a name: `오픈채팅, …`, `팀채팅, …`, `나와의 채팅, …`. "" if this room is not called in
    that way. In another language the word is not known, but it is not somebody's name: `영희, 민수` is a group, and never Minsu alone.
    `rival`: whether it may be this room; for a group, KakaoTalk's database may lack the name that comes first."""
    first, _, rest = title.partition(", ")
    if kakao_db.ONESELF in (first, room.name):
        return rest if first == room.name else ""
    if first == OPEN:
        return rest if room.kind != "normal" else ""
    if first == TEAM and TEAM not in people:
        return rest if room.kind == "normal" else ""
    return rest if (room.kind != "normal" or rival) and kakao_db.plain(first) not in people else ""


def called(room, title, people, rival=False):
    """Whether the window can call this room so."""
    if room.name == kakao_db.ONESELF:  # there the user's own name follows
        return title.partition(", ")[0] == room.name
    names = (kakao_db.plain(title), kakao_db.plain(short(room, title, people, rival)))
    return bool(room.name) and kakao_db.plain(room.name) in names


def has_members(room, title):
    """The window calls a room without a name by all its members, in any order; the database gives us the first four."""
    return ", " in room.name and set(room.name.split(", ")) <= set(title.split(", "))


def the_one(chats, room, rooms, last, people):
    """The rows of the window that are this room, and whether its last message had to tell. By the name alone only if no
    other room can be called so, because the other one may be further down in the list than was read, or up here instead of
    the one that is meant. `last`: the last message of each room, by number."""

    def same_end(r, chat):
        return bool(last.get(r.id)) and one_line(chat["last"])[:20] == last[r.id][:20]

    sure, told = [], []
    for i, chat in enumerate(chats):
        title = one_line(chat["title"])
        by_name = called(room, title, people)
        if not (by_name or has_members(room, title)):
            continue
        rivals = [r for r in rooms if r.id != room.id and (called(r, title, people, True) or has_members(r, title))]
        if by_name and not rivals:
            sure.append(i)
        if same_end(room, chat) and not any(same_end(r, chat) for r in rivals):
            told.append(i)
    return (sure, False) if len(sure) == 1 else (told, True)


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


def longest(files):
    """How many seconds to wait until everything has been sent: a minute, and more for large files."""
    return min(900, 60 + 2 * sum(os.path.getsize(f) for f in files) // 1_000_000) if files else 20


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
        found, people = kakao_db.rooms(db, names), {kakao_db.plain(name) for name in names.values()}
        room = kakao_db.pick_room(found, a.room)
        if not room.name:
            raise Problem(
                "this room has no name, so it cannot be told apart in KakaoTalk's window: nothing was sent. The user can "
                "send it in KakaoTalk, or give the room a name there; then send again"
            )
        sent = f"FROM NTChatMessage WHERE logId<{messages.UNSENT}"
        after = db.query(f"SELECT max(logId) log {sent} AND chatId={room.id};")[0]["log"] or 0
        # who came or left is not what the window shows of a room
        ends = db.query(
            f"SELECT chatId id,substr(message,1,200) text,max(logId) {sent} AND {messages.WRITTEN} GROUP BY chatId;"
        )
        last = {r["id"]: one_line(r["text"]) for r in ends}
    if not kakaotalk_runs():
        raise Problem("KakaoTalk is not running: open it (`open -a KakaoTalk`), then send again")
    if locked():
        raise Problem("the screen of this Mac is locked, and KakaoTalk's window cannot be used then: nothing was sent")
    for most in (60, 5000):  # the first takes 5 seconds, all of them longer
        chats = listed(most)
        if len(chats) < min(5, len(found)):
            open_again()
            chats = listed(most)
        fits, by_last = the_one(chats, room, found, last, people)
        if fits:
            break
    if len(fits) != 1:
        raise Problem(
            f"it is not certain which room in KakaoTalk's window is {room.name}, because another one can be called so too, or "
            "none is called so: nothing was sent. The user can send it in KakaoTalk, or give the friend or the room a name "
            "there that no other has; then send again"
        )
    what = " and ".join([f'"{one_line(text)}"'] * bool(text) + [os.path.basename(f) for f in files])
    if a.dry_run:
        print(f"Would send to {room.name} (nothing was sent): {what}")
        return 0
    chat = chats[fits[0]]
    how = ["last" if by_last else "name", str(fits[0]), chat["title"], chat["last"]]
    how.append(short(room, chat["title"], people) or chat["title"])

    most = longest(files)

    def arrived(most=most):
        """KakaoTalk's own messages are what counts: it has a file there only when that is uploaded."""
        for _ in range(most):
            texts, n = written(config, room, after, me)
            if (not text or one_line(text) in texts) and n >= len(files):
                return True
            time.sleep(1)
        return False

    code, said = window("send", *how, *files, text=text, seconds=100 + 30 * len(files), arrived=arrived)
    if code == 1:
        raise Problem(f"nothing was sent: {said}")
    whole = arrived(3)
    texts, n = written(config, room, after, me)
    if not whole:
        print(
            f"NOT CONFIRMED: KakaoTalk does not have all of it in {room.name}. Do not send it again before the user looked."
        )
        print(f"It has {n} of {len(files)} photos and files, and these texts: {' | '.join(texts) or 'none'}. {said}")
        return 1
    twice = f" {texts.count(one_line(text))} TIMES, tell the user" if texts.count(one_line(text)) > 1 else ""
    print(f"Sent{twice} to {room.name}, {when(time.time())}: {what}")
    print("Its chat was opened for this, so what was unread there is marked as read.")
    if code:
        print(f"All of it has arrived, but the window needs a look: {said}")
    return 0
