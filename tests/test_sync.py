import datetime
import errno
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import time
from types import SimpleNamespace
from urllib.error import URLError
from urllib.parse import urlparse

import archive
import kakao_db
import pytest
from conftest import JPG, ME, MP4, PNG, ROOMS, YUNA, items, saved

HOUR, DAY = 3600, 86400


def minute(kakao, ago):
    return datetime.datetime.fromtimestamp(kakao.now - ago).strftime("%Y-%m-%d_%H%M")


def notes():
    return [r["note"] for r in archive.Store().all("SELECT note FROM runs ORDER BY rowid")]


def last_address(kakao):
    return list(kakao.files)[-1]


def test_everything_is_saved_once(kakao, ready, run):
    kakao.media(101, 2, PNG, ago=2 * HOUR)
    kakao.media(101, 3, MP4, ago=3 * HOUR, by=ME)
    kakao.media(102, 18, b"%PDF-1.7 made up", ago=4 * HOUR, by=YUNA, days=14, name="계획.pdf")
    kakao.media(101, 5, MP4, ago=5 * HOUR, days=14)
    ready()
    code, out, _ = run("sync")
    first = saved()
    assert code == 0 and "4 saved" in out
    assert sorted(first) == sorted(
        [
            f"photos/{minute(kakao, 2 * HOUR)[:7]}/{minute(kakao, 2 * HOUR)}_민수_1.png",
            f"videos/{minute(kakao, 3 * HOUR)[:7]}/{minute(kakao, 3 * HOUR)}_민수_하나_1.mp4",
            f"files/{minute(kakao, 4 * HOUR)[:7]}/계획.pdf",
            f"voice/{minute(kakao, 5 * HOUR)[:7]}/{minute(kakao, 5 * HOUR)}_민수_1.m4a",
        ]
    )
    asked = len(kakao.asked)
    code, out, _ = run("sync")
    assert code == 0 and "0 saved" in out
    assert saved() == first and len(kakao.asked) == asked, "the second run fetched something again"
    dates = sorted(os.path.getmtime(os.path.join(archive.HOME, path)) for path in first)
    assert dates == [kakao.now - n * HOUR for n in (5, 4, 3, 2)], "Finder shows when they were sent"


def test_bundle_of_photos_keeps_its_order(kakao, ready, run):
    pictures = [PNG + bytes([i]) * (i + 1) for i in range(12)]
    urls = [f"https://talk.kakaocdn.net/b{i}?expires={kakao.now + HOUR}" for i in range(12)]
    kakao.files.update(zip(urls, pictures))
    # KakaoTalk often leaves the checksums out
    kakao.send(101, 27, "사진 12장", imageUrls=urls, sl=[len(p) for p in pictures], csl=[])
    ready()
    run("sync")
    found = sorted(saved().items(), key=lambda f: int(f[0].rsplit("_", 1)[1][:-4]))
    assert [content for _, content in found] == pictures
    assert found[0][0].endswith("_민수_1.png") and found[-1][0].endswith("_민수_12.png")


def test_the_better_video_is_taken(kakao, ready, run):
    better = f"https://talk.kakaocdn.net/high?expires={kakao.now + HOUR}"
    kakao.files[better] = MP4 * 3
    kakao.media(101, 3, MP4, urlh=better, sh=len(MP4 * 3), csh="")
    ready()
    run("sync")
    assert list(saved().values()) == [MP4 * 3]


def test_same_names_do_not_replace_each_other(kakao, ready, run):
    for i, room in enumerate((101, 102, 107)):
        kakao.media(room, 18, b"file %d" % i, days=14, name="보고서.pdf")
    ready()
    run("sync")
    assert sorted(os.path.basename(p) for p in saved()) == ["보고서 (2).pdf", "보고서 (3).pdf", "보고서.pdf"]
    assert len(set(saved().values())) == 3


def test_the_name_of_a_deleted_file_is_not_used_again(kakao, ready, run):
    log = kakao.media(101, 18, b"first", days=14, name="견적서 A.txt")
    ready()
    run("sync")
    os.remove(os.path.join(archive.HOME, items()[log]["path"]))
    kakao.media(102, 18, b"second", days=14, name="견적서 a.txt")
    kakao.write()
    run("sync")
    assert [os.path.basename(path) for path in saved()] == ["견적서 a (2).txt"], (
        "the first message would show this file"
    )


def test_files_are_marked_as_coming_from_the_internet(kakao, ready, run):
    kakao.media(103, 18, b"#!/bin/sh", days=14, name="game.command")
    kakao.media(103, 2, PNG)
    ready()
    run("sync")
    marks = {}
    for path in saved():
        command = ["/usr/bin/xattr", "-p", "com.apple.quarantine", os.path.join(archive.HOME, path)]
        marks[path.split("/")[0]] = subprocess.run(command, capture_output=True, text=True).stdout.strip()
    assert re.fullmatch(r"0082;[0-9a-f]{8};KakaoTalk;", marks["files"]) and marks["photos"] == ""


def test_an_open_chat_that_was_picked_by_name_keeps_its_videos(kakao, ready, run):
    for room in (103, 104):
        kakao.media(room, 3, MP4 + str(room).encode())
    ready("none")
    run("config", "--rooms", "open", "--add", "등산 모임", "--recommended")
    run("sync")
    assert list(saved().values()) == [MP4 + b"103"]


@pytest.mark.parametrize("wrong", [{"s": 9999}, {"cs": "0" * 40}], ids=["size", "checksum"])
def test_a_wrong_download_is_not_kept_and_is_tried_again(kakao, ready, run, wrong):
    log = kakao.media(101, 2, JPG, **wrong)
    ready()
    code, out, _ = run("sync")
    assert code == 1 and "1 failed" in out
    assert not saved() and items()[log]["status"] == "failed"
    # the next time the server is all right
    url = next(iter(kakao.files))
    kakao.messages[0] = (*kakao.messages[0][:6], json.dumps({"url": url, "s": len(JPG)}))
    kakao.write()
    code, out, _ = run("sync")
    assert code == 0 and list(saved().values()) == [JPG]
    assert (items()[log]["status"], items()[log]["tries"]) == ("saved", 2)


def test_too_late(kakao, ready, run):
    long_ago = kakao.media(101, 2, PNG, ago=5 * 86400)
    ready(since=kakao.now - HOUR)
    code, out, _ = run("sync")
    assert code == 0 and not kakao.asked, "an address that has expired was still asked"
    assert items()[long_ago]["status"] == "before" and "missed" not in out

    # sent and expired while the room was being kept, for example because the Mac was off
    late = kakao.media(101, 2, JPG, ago=4 * 86400)
    ready(since=kakao.now - 30 * 86400)
    code, out, _ = run("sync")
    assert items()[late]["status"] == "missed" and "1 missed" in out and not saved()
    assert items()[long_ago]["status"] == "before", "what was too late from the beginning does not turn into a loss"


def test_what_expired_after_the_choice_was_missed_also_when_it_is_older(kakao, ready, run):
    log = kakao.media(101, 2, PNG, ago=5 * DAY)
    ready(since=kakao.now - 4 * DAY)
    assert "1 missed" in run("sync")[1] and items()[log]["status"] == "missed"


@pytest.mark.parametrize("worked", [True, False], ids=["there were runs", "macOS never allowed one"])
def test_what_comes_after_weeks_is_looked_at_all_the_same(kakao, ready, run, worked):
    """KakaoTalk was closed, or signed in somewhere else, and now receives everything at once."""
    for days in range(1, 25):
        kakao.media(101, 2, PNG, ago=days * DAY + 60)
    ready(since=kakao.now - 21 * DAY)
    with archive.Store().db as db:
        for days in reversed(range(20)):
            row = (kakao.now - days * DAY, kakao.now - 21 * DAY, "" if worked else "macOS did not let this program ...")
            db.execute("INSERT INTO runs(started,newest,note) VALUES(?,?,?)", row)
    out = run("sync")[1]
    states = [i["status"] for i in items().values()]
    assert "2 saved" in out and "21 missed" in out
    assert states == ["saved"] * 2 + ["missed"] * 21 + ["before"], (
        "two were sent before the choice, and expired after it"
    )


def test_since_the_first_choice_nothing_is_overlooked(kakao, ready, run):
    """For three weeks no run could work, and then the user chose again."""
    log = kakao.media(101, 2, PNG, ago=19 * DAY)
    ready(since=kakao.now - 21 * DAY)
    run("config", "--except", "가족")
    assert "1 missed" in run("sync")[1] and items()[log]["status"] == "missed"


def test_what_was_kept_before_the_choice_changed_is_missed_all_the_same(kakao, ready, run):
    for i in range(3):
        kakao.media(102, 2, PNG + bytes([i]), ago=4 * DAY)  # expired yesterday, while this Mac was off
    kakao.media(101, 2, PNG, ago=4 * DAY)
    kakao.media(102, 3, MP4, ago=4 * DAY)
    ready("none")
    config = archive.load()
    archive.save({**config, "rooms": archive.room_rule("none", [102]), "kinds": {**config["kinds"], "video": "off"}})
    run("config", "--add", "민수", "--video", "all")
    out = run("sync")[1]
    assert "3 missed" in out and sorted(i["status"] for i in items().values()) == ["before"] * 2 + ["missed"] * 3
    choices = [*archive.load()["past"], archive.load()]
    run("config", "--add", "민수")
    assert [*archive.load()["past"], archive.load()] == choices, "that was no change"


def test_what_failed_is_not_missed_once_it_is_not_kept_any_more(kakao, ready, run, monkeypatch):
    logs = [kakao.media(room, kind, PNG, ago=3 * DAY - 60) for room, kind in ((101, 2), (102, 2), (101, 3))]
    kakao.files.clear()
    ready()
    out = run("sync")[1]
    assert "2 failed" in out and "1 failed" in out
    run("config", "--except", "가족", "--video", "off")
    assert run("sync")[1].count("1 failed") == 1 and list(items()) == logs[:1]
    run("config", "--add", "가족")
    clock = time.time
    monkeypatch.setattr(time, "time", lambda: clock() + 61)
    assert "2 missed" in run("sync")[1], "from the family it was kept again when it expired"
    assert {log: i["status"] for log, i in items().items()} == dict.fromkeys(logs[:2], "missed")


def test_what_failed_and_expired_while_it_was_not_kept_is_not_missed(kakao, ready, run):
    log = kakao.media(101, 2, PNG)
    kakao.files.clear()
    ready()
    run("sync")
    run("config", "--except", "민수")
    run("config", "--add", "민수")
    config = archive.load()
    for choice, hours in zip([*config["past"], config], (700, 3, 1)):
        choice["since"] = kakao.now - hours * HOUR
    archive.save(config)
    archive.Store().set(items()[log], expires=kakao.now - 2 * HOUR)
    kakao.messages.clear()
    kakao.write()
    assert "missed" not in run("sync")[1] and items()[log]["status"] == "before"


def test_failed_until_the_deadline_counts_as_missed(kakao, ready, run):
    log = kakao.media(101, 2, PNG, ago=3 * 86400 - 2)
    kakao.files.clear()
    ready()
    run("sync")
    assert items()[log]["status"] == "failed" and "HTTP 410" in items()[log]["error"]
    archive.time.sleep(2.1)
    run("sync")
    assert items()[log]["status"] == "missed" and "HTTP 410" in items()[log]["error"]


@pytest.mark.parametrize(
    ("expires", "ago"),
    [(time.time() - 9, DAY), (0, 4 * DAY), (3_500_000_000, 99 * DAY)],
    ids=["its address says", "its age says", "nobody looks at it any more"],
)
def test_what_failed_is_given_up_also_when_its_message_is_gone(kakao, ready, run, expires, ago):
    log = kakao.media(101, 2, PNG)
    kakao.files.clear()
    ready()
    assert run("sync")[0] == 1
    kakao.messages.clear()  # deleted by its sender
    kakao.write()
    assert "failed, tried again next time" in run("sync")[1]
    archive.Store().set(items()[log], expires=int(expires), sent_at=kakao.now - ago)  # time goes by
    code, out, _ = run("sync")
    assert code == 0 and "1 missed" in out and items()[log]["status"] == "missed"
    assert "missed" not in run("sync")[1], "it is told once"


def test_how_long_an_address_that_does_not_say_it_is_good(kakao, ready, run):
    for kind, content in ((2, PNG), (3, MP4), (18, b"a file"), (5, MP4)):
        address = f"https://talk.kakaocdn.net/{kind}"
        kakao.files[address] = content
        kakao.send(101, kind, ago=4 * DAY, url=address, s=len(content))
    ready()
    run("sync")
    found = {i["kind"]: i["status"] for i in items().values()}
    assert found == {"photo": "missed", "video": "missed", "file": "saved", "voice": "saved"}


def test_only_kakaotalks_servers_are_asked(kakao, ready, run):
    for i, url in enumerate(
        (
            "https://evil.example/x",
            "http://talk.kakaocdn.net/x",
            "file:///etc/hosts",
            "https://kakaocdn.net.evil.example/x",
            "https://talk.kakaocdn.net:81/x",
        )
    ):
        kakao.send(103, 2, "사진", url=f"{url}?expires={kakao.now + HOUR + i}", s=10)
    ready()
    code, out, _ = run("sync")
    assert code == 0 and "5 messages not understood" in out and not kakao.asked and not saved()


def test_a_server_can_only_send_us_on_to_another_one_of_kakaotalks(kakao, ready, run):
    there = f"https://dn-m.talk.kakao.com/x?expires={kakao.now + HOUR}"
    for other in (there, "https://evil.example/x", "http://talk.kakaocdn.net/x", "http://127.0.0.1/x"):
        kakao.media(101, 2, PNG)
        kakao.files.update({last_address(kakao): other, other: PNG})
    ready()
    code, out, _ = run("sync")
    assert code == 1 and "1 new, 0 already saved, 3 failed" in out and list(saved().values()) == [PNG]
    assert {urlparse(url)[:2] for url in kakao.asked} == {
        ("https", "talk.kakaocdn.net"),
        ("https", "dn-m.talk.kakao.com"),
    }


@pytest.mark.parametrize(
    ("message", "server", "most"),
    [(10, None, 10**6), (0, 10, 10**6), (0, None, 4 * 10**6)],
    ids=["the message says", "the server says", "nobody says"],
)
def test_a_download_ends_when_more_comes_than_was_announced(kakao, ready, run, monkeypatch, message, server, most):
    monkeypatch.setattr(archive, "MOST", 10**6)
    kakao.media(101, 2, PNG + bytes(9 * 10**6), s=message, cs="")
    kakao.announces = server
    ready()
    code, out, _ = run("sync")
    assert code == 1 and "bytes came" in out and not saved()
    assert kakao.sent < most, "in three tries"


def test_a_server_that_fails_twice_is_asked_a_third_time(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG)
    ready()
    (url,), waited = kakao.files, []
    kakao.files[url] = URLError("busy")

    def wait(seconds):
        waited.append(seconds)
        if len(waited) == 2:
            kakao.files[url] = PNG

    monkeypatch.setattr(archive.STOP, "wait", wait)
    assert run("sync")[0] == 0 and waited == [1, 4] and list(saved().values()) == [PNG]


def test_a_download_that_breaks_off_is_not_kept(kakao, ready, run):
    kakao.media(101, 2, PNG, s=0, cs="")
    kakao.announces = 9999
    ready()
    assert "508 bytes came instead of 9999" in run("sync")[1] and not saved()
    kakao.announces = len(PNG)
    assert run("sync")[0] == 0 and len(saved()) == 1


def test_a_page_with_an_error_is_not_taken_for_a_photo(kakao, ready, run):
    log = kakao.media(101, 2, b"<html>Sorry</html>", s=0, cs="")
    kakao.media(101, 18, b"<html>Hello</html>", s=0, cs="", days=14, name="a.html")
    ready()
    code, out, _ = run("sync")
    assert code == 1 and "what came is not a photo" in out and items()[log]["status"] == "failed"
    assert list(saved().values()) == [b"<html>Hello</html>"], "a file can be anything"
    kakao.files[next(iter(kakao.files))] = b"BM" + bytes(700)
    assert run("sync")[0] == 0 and items()[log]["path"].endswith(".bmp")


def test_an_empty_file_is_kept_only_if_it_was_sent_empty(kakao, ready, run):
    kakao.media(101, 18, b"", days=14, name="empty.txt")
    log = kakao.media(101, 18, b"", days=14, name="nothing.txt", cs="")
    ready()
    assert run("sync")[0] == 1 and items()[log]["error"] == "ValueError: what came is not a file"
    assert [os.path.basename(path) for path in saved()] == ["empty.txt"]


def test_a_photo_of_an_unknown_kind_is_kept_when_its_checksum_fits(kakao, ready, run):
    kakao.media(101, 2, b"a new kind of photo")
    ready()
    assert run("sync")[0] == 0 and next(iter(saved())).endswith(".bin")


def test_strange_messages_do_not_stop_the_others(kakao, ready, run):
    good = f"https://talk.kakaocdn.net/x?expires={kakao.now + HOUR}"
    kakao.files[good] = JPG
    strange = [
        None, "", "{oops", "[]", "null", "7", "{}", {"url": 5}, {"url": "https://[x"}, {"url": good, "cs": 5},
        {"url": good, "name": 5}, {"url": good, "s": -1}, {"url": good, "s": 10**25}, {"url": good + "0" * 30},
        {"imageUrls": good}, {"imageUrls": 5}, {"imageUrls": [good, 5]}, {"imageUrls": [good], "sl": 5},
        {"imageUrls": [good], "csl": [5]}, {"imageUrls": [good] * 101},
    ]  # fmt: skip
    for attachment in strange:
        kakao.send(103, 18, "파일", ago=100)
        kakao.messages[-1] = (
            *kakao.messages[-1][:6],
            attachment if attachment is None or isinstance(attachment, str) else json.dumps(attachment),
        )
    kakao.media(101, 2, PNG)
    ready()
    code, out, _ = run("sync")
    assert code == 0 and f"{len(strange)} messages not understood" in out
    assert list(saved().values()) == [PNG] and len(kakao.asked) == 1


def test_half_an_emoji_does_no_harm(kakao, ready, run):
    log = kakao.media(101, 18, b"hello", days=14, name="보고서\ud83d.pdf")
    kakao.send(103, 2, "사진", ago=5 * DAY, url=f"https://talk.kakaocdn.net/y?expires={kakao.now - DAY}", cs="\ud83d")
    ready()
    code, out, _ = run("sync")
    assert code == 0 and "1 missed" in out and items()[log]["path"].endswith("보고서?.pdf")


def test_a_file_that_cannot_be_put_in_its_place_does_not_stop_the_others(kakao, ready, run, monkeypatch):
    kakao.media(101, 18, b"one", days=14, name="1.txt")
    kakao.media(101, 18, b"two", days=14, name="2.txt")
    ready()
    move = os.replace
    with monkeypatch.context() as m:
        m.setattr(archive.os, "replace", lambda a, b: move("/gone" if b.endswith("1.txt") else a, b))
        code, out, _ = run("sync")
    assert code == 1 and "1 new, 0 already saved, 1 failed" in out and list(saved().values()) == [b"two"]
    assert run("sync")[0] == 0 and sorted(saved().values()) == [b"one", b"two"]


def test_a_change_in_kakaotalk_is_noticed(kakao, ready, run, monkeypatch):
    def strange(kind, ago):
        kakao.send(102, kind, "사진", ago=ago, photoUrl="https://talk.kakaocdn.net/x")

    kakao.media(101, 2, PNG, ago=5 * HOUR)
    for i in range(4):
        strange(2, 4 * HOUR - i)
        strange(3, 4 * HOUR - i)
    ready()
    assert run("sync")[1].count("4 failed") == 2 and notes() == [""], "4 can be a coincidence"
    strange(2, 3 * HOUR)
    kakao.media(101, 18, b"hello", days=14, name="a.txt")
    kakao.write()
    code, out, _ = run("sync")
    assert code == 1 and "KakaoTalk has probably changed how it stores these: photo (" in out
    assert len(saved()) == 2, "files are as they were, and are saved"
    assert [bool(note) for note in notes()] == [False, True], "it does not count as a run that worked"
    monkeypatch.setattr(archive, "KEEP_FREE", 10**18)
    kakao.media(101, 18, b"hello again", days=14, name="b.txt")
    kakao.write()
    assert "\nstopped: less than" in run("sync")[1], "this comes first: the user can do something about it"


def test_one_that_makes_no_sense_is_missed_in_the_end(kakao, ready, run):
    """With one voice message a week nobody would hear otherwise that KakaoTalk stores them in a new way."""
    kakao.media(101, 2, PNG)
    logs = [kakao.send(room, 5, "음성메시지", ago=14 * DAY - 2, voiceUrl="?") for room in (101, 103)]
    ready()
    out = run("sync")[1]
    assert "2 messages not understood" in out and "voice: 0 new, 0 already saved, 1 failed" in out
    assert "makes no sense" in items()[logs[0]]["error"] and logs[1] not in items(), "strangers can send anything"
    archive.time.sleep(2.1)
    assert "1 missed" in run("sync")[1] and items()[logs[0]]["status"] == "missed" and len(saved()) == 1


def test_a_stranger_cannot_keep_a_run_busy(kakao, ready):
    """Thousands of addresses that never answer would take days, and meanwhile the photos of friends expire."""
    logs = [kakao.media(103, 2, PNG + bytes([i]), ago=90 - i, by=77) for i in range(9)]
    other = kakao.media(103, 2, JPG)
    kakao.files = {url: content for i, (url, content) in enumerate(kakao.files.items()) if i > 5}
    ready()
    result = archive.sync(say=str, workers=1)["kinds"]["photo"]
    assert (result["saved"], result["failed"]) == (1, 9) and items()[other]["status"] == "saved"
    assert [items()[log]["tries"] for log in logs] == [1] * 5 + [0] * 4 and "HTTP 410" in items()[logs[8]]["error"]
    kakao.asked.clear()
    archive.sync(say=str, workers=1)
    assert [items()[log]["status"] for log in logs] == ["failed"] * 6 + ["saved"] * 3, "their turn came first now"
    assert len(kakao.asked) == 3 + 5 * 1 and [items()[log]["tries"] for log in logs] == [2] * 4 + [1] * 5


def test_a_friend_whose_photos_fail_is_no_stranger(kakao, ready):
    urls = [f"https://talk.kakaocdn.net/b{i}?expires={kakao.now + HOUR + i}" for i in range(9)]
    kakao.files[urls[-1]] = PNG
    kakao.send(101, 27, "사진 9장", imageUrls=urls)
    ready()
    archive.sync(say=str, workers=1)
    assert kakao.asked == urls and len(saved()) == 1


def test_nobody_in_an_open_chat_can_make_it_look_as_if_nothing_works(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG, ago=2 * HOUR)
    for room in range(201, 206):
        monkeypatch.setitem(ROOMS, room, (4, 9003, "", 0, []))
    for i in range(9):  # the same person is in several of them
        kakao.send((103, *range(201, 206))[i % 6], 2, "사진", ago=HOUR - i, url="https://evil.example/x")
    ready()
    assert run("sync")[0] == 0 and len(saved()) == 1
    assert run("sync")[0] == 0, "now there is nothing else to save"
    for _ in range(9):
        kakao.media(103, 2, PNG)
    for url in list(kakao.files)[1:]:
        del kakao.files[url]
    kakao.write()
    assert "9 failed" in run("sync")[1] and notes() == ["", "", ""]


def test_a_run_that_could_fetch_nothing_does_not_count(kakao, ready, run):
    store = archive.Store()
    with store.db:
        store.db.execute("INSERT INTO runs(started,note) VALUES(?,'')", (kakao.now - 25 * DAY,))
    kakao.media(101, 18, b"long ago", ago=20 * DAY, days=40, name="a.txt")
    kakao.media(101, 2, PNG)
    kakao.media(101, 2, JPG)
    server, broken = kakao.files, URLError("no\n! internet\x1b[31m")
    kakao.files = {url: broken for url in list(server)[1:]}
    ready()
    code, out, _ = run("sync")
    assert code == 1 and "\nnothing could be fetched: URLError: <urlopen error no ! internet[31m>\n" in out
    kakao.files = server
    assert run("sync")[0] == 0 and len(saved()) == 3, "it looks as far back as the last run that worked did"
    assert [bool(note) for note in notes()] == [False, True, False]


def test_two_photos_that_cannot_be_fetched_are_no_reason_to_worry(kakao, ready, run):
    for _ in range(2):
        kakao.media(101, 2, PNG)
    kakao.files.clear()
    ready()
    code, out, _ = run("sync")
    assert code == 1 and "2 failed" in out and notes() == [""]


def test_a_killed_run_is_put_right(kakao, ready, run):
    log = kakao.media(101, 2, PNG)
    ready()
    run("sync")
    store, path = archive.Store(), next(iter(saved()))
    open(os.path.join(archive.HOME, "photos", ".part-1-2-3"), "w").close()
    store.set(items()[log], status="saving")  # killed right after the file got its name
    assert run("sync")[0] == 0 and items()[log]["status"] == "saved" and len(saved()) == 1
    store.set(items()[log], status="saving")  # killed right before
    os.remove(os.path.join(archive.HOME, path))
    assert run("sync")[0] == 0 and items()[log]["status"] == "saved" and list(saved()) == [path]


def test_stops_when_the_mac_is_nearly_full(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG)
    ready()
    monkeypatch.setattr(archive, "KEEP_FREE", 10**18)
    code, out, _ = run("sync")
    assert code == 1 and "\nstopped: less than" in out and not saved() and not kakao.asked
    assert "1 failed" in out and [(i["error"], i["tries"]) for i in items().values()] == [("no space", 0)]
    monkeypatch.setattr(archive, "KEEP_FREE", 1000)
    assert run("sync")[0] == 0 and len(saved()) == 1


def test_on_a_mac_that_is_really_full_it_says_so(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG)
    ready()

    def fail(error):
        def call(*args, **more):
            raise error

        return call

    for error in (OSError(errno.ENOSPC, "No space left"), sqlite3.OperationalError("database or disk is full")):
        for place, name in ((kakao_db.tempfile, "mkdtemp"), (archive.Store, "put")):
            with monkeypatch.context() as m:
                m.setattr(place, name, fail(error))
                code, out, err = run("sync")
            assert code == 2 and "there is no space left on this Mac" in err and not saved()
            assert not list(pathlib.Path(archive.HOME).rglob(".part-*")), "what came is deleted, and not only next time"
            archive.STOP.clear()
    monkeypatch.setattr(kakao_db.tempfile, "mkdtemp", fail(OSError(errno.EIO, "Input/output error")))
    with pytest.raises(OSError, match="Input/output"):
        run("sync")
    monkeypatch.undo()


def test_one_that_is_too_big_does_not_stop_the_others(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG)
    big = kakao.media(103, 18, b"what a stranger says about its size", days=14, s=2 * 10**9)
    ready()
    monkeypatch.setattr(archive, "KEEP_FREE", 20 * 10**9)
    monkeypatch.setattr(archive.shutil, "disk_usage", lambda path: SimpleNamespace(free=21 * 10**9))
    code, out, _ = run("sync")
    assert code == 1 and list(saved().values()) == [PNG] and notes() == [""]
    assert items()[big]["error"] == "ValueError: with its 2.0 GB, less than 20 GB would stay free"


def test_what_expires_first_is_fetched_first_and_what_strangers_send_last(kakao, ready):
    for room, ago, days in ((101, 60, 3), (101, 2 * DAY, 3), (101, 3 * DAY, 14), (102, DAY, 3), (103, 2.5 * DAY, 3)):
        kakao.media(room, 18 if days == 14 else 2, PNG, ago=int(ago), days=days, name="a.txt")
    ready()
    archive.sync(say=str, workers=1)
    assert [int(url.split("/")[3].split("?")[0]) for url in kakao.asked] == [1, 3, 0, 2, 4]


def test_the_disk_that_the_files_go_to_has_to_have_space(kakao, ready, run, monkeypatch):
    for i in range(9):  # more than 5 have failed before the photo has its turn, whatever the 4 workers do
        kakao.media(103, 3, MP4 + bytes([i]), ago=90 - i)
    kakao.media(103, 2, PNG)
    ready(video="all")
    videos = archive.folder("videos")  # the user may have moved them, with a link in their place
    monkeypatch.setattr(
        archive.shutil, "disk_usage", lambda path: SimpleNamespace(free=0 if path == videos else 10**12)
    )
    code, out, _ = run("sync")
    assert code == 1 and "stopped: less than" in out and list(saved().values()) == [PNG]
    assert [i["error"] for i in items().values()] == ["no space"] * 9 + [None], "that is not the fault of who sent them"


def test_a_download_ends_when_the_program_is_told_to_end(kakao, ready, run):
    kakao.media(101, 2, PNG + bytes(9 * 10**6))
    ready()
    archive.STOP.set()
    code, out, _ = run("sync")
    assert code == 1 and "told to end" in out and not saved() and kakao.sent < 10**6


def test_two_at_the_same_time(kakao, ready, run, monkeypatch):
    """Nobody is told to come back later because of the automatic run, which takes a few seconds."""
    kakao.media(101, 2, PNG)
    ready()
    waited, other = [], archive.only_one()
    monkeypatch.setattr(time, "sleep", waited.append)
    with archive.only_one():
        for command in (("sync",), ("forget", "가족")):
            code, _, err = run(*command)
            assert code == 2 and "another sync is running" in err and sum(waited) == 60
            waited.clear()
        assert run("sync", "--new")[0] == 2 and not waited, "that one comes again soon"
    other.__enter__()
    monkeypatch.setattr(time, "sleep", lambda seconds: other.__exit__(None, None, None))
    assert run("sync")[0] == 0 and len(saved()) == 1


def test_only_the_user_can_open_the_archive(kakao, ready, run):
    kakao.media(101, 2, PNG)
    ready()
    run("sync")
    for folder, _, names in os.walk(archive.HOME):
        assert os.stat(folder).st_mode & 0o077 == 0, folder
        for name in names:
            assert name == ".lock" or os.stat(os.path.join(folder, name)).st_mode & 0o077 == 0, name
