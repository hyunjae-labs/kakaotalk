"""Copying, counting and reading in cases that are rare: a full disk, a killed run, broken letters, emptied messages."""

import os
import shutil
import sqlite3
import subprocess
import sys
import time

import archive
import kakao_db
import messages
import pytest
from conftest import ACCOUNT, ME, PNG, ROOMS, items, photo, saved

DAY = 86400
DELETED = kakao_db.DELETED
UNSENT = 2**63 - 1
NOTHING_LEFT = "with nothing left of them"


def lines(run, *command):
    return run("search", *command)[1].splitlines()


def said(run, *command):
    """What the search shows of each message, without the time."""
    return [line[17:] for line in lines(run, *command)[1:] if line[:2] == "20"]


def leave(kakao, monkeypatch, *rooms):
    """KakaoTalk has nothing of these rooms any more."""
    for room in rooms:
        monkeypatch.delitem(ROOMS, room)
    kakao.messages = [m for m in kakao.messages if m[0] not in rooms]
    kakao.write()


def change(kakao, log, kind, text=None):
    """KakaoTalk writes another type, and maybe another text (as SQL), in a message that it has already."""
    words = "" if text is None else f",message={text}"
    kakao.sql(f"UPDATE NTChatMessage SET type={kind}{words} WHERE logId={log};")


def kept():
    """The messages in the archive: {number: text}."""
    return {r["logId"]: r["message"] for r in archive.Store().all(f"SELECT * FROM messages WHERE {messages.WRITTEN}")}


# ---- copying ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "leave_out, add, expected",
    [
        ([], [], ["떠돌이 900", "떠돌이 901"]),
        ([102], [], []),
        ([102], [900], ["떠돌이 900"]),
        ([901], [], []),
    ],
)
def test_messages_in_no_room_could_be_of_the_one_that_is_excepted(kakao, ready, run, leave_out, add, expected):
    """A room that was left and made anew has another number, and nobody can say whose the old messages are."""
    kakao.send(101, 1, "안녕")
    kakao.send(102, 1, "비밀")
    ready("all")
    kakao.sql(*(f"INSERT INTO NTChatMessage VALUES({i},{i},1,11,{kakao.now},'떠돌이 {i}',NULL,0);" for i in (900, 901)))
    config = archive.load()
    config["rooms"].update({"except": leave_out, "add": add})
    archive.save(config)
    run("sync")
    texts = sorted(kept().values())
    assert "안녕" in texts and ("비밀" in texts) == (102 not in leave_out)
    assert [text for text in texts if "떠돌이" in text] == expected


@pytest.mark.parametrize("error, full", [("database or disk is full", True), ("database is locked", False)])
def test_a_disk_that_is_full_while_messages_are_copied(kakao, ready, run, monkeypatch, error, full):
    """It does not get better by itself, so the user hears of it at once; of another reason only if it stays for a day."""
    kakao.send(101, 1, "안녕")
    ready()
    assert run("sync")[0] == 0
    kakao.media(101, 2, PNG)
    kakao.write()

    def broken(*_):
        raise sqlite3.OperationalError(error)

    monkeypatch.setattr(messages, "keep", broken)
    assert run("sync", "--auto")[0] == 1
    assert len(saved()) == 1 and [i["status"] for i in items().values()] == ["saved"], "the photo cannot wait"
    note = archive.Store().all("SELECT note FROM runs ORDER BY rowid DESC LIMIT 1")[0]["note"]
    assert note and note.startswith("stopped") == full
    assert kakao.told == (["stopped"] if full else [])


def test_broken_letters_are_copied_once(kakao, ready, run):
    """The copy has a sign in place of what is no letter, so it is never the same as what KakaoTalk has."""
    log = kakao.send(101, 1, "안녕")
    ready()

    def becomes(content):
        kakao.sql(f"UPDATE NTChatMessage SET message=CAST(X'{content.hex()}' AS TEXT) WHERE logId={log};")

    becomes(b"\xec\x95\x88\xed")
    assert "messages: 3 new or changed\n" in run("sync")[1] and kept() == {log: "안\ufffd"}
    for _ in range(2):
        assert "messages:" not in run("sync")[1]
    for content in (b"\xec\x95\x88\xec\x95\x88\xed", "안녕히".encode()):
        becomes(content)
        assert "messages: 1 new or changed\n" in run("sync")[1]
        assert kept() == {log: content.decode(errors="replace")}
        assert "messages:" not in run("sync")[1]


# ---- after a run that was killed -------------------------------------------------------------------------------------


def killed_while_writing():
    """A process that ends in the middle of writing to the archive. What it had written by then has to be taken back,
    and that is a change of the file, which a program that only reads cannot make."""
    path = archive.Store().path
    code = (
        "import os,sqlite3,sys\n"
        "db = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
        "db.execute('PRAGMA cache_size=1')\n"
        "db.execute('BEGIN IMMEDIATE')\n"
        "sql = 'INSERT INTO messages(chatId,logId,type,message) VALUES(1,?,1,?)'\n"
        "db.executemany(sql, [(i, '숙소' * 500) for i in range(300)])\n"
        "os.kill(os.getpid(), 9)\n"
    )
    assert subprocess.run([sys.executable, "-I", "-c", code, path]).returncode == -9
    assert os.path.getsize(path + "-journal") > 1000


def test_a_search_tries_again_after_a_run_was_killed(kakao, ready, run, monkeypatch):
    kakao.send(102, 1, "숙소는 바다 앞", ago=9000)
    ready()
    run("sync")
    kakao.send(101, 1, "숙소 어디야?", ago=60)  # only KakaoTalk has it
    kakao.write()
    usual, real, calls = run("search", "숙소"), archive.open_db, []
    assert usual[0] == 0 and '"숙소": 2 found\n' in usual[1]

    def open_db(*args):
        calls.append(args)
        if len(calls) == 1:
            killed_while_writing()
        return real(*args)

    monkeypatch.setattr(archive, "open_db", open_db)
    assert run("search", "숙소") == usual and calls


def test_the_archive_answers_alone_if_it_goes_on_failing(kakao, ready, run, monkeypatch):
    kakao.send(102, 1, "숙소는 바다 앞", ago=9000)
    ready()
    run("sync")

    def open_db(*_):
        raise kakao_db.Problem("a reason")

    monkeypatch.setattr(archive, "open_db", open_db)
    code, out, err = run("search", "숙소")
    assert code == 0 and not err and out.count("KakaoTalk could not be read: a reason\n") == 1
    assert said(run, "숙소") == ["가족 · 민수😀: 숙소는 바다 앞"]


# ---- counting --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("unsent", [0, 1, 2])
def test_a_gap_is_told_once_whatever_could_not_be_sent(kakao, ready, run, unsent):
    """All messages that could not be sent have the same number, and they come after the gap."""

    def at(ago):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(kakao.now - ago))

    kakao.send(102, 1, "다녀올게", ago=5 * DAY)
    kakao.gap(102, ago=DAY)
    ready()
    for i in range(unsent):
        kakao.sql(f"INSERT INTO NTChatMessage VALUES(102,{UNSENT},1,{ME},{kakao.now - 60 + i},'못 보낸 말',NULL,0);")
    place = f"from {at(5 * DAY)} to {at(DAY)}"
    lacks = [line for line in lines(run, "없는말", "--room", "가족") if "lacks" in line]
    assert lacks == [f"This Mac lacks messages of 가족 {place}; the phone may have them."]
    assert run("status")[1].count(f"  가족: {place}\n") == 1


# ---- what was deleted ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("empty", ["''", "NULL"])
def test_the_words_of_an_emptied_message_are_shown_as_deleted(kakao, ready, run, monkeypatch, empty):
    """KakaoTalk still has the message, only not what it said: that is not `only in the archive`."""
    log = kakao.send(102, 1, "현관 열쇠는 화분 밑에", ago=90)
    kakao.send(102, 1, "고마워", ago=80, by=ME)
    never = kakao.send(102, 1, "아무도 못 본 말", ago=70)
    ready()
    kakao.sql(f"UPDATE NTChatMessage SET type={1 + DELETED},message={empty} WHERE logId={never};")
    run("sync")
    change(kakao, log, 1 + DELETED, empty)
    shown = "가족 · 민수😀: 현관 열쇠는 화분 밑에 (deleted)"
    for when in ("before the next sync", "after it"):
        assert lines(run, "열쇠")[0] == '"열쇠": 1 found' and said(run, "열쇠") == [shown], when
        assert lines(run, "--room", "가족")[0] == f'"messages": 2 found (1 more were deleted, {NOTHING_LEFT})', when
        assert said(run, "--room", "가족") == ["가족 · me: 고마워", shown], when
        around = [line[19:] for line in lines(run, "고마워", "--around", "3")[1:]]
        assert around == [shown, "가족 · me: 고마워"], when
        assert "no longer in KakaoTalk" not in run("status")[1], when
        run("sync")
        assert "messages:" not in run("sync")[1], when
    leave(kakao, monkeypatch, 102)
    assert said(run, "열쇠") == ["가족 (gone) · 민수😀: 현관 열쇠는 화분 밑에 (deleted, only in the archive)"]


def test_a_deleted_file_without_a_name_is_shown_if_it_was_saved(kakao, ready, run):
    """Its message says nothing, but the file is here."""
    first = kakao.media(101, 18, b"1", ago=20 * DAY, days=14, name="")  # too late for this one
    second = kakao.media(101, 18, b"2", ago=600, days=14, name="")
    kakao.send(101, 1, "이거 봐", ago=595)
    ready()
    run("sync")
    assert len(saved()) == 1 and list(saved())[0].startswith("files/")
    assert [line[17:] for line in lines(run, "--kind", "file") if line[:2] == "20"] == ["민수😀: file"] * 2
    for log in (first, second):
        change(kakao, log, 18 + DELETED)
    for _ in range(2):
        out = lines(run, "--kind", "file")
        assert out[0] == f'"file": 1 found (1 more were deleted, {NOTHING_LEFT})'
        assert out[1][17:] == "민수😀: file (deleted)" and out[2].startswith("    saved: files/")
        near = [line for line in lines(run, "이거 봐") if "near it" in line]
        assert len(near) == 1 and "민수😀 (deleted): saved: files/" in near[0]
        run("sync")


# ---- rooms that are gone ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("order", [(201, 202, 203), (203, 202, 201), (202, 203, 201)])
def test_rooms_that_are_gone_are_listed_by_their_last_conversation(kakao, ready, run, monkeypatch, order):
    for days, room in enumerate(order, 1):
        monkeypatch.setitem(ROOMS, room, (1, 0, f"여행 {room}", 0, []))
        kakao.send(room, 1, "안녕", ago=days * DAY)
    ready()
    run("sync")

    def listed(*command):
        return [int(line.split("#")[1][:3]) for line in run("rooms", "여행", *command)[1].splitlines() if "#" in line]

    assert listed() == list(order), "as long as KakaoTalk has them"
    leave(kakao, monkeypatch, *order)
    assert run("rooms", "여행")[1].count("  (gone)\n") == 3
    assert listed() == list(order) and listed("--limit", "1") == [order[0]]


# ---- the program that reads ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("with_archive", [True, False])
@pytest.mark.parametrize(
    "statement",
    [
        "VACUUM INTO '{new}'",
        "VACUUM kept INTO '{new}'",
        "ATTACH '{other}' AS x",
        "ATTACH '{new}' AS x",
        "INSERT INTO kept.people VALUES(1,'x')",
        "INSERT INTO main.NTOpenLink VALUES(1,'x')",
        "DELETE FROM kept.messages",
        "DELETE FROM main.NTChatMessage",
        "CREATE TABLE kept.x(y)",
        "CREATE TABLE main.x(y)",
    ],
)
def test_the_program_only_reads_and_only_its_two_files(kakao, ready, run, tmp_path, statement, with_archive):
    """A copy that SQLite makes would be readable for everybody, and another database is nobody's business here."""
    kakao.send(101, 1, photo("안녕").decode(errors="replace"))
    ready()
    run("sync")
    folder = tmp_path / "files"
    folder.mkdir()
    for name in ("kept.db", "other.db"):
        shutil.copy(archive.Store().path, folder / name)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    count = "SELECT count(*) n FROM NTChatMessage;"
    with kakao_db.Db(ACCOUNT, archive.folder(), str(folder / "kept.db") if with_archive else None) as db:
        copy = {name: os.path.getsize(os.path.join(db.dir, name)) for name in os.listdir(db.dir)}
        for end in ("", ";"):
            with pytest.raises(kakao_db.Problem):
                db.query(statement.format(new=folder / "new.db", other=folder / "other.db") + end)
            assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
        assert {name: os.path.getsize(os.path.join(db.dir, name)) for name in os.listdir(db.dir)} == copy
        assert db.query(count) == [{"n": 3}], "a question is still answered"
