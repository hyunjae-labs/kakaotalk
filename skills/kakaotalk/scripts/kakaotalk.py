#!/usr/bin/env python3
"""Search KakaoTalk messages on this Mac and keep them, and photos, videos, files and voice messages before they expire.

setup                                find the account and check that the database opens
rooms [NAME] [--limit N]             rooms, the latest conversation first (`*`: kept)
config [--rooms all|normal|open|none] [--add ROOM ...] [--except ROOM ...]
       [--text|--photo|--video|--file|--voice all|except-open|off] [--recommended]   what is kept; alone: show it
sync                                 save everything new now
forget ROOM                          leave a room out from now on, and delete all that was saved from it
auto on [--at HH:MM] | off           the same by itself: every half hour, after every login and once a day
search [WORD ...] [--room R] [--kind K] [--since DATE] [--until DATE] [--limit N] [--around N] [--full]
       [--get] [--reacted] [--mine]  in messages, and in the text of saved photos and files; "A|B": either word or phrase.
                                     `--get`: fetch the photos and files of what is found; `--full`: whole messages, also
                                     the long ones; `--reacted`: with an emoji reaction; `--mine`: written by the user
send ROOM [TEXT] [--file FILE ...] [--dry-run]
                                     send it (`-`: the text comes from the input), and check that it arrived
status
uninstall                            end the automatic run and delete its program; what was saved stays
"""

from __future__ import annotations

import argparse
import errno
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # the automatic run starts this file through a link

import archive  # noqa: E402
import daily  # noqa: E402
import kakao_db  # noqa: E402
import messages  # noqa: E402
import reading  # noqa: E402
import search  # noqa: E402
import sending  # noqa: E402
from common import HOME, Problem, megabytes, when  # noqa: E402

# ---- setting up ------------------------------------------------------------------------------------------------------


OFF = """
Automatic saving is off, and stays off unless the user asks for it. If they have asked, `config` prints what to ask them
first. Otherwise you may say in one sentence that it exists: photos cannot be fetched after 20 days, and leaving a room
deletes its messages, so on request this Mac keeps a copy of what is new."""

# Printed at the moment when they have to be asked: in the instructions they were forgotten, or asked too early.
QUESTIONS = """No rooms are chosen yet, and nothing is being kept.
If the user wants automatic saving, end your turn now with these two questions, in their language, unless they have
answered them already. Let them answer in their own words; do not make it a list of options.

  Just tell me two things. If you are not sure, say "you decide".

  1. Which rooms should I keep? Say it any way you like: "only the family and work rooms", "everything but open chats",
     "show me the rooms". If you cannot decide, say "all rooms".

  2. What should I keep? Messages can disappear from KakaoTalk, for example when you leave a room, so I keep a copy.
     Photos, videos, files and voice messages cannot be fetched any more some weeks later, so I save them before that,
     and read the text in them (only on this Mac) so that you can find them by it. I suggest all messages, photos, files
     and voice messages, and the videos of all rooms but open chats. Say "as you suggest", or only what you want different.

The answer goes into `config`; after that come `sync` and `auto on`."""


def cmd_setup(a):
    try:
        config = archive.load()
    except Problem:
        config = {}
    before = config.get("account")
    config["account"] = kakao_db.find_account(before)
    if before not in (None, config["account"]):  # what was chosen are the rooms of the other account
        config = {k: v for k, v in config.items() if k not in ("rooms", "past", "since")}
    config.setdefault("kinds", dict(archive.RECOMMENDED))
    archive.save(config)
    with archive.open_db(config) as db:
        names, me = kakao_db.people(db)
        n = db.query("SELECT count(*) n FROM NTChatMessage;")[0]["n"]
        since, until = when(kakao_db.oldest(db), "%Y-%m-%d"), when(kakao_db.newest(db))
    print(f"Ready: the KakaoTalk of {names[me]}, {n:,} messages, {since} to {until}. Search works now.")
    try:
        reading.reader()
    except (Problem, OSError, subprocess.SubprocessError) as e:
        print(f"Photos can be saved, but the text in them cannot be searched: {e}")
    if "rooms" not in config:
        print(OFF)


# ---- what is kept ----------------------------------------------------------------------------------------------------


def cmd_rooms(a):
    config, store = archive.load(), archive.Store()
    daily.trouble()
    with archive.open_all(config, store) as (db, _, why):
        found = kakao_db.rooms(db, kakao_db.people(db)[0], latest=True)
    gone = messages.gone_rooms(store, found)
    if why:
        print(search.alone(store, why))
        found, gone = [r._replace(gone=None) for r in gone], []
    if a.name:
        shown = [r for r in found + gone if kakao_db.in_name(a.name, r.name)]
    else:
        shown = [r for r in found if r.kind != "channel"]
    if a.name and not shown:
        print(f'No room has "{a.name}" in its name.')
    for r in shown[: a.limit]:
        kept = "*" if "rooms" in config and not r.gone and archive.wants(config, r) else " "
        mark = "  (gone)" if r.gone else ""
        print(f"{kept} {when(r.last, '%Y-%m-%d')}  {r.kind:7}  {r.name or '(no name)'}  #{r.id}{mark}")
    more = len(shown) - a.limit
    count = {k: sum(r.kind == k for r in found) for k in ("normal", "open", "channel")}
    print(
        (f"... and {more} more. " if more > 0 else "")
        + f"All: {count['normal']} normal, {count['open']} open chats, {count['channel']} channels (ads and notices)"
        + (f", {len(gone)} gone (KakaoTalk does not have them any more; what was kept is here)." if gone else ".")
    )
    return 0 if shown else 1


def room_names(store, found):
    gone = messages.gone_rooms(store, found)
    if not found:  # KakaoTalk cannot be read now, so it is not known which are gone
        gone = [r._replace(gone=None) for r in gone]
    return search.room_labels(found + gone)


def describe(config, names):
    rule = config["rooms"]
    base = [k for k in ("normal", "open", "channel") if rule[k]]
    text = "all rooms" if len(base) == 3 else " and ".join({"open": "open chats"}.get(k, k + " rooms") for k in base)
    if rule["add"]:
        text = (text + " + " if text else "") + ", ".join(names.get(i, f"#{i}") for i in rule["add"])
    if rule["except"]:
        text += " except " + ", ".join(names.get(i, f"#{i}") for i in rule["except"])
    kinds = ", ".join(f"{k} {v}" for k, v in config["kinds"].items())
    named = [names[i] for i in rule["add"] if names.get(i, "").endswith("(open chat)")]
    limited = [k for k, v in config["kinds"].items() if v == "except-open"]
    if named and limited:
        kinds += f"; {' and '.join(limited)} also from {', '.join(named)}, because it is kept by name"
    return f"Rooms: {text or 'none'}\nKinds: {kinds}"


def cmd_config(a):
    config = archive.load()
    with archive.open_db(config) as db:
        names, _ = kakao_db.people(db)
        found = kakao_db.rooms(db, names)
    add, leave_out = ([kakao_db.pick_room(found, t).id for t in texts or []] for texts in (a.add, a.leave_out))
    choice = {"kinds": dict(archive.RECOMMENDED) if a.recommended else dict(config["kinds"])}
    choice["kinds"].update({k: getattr(a, k) for k in archive.RECOMMENDED if getattr(a, k)})
    if a.rooms:
        choice["rooms"] = archive.room_rule(a.rooms, add, leave_out)
    elif add or leave_out:
        choice["rooms"] = archive.changed_rule(config.get("rooms") or archive.room_rule("none"), add, leave_out)
    changed = archive.choose(config, **choice)
    if "rooms" not in config:
        print(QUESTIONS)
        return
    print(describe(config, room_names(archive.Store(), found)))
    print(f"That is {sum(archive.wants(config, r) for r in found)} of {len(found)} rooms today.")
    if changed:
        print("Run `sync` now: it saves what can still be fetched.")


def cmd_forget(a):
    config, store = archive.load(), archive.Store()
    with archive.only_one(60):
        with archive.open_all(config, store) as (db, _, why):
            found = kakao_db.rooms(db, kakao_db.people(db)[0])
        gone = messages.gone_rooms(store, found)
        if why:  # it is not known which are gone, so none may be taken for one that cannot come back
            gone = [r._replace(gone=None) for r in gone]
        room = kakao_db.pick_room(found + gone, a.room)
        if not room.gone and "rooms" in config and archive.wants(config, room):
            # or the next run would copy it all again
            archive.choose(config, rooms=archive.changed_rule(config["rooms"], [], [room.id]))
        files, said = store.forget(room.id)
    print(
        f"Deleted from the archive, all that was saved from {room.name or '(no name)'}: {files:,} photos and other files, "
        f"{said:,} messages. The room is not kept any more."
    )
    if not (room.gone or why):
        print("KakaoTalk itself still has its messages on this Mac, so a search goes on finding them there.")


def totals(rows, key):
    """[(room or kind, (how many files, how many bytes))], the most bytes first."""
    found = {}
    for r in rows:
        n, size = found.get(r[key], (0, 0))
        found[r[key]] = (n + 1, size + r["size"])
    return sorted(found.items(), key=lambda f: -f[1][1])


def cmd_status(a):
    config, store = archive.load(), archive.Store()
    daily.trouble()
    found, missing, broken = [], [], False
    count = f"SELECT count(*) n FROM {{}} WHERE {messages.WRITTEN}"
    kept = f"{store.all(count.format('messages'))[0]['n']:,}"
    try:
        with archive.open_db(config, store) as db:
            found = kakao_db.rooms(db, kakao_db.people(db)[0])
            oldest, newest = kakao_db.oldest(db), kakao_db.newest(db)
            if gone := db.query(f"{count.format(messages.EVERY)} AND gone;")[0]["n"]:
                kept += f", {gone:,} of them no longer in KakaoTalk"
            if "rooms" in config:
                missing = archive.gaps(db, config, found)
        print(f"Search works. KakaoTalk's messages on this Mac: {when(oldest, '%Y-%m-%d')} to {when(newest)}")
        if behind := daily.behind(newest):
            print(behind)
    except Problem as e:
        broken, ends = True, messages.ends(store)
        only = f"KakaoTalk could not be read, so a search finds only what is in the archive, which ends {when(ends)}"
        print(f"{only if ends else 'Search does not work now'}: {e}")
    if "rooms" not in config:
        print(
            "Automatic saving is off: search works, and nothing is being kept. That is fine unless the user wants it."
        )
        return int(broken)
    names = room_names(store, found)
    print(describe(config, names))
    last = store.all("SELECT * FROM runs ORDER BY rowid DESC LIMIT 1")
    if last:
        r = last[0]
        print(
            f"Last run: {when(r['started'])}{' (automatic)' if r['auto'] else ''}: {r['saved'] or 0} saved, "
            f"{r['failed'] or 0} failed, {r['missed'] or 0} missed" + (f". {r['note']}" if r["note"] else "")
        )
    saved = store.all("SELECT kind,chat_id,path,size FROM items WHERE status='saved'")
    here = [r for r in saved if os.path.exists(os.path.join(HOME, r["path"]))]
    kinds = ", ".join(f"{kind} {n:,} ({megabytes(size)})" for kind, (n, size) in totals(here, "kind"))
    print(f"Messages kept: {kept}")
    print(f"Saved: {kinds or 'nothing yet'}")
    by_room = totals(here, "chat_id")
    for room, (n, size) in by_room[:5]:
        print(f"  {names.get(room, f'#{room}')}: {n:,} ({megabytes(size)})")
    if len(by_room) > 5:
        print(f"  ... and less in {len(by_room) - 5} more rooms")
    lost = {r["status"]: r["n"] for r in store.all("SELECT status,count(*) n FROM items GROUP BY status")}
    print(
        f"Missed: {lost.get('missed', 0)}, to be tried again: {lost.get('failed', 0)}, "
        f"already expired when it was chosen: {lost.get('before', 0)}"
        + (f", deleted from the archive: {len(saved) - len(here)}" if len(saved) > len(here) else "")
    )
    in_app = store.all(
        "SELECT chat_id,group_concat(DISTINCT kind) kinds,count(*) n,min(sent_at) first,max(sent_at) last FROM items "
        f"WHERE status='missed' AND sent_at>? AND chat_id IN {kakao_db.ids(r.id for r in found)} "
        "GROUP BY chat_id ORDER BY first",
        time.time() - archive.IN_APP,
    )
    for r in in_app[:10]:
        sent = when(r["first"]) + (f" to {when(r['last'])}" if r["last"] > r["first"] else "")
        until = when(r["first"] + archive.IN_APP, "%m-%d %H:%M")
        print(
            f"  missed in {names[r['chat_id']]}: {r['n']} ({r['kinds']}), sent {sent}; "
            f"the KakaoTalk app has {'it' if r['n'] == 1 else 'the first'} until {until}"
        )
    if len(in_app) > 10:
        print(f"  ... and in {len(in_app) - 10} more rooms, of which the app has the first later")
    if missing:
        print(
            "This Mac or KakaoTalk was off, and messages from then are missing. Photos and files among them were not saved; "
            "the phone has them until about two weeks after they were sent:"
        )
    for g in missing[:10]:
        print(f"  {names[g['chat']]}: from {when(g['first'])} to {when(g['last'])}")
    if len(missing) > 10:
        print(f"  ... and {len(missing) - 10} more like these")
    read = {
        r["kind"]: r
        for r in store.all(
            "SELECT i.kind,sum(t.error='' AND (t.text!='' OR t.things!='')) n,sum(t.error!='') bad "
            "FROM texts t JOIN items i USING(chat_id,log_id,idx) GROUP BY i.kind"
        )
    }
    print(
        "Read for search: "
        + (", ".join(f"{r['n']} {kind}s" for kind, r in sorted(read.items(), reverse=True)) or "nothing yet")
        + f", {sum(r['bad'] for r in read.values())} could not be read"
    )
    daily.automatic()
    print(f"Folder: {HOME} ({shutil.disk_usage(HOME).free / 1e9:.0f} GB free on this Mac)")
    return int(broken)


# ---- the command line ------------------------------------------------------------------------------------------------


def main():
    p = argparse.ArgumentParser(
        prog="kakaotalk", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")
    sub.add_parser("setup").set_defaults(run=cmd_setup)
    c = sub.add_parser("rooms")
    c.add_argument("name", nargs="?")
    c.add_argument("--limit", type=int, default=20)
    c.set_defaults(run=cmd_rooms)
    c = sub.add_parser("config")
    c.add_argument("--rooms", choices=list(archive.PRESETS))
    c.add_argument("--add", action="append", metavar="ROOM")
    c.add_argument("--except", action="append", metavar="ROOM", dest="leave_out")
    c.add_argument("--recommended", action="store_true")
    for kind in archive.RECOMMENDED:
        c.add_argument("--" + kind, choices=["all", "except-open", "off"])
    c.set_defaults(run=cmd_config)
    c = sub.add_parser("forget")
    c.add_argument("room")
    c.set_defaults(run=cmd_forget)
    c = sub.add_parser("sync")
    c.add_argument("--auto", action="store_true", help=argparse.SUPPRESS)
    c.add_argument("--new", action="store_true", help=argparse.SUPPRESS)
    c.set_defaults(run=daily.cmd_sync)
    c = sub.add_parser("auto")
    c.add_argument("what", choices=["on", "off"])
    c.add_argument("--at", metavar="HH:MM")
    c.set_defaults(run=daily.cmd_auto)
    sub.add_parser("daily").set_defaults(run=daily.cmd_daily)  # what launchd starts through daily_run.c
    sub.add_parser("uninstall").set_defaults(run=daily.cmd_uninstall)
    c = sub.add_parser("search")
    c.add_argument("words", nargs="*")
    c.add_argument("--room")
    c.add_argument("--kind", choices=list(archive.FOLDERS))
    c.add_argument("--since")
    c.add_argument("--until")
    c.add_argument("--limit", type=int)
    c.add_argument("--around", type=int, default=0)
    c.add_argument("--full", action="store_true")
    c.add_argument("--get", action="store_true")
    c.add_argument("--reacted", action="store_true")
    c.add_argument("--mine", action="store_true")
    c.set_defaults(run=search.cmd_search)
    c = sub.add_parser("send")
    c.add_argument("room")
    c.add_argument("text", nargs="?")
    c.add_argument("--file", action="append")
    c.add_argument("--dry-run", action="store_true")
    c.set_defaults(run=sending.cmd_send)
    sub.add_parser("status").set_defaults(run=cmd_status)
    a = p.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that the copy of the database is deleted
    try:
        daily.update_copy()
        return a.run(a) or 0
    except Problem as e:
        print(f"kakaotalk: {e}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.OperationalError) as e:
        if getattr(e, "errno", None) != errno.ENOSPC and "disk is full" not in str(e):
            raise
        print("kakaotalk: there is no space left on this Mac: the user has to make room", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
