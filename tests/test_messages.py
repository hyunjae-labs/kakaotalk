"""The messages in the archive: what KakaoTalk does not have any more is still found, and what was deleted is shown as such."""

import json
import os
import shutil
import sqlite3
import threading
import time

import archive
import kakao_db
import messages
import pytest
from conftest import ACCOUNT, ME, MINSU, PNG, ROOMS, YUNA, items, photo, saved

DAY = 86400
DELETED = kakao_db.DELETED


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


def change(kakao, log, kind=None, text=None):
    """KakaoTalk writes something else in a message that it has already."""
    of = "".join(
        [f"type={kind}," if kind is not None else "", f"message={kakao_db.lit(text)}," if text is not None else ""]
    )
    kakao.sql(f"UPDATE NTChatMessage SET {of.rstrip(',')} WHERE logId={log};")


def kept():
    """The messages in the archive: {number: text}."""
    return {r["logId"]: r["message"] for r in archive.Store().all(f"SELECT * FROM messages WHERE {messages.WRITTEN}")}


# ---- what stays ------------------------------------------------------------------------------------------------------


def test_what_kakaotalk_drops_is_still_found(kakao, ready, run, monkeypatch):
    """It drops a room that the user leaves, and all channels when they sign in anew."""
    kakao.send(102, 1, "제주도 숙소는 바다 앞", ago=9000, by=YUNA)
    kakao.send(102, 1, "숙소 좋다", ago=8900, by=ME)
    kakao.send(105, 71, "숙소 예약이 완료되었습니다", ago=8000)
    kakao.send(101, 1, "숙소 어디야?", ago=700)
    ready()
    assert "messages: 10 new or changed\n" in run("sync")[1], "four, and what KakaoTalk notes itself"
    before = said(run, "숙소")
    leave(kakao, monkeypatch, 102, 105)
    assert before == [
        "민수😀: 숙소 어디야?",
        "가짜은행 · 민수😀: 숙소 예약이 완료되었습니다",
        "가족 · me: 숙소 좋다",
        "가족 · 유나: 제주도 숙소는 바다 앞",
    ]
    assert lines(run, "숙소")[0] == '"숙소": 4 found' and said(run, "숙소") == [
        "민수😀: 숙소 어디야?",
        "가짜은행 (gone) · 민수😀: 숙소 예약이 완료되었습니다 (only in the archive)",
        "가족 (gone) · me: 숙소 좋다 (only in the archive)",
        "가족 (gone) · 유나: 제주도 숙소는 바다 앞 (only in the archive)",
    ]
    assert len(said(run, "유나 숙소")) == 1 and len(said(run, "숙소", "--room", "가족")) == 2, (
        "by who wrote it, and where"
    )
    assert said(run, "제주도", "--around", "3") == [], "they begin with a mark there"
    assert [line[2:4] for line in lines(run, "제주도", "--around", "3")[1:]] == ["20", "20"]
    out = run("rooms", "가족")[1]
    assert "가족  #102  (gone)" in out and time.strftime("%Y-%m-%d", time.localtime(kakao.now - 8900)) in out
    out = run("status")[1]
    assert "Messages kept: 4, 3 of them no longer in KakaoTalk\n" in out
    run("sync")
    assert len(said(run, "숙소")) == 4 and len(kept()) == 4, "a run does not take it away"


def test_what_is_new_does_not_wait_for_the_next_run(kakao, ready, run, monkeypatch):
    """When the user leaves a room, or a photo is deleted for everyone, it is too late for what was not saved."""
    kakao.send(102, 1, "숙소는 바다 앞", by=YUNA)
    kakao.media(102, 2, photo("숙소 약도"), by=YUNA)
    ready()
    assert run("sync", "--new") == (0, "1 photos and files read for search\n", "") and len(saved()) == 1
    assert run("sync", "--new") == (0, "", "") and len(kakao.asked) == 1
    assert not archive.Store().all("SELECT 1 FROM runs"), "it does not count as one of them"
    leave(kakao, monkeypatch, 102)
    sent, text = said(run, "숙소")
    assert text == "가족 (gone) · 유나: 숙소는 바다 앞 (only in the archive)"
    assert sent.startswith("가족 (gone) · 유나: 사진") and "숙소 약도" in "".join(lines(run, "약도"))


def test_what_cannot_be_fetched_is_not_tried_every_half_hour(kakao, ready, run):
    """A file that never fits its checksum would be downloaded 48 times a day."""
    kakao.media(102, 2, PNG)
    url = next(iter(kakao.files))
    kakao.files[url] = OSError("the network is down")
    ready()
    run("sync", "--new")
    asked = len(kakao.asked)
    kakao.files[url] = PNG
    assert asked and run("sync", "--new") == (0, "", "") and len(kakao.asked) == asked and not saved()
    assert "to be tried again: 1" in run("status")[1]
    assert run("sync")[0] == 0 and list(saved().values()) == [PNG], "the next run does"


def test_what_rooms_and_people_were_called_last(kakao, ready, run, monkeypatch):
    """KakaoTalk may not know them any more, or not by a name."""
    kakao.send(102, 1, "어디 갈까", ago=5 * DAY)
    kakao.send(107, 1, "숙소 정했어?", ago=3 * DAY)  # a room without a name of its own, called by its members
    kakao.send(102, 1, "숙소는 바다 앞", ago=2 * DAY, by=YUNA)
    kakao.send(102, 0, "{}", ago=60)
    ready(rooms="all")
    run("config", "--text", "except-open")
    run("sync")
    assert messages.writers(archive.Store()) == {MINSU: "민수😀", YUNA: "유나"}, "only of those who wrote something"
    monkeypatch.setitem(ROOMS, 102, (1, 0, "여행 가족", 0, []))
    monkeypatch.setitem(ROOMS, 107, (1, 0, "", 0, []))
    kakao.write()
    kakao.sql(f"UPDATE NTUser SET friendNickName='유나 이모' WHERE userId={YUNA};")
    run("sync")
    leave(kakao, monkeypatch, 102, 107, 106)
    kakao.sql(f"DELETE FROM NTUser WHERE userId={YUNA};")
    assert said(run, "숙소") == [
        "여행 가족 (gone) · 유나 이모: 숙소는 바다 앞 (only in the archive)",
        "민수😀, 유나 (gone) · 민수😀: 숙소 정했어? (only in the archive)",
    ]
    day = time.strftime("%Y-%m-%d", time.localtime(kakao.now - 2 * DAY))
    out = run("rooms", "여행")[1].splitlines()
    assert out[0] == f"  {day}  normal   여행 가족  #102  (gone)", "not when somebody left"
    assert out[1].endswith("2 gone (KakaoTalk does not have them any more; what was kept is here)."), (
        "nothing is in 106"
    )


def test_the_same_number_in_two_rooms(kakao, ready, run, monkeypatch):
    kakao.send(102, 1, "숙소는 바다 앞")
    kakao.messages.append((101, 1000, 1, 11, kakao.now, "숙소는 산 밑", "{}"))
    ready()
    run("sync")
    assert len(kakao.messages) == 2 and len(said(run, "숙소")) == 2
    leave(kakao, monkeypatch, 102)
    assert said(run, "숙소") == ["민수😀: 숙소는 산 밑", "가족 (gone) · 민수😀: 숙소는 바다 앞 (only in the archive)"]


def test_only_what_is_new_or_changed_is_copied(kakao, ready, run, monkeypatch):
    monkeypatch.setattr(messages, "STEP", 3)
    for i in range(10):
        kakao.send(102, 1, f"글 {i}", ago=900 - i)
    ready()
    assert "messages: 12 new or changed\n" in run("sync")[1] and len(kept()) == 10
    assert "messages:" not in run("sync")[1]
    kakao.send(102, 1, "하나 더", ago=10)
    kakao.write()
    change(kakao, 1003, text="고친 글")
    assert "messages: 2 new or changed\n" in run("sync")[1] and "messages:" not in run("sync")[1]
    assert kept() == {**{1000 + i: f"글 {i}" for i in range(10)}, 1003: "고친 글", 1010: "하나 더"}
    assert said(run, "고친") == ["가족 · 민수😀: 고친 글"] and "0 found" in lines(run, "글 3")[0], (
        "as KakaoTalk has it now"
    )


def test_the_words_stay_when_kakaotalk_empties_a_message(kakao, ready, run):
    """It does not do that today, not even with one that was deleted for everyone."""
    first, second = (kakao.send(101, 1, f"{what} 열쇠는 화분 밑에", ago=90) for what in ("현관", "창고"))
    ready()
    run("sync")
    change(kakao, first, 1 + DELETED, "")
    change(kakao, second, 1 + DELETED)
    shown = ["민수😀: 창고 열쇠는 화분 밑에 (deleted)", "민수😀: 현관 열쇠는 화분 밑에 (deleted)"]
    assert said(run, "열쇠") == shown
    assert "messages: 2 new or changed" in run("sync")[1] and "messages:" not in run("sync")[1]
    assert said(run, "열쇠") == shown and lines(run, "열쇠")[0] == '"열쇠": 2 found'
    assert "with nothing left" not in run("search", "--room", "민수")[1]


def test_what_could_not_be_sent_is_not_kept(kakao, ready, run):
    kakao.send(101, 1, "안녕")
    ready()
    kakao.sql(f"INSERT INTO NTChatMessage VALUES(101,{2**63 - 1},1,{ME},{kakao.now},'못 보낸 말',NULL,0);")
    run("sync")
    assert list(kept().values()) == ["안녕"] and said(run, "못 보낸") == ["민수😀 · me: 못 보낸 말 (not sent)"]


def test_an_old_one_that_could_not_be_sent_does_not_make_a_room_old(kakao, ready, run):
    kakao.send(102, 1, "저녁 먹자", ago=60)
    kakao.send(101, 1, "안녕", ago=9 * DAY)
    ready()
    kakao.sql(f"INSERT INTO NTChatMessage VALUES(102,{2**63 - 1},1,{ME},{kakao.now - 90 * DAY},'못 보낸 말',NULL,0);")
    first = run("rooms")[1].splitlines()[0]
    assert "가족" in first and time.strftime("%Y-%m-%d", time.localtime(kakao.now - 60)) in first


def test_a_photo_that_was_only_asked_for_is_found_after_its_message_is_gone(kakao, ready, run, monkeypatch):
    """Without automatic saving no `sync` ever notes the message, the room and the sender."""
    kakao.media(102, 2, photo("여권번호 M123"), ago=9000, by=YUNA)
    ready()
    archive.save({k: v for k, v in archive.load().items() if k != "rooms"})
    run("search", "--room", "가족", "--kind", "photo", "--get")
    leave(kakao, monkeypatch, 102)
    out = lines(run, "여권번호")
    assert "가족 (gone) · 유나" in out[1] and out[2].startswith("    saved: photos/")
    assert "(gone)" in run("rooms", "가족")[1] and "등산 모임" not in str(archive.Store().all("SELECT name FROM rooms"))


@pytest.mark.parametrize("text", ["all", "off"])
def test_a_photo_is_found_after_its_message_is_gone(kakao, ready, run, monkeypatch, text):
    """Also when messages are not kept, and right after it was saved."""
    kakao.media(102, 2, photo("여권번호 M123"), ago=9000, by=YUNA)
    kakao.media(102, 18, b"1", ago=8000, by=YUNA, days=14, name="견적서.pdf")
    kakao.send(102, 1, "여기 있어", ago=8990)
    kakao.media(104, 18, b"1", ago=20 * DAY, days=14, name="못 받은 것.pdf")
    ready(text=text)
    run("sync")
    leave(kakao, monkeypatch, 102)
    assert len(kept()) == (4 if text == "all" else 2)
    out = lines(run, "여권번호")
    shown = "사진" if text == "all" else "photo"
    assert out[0] == '"여권번호": 1 found' and out[1].endswith(f"가족 (gone) · 유나: {shown} (only in the archive)")
    assert out[2].startswith("    saved: photos/") and out[2].endswith(': "여권번호 M123"')
    out = lines(run, "견적서")
    assert out[1].endswith(": 견적서.pdf (only in the archive)") and out[2].startswith("    saved: files/")
    assert " found by the name" in lines(run, "유나", "--since", "2020-01-01")[0] and "0 found" in lines(run, "유나")[0]
    if text == "all":
        assert "near it" in lines(run, "여기 있어")[2] and "saved: photos/" in lines(run, "여기 있어")[2]

    for path in saved():
        os.remove(os.path.join(archive.HOME, path))
    run("sync")
    assert run("search", "여권번호")[0] == 1, "the user deleted the photo, so its text is gone too"
    assert lines(run, "견적서")[2] == "    file: deleted from the archive"


# ---- what was deleted ------------------------------------------------------------------------------------------------


def test_what_was_deleted_is_shown_and_marked(kakao, ready, run):
    """KakaoTalk only marks a message that was deleted for everyone: its words are still in the database."""
    kakao.send(101, 1, "계좌는 1234", ago=900)
    kakao.send(101, 1 + DELETED, "계좌는 9999", ago=800)
    kakao.send(101, 26 + DELETED, "계좌 확인했어", ago=700, by=ME)
    kakao.send(101, 20 + DELETED, "", ago=600)
    kakao.send(101, 0 + DELETED, json.dumps({"feedType": 1, "text": "계좌"}), ago=500)
    ready()
    code, out, _ = run("search", "계좌")
    assert (
        code == 0
        and out.startswith('"계좌": 3 found\n')
        and said(run, "계좌")
        == [
            "민수😀 · me: 계좌 확인했어 (deleted)",
            "민수😀: 계좌는 9999 (deleted)",
            "민수😀: 계좌는 1234",
        ]
    )
    around = lines(run, "1234", "--around", "5")[1:]
    assert [line[19:] for line in around] == [
        "민수😀: 계좌는 1234",
        "민수😀: 계좌는 9999 (deleted)",
        "민수😀 · me: 계좌 확인했어 (deleted)",
    ]
    for _ in range(2):
        assert lines(run, "--room", "민수")[0] == '"messages": 3 found (1 more were deleted, with nothing left of them)'
        assert len(said(run, "계좌")) == 3 and "only in the archive" not in run("search", "계좌")[1]
        run("sync")
    assert "Messages kept: 4\n" in run("status")[1], "all of them are in KakaoTalk as well"


def test_a_deleted_photo_is_shown_if_it_was_saved(kakao, ready, run):
    logs = [kakao.media(101, 2, photo("여권번호"), ago=900), kakao.media(101, 2, PNG, ago=5 * DAY)]
    logs += [kakao.media(101, 18, b"1", ago=800, days=14, name="계약서.pdf")]
    ready()
    assert "1 missed" in run("sync")[1]
    logs += [kakao.media(101, 2, photo("비행기표"), ago=700)]
    logs += [kakao.media(101, 18, b"2", ago=600, days=14, name="견적서.pdf")]
    kakao.send(101, 1, "이거 봐", ago=695)
    kakao.write()
    for log, kind in zip(logs, (2, 2, 18, 2, 18)):
        change(kakao, log, kind + DELETED)
    asked = len(kakao.asked)
    run("sync")
    assert len(kakao.asked) == asked and len(saved()) == 2, "what was deleted is not fetched any more"

    out = lines(run, "여권번호")
    assert out[0] == '"여권번호": 1 found' and out[1].endswith("민수😀: 사진 (deleted)") and "saved: photos/" in out[2]
    for command in (["--kind", "photo"], ["민수", "--kind", "photo"]):
        out = lines(run, *command)
        assert out[0].endswith("(2 more were deleted, with nothing left of them)") and " 1 found" in out[0], command
        assert "saved: photos/" in out[2] and "not saved" not in "".join(out)
    out = lines(run, "--kind", "file")
    assert out[1].endswith("견적서.pdf (deleted)") and out[2] == "    file: not saved", (
        "the app does not have it either"
    )
    assert out[3].endswith("계약서.pdf (deleted)") and out[4].startswith("    saved: files/")
    assert lines(run, "--room", "민수")[0].startswith('"messages": 4 found (2 more')
    out = lines(run, "이거 봐")
    near = [line for line in out if "near it" in line]
    assert len(near) == 2 and "photo: not saved" not in "".join(out) and all("민수😀 (deleted): " in n for n in near)


# ---- which are kept --------------------------------------------------------------------------------------------------


def test_the_user_chooses_whose_messages_are_kept(kakao, ready, run):
    for room in (101, 102, 103, 104, 105):
        kakao.send(room, 1, f"글 {room}")

    def texts(rooms="all", *command, **kinds):
        shutil.rmtree(archive.HOME, ignore_errors=True)
        ready(rooms, **kinds)
        if command:
            run("config", *command)
        run("sync")
        return sorted(int(text[-3:]) for text in kept().values())

    assert texts() == [101, 102, 103, 104, 105] and texts("normal") == [101, 102] and texts("open") == [103, 104]
    assert texts("all", "--except", "가족", "--except", "사진 교환") == [101, 103, 105]
    assert texts("none", "--add", "등산") == [103] and texts("none") == [] and texts(text="off") == []
    assert texts(text="except-open") == [101, 102, 105] and texts("all", "--add", "등산", text="except-open") == [
        101,
        102,
        103,
        105,
    ]
    out = run("config", "--text", "off")[1]
    assert "Kinds: text off, photo all" in out
    run("sync")
    assert len(kept()) == 4, "what was kept stays"


def test_a_choice_from_before_there_was_text_to_choose(kakao, ready, run):
    kakao.send(101, 1, "안녕")
    ready()
    config = archive.load()
    del config["kinds"]["text"]
    archive.save(config)
    assert "Kinds: text all, photo all" in run("config")[1]
    run("sync")
    assert len(kept()) == 1


def test_messages_in_no_room_are_kept_if_all_are(kakao, ready, run):
    """A few are in a room that KakaoTalk does not have any more, and nobody can say which one that was."""
    kakao.send(101, 1, "안녕")

    def strays(rooms, add=(), leave_out=(), **kinds):
        ready(rooms, **kinds)
        kakao.sql(
            *(f"INSERT INTO NTChatMessage VALUES({i},{i},1,11,{kakao.now},'떠돌이 {i}',NULL,0);" for i in (900, 901))
        )
        archive.save({**archive.load(), "rooms": archive.room_rule(rooms, add, leave_out)})
        run("sync")
        return [text for text in kept().values() if "떠돌이" in text]

    assert strays("normal") == strays("all", text="except-open") == strays("none", add=[901], text="off") == []
    assert strays("all", leave_out=[102]) == [], "it could be an old room of the same people"
    assert strays("none", add=[901]) == ["떠돌이 901"]
    assert strays("all") == ["떠돌이 900", "떠돌이 901"] and said(run, "떠돌이 900") == ["? · 민수😀: 떠돌이 900"]


# ---- without KakaoTalk -----------------------------------------------------------------------------------------------


def test_the_archive_answers_when_kakaotalk_cannot(kakao, ready, run, monkeypatch):
    kakao.send(102, 1, "숙소는 바다 앞", ago=9000, by=YUNA)
    kakao.media(102, 2, photo("지도"), ago=8990, by=ME)
    kakao.send(103, 1, "숙소 어때요", ago=8000)
    ready()
    code, _, err = run("search", "숙소")
    assert code == 0 and not err
    kakao.file().rename(kakao.file().with_name("away"))
    code, out, err = run("search", "숙소")
    assert code == 2 and not out and "database is gone" in err, "nothing was kept yet"
    kakao.file().with_name("away").rename(kakao.file())
    run("sync")

    ends = time.strftime("%Y-%m-%d %H:%M", time.localtime(kakao.now - 8000))
    for broken in ("gone", "damaged"):
        if broken == "gone":
            kakao.file().rename(kakao.file().with_name("away"))  # the user has signed out
        else:
            kakao.file().write_bytes(b"not what it was" * 1000)
        code, out, err = run("search", "숙소")
        first, *rest = out.splitlines()
        assert first.startswith(
            f"! This is from the archive alone, which ends {ends}, because KakaoTalk could not be read: "
        )
        assert ("database is gone" if broken == "gone" else "could not be read: ") in first and code == 0 and not err
        assert rest[0] == '"숙소": 2 found' and rest[1].endswith("등산 모임 (open chat) · 민수😀: 숙소 어때요")
        assert rest[2].endswith("가족 · 유나: 숙소는 바다 앞"), "nobody knows whether it was left"
        assert " me: saved: photos/" in rest[3] and "KakaoTalk has received nothing" not in out and len(rest) == 5
    assert "1 found" in run("search", "숙소", "--room", "가족", "--around", "1")[1]
    code, out, _ = run("search", "없는말")
    assert code == 1 and "This Mac has no messages from before" in out
    code, out, _ = run("status")
    only = f"KakaoTalk could not be read, so a search finds only what is in the archive, which ends {ends}: "
    assert code == 1 and out.startswith(only) and "Messages kept: 3\n" in out


# ---- when something goes wrong ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("error", [kakao_db.Problem("a reason"), sqlite3.OperationalError("a reason")])
def test_photos_are_saved_when_the_messages_cannot_be(kakao, ready, run, monkeypatch, error):
    kakao.media(101, 2, PNG)
    ready()

    def broken(*_):
        raise error

    monkeypatch.setattr(messages, "keep", broken)
    code, out, _ = run("sync")
    assert code == 1 and "the messages could not be kept: a reason\n" in out and len(saved()) == 1
    assert "the messages could not be kept: a reason" in run("status")[1]
    assert archive.Store().worked()["started"] == 0, "so it is tried again soon"
    assert [i["status"] for i in items().values()] == ["saved"]


def test_a_message_is_looked_up_by_its_number(kakao, ready, run):
    """By an index that begins with the type, SQLite went through the whole room for each message: over a minute."""
    kakao.send(101, 1, "안녕")
    ready()
    run("sync")
    with archive.open_db(archive.load(), archive.Store()) as db:
        plan = [r["detail"] for r in db.query(f"EXPLAIN QUERY PLAN SELECT count(*) FROM {messages.EVERY};")]
    assert "by_number (chatId=? AND logId=?)" in "".join(plan) and "by_type" not in "".join(plan)


def test_a_search_waits_while_something_is_kept(kakao, ready, run):
    kakao.send(101, 1, "안녕")
    ready()
    run("sync")
    writer = sqlite3.connect(archive.Store().path, check_same_thread=False, isolation_level=None)
    writer.execute("BEGIN EXCLUSIVE")
    threading.Timer(0.7, lambda: writer.execute("COMMIT")).start()
    config, begun = archive.load(), time.time()
    with kakao_db.Db(config["account"], archive.folder(), os.path.join(archive.HOME, "archive.db")) as db:
        assert db.query("SELECT count(*) n FROM kept.messages WHERE type=1;") == [{"n": 1}]
    assert time.time() - begun > 0.4


def test_the_archive_is_only_read_by_a_question(kakao, ready, run, tmp_path):
    kakao.send(101, 1, "안녕")
    ready()
    run("sync")
    path = tmp_path / "it's a 폴더?&#"
    path.mkdir()
    shutil.copy(archive.Store().path, path / "a.db")
    with kakao_db.Db(ACCOUNT, archive.folder(), str(path / "a.db")) as db:
        both = "SELECT (SELECT count(*) FROM NTChatMessage) a,(SELECT count(*) FROM kept.messages) b;"
        assert db.query(both) == [{"a": 3, "b": 3}]
        for change_it in ("DELETE FROM kept.messages;", "CREATE TABLE kept.x(y);"):
            with pytest.raises(kakao_db.Problem):
                db.query(change_it)
        assert db.query(both) == [{"a": 3, "b": 3}]
    assert os.listdir(path) == ["a.db"]


# ---- where some are missing ------------------------------------------------------------------------------------------


def test_what_came_while_the_user_was_signed_out_is_missing(kakao, ready, run):
    """KakaoTalk begins anew, with what came last. What is missing is what came after the last one in the archive."""

    def at(days):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(kakao.now - days * DAY))

    last = kakao.send(102, 1, "다녀올게", ago=9 * DAY)
    ready()
    run("sync")
    kakao.messages.pop()
    kakao.messages.append((102, 5000, 1, YUNA, kakao.now - DAY, "잘 다녀왔어?", "{}"))
    kakao.write()  # the notes at the beginning of the room have lower numbers than the first message
    kakao.sql("UPDATE NTChatMessage SET logId=4000+logId WHERE logId<10;")
    lacks = [line for line in lines(run, "없는말", "--room", "가족") if "lacks" in line]
    assert lacks == [f"This Mac lacks messages of 가족 from {at(9)} to {at(1)}; the phone may have them."]
    assert f"\n  가족: from {at(9)} to {at(1)}\n" in run("status")[1]
    assert "messages of 1 rooms are missing" in run("sync")[1]
    kakao.sql(f"UPDATE NTChatMessage SET prevId={last} WHERE logId=4003;")  # the first one after the mark
    assert "lacks" not in run("search", "없는말")[1], "nothing came in between"
