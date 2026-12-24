"""Sending. KakaoTalk's window is played by the tests; what arrived is looked up in the made-up KakaoTalk."""

import json

import pytest
import sending
from conftest import ME, MINSU


@pytest.fixture
def window(kakao, ready, monkeypatch):
    """What the window lists, and what comes of a message: it ends up `arrives` times in the room."""
    ready()
    kakao.titles = [(101, "민수😀", "안녕"), (102, "가족", "")]
    kakao.sent_to, kakao.arrives = [], 1

    def window(*command, text="", seconds=90):
        if command[0] == "rooms":
            kakao.shown = [{"title": t, "last": m} for _, t, m in kakao.titles]
            return 0, json.dumps(kakao.shown + [{"title": f"방 {n}", "last": ""} for n in range(9)])
        room = kakao.titles[int(command[1])]
        assert command[0] == "send" and command[2] == room[1]
        if kakao.refuses:
            return 1, kakao.refuses
        kakao.sent_to.append((room[0], text, *command[3:]))
        for _ in range(kakao.arrives):
            if text:
                kakao.send(room[0], 1, text, ago=0, by=ME)
            if len(command) > 3:
                kakao.send(room[0], 27, "사진 2장", ago=0, by=ME, imageUrls=["a"] * len(command[3:]))
        kakao.write()
        return 0, "done"

    kakao.refuses = ""
    monkeypatch.setattr(sending, "window", window)
    monkeypatch.setattr(sending, "locked", lambda: False)
    monkeypatch.setattr(sending, "kakaotalk_runs", lambda: True)
    monkeypatch.setattr(sending.time, "sleep", lambda seconds: None)
    return kakao


def test_a_message_is_sent_and_found_in_kakaotalk(window, run):
    code, out, _ = run("send", "민수", "10분 늦어\n미안")
    assert code == 0 and window.sent_to == [(101, "10분 늦어\n미안")]
    assert "Sent to 민수😀, " in out and "10분 늦어 미안" in out and "marked as read" in out


def test_nothing_is_called_sent_that_kakaotalk_does_not_have(window, run):
    window.arrives = 0
    code, out, _ = run("send", "민수", "10분 늦어")
    assert code == 1 and "NOT CONFIRMED" in out and "Sent" not in out
    window.arrives = 2
    assert "Sent 2 TIMES, tell the user" in run("send", "민수", "이제 출발")[1]


def test_a_try_sends_nothing(window, run):
    code, out, _ = run("send", "가족", "안녕", "--dry-run")
    assert code == 0 and "Would send to 가족" in out and not window.sent_to


def test_when_it_is_not_clear_who_is_meant_nothing_is_sent(window, run, monkeypatch):
    window.titles += [(109, "민수😀", "다른 사람")]
    window.send(101, 1, "안녕", ago=50, by=MINSU)
    window.write()
    assert run("send", "민수", "나야")[0] == 0 and window.sent_to == [(101, "나야")], "told apart by the last message"
    window.sent_to.clear()
    window.titles = [(5, "민수네", "")]
    assert run("send", "민수", "나야")[0] == 2 and not window.sent_to
    assert run("send", "없는 방", "나야")[0] == 2 and not window.sent_to
    monkeypatch.setattr(sending, "locked", lambda: True)
    assert "locked" in run("send", "가족", "나야")[2] and not window.sent_to
    monkeypatch.setattr(sending, "locked", lambda: False)
    window.titles, window.refuses = [(102, "가족", "")], "this room takes no messages"
    code, _, err = run("send", "가족", "나야")
    assert code == 2 and "nothing was sent: this room takes no messages" in err


def test_photos_and_files(window, run, tmp_path):
    files = [tmp_path / "약도.png", tmp_path / "메모.txt"]
    assert "there is no file" in run("send", "가족", "--file", str(files[0]))[2] and not window.sent_to
    for f in files:
        f.write_text("x")
    code, out, _ = run("send", "가족", "여기야", "--file", str(files[0]), "--file", str(files[1]))
    assert code == 0 and window.sent_to == [(102, "여기야", *map(str, files))]
    assert '"여기야" and 약도.png and 메모.txt' in out
    window.arrives = 0
    code, out, _ = run("send", "가족", "--file", str(files[0]))
    assert code == 1 and "NOT CONFIRMED" in out and "0 of 1" in out


def test_how_the_window_calls_a_room():
    def one(name, last, *chats):  # which of these
        return [chats[i][0] for i in sending.the_one([{"title": t, "last": m} for _, t, m in chats], name, last)]

    assert one("나와의 채팅", "", (1, "나와의 채팅, 하나", ""), (2, "하나", "")) == [1]
    assert one("등산 모임", "", (1, "오픈채팅, 등산 모임", ""), (2, "등산 모임 임원", "")) == [1]
    assert one("민수, 유나", "가자", (1, "유나, 민수, 태오", "가자"), (2, "유나, 민수, 솔이", "싫어")) == [1]
    assert one("엄마", "", (1, "엄마, 아버지", "")) == [], "a room with somebody else in it"
