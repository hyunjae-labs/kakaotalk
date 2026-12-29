"""Finds messages, in KakaoTalk and in the archive, also by the text in saved photos and files."""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import subprocess
import time
import unicodedata
from collections import Counter

import archive
import kakao_db
import looks
import messages
import reading
from common import HOME, Problem, one_line, when
from daily import behind, trouble
from kakao_db import ids, lit
from messages import COLUMNS, EVERY, LEFT, REACTED, UNSENT, WRITTEN

# what is shown of a message without text; 26 is an answer to another one
WORDLESS = {**kakao_db.KINDS, **dict.fromkeys((6, 12, 20, 25, 26), "emoticon")}
WHOLE = re.compile(r"https?://\S+|\d+(?:[-,./: ]{1,3}\d+){0,5}", re.I)  # an address; an amount, an account number


def day(text, end=False):
    for form in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return int(time.mktime(time.strptime(text, form))) + (86399 if end and len(text) <= 10 else 0)
        except ValueError:
            continue
    raise Problem(f'"{text}" is not a date like 2026-12-21')


# ---- finding ---------------------------------------------------------------------------------------------------------


def words_in(texts):
    """What was typed as [[ways to say the first word], ...]. Every word has to be there; "A|B" is one or the other, and
    these can have spaces in them: "회의 장소|모임 장소"."""
    typed = [w for text in texts for w in ([text] if "|" in text else text.split())]
    words = [[" ".join(way.split()) for way in w.split("|") if way.strip()] for w in typed]
    return [ways for ways in words if ways]


def fits(ways, name):
    """Whether a word, in one of the ways to say it, is in the name of a room or a person."""
    return any(kakao_db.in_name(w, name) for w in ways)


def rooms_meant(rooms, text):
    """The room that --room asks for. By a name, that is also what is gone under the same one: a room that the user left,
    and one that was made anew, are one to them, and two to KakaoTalk. (Without KakaoTalk any of them may be gone.)"""
    here = {(r.kind, r.name if r.gone is None and r.name else r.id): r for r in rooms if not r.gone}
    try:
        room = kakao_db.pick_room(list(here.values()), text)
    except Problem:
        room = kakao_db.pick_room(rooms, text)
    if kakao_db.NUMBER.fullmatch(text) or not room.name:
        return ids([room.id])
    same = [r for r in rooms if (r.kind, r.name) == (room.kind, room.name)]
    return ids({room.id, *(r.id for r in same if r.gone is not False)})


def pairs(numbers):
    """Rows of two numbers each, for VALUES."""
    return ",".join(f"({int(a)},{int(b)})" for a, b in numbers)


def condition(a, words, texts, names, rooms):
    """The search as SQL: which messages to look at, whether one says one of the words, and for each word whether it fits.

    Each word is in the message or its photos, or in the name of the room or the sender, and one at least is said: a
    name alone would bring everything they ever wrote. With --kind, --room or --since that is little enough to list, so
    there a name will do; only not the name of the room that --room gives, which would fit every message in it."""
    where, each, said, named = [WRITTEN], [], [], []
    for ways in words:
        here = []
        # a message can also have its Hangul in single letters, the way macOS writes the names of files
        for w in dict.fromkeys(unicodedata.normalize(form, w) for w in ways for form in ("NFC", "NFD")):
            # a space in a phrase can be a new line in the message: `_` is any one sign
            escaped = re.sub(r"([\\%_])", r"\\\1", w).replace(" ", "_")
            here.append(f"message LIKE {lit('%' + escaped + '%')} ESCAPE '\\'")
        pictures = texts.messages(ways)
        if pictures:
            here.append(f"(chatId,logId) IN (VALUES {pairs(pictures)})")
        sender = f"authorId IN {ids(i for i, n in names.items() if fits(ways, n))}"
        room = f"chatId IN {ids(r.id for r in rooms if fits(ways, r.name))}"
        each.append(f"({' OR '.join([*here, sender, room])})")
        said += here
        named += [sender] if a.room else [sender, room]
    says = f"coalesce({' OR '.join(said) or '1'},0)"
    where.append(f"({' OR '.join([says, *(named if a.kind or a.room or a.since or a.reacted else [])])})")
    if a.room:
        where.append(f"chatId IN {rooms_meant(rooms, a.room)}")
    if a.kind:
        where.append(f"type%{kakao_db.DELETED} IN {ids(t for t, k in kakao_db.KINDS.items() if k == a.kind)}")
    if a.reacted:
        where.append(REACTED)
    if a.mine:
        where.append(f"authorId={int(a.mine)}")
    if a.since:
        where.append(f"sentAt>={day(a.since)}")
    if a.until:
        where.append(f"sentAt<={day(a.until, end=True)}")
    return " AND ".join(where), says, each


def find(db, where, says, limit, fit="0"):
    """How many messages say it, how many only fit by a name, of how many nothing is left because they were deleted, and
    the latest ones. Those that say it come first: many a word is also in the name of somebody who writes a lot. Then
    comes what fits best, by this number."""
    # one pass over the messages for both the counts and the hits; the left join gives the counts without a hit too
    rows = db.query(
        f"WITH h AS MATERIALIZED (SELECT {COLUMNS},{LEFT} here,{says} said,{fit} fit FROM {EVERY} WHERE {where}) "
        "SELECT (SELECT count(*) FROM h WHERE here AND said) saying,"
        "(SELECT count(*) FROM h WHERE here AND NOT said) named,"
        "(SELECT count(*) FROM h WHERE NOT here) lost,x.* FROM (SELECT 1) LEFT JOIN "
        f"(SELECT * FROM h WHERE here ORDER BY said DESC,fit DESC,at DESC,log DESC LIMIT {int(limit)}) x;"
    )
    first = rows[0]
    return first["saying"], first["named"], first["lost"], [r for r in rows if r["log"] is not None]


def beyond(db, a, words, texts, names, rooms, people, me, hits):
    """What to list below the hits, with a line that says what it is. Whoever looks in the chat with one person may mean
    all that this person wrote: so what fits in other rooms. And if nothing fits all of the words, what fits best."""
    title = ""
    anywhere = argparse.Namespace(**{**vars(a), "room": None})
    where, says, each = condition(anywhere, words, texts, names, rooms)
    if a.room and not a.mine:
        chats = rooms_meant(rooms, a.room)
        others = f"chatId IN {chats} AND authorId<>{int(me)} AND {WRITTEN}"
        who = [r["who"] for r in db.query(f"SELECT DISTINCT authorId who FROM {EVERY} WHERE {others} LIMIT 2;")]
        theirs = f"(authorId={who[0]} AND chatId NOT IN {chats})" if len(who) == 1 else "0"
        n, _, _, more = find(db, " AND ".join([theirs, where, says, *each]), says, 3)
        if more:
            latest = f", the latest {len(more)} of {n:,}" if n > len(more) else ""
            return f"What {people.get(who[0], '?')} wrote in other rooms fits too{latest}:", more
        if len(who) == 1 and not hits:
            title = f"Nothing that {people.get(who[0], '?')} wrote in other rooms fits either: try other words."
        where += f" AND (chatId IN {chats} OR {theirs})"
    if hits or len(words) < 2:
        return title, []
    best = "+".join(f"coalesce({word},0)" for word in each)
    more = find(db, f"{where} AND {says}", says, 3, best)[3]
    return "No message fits all of that. The closest:" if more else title, more


# ---- showing ---------------------------------------------------------------------------------------------------------


def labels(names, most=None):
    """How rooms or people are shown, by number: with this number if two would look the same, or one like the user (`me`),
    like nobody or as if it had its number already, and never like a room and a person, which is `가족 · 민수`."""
    short = {i: name.replace("·", " ") for i, name in names.items()}
    short = {i: name if not most or len(name) <= most else name[: most - 1] + "…" for i, name in short.items()}
    looks = {i: kakao_db.plain(name) for i, name in short.items()}  # some signs cannot be seen
    times = Counter(looks.values())
    unclear = {i for i, name in short.items() if times[looks[i]] > 1 or looks[i] in ("me", "") or "#" in name}
    return {i: f"{name} #{i}" if i in unclear else name for i, name in short.items()}


def alone(store, why):
    """What has to be known first when KakaoTalk's own messages could not be searched."""
    ends = when(messages.ends(store))
    return f"! This is from the archive alone, which ends {ends}, because KakaoTalk could not be read: {why}"


def room_labels(rooms, most=None):
    """Open chats are marked: anybody can call one like somebody's family room."""
    marks = {(True, False): " (open chat)", (False, True): " (gone)", (True, True): " (open chat, gone)"}
    shown = labels({r.id: r.name or "(no name)" for r in rooms}, most)
    return {r.id: shown[r.id] + marks.get((r.kind == "open", bool(r.gone)), "") for r in rooms}


def piece(text, at, size):
    """`size` letters of a text around one place in it, and more where that would cut an address or a number in two (but
    not for one that is longer than any real one, which would only fill the page)."""
    start = max(0, min(at - size // 3, len(text) - size))
    end = start + size
    for m in WHOLE.finditer(text):
        if len(m[0]) > 1500:
            continue
        if m.start() < start < m.end():
            start = m.start()
        if m.start() < end < m.end():
            end = m.end()
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def snippet(text, words, size):
    """The part of a message around the first word that was searched, or around what it asks for."""
    low = reading.folded(text)
    at = [p for p in (low.find(reading.folded(w)) for w in words) if p >= 0]
    return piece(text, min(at) if at else looks.place(text, words) or 0, size)


def excerpt(texts, key, ways):
    """What a saved photo or file says about a word: the text around it, or the name of a thing in the photo."""
    found = texts.where(key, ways)
    if not found:
        return ""
    at, thing = found
    return f" (shows {thing})" if thing else f': "{one_line(piece(texts.rows[key][0], at, 60))}"'


def attached(store, texts, m, words, mark, tried):
    """Print where the photos or files of one message are, and what they say about the words. Returns how many are here."""
    here, missing = [], Counter()
    items = store.all("SELECT * FROM items WHERE chat_id=? AND log_id=? ORDER BY idx", m["chat"], m["log"])
    for r in items:
        if r["status"] != "saved":
            missing["not saved", tried or r["late"] >= archive.LATE_TRIES] += 1
        elif not os.path.exists(os.path.join(HOME, r["path"])):
            missing["deleted from the archive", tried] += 1
        else:
            said = [text for text in (excerpt(texts, (m["chat"], m["log"], r["idx"]), ways) for ways in words) if text]
            here.append((len(said), r["path"], said[0] if said else ""))
    most = max((h[0] for h in here), default=0)
    fit = [h for h in here if h[0] == most]  # of many photos in one message, the ones that fit best
    for _, path, said in fit[:4]:
        # a path that would lose something on one line, like two spaces in a row, is quoted: it still has to open
        print(f"    {mark}saved: {path if one_line(path) == path else repr(path)}{said}")
    if len(fit) > 4:
        print(f"    ... and {len(fit) - 4} more next to it")
    for (state, asked), n in missing.items() if items else [(("not saved", tried), 1)]:
        what = f"{n} more of this message" if here else kakao_db.KINDS[m["type"]]
        print(f"    {mark}{what}: {where_else(m, state, asked)}")
    return len(here)


def where_else(m, state, tried):
    """Where a photo or file that is not in the archive can be had, and until when. `tried`: its key was of no use."""
    if m["gone"] or m["deleted"]:
        return state
    now, form = time.time(), "%m-%d %H:%M"
    in_app = m["at"] + archive.IN_APP
    if state == "not saved" and not tried and m["at"] + archive.REACH > now:
        return f"{state} yet; the same search with --get fetches it, until {when(m['at'] + archive.REACH, form)}"
    if in_app > now:
        return f"{state}; the KakaoTalk app still has it until {when(in_app, form)}"
    return state + "; KakaoTalk does not give it out any more"


def blocks(hits, around):
    """What is printed together, the first hit first: a hit and the messages around it, in the order they were sent. Hits
    that are close to each other share one block, or the same lines would come twice."""
    if not around:
        return [[h] for h in hits]
    found = []
    for h in hits:
        block = {(m["chat"], m["log"]): m for m in [*around.get((h["chat"], h["log"]), []), h]}
        for other in [b for b in found if b.keys() & block.keys()]:
            found.remove(other)
            block.update(other)
        found.append(block)
    place = {(h["chat"], h["log"]): i for i, h in enumerate(hits)}
    found.sort(key=lambda b: min(place[k] for k in b if k in place))
    return [[b[k] for k in sorted(b)] for b in found]


def namesakes(words, hits, more, names, people):
    """Whoever asks for the account number that `엄마` sent must not get the one from `하준 엄마`: for each word that hits
    have only in the name of their sender, who else has it in theirs. `more`: not all that was found is shown."""

    def listed(who):
        shown = sorted({people[i] for i in who}, key=lambda n: (len(n), n))
        return ", ".join(shown[:5]) + (f" and {len(shown) - 5} more" if len(shown) > 5 else "")

    for ways in words:
        wrote = {
            h["who"]
            for h in hits
            if fits(ways, names.get(h["who"], ""))
            and not any(reading.folded(w) in reading.folded(h["text"] or "") for w in ways)
        }
        if not wrote:
            continue
        word, plain = "|".join(ways), {kakao_db.plain(w) for w in ways}
        called = {i for i, name in names.items() if fits(ways, name)}
        whole = {i for i in called if kakao_db.plain(names[i]) in plain}
        if whole and not any(h["who"] in whole for h in hits):
            yield f"None of these is by {word}. Others have that in their name: {listed(wrote)}." + (
                " More was found than is shown: look on with --limit, --room or --until." if more else ""
            )
        elif len({people[i] for i in called}) > 1:
            yield f'"{word}" is in the names of {listed(called)}: look at who wrote it.'


def remarks(a, words, hits, more, title, names, rooms, oldest, missing):
    """What one has to know to look again."""
    if words and not hits and not more:
        if a.kind:
            yield "Try it without --kind: that also finds the photos and files sent next to a message that says it."
        if a.room and not title:  # or it was tried already
            yield "Try it without --room: the same people may have written it in another room."
        known = [*names.values(), *(r.name for r in rooms)]
        if not (a.kind or a.room or a.since) and all(any(fits(ways, n) for n in known) for ways in words):
            yield "That is only in names: with --kind, --room or --since the search lists what they sent."
    if oldest and (not hits or (a.since and day(a.since) < oldest)):
        of_room = " of this room" if a.room else ""
        first = when(oldest, "%Y-%m-%d")
        yield f"This Mac has no messages{of_room} from before {first}; the phone may have them."
    if missing:
        chats, last, more = {g["chat"] for g in missing}, missing[0], len(missing) - 1
        if len(chats) > 1:
            what = f"of {len(chats)} rooms (with --room the search says from when)"
        else:
            what = f"of {room_labels(rooms)[last['chat']]} from {when(last['first'])} to {when(last['last'])}"
            what += f", and {more} more before that" if more else ""
        yield f"This Mac lacks messages {what}; the phone may have them."


def beside(h, near, told=()):
    """The photos or files of a message itself, and of the closest two in time that were not shown yet."""
    here = [m for m in near if m["chat"] == h["chat"]]
    close = [m for m in here if abs(m["at"] - h["at"]) <= 300 and (m["chat"], m["log"]) not in told]
    return [m for m in here if m["log"] == h["log"]], sorted(close, key=lambda m: abs(m["at"] - h["at"]))[:2]


def fetch_now(db, config, store, names, rooms, shown, near):
    """`--get`: what the messages that will be shown have with them. Returns why some did not come, and whether it was
    tried."""
    pairs_of = [beside(h, near) for h in shown]
    wanted = {(m["chat"], m["log"]) for own, close in pairs_of for m in own or close if not (m["gone"] or m["deleted"])}
    try:
        with archive.only_one(60):
            errors = archive.get(db, config, store, names, rooms, wanted)
            with contextlib.suppress(Problem, OSError, subprocess.SubprocessError):  # they are here all the same
                reading.read_new(store)
        return errors, True
    except Problem as e:  # the first `sync` can take an hour: what was found is shown all the same
        here = {(r["chat_id"], r["log_id"]) for r in store.all("SELECT * FROM items WHERE status='saved'")}
        old = {(m["chat"], m["log"]) for m in near if m["at"] + archive.REACH <= time.time()}
        left = len(wanted - old - here)
        return {f"{e}. Search again when that is over": left} if left else {}, False


def whole_now(db, store, names, rooms, shown):
    """`--full` and `--get`: the rest of the long texts that will be shown."""
    if not shown:
        return
    which = f"(chatId,logId) IN (VALUES {pairs((m['chat'], m['log']) for m in shown)})"
    saved = archive.get_whole(db, store, which, asked=True)
    if saved:
        messages.remember(store, [r for r in rooms if r.id in {chat for chat, _ in saved}], names)
        for m in shown:
            if text := store.all("SELECT text FROM whole WHERE chatId=? AND logId=?", m["chat"], m["log"]):
                m["text"] = text[0]["text"] or m["text"]


def is_cut(m):
    """Whether this is only the beginning: KakaoTalk keeps 4,000 letters, and counts an emoji as two."""
    return m["type"] == 1 and len((m["text"] or "").encode("utf-16-le", "replace")) // 2 in (3999, 4000)


# ---- the command -----------------------------------------------------------------------------------------------------


def cmd_search(a):
    config = archive.load()
    words = words_in(a.words)
    if not (words or a.room or a.kind or a.since or a.reacted):
        raise Problem("say what to look for: words, or at least --room, --kind, --since or --reacted")
    trouble()
    every = [v for ways in words for v in ways]
    limit = a.limit or (3 if a.around else 10)
    store = archive.Store()
    texts = reading.Texts(store)
    with archive.open_all(config, store) as (db, newest, why):
        names, me = kakao_db.people(db)
        rooms, known = kakao_db.rooms(db, names), messages.writers(store)
        rooms += [r._replace(gone=None) if why else r for r in messages.gone_rooms(store, rooms)]
        names = {**names, **known} if why else {**known, **names}
        people = labels(names, 12)
        a.mine = a.mine and me
        texts.alike = {tuple(ways): looks.alike(db, ways) for ways in words}
        where, says, each = condition(a, words, texts, names, rooms)
        saying, named, lost, hits = find(db, " AND ".join([where, *each]), says, limit)
        title, more = beyond(db, a, words, texts, names, rooms, people, me, hits) if words else ("", [])
        near, around, then = [], {}, []
        for h in (hits or more)[:1] if words and not a.around else []:
            # what was sent next may correct it
            then = db.query(
                f"SELECT {COLUMNS} FROM {EVERY} WHERE chatId={h['chat']} AND logId>{h['log']} "
                f"AND {WRITTEN} AND {LEFT} ORDER BY logId LIMIT 2;"
            )
        if hits or more:
            # photos and the like sent within 5 minutes of a hit; asked in this way it is also quick for many hits
            near = db.query(
                f"WITH h(c,t) AS (VALUES {pairs((h['chat'], h['at']) for h in hits + more)}) SELECT {COLUMNS} FROM {EVERY} "
                f"WHERE type%{kakao_db.DELETED} IN {ids(kakao_db.KINDS)} AND {LEFT} AND EXISTS "
                "(SELECT 1 FROM h WHERE c=chatId AND t BETWEEN sentAt-300 AND sentAt+300) ORDER BY sentAt,logId;"
            )
        errors, tried = {}, False
        if a.get and not why:
            errors, tried = fetch_now(db, config, store, names, rooms, hits + more, near)
        for h in hits if a.around else []:
            for sign, order in (("<", "DESC"), (">", "ASC")):
                around.setdefault((h["chat"], h["log"]), []).extend(
                    db.query(
                        f"SELECT {COLUMNS} FROM {EVERY} WHERE chatId={h['chat']} AND logId{sign}{h['log']} "
                        f"AND {WRITTEN} AND {LEFT} ORDER BY logId {order} LIMIT {int(a.around)};"
                    )
                )
        printed = [*hits, *more, *then, *(m for block in around.values() for m in block)]
        if (a.full or a.get) and not why:
            whole_now(db, store, names, rooms, [m for m in printed if is_cut(m)])
        reacted = {}
        with contextlib.suppress(Problem):  # a KakaoTalk that keeps them in another way can be searched all the same
            reacted = messages.reactions(db, {(m["chat"], m["log"]) for m in printed})
        late = "" if why else behind(newest)
        oldest, missing = 0, []
        if not hits or a.since or a.until:
            begin, end = day(a.since) if a.since else 0, day(a.until, end=True) if a.until else time.time()
            chats = rooms_meant(rooms, a.room) if a.room else None
            oldest = messages.oldest(db, chats)
            missing = messages.gaps(db, chats or ids(r.id for r in rooms if r.kind != "channel"))
            missing = [g for g in missing if g["last"] >= begin and g["first"] <= end]

    if why:
        print(alone(store, why))
        if not archive.keeps_all(config):
            print("It has only what was chosen to be kept: see `status`.")

    def count(n, shown, how=""):
        return f"{n:,} found{how}" + (f", the latest {shown}" if n > shown > 0 else "")

    first = sum(h["said"] for h in hits)
    counts = [count(saying, first)] if saying or not named else []
    if named:
        counts.append(count(named, len(hits) - first, " by the name of the sender or the room"))
    hidden = f" ({lost} more were deleted, with nothing left of them)" if lost else ""
    print(f'"{" ".join(a.words) or a.kind or "messages"}": {", and ".join(counts)}{hidden}')
    for remark in namesakes(words, hits, saying + named > len(hits), names, people):
        print(remark)
    room_of, shown = {r.id: r for r in rooms}, room_labels(rooms, 20)

    def sender(m):
        return "me" if m["who"] == me else people.get(m["who"]) or "?"

    def emoji(m):
        here = reacted.get((m["chat"], m["log"]), {})
        each = [f"{name} {n}" for name, n in sorted(here.items(), key=lambda r: -r[1])]
        return f" [reactions: {', '.join(each[:6])}{', …' if len(each) > 6 else ''}]" if each else ""

    def line(m, mark=""):
        room, where = room_of.get(m["chat"]), shown.get(m["chat"], "?")
        # not in the chat with one person: there the room already says who it was
        if not room or room.kind == "open" or m["who"] == me or names.get(m["who"]) != room.name:
            where += " · " + sender(m)
        text = one_line(m["text"]) or WORDLESS.get(m["type"], "")
        if not a.full:
            text = snippet(text, every, 60 if a.around else 80)
        marks = {
            "not sent": m["log"] == UNSENT,
            "deleted": m["deleted"],
            "only in the archive": m["gone"] and not why,
            "only the beginning: the rest cannot be had here": a.full and is_cut(m),
        }
        state = ", ".join(mark for mark, true in marks.items() if true)
        print(f"{mark}{when(m['at'])} {where}: {text}{f' ({state})' if state else ''}{emoji(m)}")

    def photos(h):
        """Those of a hit itself, or else the closest two in time. Returns how many files are here."""
        own, close = beside(h, near, told)
        n = 0
        for m in own or close:
            told.add((m["chat"], m["log"]))
            state = " (deleted)" if m["deleted"] else ""
            mark = "" if own else f"near it, {when(m['at'], '%H:%M')} {sender(m)}{state}: "
            n += attached(store, texts, m, words, mark, tried)
        return n

    found = {(h["chat"], h["log"]) for h in hits}
    told, files = found | {(m["chat"], m["log"]) for m in more}, 0  # a hit with a photo shows it itself

    def after():
        """What came next, below the first message that is shown."""
        while then:
            m = then.pop(0)
            if (m["chat"], m["log"]) not in told:
                line(m, "    after it, ")

    for i, block in enumerate(blocks(hits, around)):
        if i and a.around:
            print("--")
        for m in block:
            hit = (m["chat"], m["log"]) in found
            line(m, ("> " if hit else "  ") if a.around else "")
            files += photos(m) if hit else 0
            after()
    if title:
        print(title)
    for m in more:
        line(m)
        files += photos(m)
        after()
    if files:
        print(f"(files are in {HOME})")
    for error, n in errors.items():
        print(f"{n} could not be fetched: {error}")
    for remark in remarks(a, words, hits, more, title, names, rooms, oldest, missing):
        print(remark)
    if late:
        print(late)
    return 0 if hits or more else 1
