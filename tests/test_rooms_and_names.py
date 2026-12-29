import itertools
import json
import os

import archive
import pytest
from conftest import CHANNEL, ME, MP4, NORMAL, OPEN, PNG, ROOMS, YUNA, saved
from kakao_db import KINDS

# What a user can say about rooms, and the command it becomes.
SAYINGS = {
    "just these rooms": (["--rooms", "none", "--add", "민수", "--add", "가족"], {101, 102}),
    "normal rooms only": (["--rooms", "normal"], NORMAL),
    "all rooms": (["--rooms", "all"], NORMAL | OPEN | CHANNEL),
    "open chats only": (["--rooms", "open"], OPEN),
    "some rooms and all open chats": (["--rooms", "open", "--add", "민수"], OPEN | {101}),
    "some open chats and all normal rooms": (["--rooms", "normal", "--add", "등산 모임"], NORMAL | {103}),
    "all but one": (["--rooms", "all", "--except", "사진 교환"], NORMAL | CHANNEL | {103}),
}


@pytest.mark.parametrize("saying", SAYINGS)
def test_rooms_can_be_chosen(kakao, ready, run, saying):
    command, expected = SAYINGS[saying]
    for room in NORMAL | OPEN | CHANNEL:
        kakao.media(room, 2, PNG + str(room).encode())
    ready("none")
    assert run("config", *command)[0] == 0
    run("sync")
    assert {int(content[len(PNG) :]) for content in saved().values()} == expected


def test_adding_and_leaving_out_later(kakao, ready, run):
    ready("normal")
    run("config", "--add", "등산 모임", "--except", "가족")
    assert archive.load()["rooms"] == {"normal": True, "open": False, "channel": False, "add": [103], "except": [102]}
    run("config", "--add", "사진 교환")
    assert archive.load()["rooms"]["except"] == [102] and archive.load()["rooms"]["add"] == [103, 104]
    run("config", "--add", "가족")
    assert archive.load()["rooms"]["except"] == [] and 102 in archive.load()["rooms"]["add"]
    run("config", "--rooms", "open")
    assert archive.load()["rooms"]["add"] == []


def test_a_name_that_fits_several_rooms_changes_nothing(kakao, ready, run):
    ready("normal")
    before = archive.load()
    code, _, err = run("config", "--add", "민")  # the 1:1 room and the group both have this name in them
    assert code == 2 and "#101" in err and "#107" in err and archive.load() == before
    assert run("config", "--add", "#107")[0] == 0


def test_a_name_of_nothing_but_emoji_is_that_room_only(kakao, ready, run, monkeypatch):
    monkeypatch.setitem(ROOMS, 108, (1, 0, "🏠", 0, []))
    ready("normal")
    for no_room in ("❤️", " ", ""):
        code, _, err = run("config", "--add", no_room)
        assert code == 2 and "no room is called" in err, repr(no_room)
    assert run("config", "--add", "🏠")[0] == 0 and archive.load()["rooms"]["add"] == [108]
    assert run("rooms", "🏠")[1].count("#") == 1 and "#" not in run("rooms", "❤️")[1]
    monkeypatch.setitem(ROOMS, 109, (1, 0, "🏠🎉", 0, []))
    monkeypatch.setitem(ROOMS, 110, (1, 0, "우리집 🏠", 0, []))
    kakao.write()
    assert run("config", "--except", "🏠")[0] == 0 and archive.load()["rooms"]["except"] == [108], "its whole name"
    assert run("rooms", "🏠")[1].count("#") == 3 and run("config", "--add", "우리집🏠")[0] == 0
    monkeypatch.setitem(ROOMS, 111, (1, 0, "우리 ❤", 0, []))
    kakao.write()
    assert run("config", "--add", "❤\ufe0f")[0] == 0 and archive.load()["rooms"]["add"][-1] == 111, "two kinds of ❤"


@pytest.mark.parametrize(("kind", "open_too"), [("except-open", False), ("all", True)])
def test_videos_of_open_chats(kakao, ready, run, kind, open_too):
    for room in (101, 103):
        kakao.media(room, 3, MP4 + str(room).encode())
        kakao.media(room, 2, PNG + str(room).encode())
    ready("all", video=kind)
    run("sync")
    assert len(saved()) == (4 if open_too else 3)


def test_recommended_is_the_default():
    room = {"normal": 1, "open": 2, "channel": 3}
    config = {"rooms": archive.room_rule("all"), "kinds": archive.RECOMMENDED}
    kept = {
        (kind, where)
        for kind in set(KINDS.values())
        for where, number in room.items()
        if archive.wants(config, archive.kakao_db.Room(number, where, "", 0), kind)
    }
    assert {(k, w) for k in set(KINDS.values()) for w in room} - kept == {("video", "open")}


def test_list_of_rooms(kakao, ready, run):
    for i, room in enumerate((105, 107, 101, 103)):
        kakao.send(room, 1, "안녕", ago=1000 - i)
    ready("normal")
    lines = run("rooms", "--limit", "3")[1].splitlines()
    assert [line.split("  ")[-1] for line in lines[:3]] == ["#103", "#101", "#107"], "the latest first, no channels"
    assert "등산 모임" in lines[0] and lines[1].startswith("*") and "민수😀, 유나" in lines[2]
    assert "가짜은행" in run("rooms", "은행")[1], "a channel can still be found by its name"


def test_a_room_is_as_old_as_what_was_last_written_in_it(kakao, ready, run):
    kakao.send(102, 1, "안녕", ago=9 * 86400)
    kakao.send(103, 1, "안녕", ago=5 * 86400)
    kakao.send(102, 0, '{"feedType":2,"member":{"userId":11,"nickName":"민수"}}', ago=60)
    kakao.gap(102)
    kakao.send(106, 0, "{}")
    ready()
    lines = run("rooms")[1].splitlines()
    first, then = (archive.time.strftime("%Y-%m-%d", archive.time.localtime(kakao.now - n * 86400)) for n in (5, 9))
    assert lines[0].startswith(f"* {first}  open     등산 모임") and lines[1].startswith(f"* {then}  normal   가족")
    assert all(line.startswith("* never ") for line in lines[2:6])


def test_a_room_that_was_left_keeps_its_name(kakao, ready, run, monkeypatch):
    kakao.media(103, 2, PNG)
    ready("none")
    run("config", "--add", "등산 모임")
    run("sync")
    assert "gone" not in run("rooms", "등산")[1]
    monkeypatch.delitem(ROOMS, 103)
    kakao.messages.clear()
    kakao.write()
    lines = run("rooms", "등산")[1].splitlines()
    assert "  open     등산 모임  #103  (gone)" in lines[0]
    assert "1 gone (KakaoTalk does not have them any more" in lines[1]
    assert "등산" not in run("rooms")[1], "the list is of the rooms that are in KakaoTalk"
    for command in ("config", "status"):
        assert "Rooms: 등산 모임 (open chat, gone)\n" in run(command)[1]
    assert run("config", "--add", "등산")[0] == 2, "there is nothing more to keep from it"


# ---- status ----------------------------------------------------------------------------------------------------------


def test_status_knows_the_rooms_before_anything_was_saved(kakao, ready, run):
    kakao.send(101, 1, "안녕", ago=7200)
    ready("none")
    kakao.sql(f"INSERT INTO NTChatMessage VALUES(101,{10**17},1,10,{kakao.now - 9000},'could not be sent',NULL,0);")
    run("config", "--add", "민수", "--add", "가족")
    code, out, _ = run("status")
    oldest, newest = (
        archive.time.strftime("%Y-%m-%d %H:%M", archive.time.localtime(kakao.now - ago)) for ago in (9000, 7200)
    )  # midnight can lie between the two
    assert code == 0 and f"Search works. KakaoTalk's messages on this Mac: {oldest[:10]} to {newest}\n" in out
    assert "Rooms: 민수😀, 가족\n" in out and "Saved: nothing yet" in out


def test_a_name_that_no_room_has(kakao, ready, run):
    ready()
    code, out, _ = run("rooms", "없는방")
    assert code == 1 and out.startswith('No room has "없는방" in its name.\nAll: ')
    assert run("rooms", "민수")[0] == 0 == run("rooms")[0]


def test_a_new_choice_does_not_wait_for_the_next_run(kakao, ready, run):
    ready("normal")
    for choice, new in (
        (["--add", "등산 모임"], True),
        (["--add", "등산 모임"], False),
        (["--video", "all"], True),
        ([], False),
    ):
        assert ("\nRun `sync` now" in run("config", *choice)[1]) == new, choice


def test_an_open_chat_that_is_kept_by_name_is_told_with_all_its_kinds(kakao, ready, run):
    ready("normal")
    assert run("config", "--add", "가족")[1].splitlines()[1].endswith("video except-open")
    shown = run("config", "--add", "등산 모임")[1].splitlines()
    assert shown[0] == "Rooms: normal rooms + 가족, 등산 모임 (open chat)"
    assert shown[1].endswith("video except-open; video also from 등산 모임 (open chat), because it is kept by name")
    shown = run("config", "--photo", "except-open", "--file", "off")[1].splitlines()
    assert "file off" in shown[1] and "; photo and video also from 등산 모임 (open chat)" in shown[1]
    assert run("config", "--photo", "all", "--video", "all")[1].splitlines()[1].endswith("video all")


def test_status_shows_what_was_missed_and_the_app_still_has(kakao, ready, run, monkeypatch):
    for ago in (4, 5, 6, 7, 8, 9, 14.5):
        kakao.media(101, 2, PNG, ago=int(ago * 86400))
    kakao.media(101, 3, MP4, ago=9 * 86400)
    kakao.media(102, 2, PNG, ago=10 * 86400)
    ready()
    run("sync")

    def day(ago, form="%Y-%m-%d %H:%M"):
        return archive.time.strftime(form, archive.time.localtime(kakao.now - ago * 86400))

    def missed():
        out = run("status")[1]
        assert "Missed: 9," in out
        return [line for line in out.splitlines() if line.startswith("  missed ") or line.startswith("  ... and in")]

    until = "%m-%d %H:%M"
    assert missed() == [
        f"  missed in 가족: 1 (photo), sent {day(10)}; the KakaoTalk app has it until {day(-4, until)}",
        f"  missed in 민수😀: 7 (photo,video), sent {day(9)} to {day(4)}; the KakaoTalk app has the first until "
        + day(-5, until),
    ], "the room that has to be opened first comes first, and the app does not have the oldest any more"
    monkeypatch.delitem(ROOMS, 101)
    kakao.write()
    assert len(missed()) == 1, "the app does not have a room that was left"


def test_status_stays_short_when_much_was_missed(kakao, ready, run, monkeypatch):
    for room in range(201, 214):
        monkeypatch.setitem(ROOMS, room, (1, 0, f"모임 {room}", 0, []))
        kakao.media(room, 2, PNG, ago=5 * 86400 - room)
        kakao.media(room, 2, PNG + bytes(room))
    ready()
    run("sync")
    out = run("status")[1]
    assert "\n  모임 213: 1 (0 MB)\n" in out and "\n  ... and less in 8 more rooms\n" in out
    lines = [line for line in out.splitlines() if line.startswith(("  missed in ", "  ... and in "))]
    assert len(lines) == 11 and "모임 201: 1 " in lines[0] and lines[10].startswith("  ... and in 3 more rooms")


def test_status_shows_where_messages_are_missing(kakao, ready, run, monkeypatch):
    def missing():
        _, _, after = run("status")[1].partition("\nThis Mac or KakaoTalk was off, and messages from then are missing.")
        return list(itertools.takewhile(lambda line: line.startswith("  "), after.splitlines()[1:]))

    for room in range(201, 214):
        monkeypatch.setitem(ROOMS, room, (1, 0, f"모임 {room}", 0, []))
    for room in (105, *range(201, 214)):  # 105 is a channel
        kakao.send(room, 1, "안녕", ago=9 * 86400)
        kakao.gap(room, ago=5 * 86400 + room)
    kakao.send(102, 1, "안녕", ago=20 * 86400)
    kakao.gap(102, ago=15 * 86400)  # what was sent then cannot be opened on the phone either
    ready()
    first, last = (
        archive.time.strftime("%Y-%m-%d %H:%M", archive.time.localtime(kakao.now - s))
        for s in (9 * 86400, 5 * 86400 + 201)
    )
    assert missing()[0] == f"  모임 201: from {first} to {last}"
    assert len(missing()) == 11 and missing()[10] == "  ... and 3 more like these"
    run("config", "--rooms", "none", "--add", "모임 205", "--add", "모임 206")
    assert [line.split(":")[0] for line in missing()] == ["  모임 205", "  모임 206"], (
        "the others are not kept any more"
    )
    ready("none")
    run("config", "--add", "모임 205")
    assert missing() == [], "it was not kept yet"


def test_status_is_there_also_when_kakaotalk_cannot_be_read(kakao, ready, run):
    kakao.media(101, 2, PNG)
    ready()
    run("sync")
    path = os.path.join(archive.kakao_db.FILES, os.listdir(archive.kakao_db.FILES)[0])
    with open(path, "r+b") as f:
        f.write(b"not what it was")
    code, out, _ = run("status")
    assert code == 1 and "KakaoTalk could not be read" in out and "KakaoTalk's database could not be read" in out
    assert "Saved: photo 1" in out and "  민수😀: 1 (" in out


def test_status_counts_what_the_user_deleted_as_deleted(kakao, ready, run):
    for room in (101, 101, 102, 103, 105, 106, 107):
        kakao.media(room, 2, PNG + str(len(kakao.messages)).encode(), by=YUNA)
    ready()
    run("sync")
    out = run("status")[1]
    assert "Saved: photo 7 " in out and "  민수😀: 2 " in out and "deleted" not in out
    assert len(out.splitlines()) <= 16, "it is for a glance"
    for path in saved():
        if "_민수_유나_" in path:
            os.remove(os.path.join(archive.HOME, path))
    out = run("status")[1]
    assert "Saved: photo 5 " in out and "deleted from the archive: 2\n" in out and "  민수😀: " not in out


# ---- names of files --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("보고서.pdf", "보고서.pdf"),
        ("../../.ssh/config", "_.._.ssh_config"),
        ("/etc/passwd", "_etc_passwd"),
        (".zshrc", "zshrc"),
        ("a:b\nc.txt", "a_b_c.txt"),
        ("...", "file"),
        ("", "file"),
        ("가" * 200 + ".hwp", "가" * 60 + ".hwp"),
        ("보고서.pdf", "보고서.pdf"),  # the way a Mac writes Hangul in file names
        ("inv\u202efdp.command", "inv_fdp.command"),  # it would look like `invdnammoc.pdf`
        ("a\u200e\u200f\u2066\u2069b.txt", "a____b.txt"),
        ("가족👨\u200d👩\u200d👧.png", "가족👨\u200d👩\u200d👧.png"),
        ("CLAUDE.md", "_CLAUDE.md"),
        (".claude.Local.md.", "_claude.Local.md"),
        ("agents.MD", "_agents.MD"),
        ("GEMINI .md", "_GEMINI.md"),
        ("CLAUDE 2.md", "CLAUDE 2.md"),
        (". .claude.md", "_claude.md"),
        (". ...", "file"),
        ('$(open -a "Calculator").pdf', "_(open -a _Calculator_).pdf"),
        ("`date`.txt", "_date_.txt"),
        ("a\U0003fffdb.txt", "a_b.txt"),  # not a letter: macOS would not make the file
    ],
)
def test_names_of_files_are_safe(sent, kept):
    assert archive.original_name(sent) == kept


def test_names_of_photos():
    item = {"sent_at": 1_800_000_000, "room": "가족/여행❤️ 방", "sender": "민수😀"}
    assert archive.stem_of(item).split("_")[2:] == ["가족 여행 방", "민수"]
    assert archive.stem_of({**item, "sender": item["room"]}).split("_")[2:] == ["가족 여행 방"]
    assert archive.clean("❤️") == "no name" and len(archive.clean("가" * 99)) == 30 == len(archive.clean("a" * 99))
    long = archive.stem_of({**item, "room": "𝐀" * 40, "sender": "𝐁" * 40})
    assert "𝐀_𝐁" in long and len(f"{long}_10000.webp".encode()) <= 255, "macOS makes no file with a longer name"
    assert archive.clean('$(rm -r ~) `date` "a"') == "(rm -r ~) date a", "a shell would run it between double quotes"


@pytest.mark.parametrize(
    ("head", "kind", "end"),
    [
        (b"\xff\xd8\xff\xe0", "photo", "jpg"),
        (b"\x89PNG\r\n\x1a\n", "photo", "png"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "photo", "webp"),
        (b"GIF89a", "photo", "gif"),
        (b"\0\0\0\x18ftypheic", "photo", "heic"),
        (b"\0\0\0\x18ftypM4A ", "voice", "m4a"),
        (b"\0\0\0\x18ftypqt  ", "video", "mov"),
        (b"\0\0\0\x08wide\0\x4c\x4b\x40mdat", "video", "mov"),
        (b"RIFF\x00\x00\x00\x00AVI LIST", "video", "avi"),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "file", "bin"),
        (b"BM\x36\x10\x0e\x00", "photo", "bmp"),
        (b"something else", "photo", "bin"),
    ],
)
def test_the_content_decides_the_extension(head, kind, end):
    assert archive.extension(head, kind) == end


def test_attachments():
    address = "https://talk.kakaocdn.net/a"
    (part,) = archive.parts(18, json.dumps({"url": address + "?expires=5", "size": "7", "name": "a.txt"}))
    assert (part["size"], part["expires"], part["name"]) == (7, 5, "a.txt")
    two = archive.parts(27, json.dumps({"imageUrls": [address, address + "2"], "sl": [3], "csl": ["AB"]}))
    assert [(p["idx"], p["size"], p["sha1"]) for p in two] == [(0, 3, "ab"), (1, 0, "")]
    # what KakaoTalk really leaves out, and how long some of its addresses are good
    (part,) = archive.parts(2, json.dumps({"url": address + "?expires=3495600000", "s": 0, "cs": None}))
    assert (part["size"], part["expires"], part["sha1"], part["name"]) == (0, 3495600000, "", "")


def test_me_is_a_name_too(kakao, ready, run):
    kakao.media(102, 2, PNG, by=ME)
    ready()
    run("sync")
    assert next(iter(saved())).endswith("_가족_하나_1.png")
