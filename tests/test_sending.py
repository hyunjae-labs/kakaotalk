"""Sending. KakaoTalk's window is played by the tests; what arrived is looked up in the made-up KakaoTalk."""

import json
import re
import subprocess

import pytest
import sending
from conftest import ME, MINSU, ROOMS, SCRIPTS, YUNA
from kakao_db import Room, plain


@pytest.fixture
def window(kakao, ready, monkeypatch):
    """What the window lists, and what comes of a message: it ends up `arrives` times in the room."""
    ready()
    kakao.titles = [(101, "민수😀", "안녕"), (102, "가족", "")]
    kakao.sent_to, kakao.arrives = [], 1

    def window(*command, text="", seconds=90, arrived=None):
        if command[0] == "rooms":
            kakao.shown = [{"title": t, "last": m} for _, t, m in kakao.titles]
            return 0, json.dumps(kakao.shown + [{"title": f"방 {n}", "last": ""} for n in range(9)])
        what, kakao.how, row, title, last, kakao.called, *files = command
        room = kakao.titles[int(row)]
        assert what == "send" and (title, last) == room[1:]
        if kakao.refuses:
            return 1, kakao.refuses
        kakao.sent_to.append((room[0], text, *files))
        for _ in range(kakao.arrives):
            if text:
                kakao.send(room[0], 1, text, ago=0, by=ME)
            if files:
                kakao.send(room[0], 27, "사진 2장", ago=0, by=ME, imageUrls=["a"] * len(files))
        kakao.write()
        kakao.closed = arrived()
        return (0, "done") if kakao.closed else (3, "its chat was left open")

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


def test_the_chat_is_closed_only_when_everything_has_arrived(window, run, tmp_path):
    f = tmp_path / "약도.pdf"
    f.write_text("x")
    run("send", "가족", "여기야", "--file", str(f))
    assert window.closed is True
    window.arrives = 0
    code, out, _ = run("send", "가족", "--file", str(f))
    assert window.closed is False and code == 1 and "left open" in out


def test_a_large_file_gets_more_time(tmp_path):
    small, large = tmp_path / "a", tmp_path / "b"
    small.write_text("x")
    with open(large, "wb") as f:
        f.truncate(200_000_000)
    assert sending.longest([]) == 20 and sending.longest([small]) == 60 and sending.longest([small, large]) == 460


def test_window_swift_is_told_to_close_only_after_the_upload(tmp_path, monkeypatch):
    """A program in the place of window.swift notes what it is told."""
    program = tmp_path / "window"
    program.write_text(
        "#!/usr/bin/python3\nimport sys\ni = sys.stdin.buffer\n"
        "text = i.read(int(i.readline())).decode()\nprint('sent', flush=True)\n"
        "last = i.readline().decode().strip()\nprint(repr(text), last or 'left open')\nsys.exit(0 if last else 3)\n"
    )
    program.chmod(0o755)
    monkeypatch.setattr(sending, "compiled", lambda source: str(program))
    assert sending.window("send", text="둘\n줄", arrived=lambda: True) == (0, "'둘\\n줄' close")
    assert sending.window("send", text="", arrived=lambda: False) == (3, "'' left open")
    program.write_text("#!/bin/sh\necho 'the room moved'\nexit 1\n")
    assert sending.window("send", text="네", arrived=lambda: 1 / 0) == (1, "the room moved"), "nothing was sent"
    program.write_text("#!/bin/sh\nexec sleep 20\n")
    assert sending.window("send", text="네", seconds=0.5, arrived=lambda: 1 / 0)[0] == 3


def test_a_try_sends_nothing(window, run):
    code, out, _ = run("send", "가족", "안녕", "--dry-run")
    assert code == 0 and "Would send to 가족" in out and not window.sent_to


def test_when_it_is_not_clear_who_is_meant_nothing_is_sent(window, run, monkeypatch):
    window.titles += [(109, "민수😀", "다른 사람")]
    window.send(101, 1, "안녕", ago=50, by=MINSU)
    window.write()
    assert run("send", "민수", "나야")[0] == 0 and window.sent_to == [(101, "나야")], "told apart by the last message"
    assert window.how == "last", "and window.swift has to look at that again"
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


PEOPLE = {plain(n) for n in ("민수", "영희", "유나", "태오", "솔이", "엄마", "아버지", "하나")}


def one(room, last, *chats, others=()):
    """Which of these chats is the room. `others`: more rooms that KakaoTalk has: (name, last message, kind)."""
    rooms = [Room(100 + n, kind, name, 0) for n, (name, _, kind) in enumerate(others)]
    ends = {1: last, **{100 + n: end for n, (_, end, _) in enumerate(others)}}
    shown = [{"title": t, "last": m} for _, t, m in chats]
    return [chats[i][0] for i in sending.the_one(shown, room, [room, *rooms], ends, PEOPLE)[0]]


def test_how_the_window_calls_a_room():
    oneself, hiking = Room(1, "normal", "나와의 채팅", 0), Room(1, "open", "등산 모임", 0)
    group = Room(1, "normal", "민수, 유나", 0)
    assert one(oneself, "", (1, "나와의 채팅, 하나", ""), (2, "하나", "")) == [1]
    assert one(hiking, "", (1, "오픈채팅, 등산 모임", ""), (2, "등산 모임 임원", "")) == [1]
    assert one(hiking, "", (1, "Open Chat, 등산 모임", "")) == [1], "KakaoTalk in another language"
    assert one(group, "가자", (1, "유나, 민수, 태오", "가자"), (2, "유나, 민수, 솔이", "싫어")) == [1]
    assert one(group, "", (1, "민수, 유나", "가자"), others=[("민수", "", "normal")]) == [1]
    assert one(Room(1, "normal", "엄마", 0), "", (1, "엄마, 아버지", "")) == [], "a room with somebody else in it"


def test_the_window_puts_a_word_before_the_name_of_a_team_chat():
    """In KakaoTalk's database it is a normal room, and the word is only in the window."""
    cousins = Room(1, "normal", "사촌 모임", 0)
    assert one(cousins, "", (1, "팀채팅, 사촌 모임", ""), (2, "사촌 모임 임원", "")) == [1]
    assert one(cousins, "", (1, "영희, 사촌 모임", "")) == [], "a group of two people"
    namesake = [("사촌 모임", "아니", "normal")]
    assert one(cousins, "네", (2, "팀채팅, 사촌 모임", "아니"), others=namesake) == [], "the other one"
    assert one(cousins, "네", (2, "팀채팅, 사촌 모임", "아니"), (1, "사촌 모임", "네"), others=namesake) == [1]
    stranger = Room(1, "open", "사촌 모임", 0)
    assert one(stranger, "", (2, "팀채팅, 사촌 모임", "")) == [], "an open chat is never called so"


def test_a_namesake_is_not_taken_for_the_one_that_is_meant():
    minsu = Room(1, "normal", "민수", 0)
    assert one(minsu, "네", (2, "영희, 민수", "네")) == [], "a group, and Minsu is one of it"
    assert one(minsu, "네", (2, "민수", "아니")) == [2], "nobody else can be called so"
    namesake = [("민수", "아니", "normal")]
    assert one(minsu, "네", (2, "민수", "아니"), others=namesake) == [], "the one that is meant is further down"
    assert one(minsu, "네", (2, "민수", "아니"), (1, "민수", "네"), others=namesake) == [1]
    assert one(minsu, "네", (2, "민수", "네"), others=[("민수", "네", "normal")]) == [], "both end with the same"
    assert one(minsu, "", (2, "민수", ""), others=[("민수", "", "normal")]) == []
    group = Room(1, "normal", "민수, 유나", 0)
    assert one(group, "네", (2, "유나, 민수, 솔이", "네"), others=[("민수, 유나, 솔이", "네", "normal")]) == []
    stranger = Room(1, "open", "민수", 0)
    assert one(stranger, "네", (2, "누군가, 민수", "아니"), others=[("민수", "아니", "normal")]) == []


def test_a_namesake_further_down_gets_nothing(window, run, monkeypatch):
    monkeypatch.setitem(ROOMS, 108, (0, 0, "민수", 0, []))
    window.send(101, 1, "안녕", ago=5000, by=MINSU)
    window.send(108, 1, "회의 자료", ago=50, by=YUNA)
    window.write()
    window.titles = [(108, "민수", "회의 자료"), (102, "가족", "")]
    assert 'in quotes like "#1' in run("send", "민수", "나야")[2], "a shell takes a bare # for a comment"
    code, _, err = run("send", "#101", "나야")
    assert code == 2 and not window.sent_to
    assert "not certain which room" in err and "nothing was sent" in err and "give the friend" in err
    window.titles += [(101, "민수", "안녕")]
    assert run("send", "#101", "나야")[0] == 0 and window.sent_to == [(101, "나야")]


def test_the_last_message_is_not_a_note_of_kakaotalk(window, run, monkeypatch):
    """Who left, or a call: the window goes on showing what was written before."""
    monkeypatch.setitem(ROOMS, 108, (0, 0, "민수", 0, []))
    window.send(101, 1, "안녕", ago=50)
    window.send(101, 0, '{"feedType": 2}', ago=40)
    window.write()
    window.titles = [(101, "민수", "안녕")]
    assert run("send", "#101", "나야")[0] == 0 and window.sent_to == [(101, "나야")]


def test_nothing_is_sent_to_a_room_without_a_name(window, run, monkeypatch):
    monkeypatch.setitem(ROOMS, 108, (1, 0, "", 0, []))
    window.send(108, 1, "네", ago=50)
    window.write()
    window.titles = [(102, "가족", "네")]
    code, _, err = run("send", "#108", "나야")
    assert code == 2 and not window.sent_to and "has no name" in err


def test_the_window_of_an_open_chat_is_called_without_the_word(window, run):
    window.titles = [(103, "오픈채팅, 등산 모임", "")]
    assert run("send", "등산", "나야")[0] == 0 and (window.how, window.called) == ("name", "등산 모임")


def test_what_window_swift_chooses(tmp_path):
    """The part of it that only compares, without KakaoTalk."""
    source = (SCRIPTS / "window.swift").read_text()
    pure = re.search(r"// ---- which one it is.*?// ---- end of that", source, re.S)[0]
    (tmp_path / "main.swift").write_text(
        pure
        + """
        let two = [("가족", ""), ("민수", "네"), ("유나", ""), ("민수", "아니")]
        func row(_ title: String, _ last: String, _ byLast: Bool, near: Int = 3) -> Int? {
            rowOf(two, near: near, title: title, last: last, byLast: byLast)
        }
        precondition(row("민수", "아니", true) == 3 && row("민수", "네", true) == 1, "namesakes close together")
        precondition(row("민수", "아니", false) == nil && row("민수", "새 말", true) == nil)
        precondition(row("유나", "새 말", false) == 2 && row("유나", "", false, near: 18) == nil)
        func chat(_ chats: [(String, Bool, Bool)], _ waited: Bool) -> Int? {
            chatOf(chats.map { (name: $0.0, isNew: $0.1, cameToFront: $0.2) }, names: ["영희, 민수"], waited: waited)
        }
        precondition(chat([("영희, 민수", false, true)], false) == nil, "the new one may still come")
        precondition(chat([("영희, 민수", false, false), ("영희, 민수", true, true)], false) == 1)
        precondition(chat([("영희, 민수", false, true)], true) == 0)
        precondition(chat([("영희, 민수", false, false)], true) == nil, "nobody asked for that one")
        precondition(chat([("영희, 민수", false, true), ("영희, 민수", false, false)], true) == nil)
        precondition(chat([("영희, 민수", false, true), ("가족", true, false)], true) == nil)
        precondition(chat([("민수", true, true)], true) == nil && chat([("", true, true)], true) == nil)
        """
    )
    made = subprocess.run(
        ["/usr/bin/swiftc", "-o", tmp_path / "t", tmp_path / "main.swift"], capture_output=True, text=True
    )
    assert not made.returncode, made.stderr
    done = subprocess.run([tmp_path / "t"], capture_output=True, text=True)
    assert not done.returncode, done.stderr
