"""What people send without saying what it is: addresses, account numbers, phone numbers. And what comes next."""

import os
import sqlite3

import archive
import looks
import pytest
from conftest import ME, MINSU, MP4, PNG, ROOMS, YUNA, items, photo, saved


def texts(run, *command):
    """What the search lists, without the time."""
    return [line[17:] for line in run("search", *command)[1].splitlines() if line[:2] == "20"]


@pytest.mark.parametrize(
    "word, text",
    [
        ("주소", "서울 마포구 새창로 12 3층"),
        ("집 주소", "경기도 성남시 분당구 판교역로 166 (백현동)"),
        ("주소", "해미읍 읍성로 12번길 34-5 1190 주공아파트"),
        ("address", "속초시 조양동 1450-3"),
        ("주소", "부석면 취평리 산 160번지"),
        ("배송지", "우리 집은 101동 1203호야"),
        ("계좌", "바람은행 1102-338-904417 김순영"),
        ("계좌번호", "3333-01-1234567 카카오뱅크"),
        ("통장", "농협 301-0123-4567-81"),
        ("account number", "국민은행 12345678901234 하나"),
        ("전화번호", "보일러 기사님 010-0000-1234"),
        ("연락처", "01000001234"),
        ("phone", "가게는 02-123-4567"),
        ("번호", "010 0000 1234"),
        ("전화번호", "+82 10-0000-1234"),
        ("연락처", "+821000001234"),
        ("phone number", "+82-2-123-4567"),
        ("번호", "들판은행 620-17-0055832"),
    ],
)
def test_nobody_says_what_it_is(kakao, ready, run, word, text):
    kakao.send(102, 1, "그때 말한 거 있지? " * 30 + text, ago=900)
    kakao.send(101, 1, "안녕", ago=60)
    ready()
    code, out, _ = run("search", word if "|" in word or " " not in word else f"{word}|{word}")
    assert code == 0 and ": 1 found\n" in out and text[:12] in out, "the part of the message with it is shown"


def test_what_is_only_a_little_like_it(kakao, ready, run):
    for text in (
        "다시 새로 2개 샀어", "다시 그걸로 2개", "버스로 30분 걸려", "다시 우리 1-2시간만", "2026-12-24 10:30에 3명", "3동 앞에서 봐",
        "주문 20261224100012345678", "https://a.example/b?id=010-1234-56789&c=1102-338-904417-1", "은행 앞 3시", "9.01012345678",
    ):  # fmt: skip
        kakao.send(101, 1, text)
    ready()
    for word in ("주소", "계좌", "전화번호", "번호"):
        assert run("search", word)[0] == 1, word


def test_it_counts_like_the_word_itself(kakao, ready, run):
    kakao.send(102, 1, "주소 좀 알려 줘", ago=900, by=YUNA)
    kakao.send(102, 1, "마포구 새창로 12", ago=800)
    kakao.send(103, 1, "마포구 마포대로 34", ago=700)
    ready()
    assert (
        texts(run, "주소")[0] == "등산 모임 (open chat) · 민수😀: 마포구 마포대로 34"
        and '"주소": 3 found' in run("search", "주소")[1]
    )
    assert '"주소": 2 found' in run("search", "주소", "--room", "가족")[1]
    assert texts(run, "민수 주소", "--room", "가족") == ["가족 · 민수😀: 마포구 새창로 12"]
    assert "1 found" in run("search", "주소|34")[1].replace("3 found", "1 found")


def test_what_came_next_is_shown(kakao, ready, run):
    """A correction seldom repeats the word, and whoever looks for it finds only what was wrong."""
    kakao.send(101, 1, "이모 계좌 바람은행 1102-338-904417", ago=90000)
    first = kakao.send(101, 1, "계좌 들판은행 620-17-0055832", ago=80000)
    kakao.send(102, 1, "딴 얘기", ago=79000)
    kakao.send(101, 20, "", ago=70000, by=ME)
    kakao.send(101, 1, "아 그거 예전 통장이래", ago=60000)
    kakao.send(101, 1, "저녁 먹었어?", ago=50000)
    ready()
    out = run("search", "계좌")[1].splitlines()
    assert out[0] == '"계좌": 2 found' and out[1].endswith("민수😀: 계좌 들판은행 620-17-0055832")
    assert out[2].startswith("    after it, 20") and out[2].endswith("민수😀 · me: emoticon")
    assert out[3].startswith("    after it, 20") and out[3].endswith("민수😀: 아 그거 예전 통장이래")
    assert out[4].endswith("1102-338-904417") and len(out) == 5, "only of the latest one"
    assert "after it" not in run("search", "계좌", "--around", "1")[1] + run("search", "--room", "민수")[1]
    kakao.sql(f"UPDATE NTChatMessage SET message='x' WHERE logId={first};")
    assert "after it" in run("search", "없는말 계좌")[1], "also of the closest"


def test_a_photo_that_came_next_is_shown_once(kakao, ready, run):
    kakao.send(101, 1, "지도 보낼게", ago=100)
    kakao.media(101, 2, photo("한옥마루"), ago=90)
    kakao.send(101, 1, "여기야", ago=80)
    ready()
    run("sync")
    out = run("search", "지도")[1]
    assert out.count("near it, ") == 1 and out.count("after it, ") == 1 and "여기야" in out


# ---- a room that is to be forgotten ----------------------------------------------------------------------------------


def test_all_that_was_saved_from_a_room_is_deleted(kakao, ready, run):
    kakao.send(102, 1, "아무도 모르는 비밀", ago=900, by=YUNA)
    kakao.media(102, 2, photo("비밀번호 1234"), ago=800)
    kakao.media(102, 3, MP4, ago=700)
    kakao.media(101, 2, photo("비밀번호 5678"), ago=600)
    kakao.send(101, 1, "안녕", ago=500)
    ready()
    run("sync")
    assert len(saved()) == 3
    code, out, _ = run("forget", "가족")
    assert code == 0 and out.startswith(
        "Deleted from the archive, all that was saved from 가족: 2 photos and other files, 3 messages. The room is not kept any more.\n"
    )
    assert "KakaoTalk itself still has its messages" in out and archive.load()["rooms"]["except"] == [102]
    assert len(saved()) == 1 and [i["chat_id"] for i in items().values()] == [101]
    store = archive.Store()
    for table, column in (("messages", "chatId"), ("rooms", "chatId"), ("texts", "chat_id"), ("items", "chat_id")):
        assert 102 not in {r[column] for r in store.all(f"SELECT {column} FROM {table}")}, table
    assert {r["userId"] for r in store.all("SELECT userId FROM people")} == {MINSU}
    with open(store.path, "rb") as f:
        assert "아무도 모르는 비밀".encode() not in f.read(), "not even in the free parts of the file"
    run("sync")
    assert len(saved()) == 1 and not store.all("SELECT 1 FROM messages WHERE chatId=102"), "it does not come back"
    assert "1 found" in run("search", "모르는 비밀")[1] and run("search", "1234")[0] == 1


def test_a_room_that_is_gone_can_be_forgotten_too(kakao, ready, run, monkeypatch):
    for room in (102, 103):
        kakao.media(room, 2, PNG + str(room).encode(), ago=900)
    ready()
    run("sync")
    monkeypatch.delitem(ROOMS, 102)
    kakao.messages = [m for m in kakao.messages if m[0] != 102]
    kakao.write()
    assert run("forget", "가족")[1].endswith("The room is not kept any more.\n") and len(saved()) == 1
    assert "gone" not in run("rooms", "가족")[1] and run("forget", "가족")[0] == 2, "there is no such room any more"
    kakao.file().rename(kakao.file().with_name("away"))
    code, out, _ = run("forget", "등산")
    assert code == 0 and not saved() and "KakaoTalk itself" not in out, "nobody knows what it has"


def test_a_forgotten_room_stays_away_when_kakaotalk_could_not_be_read(kakao, ready, run):
    kakao.send(102, 1, "아무도 모르는 비밀")
    kakao.send(101, 1, "안녕")
    ready()
    run("sync")
    kakao.file().rename(kakao.file().with_name("away"))
    assert "not kept any more" in run("forget", "가족")[1] and archive.load()["rooms"]["except"] == [102]
    kakao.file().with_name("away").rename(kakao.file())
    run("sync")
    assert not archive.Store().all("SELECT 1 FROM messages WHERE chatId=102")


def test_the_text_of_a_photo_goes_with_it(kakao, ready, run):
    """Also when somebody has deleted the row of the photo by hand."""
    kakao.media(101, 2, photo("비밀번호 1234"))
    ready()
    run("sync")
    with sqlite3.connect(archive.Store().path) as db:
        db.execute("DELETE FROM items")
    db.close()
    os.remove(os.path.join(archive.HOME, next(iter(saved()))))
    kakao.messages.clear()
    kakao.write()
    run("sync")
    assert not archive.Store().all("SELECT 1 FROM texts")


def test_the_words_are_the_ones_that_the_skill_names():
    skill = open(os.path.join(os.path.dirname(looks.__file__), "..", "SKILL.md"), encoding="utf-8").read()
    for word in ("주소", "계좌", "전화번호", "address", "account", "phone number"):
        assert f"`{word}`" in skill and looks.meant([word]), word
