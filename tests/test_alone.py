"""When KakaoTalk's own database cannot be read, for example after the user has signed out, the archive answers alone."""

import shutil
import time

import archive
import kakao_db
import pytest
from conftest import ACCOUNT, ME, ROOMS, YUNA, photo

DAY = 86400
DELETED = kakao_db.DELETED
CHOSEN = "It has only what was chosen to be kept: see `status`."


def lines(run, *command):
    return run(*command)[1].splitlines()


def lacks(run, *command):
    return [line for line in lines(run, "search", *command) if "lacks" in line]


def leave(kakao, monkeypatch, *rooms):
    """KakaoTalk has nothing of these rooms any more."""
    for room in rooms:
        monkeypatch.delitem(ROOMS, room)
    kakao.messages = [m for m in kakao.messages if m[0] not in rooms]
    kakao.write()


def sign_out(kakao):
    """KakaoTalk's database is not there any more."""
    kakao.file().rename(kakao.file().with_name("away"))


def at(kakao, ago):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(kakao.now - ago))


def test_the_user_is_found_by_name(kakao, ready, run):
    """The archive knows what the user is called; `me` is only how that is shown, and nobody's name."""
    kakao.send(102, 1, "내가 살게", ago=900, by=ME)
    kakao.send(102, 1, "고마워", ago=800, by=YUNA)
    ready()
    run("sync")
    named = ["search", "하나", "--since", "2020-01-01"]
    count, hit = lines(run, *named)[:2]
    assert count == '"하나": 1 found by the name of the sender or the room' and hit.endswith("가족 · me: 내가 살게")
    assert "0 found" in run("search", "me", "--since", "2020-01-01")[1]
    sign_out(kakao)
    code, out, _ = run(*named)
    assert code == 0 and count in out.splitlines() and hit in out and "가족 · 유나: 고마워" in out, "that came next"
    assert "0 found" in run("search", "me", "--since", "2020-01-01")[1]


def test_a_room_that_was_made_anew_is_one_with_the_old_one(kakao, ready, run, monkeypatch):
    """Nobody knows now which of the two the user has left, so there is nothing to ask."""
    kakao.send(102, 1, "숙소는 바다 앞", ago=9000)
    ready()
    run("sync")
    leave(kakao, monkeypatch, 102)
    monkeypatch.setitem(ROOMS, 108, (1, 0, "가족", 0, []))
    kakao.send(108, 1, "숙소 다시 예약했어", ago=600)
    kakao.write()
    run("sync")
    sign_out(kakao)
    code, out, err = run("search", "숙소", "--room", "가족")
    assert code == 0 and not err and '"숙소": 2 found' in out
    assert "가족 #108 · 민수😀: 숙소 다시 예약했어" in out and "가족 #102 · 민수😀: 숙소는 바다 앞" in out
    out = run("search", "숙소", "--room", "#102")[1]
    assert '"숙소": 1 found' in out and "바다" in out, "by its number it is only that one"


def test_an_open_chat_with_the_name_of_the_family_is_another_room(kakao, ready, run, monkeypatch):
    """A stranger can call one like that, so there the user still has to say which one is meant."""
    monkeypatch.setitem(ROOMS, 109, (4, 9003, "가족", 0, []))
    kakao.send(102, 1, "숙소는 바다 앞", ago=9000)
    kakao.send(109, 1, "숙소 팝니다", ago=600)
    ready()
    run("sync")
    sign_out(kakao)
    code, out, err = run("search", "숙소", "--room", "가족")
    assert code == 2 and not out and "#102  normal  가족" in err and "#109  open  가족" in err


@pytest.mark.parametrize("broken", ["gone", "damaged"])
def test_the_rooms_in_the_archive_are_listed(kakao, ready, run, broken):
    for room, days in ((102, 9), (101, 5), (103, 7), (105, 6)):
        kakao.send(room, 1, "안녕", ago=days * DAY)
    kakao.send(104, 0, "{}", ago=8 * DAY)  # nobody wrote anything there
    ready()
    run("sync")
    sign_out(kakao)
    if broken == "damaged":
        kakao.file().write_bytes(b"not what it was" * 1000)
    first = lines(run, "search", "안녕")[0]
    assert first.startswith(f"! This is from the archive alone, which ends {at(kakao, 5 * DAY)}, because KakaoTalk ")
    all_of_them = "All: 2 normal, 1 open chats, 1 channels (ads and notices)."
    code, out, err = run("rooms")
    assert code == 0 and not err
    top, *shown, last = out.splitlines()
    assert top == first and last == all_of_them and "(gone)" not in out
    rooms = [(at(kakao, days * DAY)[:10], f"#{room}") for room, days in ((101, 5), (103, 7), (102, 9))]
    assert [(line[2:12], line.split("  ")[-1]) for line in shown] == rooms, "the latest first, and no channels"
    code, out, _ = run("rooms", "은행")
    top, found, last = out.splitlines()
    assert code == 0 and top == first and "channel  가짜은행  #105" in found and last == all_of_them
    assert run("rooms", "회사")[0] == 1, "as with KakaoTalk"


# ---- what is said about it -------------------------------------------------------------------------------------------


def test_the_first_line_says_it_for_all_messages(kakao, ready, run, monkeypatch):
    kakao.send(102, 1, "숙소는 바다 앞", ago=900)
    kakao.send(102, 1 + DELETED, "숙소 비밀번호는 1234", ago=800)
    ready()
    run("sync")

    def shown():
        return [line[17:] for line in lines(run, "search", "숙소") if line[:2] == "20"]

    usual = ["가족 · 민수😀: 숙소 비밀번호는 1234 (deleted)", "가족 · 민수😀: 숙소는 바다 앞"]
    assert shown() == usual
    sign_out(kakao)
    assert shown() == usual
    kakao.file().with_name("away").rename(kakao.file())
    leave(kakao, monkeypatch, 102)
    assert shown() == [
        "가족 (gone) · 민수😀: 숙소 비밀번호는 1234 (deleted, only in the archive)",
        "가족 (gone) · 민수😀: 숙소는 바다 앞 (only in the archive)",
    ], "with KakaoTalk it is worth saying"


@pytest.mark.parametrize(
    "rooms, command, kinds, told",
    [
        ("all", [], {}, False),  # but for the videos of open chats, as it is recommended
        ("normal", [], {}, True),
        ("none", ["--add", "민수"], {}, True),
        ("all", ["--except", "가족"], {}, True),
        ("all", [], {"text": "except-open"}, True),
        ("all", [], {"text": "off"}, True),
    ],
)
def test_what_was_not_chosen_is_not_in_it(kakao, ready, run, rooms, command, kinds, told):
    """Otherwise it would look as if nobody had ever said it."""
    kakao.media(101, 2, photo("지도"))
    ready(rooms, **kinds)
    if command:
        run("config", *command)
    run("sync")
    assert CHOSEN not in run("search", "지도")[1]
    sign_out(kakao)
    for word, n in (("지도", 1), ("없는말", 0)):
        out = lines(run, "search", word)
        assert out[0].startswith("! This is from the archive alone") and out.count(CHOSEN) == told
        assert out[1 + told] == f'"{word}": {n} found' and (out[1] == CHOSEN) == told


def test_status_says_what_a_search_still_finds(kakao, ready, run):
    kakao.send(102, 1, "안녕", ago=9000)
    ready()
    run("sync")
    sign_out(kakao)
    why = lines(run, "search", "안녕")[0].partition(" because KakaoTalk could not be read: ")[2]
    code, out, _ = run("status")
    assert code == 1 and why and "Messages kept: 1\n" in out
    alone = "KakaoTalk could not be read, so a search finds only what is in the archive, which ends"
    assert out.splitlines()[0] == f"{alone} {at(kakao, 9000)}: {why}"


def test_it_ends_with_what_somebody_wrote(kakao, ready, run):
    """Who came and left, and calls, are not shown, so it would seem to have more than it has."""
    kakao.send(102, 1, "안녕", ago=9000)
    for i, kind in enumerate((0, 51, 52, 1999, DELETED)):
        kakao.send(102, kind, "{}", ago=600 - i, by=0)
    ready()
    run("sync")
    sign_out(kakao)
    assert f" which ends {at(kakao, 9000)}, because " in lines(run, "search", "안녕")[0]


@pytest.mark.parametrize("notes", [(), (0, 51, 52, 1999)])
def test_an_archive_with_nothing_that_somebody_wrote(kakao, ready, run, notes):
    for kind in notes:
        kakao.send(102, kind, "{}", by=0)
    ready()
    run("sync")
    assert bool(archive.Store().all("SELECT 1 FROM messages")) == bool(notes)
    sign_out(kakao)
    for command in (["search", "안녕"], ["rooms"]):
        code, out, err = run(*command)
        assert code == 2 and not out and "database is gone" in err
    code, out, _ = run("status")
    assert code == 1 and out.startswith("Search does not work now: ") and "database is gone" in out


# ---- where some are missing ------------------------------------------------------------------------------------------


def with_a_gap(kakao, room):
    """Messages from between the 9th and the 7th day never came. Returns the numbers: before it, its note, after it."""
    before = kakao.send(room, 1, "첫째", ago=9 * DAY)
    note = kakao.gap(room, ago=6 * DAY)
    return before, note, kakao.send(room, 1, "셋째", ago=7 * DAY)


def missing(kakao, name):
    span = f"from {at(kakao, 9 * DAY)} to {at(kakao, 7 * DAY)}"
    return [f"This Mac lacks messages of {name} {span}; the phone may have them."]


def test_messages_that_never_came_are_told(kakao, ready, run):
    with_a_gap(kakao, 101)
    with_a_gap(kakao, 105)  # a channel, so only if the user asks for it
    ready()
    run("sync")
    with_kakaotalk = lacks(run, "둘째")
    sign_out(kakao)
    assert lacks(run, "둘째") == with_kakaotalk == missing(kakao, "민수😀")
    assert lacks(run, "째", "--since", at(kakao, 8 * DAY)) == missing(kakao, "민수😀")
    assert lacks(run, "둘째", "--room", "가짜은행") == missing(kakao, "가짜은행")
    assert lacks(run, "첫째") == lacks(run, "째", "--since", at(kakao, 6 * DAY)) == []


def test_messages_of_a_room_that_was_left_never_came(kakao, ready, run, monkeypatch):
    with_a_gap(kakao, 102)
    kakao.send(101, 1, "안녕")
    ready()
    run("sync")
    assert lacks(run, "둘째") == missing(kakao, "가족"), "once, though both KakaoTalk and the archive have the note"
    leave(kakao, monkeypatch, 102)
    for command in (["둘째"], ["둘째", "--room", "가족"]):
        told = lacks(run, *command)
        assert [line.replace(" (gone)", "") for line in told] == missing(kakao, "가족")


@pytest.mark.parametrize("note_stays", [True, False])
def test_messages_that_came_later_are_not_missing(kakao, ready, run, monkeypatch, note_stays):
    """KakaoTalk gets them when the user scrolls up, and changes nothing else than the number of the one before."""
    rooms = {room: with_a_gap(kakao, room) for room in (101, 102)}
    ready()
    run("sync")
    before, note, after = rooms[102]
    kakao.sql(f"UPDATE NTChatMessage SET prevId={before} WHERE logId={after};")
    if not note_stays:
        kakao.sql(f"DELETE FROM NTChatMessage WHERE logId={note};")
    run("sync")
    sign_out(kakao)
    assert lacks(run, "둘째") == missing(kakao, "민수😀"), "only where they did not come"
    assert lacks(run, "둘째", "--room", "가족") == []
    leave(kakao, monkeypatch, 101, 102)
    assert [line.replace(" (gone)", "") for line in lacks(run, "둘째")] == missing(kakao, "민수😀")


def test_it_waits_for_a_run_that_is_writing(kakao, ready, run):
    """As long as a search with KakaoTalk does."""
    ready()
    with kakao_db.Nothing(ACCOUNT, archive.Store().path) as db:
        assert [list(row.values()) for row in db.query("PRAGMA busy_timeout")] == [[20000]]


def test_the_archive_is_only_read(kakao, ready, run, tmp_path):
    kakao.send(101, 1, "안녕")
    ready()
    run("sync")
    path = tmp_path / "it's a 폴더?&#"
    path.mkdir()
    shutil.copy(archive.Store().path, path / "a.db")
    before = (path / "a.db").read_bytes()
    with kakao_db.Nothing(ACCOUNT, str(path / "a.db")) as db:
        for change_it in ("DELETE FROM kept.messages;", "UPDATE kept.items SET path='';", "CREATE TABLE kept.x(y);"):
            with pytest.raises(kakao_db.Problem):
                db.query(change_it)
        assert db.query("SELECT count(*) n FROM kept.messages WHERE type=1;") == [{"n": 1}]
    assert (path / "a.db").read_bytes() == before and [p.name for p in path.iterdir()] == ["a.db"]
