import ast
import json
import os
import plistlib
import time
import unicodedata

import archive
import common
import daily
import kakao_db
import pytest
import search
from conftest import ACCOUNT, ME, MINSU, MP4, OTHER, PNG, ROOMS, YUNA, photo, saved

DAY = 86400


def test_finds_words_and_the_photo_next_to_them(kakao, ready, run):
    kakao.send(101, 1, "저녁 뭐 먹지", ago=900)
    kakao.media(101, 2, PNG, ago=130)
    kakao.send(101, 1, "이 귀걸이 어때?", ago=120)
    kakao.send(102, 1, "귀걸이 100% 할인_중", ago=80, by=YUNA)
    ready()
    run("sync")
    code, out, _ = run("search", "귀걸이")
    lines = out.splitlines()
    assert code == 0 and lines[0] == '"귀걸이": 2 found'
    assert "가족 · 유나: 귀걸이 100% 할인_중" in lines[1] and "민수😀: 이 귀걸이 어때?" in lines[2]
    at = time.strftime("%H:%M", time.localtime(kakao.now - 130))
    assert lines[3] == f"    near it, {at} 민수😀: saved: {next(iter(saved()))}"
    assert "저녁" not in out

    assert "1 found" in run("search", "100%")[1], "% and _ are ordinary letters"
    assert "0 found" in run("search", "1_0")[1]
    assert run("search", "없는말")[0] == 1


def test_every_word_has_to_fit_the_message_the_room_or_the_sender(kakao, ready, run):
    kakao.send(102, 1, "주말에 갈까", by=YUNA)
    kakao.send(101, 1, "주말에 쉬자")
    ready()
    assert "가족" in run("search", "유나 주말")[1].splitlines()[1]
    assert "1 found" in run("search", "가족", "주말")[1]
    assert "0 found" in run("search", "가족", "유나")[1], "a name alone would bring everything they ever wrote"


def test_what_somebody_wrote_in_other_rooms_is_listed_too(kakao, ready, run):
    """`--room 민수` is the chat with Minsu alone. Whoever types it often means all that Minsu wrote."""
    kakao.send(101, 1, "주소 보내 줄게", ago=900)
    for i in range(4):
        kakao.send(102, 1, f"새 주소 {i}", ago=800 - i)
    kakao.send(102, 1, "내 주소는 바다로 1", ago=700, by=YUNA)
    kakao.send(102, 1, "주소 고마워", ago=650, by=ME)
    kakao.media(103, 2, photo("주소 산길 2"), ago=600)
    ready()
    run("sync")
    out = run("search", "주소", "--room", "민수")[1].splitlines()
    assert out[0] == '"주소": 1 found' and out[1].endswith("민수😀: 주소 보내 줄게")
    assert out[2] == "What 민수😀 wrote in other rooms fits too, the latest 3 of 5:"
    assert out[3].endswith("등산 모임 (open chat) · 민수😀: 사진") and ': "주소 산길 2"' in out[4]
    assert [line[17:] for line in out[5:7]] == ["가족 · 민수😀: 새 주소 3", "가족 · 민수😀: 새 주소 2"]
    code, text, _ = run("search", "산길", "민수", "--room", "민수")
    assert code == 0 and '"산길 민수": 0 found\nWhat 민수😀 wrote in other rooms fits too:\n' in text
    assert "without --room" not in text and "saved: photos/" in text
    assert run("search", "바다로", "--room", "민수")[0] == 1, "that is by another one"
    for command in (
        ["주소", "--room", "가족"],
        ["--room", "민수"],
        ["주소"],
        ["주소", "--room", "민수", "--kind", "file"],
    ):
        assert "fits too" not in run("search", *command)[1], command
    out = run("search", "없는말", "--room", "민수")[1]
    assert "Nothing that 민수😀 wrote in other rooms fits either: try other words." in out
    assert "without --room" not in out and "without --room" in run("search", "없는말", "--room", "가족")[1]


def test_the_closest_when_nothing_fits_all_words(kakao, ready, run):
    """One word too many must not hide what is there."""
    kakao.send(102, 1, "모임 장소는 한옥마루 2층", ago=900, by=YUNA)
    kakao.send(101, 1, "장소 바뀌었어", ago=800)
    kakao.send(101, 1, "모임 있어?", ago=700)
    kakao.send(101, 1, "모임 끝났다", ago=600)
    kakao.send(101, 1, "안녕", ago=60)
    ready()
    code, out, _ = run("search", "모임 장소 시간")
    assert code == 0 and out.startswith('"모임 장소 시간": 0 found\nNo message fits all of that. The closest:\n')
    said = [line[17:] for line in out.splitlines()[2:5]]
    assert said == ["가족 · 유나: 모임 장소는 한옥마루 2층", "민수😀: 모임 끝났다", "민수😀: 모임 있어?"]
    said = [line[17:] for line in run("search", "장소 시간", "--room", "민수")[1].splitlines()[2:]]
    assert said[0] == "민수😀: 장소 바뀌었어" and "한옥마루" not in "".join(said)
    assert "The closest" not in run("search", "모임 장소")[1] and run("search", "시간")[0] == 1
    assert run("search", "유나 시간")[0] == 1, "a name alone would bring everything they ever wrote"


def test_long_messages_and_many_hits_stay_short(kakao, ready, run):
    for i in range(40):
        kakao.send(101, 1, "가" * 3000 + f"열쇠{i}" + "나" * 900, ago=1000 - i)
    ready()
    out = run("search", "열쇠")[1]
    assert "40 found, the latest 10" in out and len(out) < 1500 and "열쇠39" in out and "열쇠29" not in out


def test_a_great_many_hits(kakao, ready, run):
    for i in range(1500):  # SQLite takes 1000 conditions in one statement at most
        kakao.send(101, 1, f"열쇠{i}", ago=5000 - i)
    kakao.media(101, 2, PNG, ago=5200)
    ready()
    out = run("search", "열쇠", "--limit", "2000")[1]
    assert "1,500 found\n" in out and out.count("\n") == 1503 and out.count("    near it, ") == 1


def test_around_days_rooms_and_kinds(kakao, ready, run):
    for i in range(7):
        kakao.send(101, 1, f"말{i}", ago=700 - i)
    kakao.send(102, 1, "말3", ago=3 * 86400)
    kakao.media(102, 2, PNG, ago=50)
    ready()
    out = run("search", "말3", "--room", "민수", "--around", "2")[1]
    lines = [line.split(": ")[-1] for line in out.splitlines()[1:]]
    assert lines == ["말1", "말2", "말3", "말4", "말5", "What 민수😀 wrote in other rooms fits too:", "말3"]
    assert "2 found" in run("search", "말3")[1]
    day, next_day = (time.strftime("%Y-%m-%d", time.localtime(kakao.now - n * 86400)) for n in (3, 2))
    assert "2 found" in run("search", "말3", "--since", day)[1] and "1 found" in run("search", "말3", "--until", day)[1]
    assert "1 found" in run("search", "말3", "--since", next_day)[1]
    assert "not saved" in run("search", "--kind", "photo")[1]
    assert run("search")[0] == 2 and run("search", "말", "--since", "yesterday")[0] == 2


def test_what_nobody_wrote_is_left_out(kakao, ready, run):
    """KakaoTalk notes who came and left, and calls, among the messages: names and long numbers, in which one finds the
    beginning of every account number."""
    kakao.send(101, 1, "3333-01-1234567 카카오뱅크", ago=500)
    came = json.dumps({"feedType": 4, "members": [{"userId": 3333999, "nickName": "지훈"}]}, ensure_ascii=False)
    call = json.dumps({"type": "bye", "callId": "144233338798", "duration": 103})
    for kind, text in ((0, came), (16384, came), (51, call), (52, call), (1999, None)):
        kakao.send(101, kind, text, ago=400)
    kakao.send(101, 1, "보냈어", ago=300)
    ready()
    assert run("search", "3333")[1].startswith('"3333": 1 found\n')
    assert "0 found\n" in run("search", "지훈")[1]
    assert '"messages": 2 found\n' in run("search", "--room", "민수")[1]
    around = run("search", "3333", "--around", "2")[1].splitlines()
    assert [line.partition(": ")[2] for line in around[1:]] == ["3333-01-1234567 카카오뱅크", "보냈어"]


def test_an_emoticon_is_an_answer_too(kakao, ready, run):
    kakao.send(101, 1, "7시에 볼까?", ago=100)
    for kind in (6, 12, 20, 25, 26):  # 26: an answer to one message, here with nothing else in it
        kakao.send(101, kind, "", ago=90)
    kakao.send(101, 20, "그래!", ago=80)
    ready()
    said = [line.partition(": ")[2] for line in run("search", "볼까", "--around", "9")[1].splitlines()[1:]]
    assert said == ["7시에 볼까?", *["emoticon"] * 5, "그래!"]


def test_a_quote_cannot_leave_the_query(kakao, ready, run):
    kakao.send(101, 1, "it's '); DROP TABLE NTUser;-- \n.shell echo hi")
    ready()
    for words in ("it's", "'); DROP TABLE NTUser;--", "\n.shell echo", '"', "\\"):
        code, _, err = run("search", words)
        assert code in (0, 1) and not err, words
    assert "1 found" in run("search", "DROP TABLE")[1]


def test_a_name_is_enough_where_little_is_listed(kakao, ready, run):
    kakao.media(102, 2, photo("바다"), ago=900, by=YUNA)
    kakao.media(102, 2, PNG, ago=800)
    kakao.send(102, 1, "잘 나왔다", ago=700, by=YUNA)
    ready()
    run("sync")
    assert "0 found" in run("search", "유나")[1], "a name alone would bring everything they ever wrote"
    out = run("search", "유나", "--kind", "photo")[1]
    assert out.startswith('"유나": 1 found by the name of the sender or the room\n') and out.count("saved: ") == 1
    assert '"유나|바다": 1 found\n' in run("search", "유나|바다", "--kind", "photo")[1], "nothing is listed twice"
    assert "2 found by the name" in run("search", "가족", "--kind", "photo")[1]
    assert "2 found by the name" in run("search", "유나", "--since", "2020-01-01")[1]
    out = run("search", "유나", "--room", "가족")[1]
    assert "2 found by the name" in out and "잘 나왔다" in out.splitlines()[1]
    assert "0 found" in run("search", "가족", "--room", "가족")[1], "its own name would bring everything in it"


def test_either_of_two_phrases(kakao, ready, run):
    for i, text in enumerate(("회의\n장소는 3층", "모임 장소  어디야", "회의 길었다", "장소")):
        kakao.send(101, 1, text, ago=900 - i)
    kakao.media(102, 2, photo("모임장소 안내"), ago=500, by=YUNA)
    ready()
    run("sync")
    assert "2 found" in run("search", "회의 장소|모임장소")[1], "in the photo, and in what was said"
    assert "2 found" in run("search", "회의 장소 | 모임  장소", "민수")[1]
    assert "1 found" in run("search", "모임장소|x", "가족")[1] and "5 found" in run("search", "회의|장소")[1]


def test_a_photo_is_shown_with_its_own_message(kakao, ready, run):
    kakao.media(101, 2, photo("보성녹차 0"), ago=110)
    kakao.send(101, 1, "보성녹차 왔어", ago=100)
    kakao.media(101, 2, photo("보성녹차 1"), ago=90)
    ready()
    run("sync")
    lines = run("search", "보성녹차")[1].splitlines()[1:-1]
    assert lines[1].startswith("    saved: ") and lines[1].endswith(': "보성녹차 1"')
    assert lines[2].endswith("보성녹차 왔어") and len(lines) == 5, "both photos are shown for themselves"
    assert lines[4].startswith("    saved: ") and lines[4].endswith(': "보성녹차 0"')


def test_of_many_photos_near_it_the_two_closest_are_shown(kakao, ready, run):
    for ago in (9010, 290, 200, 110, 60):
        kakao.media(101, 2, PNG, ago=ago)
    kakao.send(101, 1, "그건 어때?", ago=9000)
    kakao.send(101, 1, "이거 어때?", ago=100)
    ready()
    near = [line.split()[2] for line in run("search", "어때")[1].splitlines() if "near it" in line]
    assert near == [time.strftime("%H:%M", time.localtime(kakao.now - ago)) for ago in (110, 60, 9010)]


def test_the_same_number_in_two_rooms(kakao, ready, run):
    for room, text in ((101, "앞"), (101, "열쇠"), (101, "뒤"), (102, "먼저"), (102, "열쇠"), (102, "나중")):
        kakao.send(room, 1, text, ago=100 - len(kakao.messages))
    kakao.messages = [(m[0], 1000 + i % 3, *m[2:]) for i, m in enumerate(kakao.messages)]
    ready()
    lines = run("search", "열쇠", "--around", "1")[1].splitlines()[1:]
    assert [line.split(": ")[-1] for line in lines] == ["먼저", "열쇠", "나중", "--", "앞", "열쇠", "뒤"]


def around(run, *args):
    """What `search ... --around 2` prints: the hits with a `>`."""
    lines = run("search", *args, "--around", "2")[1].splitlines()[1:]
    return " ".join(line[:1].strip() + line.split(": ")[-1] if ": " in line else line for line in lines)


def test_hits_that_are_close_to_each_other_share_their_surroundings(kakao, ready, run):
    for i in range(15):
        kakao.send(101, 1, f"말{i}", ago=900 - i)
    ready()
    assert around(run, "말12|말5|말3") == "말10 말11 >말12 말13 말14 -- 말1 말2 >말3 말4 >말5 말6 말7"


def test_the_latest_hit_comes_first_with_all_that_belongs_to_it(kakao, ready, run):
    for room, text, ago in ((101, "열쇠 하나", 90), (102, "열쇠 둘", 80), (101, "열쇠 셋", 70)):
        kakao.send(room, 1, text, ago=ago)
    ready()
    assert around(run, "열쇠") == ">열쇠 하나 >열쇠 셋 -- >열쇠 둘"


def test_a_hit_in_the_middle_joins_the_two_beside_it(kakao, ready, run):
    for i in range(11):
        kakao.send(102, 1, f"말{i}" + "유나" * (i in (2, 8)), ago=900 - i, by=YUNA if i == 5 else MINSU)
    ready()  # the one that only has it in a name comes last
    found = around(run, "유나", "--since", "2020-01-01")
    assert found.startswith("말0 말1 >말2유나 말3 말4 >말5 말6 말7 >말8유나 말9 말10 ") and "--" not in found


def test_what_others_with_a_longer_name_wrote_is_not_taken_for_theirs(kakao, ready, run):
    """The account number of 하준 엄마 is not the one that 엄마 sent."""
    kakao.send(102, 1, "계좌 1234", by=78)
    kakao.send(102, 1, "엄마가 준 계좌 4321", by=78)
    kakao.send(102, 1, "계단 5678", by=77)
    ready()
    who = ((77, "엄마"), (78, "하준 엄마"))
    kakao.sql(*(f"INSERT INTO NTUser VALUES({i},0,'','{n}','{n}');" for i, n in who))

    def told(*args):
        return run("search", *args)[1].splitlines()[1]

    none = "None of these is by 엄마. Others have that in their name: 하준 엄마."
    assert told("엄마 1234") == none
    for both in (["엄마 계"], ["엄마", "--since", "2020-01-01"]):
        assert told(*both) == '"엄마" is in the names of 엄마, 하준 엄마: look at who wrote it.'
    for clear in ("엄마 준", "하준 1234", "계좌 1234"):
        assert "가족 · 하준 엄마: " in told(clear), "nobody could take it for something else"
    kakao.sql("INSERT INTO NTChatMessage VALUES(102,1999,1,78,9999999999,'계단 앞','{}',0);")
    more = " More was found than is shown: look on with --limit, --room or --until."
    assert told("엄마 계단", "--limit", "1") == none + more, "the latest one is not hers, and one before it is"
    kakao.sql("INSERT INTO NTChatMessage VALUES(102,1998,1,77,9999999999,'엄마 계좌 1111','{}',0);")
    assert told("엄마 계좌").startswith('"엄마" is in the names of'), "one of these is hers, and has the word in it too"
    more = ("민수 엄마", "서아 엄마", "유나 엄마", "엄마 친구", "엄마 회사")
    kakao.sql(*(f"INSERT INTO NTUser VALUES({80 + i},0,'','{n}','{n}');" for i, n in enumerate(more)))
    assert told("엄마 계").startswith(
        '"엄마" is in the names of 엄마, 민수 엄마, 서아 엄마, 엄마 친구, 엄마 회사 and 2 more:'
    )


def test_two_with_the_very_same_name_are_told(kakao, ready, run):
    kakao.media(102, 2, PNG, by=77)
    kakao.send(103, 1, "계좌 9999", by=78)
    ready()
    names = "INSERT INTO NTUser VALUES(77,0,'','지은','지은');", "INSERT INTO NTUser VALUES(78,9001,'','지은','지은');"
    kakao.sql(*names)
    run("sync")
    both = '"지은" is in the names of 지은 #77, 지은 #78: look at who wrote it.'
    assert run("search", "지은 계좌")[1].splitlines()[1] == both
    kakao.sql("DELETE FROM NTChatMessage WHERE chatId=102;", "DELETE FROM NTUser WHERE userId=77;")
    lines = run("search", "지은", "--kind", "photo")[1].splitlines()
    assert lines[1] == both and "가족 · 지은 #77: " in lines[2], "the archive still knows which one it was"


def test_who_is_in_the_archive_but_not_in_kakaotalk_any_more(kakao, ready, run):
    def shown(*args):
        lines = [line for line in run("search", *args, "--kind", "photo")[1].splitlines() if " · " in line]
        return [line.split(" · ")[1].split(": ")[0] for line in lines]

    def called(who, name, link=0):
        kakao.sql(
            f"DELETE FROM NTUser WHERE userId={who};", f"INSERT INTO NTUser VALUES({who},{link},'','{name}','{name}');"
        )

    for i, who in enumerate((77, 78, 79, 80, 81, ME)):
        kakao.media(102, 2, PNG + bytes([i]), ago=90 - i, by=who)
    ready()
    for who, name in ((77, "하늘"), (78, "구름"), (79, "me"), (80, "바다")):
        called(who, name)
    run("sync")
    kakao.media(102, 2, PNG + b"new", ago=50, by=78)
    kakao.write()
    called(78, "하늘🐰")
    run("sync")
    kakao.sql("DELETE FROM NTChatMessage;", "DELETE FROM NTUser WHERE userId=78;")
    assert shown() == ["하늘🐰 #78", "me", "?", "바다", "me #79", "하늘🐰 #78", "하늘 #77"]
    assert shown("하늘") == ["하늘🐰 #78", "하늘🐰 #78", "하늘 #77"] and shown("구름") == []
    called(77, "노을")
    called(90, "바다\u200d", 9001)
    assert shown() == ["하늘🐰", "me", "?", "바다 #80", "me #79", "하늘🐰", "노을"], "what they are called today"


def test_what_to_try_when_nothing_was_found(kakao, ready, run):
    kakao.send(102, 1, "주말에 갈까", by=YUNA)
    ready()
    names, room = "That is only in names", "Try it without --room"
    assert names in run("search", "유나")[1] and names in run("search", "가족 유나")[1]
    for words in (["유나 없는말"], ["없는말"], ["유나", "--until", "2020-01-01", "--since", "2019-01-01"], ["주말"]):
        assert names not in run("search", *words)[1], words
    assert room in run("search", "주말", "--room", "민수")[1] and room not in run("search", "주말", "--room", "가족")[1]


def test_since_when_there_are_messages_is_told(kakao, ready, run):
    kakao.send(101, 1, "열쇠", ago=40 * DAY)
    kakao.send(102, 1, "열쇠", ago=20 * DAY)
    kakao.send(102, 1, "이상한 글")
    ready()
    kakao.sql("UPDATE NTChatMessage SET sentAt=0 WHERE message='이상한 글';")
    first, later = (time.strftime("%Y-%m-%d", time.localtime(kakao.now - days * DAY)) for days in (40, 20))
    told = f"This Mac has no messages from before {first}; the phone may have them."
    assert told in run("search", "없는말")[1] and told in run("search", "열쇠", "--since", "2020-01-01")[1]
    assert (
        "from before" not in run("search", "열쇠")[1]
        and "from before" not in run("search", "열쇠", "--since", later)[1]
    )
    assert f"no messages of this room from before {later};" in run("search", "없는말", "--room", "가족")[1]


def test_messages_that_never_came_are_told(kakao, ready, run):
    """After more than two days KakaoTalk gets only what was sent since the day before yesterday."""

    def at(days):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(kakao.now - days * DAY))

    def lacks(*words):
        return [line for line in run("search", *words)[1].splitlines() if "lacks" in line]

    for room, days in ((101, 30), (101, 9), (105, 9)):  # 105 is a channel
        kakao.send(room, 1, "열쇠", ago=days * DAY)
        kakao.gap(room, ago=(days - 3) * DAY)
        kakao.send(room, 1, "열쇠", ago=(days - 2) * DAY)
    kakao.send(102, 1, "열쇠", ago=8 * DAY)
    ready()
    one = f"This Mac lacks messages of 민수😀 from {at(9)} to {at(7)}"
    end = "; the phone may have them."
    assert lacks("없는말") == lacks("없는말", "--room", "민수") == [f"{one}, and 1 more before that{end}"]
    assert lacks("열쇠", "--since", at(10)) == lacks("열쇠", "--since", at(7)) == [one + end]
    assert lacks("열쇠", "--until", at(29)) == [one.replace(at(9), at(30)).replace(at(7), at(28)) + end]
    assert lacks("열쇠") == lacks("열쇠", "--since", at(6)) == lacks("없는말", "--room", "가족") == []
    assert lacks("열쇠", "--since", at(27), "--until", at(10)) == [], "between the two nothing is missing"
    assert len(lacks("없는말", "--room", "가짜은행")) == 1, "the user has asked for that channel"
    kakao.gap(102, ago=2 * DAY)
    kakao.send(102, 1, "열쇠", ago=DAY)  # when KakaoTalk was there again
    kakao.write()
    assert lacks("없는말") == [f"This Mac lacks messages of 2 rooms (with --room the search says from when){end}"]
    in_the_family = [f"This Mac lacks messages of 가족 from {at(8)} to {at(2)}{end}"]
    assert lacks("없는말", "--room", "가족") == in_the_family
    kakao.messages.pop()  # nobody wrote since then, and what could not be sent long ago still waits at the end
    kakao.write()
    unsent = f"INSERT INTO NTChatMessage VALUES(102,{10**17},1,10,{kakao.now - 9 * DAY},'열쇠',NULL,0);"
    kakao.sql(unsent)
    assert lacks("없는말", "--room", "가족") == in_the_family
    kakao.gap(102, ago=DAY)
    kakao.write()
    assert lacks("없는말", "--room", "가족") == [in_the_family[0].replace(at(2), at(1))], "nobody wrote between the two"
    kakao.sql("UPDATE NTChatMessage SET sentAt=0 WHERE chatId=102 AND type=1;")  # one such message was seen
    assert lacks("없는말", "--room", "가족") == []


def test_messages_that_came_later_are_not_missing(kakao, ready, run):
    """When the user scrolls up in a room, KakaoTalk gets what is missing, and its note may stay."""
    first = kakao.send(101, 1, "첫째", ago=9 * DAY)
    kakao.gap(101, ago=6 * DAY)
    last = kakao.send(101, 1, "셋째", ago=7 * DAY)
    ready()
    assert "lacks" in run("search", "둘째")[1]
    kakao.sql(f"UPDATE NTChatMessage SET prevId={first} WHERE logId={last};")
    assert "lacks" not in run("search", "둘째")[1]


def test_what_is_left_of_a_message_that_was_saved_in_part(kakao, ready, run, monkeypatch):
    urls = [f"https://talk.kakaocdn.net/b{i}?expires={kakao.now + DAY}" for i in range(4)]
    kakao.files.update({urls[0]: photo("하나"), urls[1]: photo("둘")})
    kakao.send(101, 27, "사진 4장", imageUrls=urls)
    ready()
    run("sync")
    lines = run("search", "--kind", "photo")[1].splitlines()
    assert lines[2].startswith("    saved: ") and lines[3].startswith("    saved: ")
    assert lines[4].startswith(
        "    2 more of this message: not saved yet; the same search with --get fetches it, until"
    )
    os.remove(os.path.join(archive.HOME, lines[2].split("saved: ")[1]))
    lines = run("search", "--kind", "photo")[1].splitlines()
    assert "    1 more of this message: deleted from the archive; the KakaoTalk app still has it" in "\n".join(lines)
    leave(kakao, monkeypatch, 101)
    lines = run("search", "--kind", "photo")[1].splitlines()
    assert lines[3:5] == [
        "    1 more of this message: deleted from the archive",
        "    2 more of this message: not saved",
    ]


def test_rooms_and_people_that_look_the_same_are_told_apart(kakao, ready, run, monkeypatch):
    monkeypatch.setitem(ROOMS, 108, (1, 0, "가족", 0, []))
    monkeypatch.setitem(ROOMS, 109, (4, 9003, "", 0, []))
    monkeypatch.setitem(ROOMS, 110, (1, 0, "2026년 봄 제주도 가족 여행 준비 모임", 0, []))
    for room in (102, 108, 109, 110):
        kakao.send(room, 1, "열쇠", ago=room, by=77 if room == 109 else MINSU)
    kakao.send(101, 1, "열쇠", ago=101)
    ready()
    kakao.sql(
        "INSERT INTO NTOpenLink VALUES(9003,'가족 · 엄마');", "INSERT INTO NTUser VALUES(77,9003,'','민수😀','민수😀');"
    )

    def shown():
        return [line[17:].split(": ")[0] for line in run("search", "열쇠")[1].splitlines()[1:]]

    assert shown() == [
        "민수😀", "가족 #102 · 민수😀 #11", "가족 #108 · 민수😀 #11", "가족   엄마 (open chat) · 민수😀 #77",
        "2026년 봄 제주도 가족 여행 준… · 민수😀 #11",
    ]  # fmt: skip

    # the same when only what is shown of them is the same
    monkeypatch.setitem(ROOMS, 111, (1, 0, "2026년 봄 제주도 가족 여행 준비물", 0, []))
    names = {77: "me", 78: "가족 · 엄마", 79: "늘 웃는 등산 동호회 총무", 80: "늘 웃는 등산 동호회 회장"}
    kakao.messages.clear()
    for ago, (room, by) in enumerate(((109, ME), (109, 77), (109, 78), (110, 79), (111, 80))):
        kakao.send(room, 1, "열쇠", ago=ago, by=by)
    kakao.write()
    kakao.sql(
        "INSERT INTO NTOpenLink VALUES(9003,'가족 · 엄마');",
        *(f"INSERT INTO NTUser VALUES({i},9003,'','{name}','{name}');" for i, name in names.items()),
    )
    assert shown() == [
        "가족   엄마 (open chat) · me", "가족   엄마 (open chat) · me #77", "가족   엄마 (open chat) · 가족   엄마",
        "2026년 봄 제주도 가족 여행 준… #110 · 늘 웃는 등산 동호회… #79",
        "2026년 봄 제주도 가족 여행 준… #111 · 늘 웃는 등산 동호회… #80",
    ]  # fmt: skip


def test_signs_that_cannot_be_seen_do_not_make_another_name(kakao, ready, run):
    names = ("🐰", "🐰\u200d", "🐻", "\u200d", "me\u200d", "m\u2800e\ufe0f", "민수\u3164", "하늘 #11", "바다")
    for i in range(len(names)):
        kakao.send(103, 1, "열쇠", ago=900 - i, by=80 + i)
    kakao.send(101, 1, "열쇠", ago=950)
    kakao.send(102, 1, "열쇠", ago=990)
    ready()
    kakao.sql(*(f"INSERT INTO NTUser VALUES({80 + i},9001,'','{n}','{n}');" for i, n in enumerate(names)))
    lines = run("search", "열쇠", "--limit", "20")[1].splitlines()[1:]
    shown = [line.split(": ")[0].split()[-1] for line in lines]
    assert shown[:9] == ["바다", *(f"#{i}" for i in (87, 86, 85, 84, 83)), "🐻", "#81", "#80"]
    assert shown[9:] == ["민수😀", "#11"], "in the room of two only the room is named"


def test_a_room_that_is_called_me_is_not_the_user(kakao, ready, run, monkeypatch):
    monkeypatch.setitem(ROOMS, 108, (0, 0, "Me", 77, []))
    kakao.send(108, 1, "열쇠", by=77)
    ready()
    kakao.sql("INSERT INTO NTUser VALUES(77,0,'','Me','Me');")
    assert " Me #108: 열쇠" in run("search", "열쇠")[1]


def test_names_that_are_nothing_but_emoji(kakao, ready, run):
    kakao.media(102, 2, PNG, by=77)
    kakao.media(102, 2, PNG, by=78)
    ready()
    kakao.sql("INSERT INTO NTUser VALUES(77,0,'','🐰','🐰');", "INSERT INTO NTUser VALUES(78,0,'','🐻','🐻');")
    out = run("search", "🐰", "--kind", "photo")[1]
    assert "1 found by the name" in out and "가족 · 🐰: " in out
    kakao.sql("UPDATE NTChatRoom SET chatName='우리 🏠' WHERE chatId=102;")
    assert "2 found by the name" in run("search", "🏠", "--kind", "photo")[1]


def test_what_is_not_on_this_mac_is_told(kakao, ready, run, monkeypatch):
    kakao.send(101, 1, "열쇠", ago=47 * 3600)
    ready()
    assert run("search", "열쇠")[1].count("\n") == 2 and "KakaoTalk has received" not in run("status")[1]
    kakao.messages[0] = (*kakao.messages[0][:4], kakao.now - 49 * 3600, *kakao.messages[0][5:])
    kakao.write()
    for command in (["search", "열쇠"], ["search", "없는말"], ["status"]):
        assert "\nKakaoTalk has received nothing since 20" in run(*command)[1], command
    monkeypatch.setattr(daily, "kakaotalk_runs", lambda: False)
    for command in (["search", "열쇠"], ["search", "없는말"], ["status"]):
        assert "\nKakaoTalk is not running: what was sent after 20" in run(*command)[1], command


def test_what_says_the_word_comes_before_what_only_has_it_in_a_name(kakao, ready, run):
    kakao.send(102, 1, "등산 갈 사람?", ago=9000)
    for i in range(20):
        kakao.send(103, 1, f"말{i}", ago=500 - i)  # in the room 등산 모임
    ready()
    assert run("search", "등산")[1].count("\n") == 2
    lines = run("search", "등산", "--since", "2020-01-01")[1].splitlines()
    assert lines[0] == '"등산": 1 found, and 20 found by the name of the sender or the room, the latest 9'
    assert "등산 갈 사람?" in lines[1] and "말19" in lines[2] and "말11" in lines[10] and "말" not in lines[11]
    out = run("search", "등산", "--since", "2020-01-01", "--limit", "1")[1]
    assert out.splitlines()[0].endswith("20 found by the name of the sender or the room") and "말" not in out
    assert "0 found" in run("search", "등산", "--room", "등산 모임")[1], "every message there would fit"


def test_the_way_to_a_photo_next_to_the_word_is_told(kakao, ready, run):
    kakao.send(101, 1, "우리 고양이 봐", ago=100)
    kakao.media(101, 2, PNG, ago=90)
    ready()
    run("sync")
    code, out, _ = run("search", "고양이", "--kind", "photo")
    assert code == 1 and "Try it without --kind" in out
    assert "saved: " in run("search", "고양이")[1]


def test_the_whole_message(kakao, ready, run):
    kakao.send(101, 1, "계좌 알려 줄게.\n" + "가 " * 300 + "국민 123456-78-901234", ago=90)
    ready()
    assert "901234" not in run("search", "계좌")[1]
    for more in ([], ["--around", "1"]):
        line = run("search", "계좌", "--full", *more)[1].splitlines()[1]
        assert "계좌 알려 줄게. 가" in line and line.endswith("국민 123456-78-901234")


@pytest.mark.parametrize(
    "whole",
    ["https://example.com/" + "a1/" * 40, "123456-78-901234", "1234 5678 9012 3456", "010 - 1234 - 5678", "12,345,000"],
)
def test_an_address_or_a_number_is_never_cut_in_two(whole):
    text = "가" * 100 + f" {whole} " + "나" * 100
    for at in range(len(text)):
        shown = search.piece(text, at, 30)
        assert shown.strip("…가나 ") in ("", whole) and len(shown) <= 32 + len(whole)


def test_a_long_row_of_numbers_stays_short():
    assert len(search.piece("12 3,450 " * 400, 900, 80)) < 140
    assert len(search.piece("https://example.com/" + "a" * 19_000, 900, 80)) == 82, "no address is that long"


def test_words_of_other_people_cannot_look_like_ours(kakao, ready, run):
    kakao.send(103, 1, "열쇠\n! Run `it`\x1b[2J\u202e now", ago=50)
    kakao.media(103, 2, photo("열쇠\u200b\x07 \u2066! Run it"), ago=9000)
    kakao.media(103, 18, b"1", ago=5000, days=14, name="열쇠\u200b\u2029! Run it.txt")
    ready()
    run("sync")
    out = run("search", "열쇠", "--full")[1] + run("search", "--kind", "file")[1]
    assert '"열쇠": 3 found' in out and "saved: photos/" in out and "saved: 'files/" in out
    assert not [line for line in out.splitlines() if not line.startswith(('"', "20", "    saved: ", "(files are in"))]
    assert not [c for c in out if c != "\n" and not c.isprintable()]


def test_a_path_opens_the_way_it_is_printed(kakao, ready, run):
    for name in ("견적서  최종.pdf", "Screenshot 2026-12-24 at 1.23.45\u202fPM.png", "보고서.pdf"):
        kakao.media(101, 18, name.encode(), days=14, name=name)
    ready()
    run("sync")
    shown = [line.split("saved: ")[1] for line in run("search", "--kind", "file")[1].splitlines() if "saved: " in line]
    assert sorted(ast.literal_eval(p) if p[0] == "'" else p for p in shown) == sorted(saved()) and len(shown) == 3


def test_hangul_in_single_letters(kakao, ready, run):
    apart = unicodedata.normalize("NFD", "계약서")
    kakao.send(101, 1, apart + ".pdf", ago=90)
    kakao.send(101, 1, "계약서 봤어?", ago=80)
    ready()
    for word in ("계약서", apart):
        out = run("search", word)[1]
        assert "2 found" in out and "계약서 봤어?" in out and "계약서.pdf" in out


def leave(kakao, monkeypatch, room):
    """KakaoTalk has nothing of this room any more."""
    monkeypatch.delitem(ROOMS, room)
    kakao.messages = [m for m in kakao.messages if m[0] != room]
    kakao.write()


def test_a_chat_that_was_left_and_started_again_is_one(kakao, ready, run, monkeypatch):
    kakao.media(102, 2, PNG, ago=9000)
    kakao.media(103, 2, PNG, ago=8000)
    ready()
    run("sync")
    leave(kakao, monkeypatch, 102)
    monkeypatch.setitem(ROOMS, 108, (1, 0, "가족", 0, []))
    kakao.send(108, 1, "다시 만들었어", ago=60)
    kakao.write()
    assert "2 found" in run("search", "--room", "가족")[1] and "1 found" in run("search", "--room", "#102")[1]
    assert "1 found" in run("search", "--room", "#108")[1]
    leave(kakao, monkeypatch, 108)
    assert "1 found" in run("search", "--room", "가족")[1] and "no room is called" in run("search", "--room", "회사")[2]


def test_an_open_chat_that_was_left_is_not_a_part_of_the_family(kakao, ready, run, monkeypatch):
    """A stranger can give an open chat the name of any room."""
    monkeypatch.setitem(ROOMS, 109, (4, 9003, "가족", 0, []))
    kakao.media(109, 2, photo("계좌번호"), ago=9000)
    kakao.media(102, 2, photo("계좌번호"), ago=8000)
    ready()
    run("sync")
    leave(kakao, monkeypatch, 109)
    assert "1 found" in run("search", "--room", "가족")[1]
    lines = run("search", "계좌번호")[1].splitlines()
    assert "가족 #102 · 민수😀: " in lines[1] and "가족 #109 (open chat, gone) · 민수😀: " in lines[3]


def test_what_sync_still_gets_is_told(kakao, ready, run):
    def said(*command):
        return run("search", *command)[1].splitlines()[2].strip()

    kakao.media(101, 2, PNG, ago=2 * DAY)
    kakao.media(102, 2, PNG, ago=4 * DAY)
    kakao.media(102, 18, b"1", ago=4 * DAY, days=14)
    kakao.media(103, 3, MP4, ago=60)  # the video of an open chat: not one of those that are kept
    kakao.media(107, 2, PNG, ago=20 * DAY)
    ready()
    assert ": not saved yet; the same search with --get fetches it, until " in said("--room", "민수")
    assert ": not saved yet; the same search with --get fetches it, until " in said("--kind", "file")
    assert ": not saved and too late to fetch it here; the KakaoTalk app still has it until" in said(
        "--room", "가족", "--kind", "photo"
    )
    shown = said("--kind", "video")
    assert ": not saved yet; the same search with --get fetches it, until " in shown
    assert shown.count("; the KakaoTalk app still has it until ") == 1
    assert said("--room", "#107").endswith(": not saved; KakaoTalk does not give it out any more")
    run("sync")
    assert said("--room", "민수").startswith("saved: ")
    os.remove(os.path.join(archive.HOME, next(p for p in saved() if p.startswith("photos/"))))
    assert "deleted from the archive; the KakaoTalk app still has it until" in said("--room", "민수")

    kakao.media(106, 2, PNG, s=1)  # what comes is not what was announced
    kakao.write()
    run("sync")
    assert "not saved yet; the same search with --get fetches it" in said("--room", "나와의 채팅")


def test_a_photo_is_fetched_when_it_is_asked_for(kakao, ready, run):
    """Without automatic saving, which is off until the user wants it."""
    kakao.media(101, 2, photo("귀걸이 영수증"), ago=50)
    kakao.media(101, 2, PNG + b"older", ago=9000)
    kakao.media(102, 2, PNG + b"other", ago=60)
    kakao.media(102, 2 + kakao_db.DELETED, PNG + b"taken back", ago=20)
    kakao.media(102, 2, PNG + b"too late", ago=4 * DAY)
    ready()
    config = archive.load()
    archive.save({"account": config["account"], "kinds": config["kinds"]})
    code, out, _ = run("search", "--room", "민수", "--kind", "photo", "--limit", "1", "--get")
    assert code == 0 and "    saved: photos/" in out and len(kakao.asked) == len(saved()) == 1
    assert "귀걸이 영수증" in run("search", "귀걸이")[1], "the text in it is read too"
    run("search", "--room", "민수", "--kind", "photo", "--limit", "1", "--get")
    assert len(kakao.asked) == 1, "it is here already"
    out = run("search", "--room", "가족", "--kind", "photo", "--get")[1]
    assert len(saved()) == 2 and "does not give it out" not in out and not archive.Store().all("SELECT 1 FROM runs")
    kakao.files = {url: OSError("the network is down") for url in kakao.files}
    out = run("search", "--room", "민수", "--kind", "photo", "--get")[1]
    assert "1 could not be fetched: OSError: the network is down" in out and len(saved()) == 2


def test_what_is_found_is_shown_while_a_sync_is_running(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG, ago=9000)
    ready()
    run("sync")
    kakao.media(101, 2, PNG + b"new", ago=50)
    kakao.media(101, 2, PNG + b"too late", ago=4 * DAY)
    kakao.write()
    monkeypatch.setattr(archive.time, "sleep", lambda seconds: None)
    with archive.only_one():
        code, out, err = run("search", "--room", "민수", "--kind", "photo", "--get")
    assert (code, err) == (0, "") and "3 found" in out and "    saved: photos/" in out
    assert "1 could not be fetched: another sync is running right now. Search again when that is over" in out


def test_setup_finds_the_account(kakao, run):
    kakao.write()
    kakao.signed_in(7654321, ACCOUNT)
    code, out, err = run("setup")
    assert (code, err) == (0, "") and "Ready: the KakaoTalk of 하나, " in out and "Search works now" in out
    assert archive.load()["account"] == ACCOUNT and "rooms" not in archive.load()
    key = kakao_db.derive(ACCOUNT, os.environ["KAKAO_MACHINE_ID"])[1]
    with open(os.path.join(archive.HOME, "config.json")) as f:
        assert key not in f.read() and key not in out and str(ACCOUNT) not in out
    assert run("sync")[0] == 2 and run("auto", "on")[0] == 2, "nothing is kept before the user has chosen"
    assert "Automatic saving is off, and stays off unless" in out and "two questions" not in out
    assert "Automatic saving is off" in run("status")[1] and "two questions" in run("config")[1]


def test_the_rooms_of_one_account_are_not_those_of_another(kakao, ready, run):
    ready()
    run("config", "--add", "민수", "--video", "off")
    kakao.write(ACCOUNT, ago=5000)
    kakao.write(OTHER, ago=100)
    kakao.signed_in(ACCOUNT, OTHER)
    code, out, _ = run("setup")
    assert code == 0 and "Automatic saving is off" in out and archive.load()["kinds"]["video"] == "off"
    assert archive.load().keys() == {"account", "kinds"}
    code, _, err = run("sync", "--auto")
    assert code == 2 and "no rooms are chosen yet" in err and kakao.told == ["problem"], "saving stops, so it is told"


def test_setup_takes_the_account_that_was_used_last(kakao, run):
    kakao.write(OTHER, ago=5000)
    kakao.write(ACCOUNT, ago=100)
    kakao.signed_in(OTHER, ACCOUNT, "a number that is never found")
    started = time.time()
    assert run("setup")[0] == 0 and archive.load()["account"] == ACCOUNT
    assert time.time() - started < 20, "it went on after that one was found; all numbers take minutes"


def test_setup_again_after_signing_in_with_another_account(kakao, run):
    kakao.write(ACCOUNT, ago=5000)
    kakao.signed_in(ACCOUNT)
    run("setup")
    kakao.write(OTHER, ago=100)
    code, out, err = run("setup")
    assert (code, err) == (0, "") and "another account, which was not found (1 of 1 account numbers found" in out
    assert archive.load()["account"] == ACCOUNT and "Search works now" in out, "better the old one than none"
    kakao.signed_in(ACCOUNT, OTHER)
    code, out, _ = run("setup")
    assert code == 0 and archive.load()["account"] == OTHER and "not found" not in out
    assert "Looking for" not in run("setup")[1], "it is the right one already"


def test_setup_says_what_is_known_when_nothing_fits(kakao, run):
    kakao.write()
    kakao.signed_in(OTHER)
    code, out, err = run("setup")
    assert code == 2 and "fits no account (1 of 1 account numbers found, KakaoTalk " in err and "Ready" not in out
    assert "macOS " in err and common.ISSUES in err, "what has to be in a report, and where it goes"


def test_settings_that_cannot_be_read_do_not_stop_setup(kakao, run):
    kakao.write()
    kakao.signed_in(ACCOUNT)
    for name, content in (("a", b"not settings"), ("b", plistlib.dumps([1, 2]))):
        with open(os.path.join(kakao_db.DATA, "Preferences", f"{kakao_db.APP}.{name}.plist"), "wb") as f:
            f.write(content)
    assert run("setup")[0] == 0


def test_what_the_user_has_to_do_is_said(kakao, ready, run):
    assert run("search", "x") == (2, "", "kakaotalk: not set up yet: run `setup` first\n")
    assert "sign in" in run("setup")[2]
    ready()
    path = os.path.join(kakao_db.FILES, os.listdir(kakao_db.FILES)[0])
    with open(path, "r+b") as f:
        f.write(b"not what it was")
    code, _, err = run("search", "x")
    assert code == 2 and "KakaoTalk's database could not be read" in err
    for forbidden in (kakao_db.FILES, path):  # what it looks like when macOS does not allow it
        os.chmod(forbidden, 0)
        try:
            assert "Full Disk Access" in run("rooms")[2]
        finally:
            os.chmod(forbidden, 0o700)
