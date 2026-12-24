"""The messages in the archive: a copy of what KakaoTalk has on this Mac, which stays when it is gone from there.

KakaoTalk drops the messages of a room when the user leaves it, and those of all channels when they sign in anew. One that
was deleted for everyone it only marks as deleted: its words are still there.
"""

from __future__ import annotations

from kakao_db import DELETED, KINDS, NOTES, Room, ids

STEP = 50_000  # how many are copied at a time
UNSENT = 2**63 - 1  # the number of one that could not be sent

# ---- asking for them -------------------------------------------------------------------------------------------------

FIELDS = "chatId,logId,type,authorId,sentAt,message,prevId"
SAME = "m.chatId=a.chatId AND m.logId=a.logId"
# Every message there is, in place of a table: KakaoTalk's own, and those that only the archive has (`gone`). KakaoTalk does
# not empty what was deleted; should it ever do that, the archive still has the words.
EVERY = (
    f"(SELECT chatId,logId,type,authorId,sentAt,CASE WHEN type>={DELETED} AND coalesce(message,'')='' THEN "
    f"(SELECT a.message FROM kept.messages a WHERE {SAME}) ELSE message END message,0 gone FROM NTChatMessage m UNION ALL "
    "SELECT chatId,logId,type,authorId,sentAt,message,1 FROM kept.messages a WHERE NOT EXISTS "
    f"(SELECT 1 FROM NTChatMessage m WHERE {SAME}))"
)
COLUMNS = f"chatId chat,logId log,authorId who,type%{DELETED} type,type>={DELETED} deleted,sentAt at,message text,gone"
WRITTEN = f"type%{DELETED} NOT IN {ids(NOTES)}"
# Whether anything is left of a message. Of a deleted one that is what was saved before, or its words; those of a photo are
# only KakaoTalk's own ("사진").
LEFT = (
    f"(type<{DELETED} OR EXISTS (SELECT 1 FROM kept.items WHERE chat_id=chatId AND log_id=logId AND status='saved') OR "
    f"type%{DELETED} NOT IN {ids(t for t, k in KINDS.items() if k != 'file')} AND coalesce(message,'')!='')"
)


def either(select):
    """The same question to KakaoTalk's messages and to those in the archive."""
    return [select.format(table) for table in ("NTChatMessage", "kept.messages")]


def oldest(db, chats=None):
    """When the first message was sent that there is, of all rooms or of these. (A few have no time.)"""
    here = f" AND chatId IN {chats}" if chats else ""
    first = either(f"SELECT min(sentAt) t FROM {{}} WHERE sentAt>1000000000{here}")
    return db.query(f"SELECT min(t) t FROM ({' UNION ALL '.join(first)});")[0]["t"] or 0


def ends(store):
    """When the last message was sent that the archive has, or None if it has none."""
    return store.all(f"SELECT max(sentAt) t FROM messages WHERE {WRITTEN}")[0]["t"]


def gaps(db, chats):
    """Where messages are missing, the latest first. When this Mac or KakaoTalk was away for longer, KakaoTalk gets only
    what was sent since the day before yesterday, and notes in each room that there was more. (Such a note before the
    first message of a room says nothing new: see `oldest`. Several without a message between them are one place.) What
    came later has filled the place: then the next message names the one before it as its `prevId`."""
    notes = either(f"SELECT chatId,logId,sentAt FROM {{}} WHERE type=1999 AND chatId IN {chats}")
    near = "logId) FROM {} WHERE chatId=m.chatId AND type<>1999 AND logId"
    before = either(f"coalesce((SELECT max({near}<m.logId),0)")
    # one that could not be sent has the highest number of all, whenever it was written
    after = either(f"coalesce((SELECT min({near}>m.logId),{UNSENT})")

    def of(number, column):
        return f"coalesce({','.join(either(f'(SELECT {column} FROM {{}} WHERE chatId=c AND logId={number})'))})"

    return db.query(
        f"WITH m AS ({' UNION '.join(notes)}),g AS (SELECT chatId c,max(logId) l,sentAt noted,max({','.join(before)}) a,"
        f"nullif(min({','.join(after)}),{UNSENT}) z FROM m GROUP BY c,a),"
        f"t AS (SELECT *,{of('a', 'sentAt')} first,{of('z', 'sentAt')} next,{of('z', 'prevId')} prev FROM g) "
        "SELECT c chat,l log,first,CASE WHEN next BETWEEN first AND noted THEN next ELSE noted END last FROM t "
        "WHERE first>1000000000 AND coalesce(prev,0)<>a ORDER BY last DESC;"
    )


def gone_rooms(store, rooms):
    """Rooms that KakaoTalk does not have any more, for example because the user left them, and the archive still has: the
    latest conversation first."""
    known = {r.id for r in rooms}
    last = f"SELECT sentAt FROM messages m WHERE m.chatId=r.chatId AND {WRITTEN} ORDER BY logId DESC LIMIT 1"
    gone = [
        Room(r["chatId"], r["kind"], r["name"], r["last"], gone=True)
        for r in store.all(f"SELECT *,({last}) last FROM rooms r")
        if r["last"] is not None and r["chatId"] not in known
    ]
    return sorted(gone, key=lambda r: -r.last)


def writers(store):
    """The names of those who wrote what is in the archive, by number: KakaoTalk may not know them any more."""
    return {r["userId"]: r["name"] for r in store.all("SELECT * FROM people")}


# ---- keeping them ----------------------------------------------------------------------------------------------------


def keep(db, store, chats):
    """Copy what is new in these chats, and what was changed. Returns how many messages that were."""
    copied, last, full = 0, 0, True
    while full:
        rows = db.query(
            "SELECT m.rowid n,m.chatId,m.logId,m.type,m.authorId,m.sentAt,coalesce(m.message,'') message,m.prevId,"
            f"a.type t,a.message w,a.prevId p FROM NTChatMessage m LEFT JOIN kept.messages a ON {SAME} "
            f"WHERE m.rowid>{last} AND m.logId<{UNSENT} AND CASE WHEN a.logId IS NULL THEN m.chatId IN {ids(chats)} "
            "ELSE a.type<>m.type OR a.prevId IS NOT m.prevId OR coalesce(m.message,'') NOT IN ('',a.message) END "
            f"ORDER BY m.rowid LIMIT {STEP};"
        )
        # broken letters were mended on the way, so to SQLite these are different for ever
        new = [r for r in rows if (r["type"], r["message"], r["prevId"]) != (r["t"], r["w"], r["p"])]
        with store.db:
            store.db.executemany(
                f"INSERT INTO messages({FIELDS}) VALUES(:{FIELDS.replace(',', ',:')}) ON CONFLICT(chatId,logId) DO UPDATE "
                "SET type=excluded.type,prevId=excluded.prevId,"
                "message=CASE excluded.message WHEN '' THEN message ELSE excluded.message END",
                new,
            )
        copied, full = copied + len(new), len(rows) == STEP
        last = rows[-1]["n"] if rows else last
    return copied


def remember(store, rooms, names):
    """Note what it takes to find things after KakaoTalk has forgotten them: the message of whatever was saved, also when
    messages are not kept, and what these rooms and whoever wrote something are called."""
    kinds = " ".join(f"WHEN '{kind}' THEN {number}" for number, kind in KINDS.items())
    noted = {r["chatId"]: (r["kind"], r["name"]) for r in store.all("SELECT * FROM rooms")}
    known = writers(store)
    with store.db:
        store.db.executemany(
            "INSERT INTO rooms VALUES(?,?,?) ON CONFLICT(chatId) DO UPDATE SET kind=excluded.kind,"
            "name=CASE excluded.name WHEN '' THEN name ELSE excluded.name END",
            [(r.id, r.kind, r.name) for r in rooms if noted.get(r.id) != (r.kind, r.name)],
        )
        store.db.execute(
            f"INSERT OR IGNORE INTO messages({FIELDS}) SELECT chat_id,log_id,CASE kind {kinds} END,who,sent_at,name,NULL "
            "FROM items WHERE status='saved'"
        )
        wrote = {r["authorId"] for r in store.all("SELECT DISTINCT authorId FROM messages")}
        store.db.executemany(
            "INSERT OR REPLACE INTO people VALUES(?,?)",
            [(i, name) for i, name in names.items() if i in wrote and known.get(i) != name],
        )
