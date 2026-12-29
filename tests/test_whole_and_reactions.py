"""What KakaoTalk has more of than its messages say: the rest of a long text, emoji reactions, and photos whose address has
expired."""

import os

import archive
import daily
import messages
import pytest
from conftest import ME, MINSU, MP4, PNG, ROOMS, YUNA, items, photo, saved

DAY = 86400
LONG = "회의록입니다. " + "가나다라마바사아자차 " * 700 + "\r\n끝으로 여권은 두 번째 서랍에"


def lines(run, *command):
    return run("search", *command)[1].splitlines()


def without_saving():
    """Automatic saving is off, as it is for everybody at first."""
    archive.save({k: v for k, v in archive.load().items() if k != "rooms"})


# ---- long texts ------------------------------------------------------------------------------------------------------


def test_the_rest_of_a_long_text_is_kept_and_found(kakao, ready, run, monkeypatch):
    kakao.long(102, LONG, by=YUNA)
    kakao.send(101, 1, "안녕")
    ready()
    assert run("search", "두 번째 서랍")[0] == 1, "KakaoTalk has only the beginning"
    run("sync")
    out = lines(run, "두 번째 서랍")
    assert out[0].endswith(": 1 found") and "끝으로 여권은 두 번째 서랍에" in out[1] and len(out[1]) < 200
    whole = lines(run, "두 번째 서랍", "--full")[1]
    assert "유나: 회의록입니다." in whole and whole.endswith("서랍에") and len(whole) > 7000
    asked = len(kakao.asked)
    run("sync")
    assert len(kakao.asked) == asked, "once is enough"
    monkeypatch.delitem(ROOMS, 102)
    kakao.messages = [m for m in kakao.messages if m[0] != 102]
    kakao.write()
    assert lines(run, "두 번째 서랍")[1].endswith("(only in the archive)")
    run("forget", "가족")
    assert run("search", "두 번째 서랍")[0] == 1 and not archive.Store().all("SELECT 1 FROM whole")


@pytest.mark.parametrize("how", ["--full", "--get"])
def test_the_rest_is_fetched_when_it_is_asked_for(kakao, ready, run, how):
    kakao.long(102, LONG, by=YUNA)
    ready()
    without_saving()
    assert "여권" not in "".join(lines(run, "회의록입니다")) and not kakao.asked
    out = lines(run, "회의록입니다", how)
    assert len(kakao.asked) == 1 and out[1].endswith("서랍에") == (how == "--full")
    assert "끝으로 여권은" in lines(run, "두 번째 서랍")[1], "from now on it is found by any of its words"
    assert archive.Store().all("SELECT name FROM rooms")[0]["name"] == "가족"


def test_what_cannot_be_had_is_told(kakao, ready, run):
    kakao.long(102, LONG, ago=30 * DAY)
    kakao.long(102, LONG, ago=60, served=False)
    ready()
    out = [line for line in lines(run, "회의록입니다", "--full") if line[:2] == "20"]
    assert len(kakao.asked) == 1 and len(out) == 2, "what is too old is not asked for"
    assert all(line.endswith("(only the beginning: the rest cannot be had here)") for line in out)


@pytest.mark.parametrize(
    "odd", [{"s": 5}, {"cs": "0" * 40}, {"k": "../../x"}, {"k": None}, {"k": "https://a.example/"}, {"s": "much"}]
)
def test_only_what_fits_is_kept(kakao, ready, run, odd):
    kakao.long(101, LONG, **odd)
    ready()
    for _ in range(7):
        assert run("sync")[0] == 0
    (row,) = archive.Store().all("SELECT * FROM whole")
    assert row["text"] == "" and row["tries"] == 5 and all("a.example" not in url for url in kakao.asked)
    assert "1 found" in lines(run, "회의록입니다")[0]


def test_another_text_at_the_same_place_is_not_taken(kakao, ready, run):
    kakao.long(101, LONG)
    other = ("다른 글 " * 4000).encode()[: len(LONG.encode())]
    kakao.files = {url: other for url in kakao.files}
    kakao.messages[0] = (*kakao.messages[0][:6], kakao.messages[0][6].replace('"cs"', '"old"'))
    ready()
    run("sync")
    assert archive.Store().all("SELECT text FROM whole")[0]["text"] == ""


def test_without_the_network_it_is_tried_again(kakao, ready, run):
    kakao.long(101, LONG)
    files, kakao.files = kakao.files, {url: OSError("the network is down") for url in kakao.files}
    ready()
    run("sync")
    assert not archive.Store().all("SELECT 1 FROM whole")
    kakao.files = files
    run("sync")
    assert run("search", "두 번째 서랍")[0] == 0


def test_a_long_text_that_was_changed(kakao, ready, run):
    log = kakao.long(101, LONG)
    ready()
    run("sync")
    kakao.sql(f"UPDATE NTChatMessage SET message=replace(message,'회의록','새 회의록') WHERE logId={log};")
    assert run("search", "두 번째 서랍")[0] == 1 and "새 회의록" in lines(run, "회의록입니다")[1]


# ---- reactions -------------------------------------------------------------------------------------------------------


def test_reactions_are_shown_and_found(kakao, ready, run, monkeypatch):
    mine = kakao.send(102, 1, "내일 3시 어때요", ago=900, by=ME)
    theirs = kakao.send(102, 1, "내일 봐요", ago=800, by=YUNA)
    back = kakao.send(101, 1, "내일은 안 돼", ago=700)
    old = kakao.send(101, 1, "내일 눈 온대", ago=600, by=ME)
    kakao.react(102, mine, ("체크", 3, "1200509_037"), ("이모티콘", 5, "1200509_029"))
    kakao.react(102, theirs, ("이모티콘", 1, "9_9"))
    kakao.react(101, back)
    kakao.react(101, old, kind=1, counts={"4": 2, "77": 1})
    ready()

    def shown(*command):
        return {line[17:].split(": ", 1)[1] for line in lines(run, *command) if line[:2] == "20"}

    everything = {
        "내일 3시 어때요 [reactions: 사랑 5, 체크 3]",
        "내일 봐요 [reactions: 이모티콘 1]",
        "내일은 안 돼",
        "내일 눈 온대 [reactions: 웃음 2, 이모티콘 1]",
    }
    assert shown("내일") == everything
    assert shown("--reacted") == everything - {"내일은 안 돼"}
    assert shown("--reacted", "--mine", "--room", "가족") == {"내일 3시 어때요 [reactions: 사랑 5, 체크 3]"}
    assert shown("눈", "--mine", "--reacted") == {"내일 눈 온대 [reactions: 웃음 2, 이모티콘 1]"}

    run("sync")
    kakao.react(101, old, kind=1, counts={})
    kakao.write()
    run("sync")
    assert "내일 눈 온대" in shown("내일"), "it was taken back"
    monkeypatch.delitem(ROOMS, 102)
    kakao.messages = [m for m in kakao.messages if m[0] != 102]
    kakao.reactions = [r for r in kakao.reactions if r[0] != 102]
    kakao.write()
    assert "내일 3시 어때요 (only in the archive) [reactions: 사랑 5, 체크 3]" in shown("--reacted")
    kakao.file().rename(kakao.file().with_name("away"))
    assert "내일 3시 어때요 [reactions: 사랑 5, 체크 3]" in shown("--reacted"), "from the archive alone"
    run("forget", "가족")
    assert not archive.Store().all("SELECT 1 FROM reactions WHERE chatId=102")


@pytest.mark.parametrize("odd", ["", "x:1", "[1]", '{"rx":[{"c":1}]}', '{"rx":[{"o":"1","c":"x","a":{"ko":"a"}}]}'])
def test_an_odd_reaction_stops_nothing(kakao, ready, run, odd):
    log = kakao.send(101, 1, "안녕")
    kakao.reactions = [(101, log, 2, odd)]
    ready()
    assert run("sync")[0] == 0 and lines(run, "안녕")[1].endswith(": 안녕")


def test_a_kakaotalk_without_reactions_can_be_searched(kakao, ready, run):
    kakao.send(101, 1, "안녕")
    ready()
    kakao.sql("DROP TABLE NTChatLogMeta;")
    assert run("sync")[0] == 0 and lines(run, "안녕")[1].endswith(": 안녕")
    code, _, err = run("search", "--reacted")
    assert code == 2 and "could not be read" in err


# ---- photos after their address has expired --------------------------------------------------------------------------


def by_key(kakao, room, kind, content, key, **more):
    """A photo that has expired, but that KakaoTalk's server still gives out by its key."""
    kakao.files[archive.KEYED + key] = content
    return kakao.media(room, kind, content, **more)


def test_an_expired_photo_is_fetched_when_it_is_asked_for(kakao, ready, run):
    by_key(kakao, 101, 2, photo("영수증 78,000"), "a/b/i_1.jpg", ago=6 * DAY, k="a/b/i_1.jpg")
    video = {"urlh": "https://talk.kakaocdn.net/high?expires=1", "sh": len(MP4) + 1, "tk": "a/b/low", "tkh": "a/b/high"}
    by_key(kakao, 102, 3, MP4 + b"h", "a/b/high", ago=19 * DAY, **video)
    ready(since=kakao.now - DAY)
    run("sync")
    assert not saved() and all(i["status"] != "saved" for i in items().values()), (
        "it had expired before the user chose to keep it"
    )
    assert "not saved yet; the same search with --get fetches it, until" in lines(run, "--kind", "photo")[2]
    asked = len(kakao.asked)
    assert "    saved: photos/" in lines(run, "--kind", "photo", "--get")[2] and len(kakao.asked) == asked + 1
    assert "saved: photos/" in lines(run, "영수증")[2], "the text in it is read too"
    assert "    saved: videos/" in lines(run, "--kind", "video", "--get")[2]
    assert MP4 + b"h" in saved().values(), "the better of the two"
    assert "Missed: 0" in run("status")[1]


def rows(status):
    return archive.Store().all("SELECT * FROM items WHERE status=?", status)


@pytest.mark.parametrize("command", [("sync",), ("sync", "--new")])
def test_a_run_that_came_too_late_uses_the_key(kakao, ready, run, command):
    by_key(kakao, 101, 2, PNG + b"late", "a/b/1", ago=6 * DAY, k="a/b/1")
    by_key(kakao, 102, 2, PNG + b"in time", "a/b/2", ago=DAY, k="a/b/2")
    ready()
    assert run(*command)[0] == 0 and set(saved().values()) == {PNG + b"late", PNG + b"in time"}
    assert sorted(archive.KEYED in url for url in kakao.asked) == [False, True], "the key only where it is needed"
    assert "Missed: 0" in run("status")[1]


def test_what_was_missed_before_the_update_is_tried_once_more(kakao, ready, run):
    by_key(kakao, 101, 2, PNG + b"old", "a/b/1", ago=16 * DAY, k="a/b/1")
    kakao.media(101, 2, PNG, ago=15 * DAY, k="a/b/gone")
    ready()
    held, kakao.files = kakao.files, {}
    run("sync")
    store = archive.Store()
    with store.db:
        store.db.execute("ALTER TABLE items DROP COLUMN late")
    assert len(rows("missed")) == 2 and {r["told"] for r in rows("missed")} == {1}
    kakao.files, kakao.asked = held, []
    assert "missed" not in run("sync")[1] and list(saved().values()) == [PNG + b"old"] and len(kakao.asked) == 2
    assert [r["told"] for r in rows("missed")] == [1], "the user has heard of it"
    run("sync")
    assert len(kakao.asked) == 2


def test_it_is_missed_when_the_key_is_of_no_use_either(kakao, ready, run):
    kakao.media(101, 2, PNG, ago=5 * DAY, k="a/b/gone")
    ready()
    code, out, _ = run("sync")
    assert code == 0 and "1 missed" in out and len(rows("missed")) == 1
    assert "the KakaoTalk app has it until" in run("status")[1]
    assert "photo: not saved; the KakaoTalk app still has it until" in lines(run, "--kind", "photo")[2]


def test_a_closed_key_server_is_no_failure_of_the_run(kakao, ready, run):
    for i in range(12):
        kakao.media(101, 2, PNG + bytes([i]), ago=5 * DAY + i, k=f"a/b/{i}")
        kakao.files[f"{archive.KEYED}a/b/{i}"] = OSError("it is closed")
    ready()
    code, out, _ = run("sync")
    assert code == 0 and "12 whose address has expired did not come by their key either" in out
    assert "nothing could be fetched" not in out and "missed" not in out and archive.Store().worked()["started"]
    assert len(kakao.asked) <= 3 * 8, "after a few that do not answer the others are not asked for"
    assert not daily.due(), "it is no reason to run again before the next day"
    run("sync", "--new")
    assert {r["late"] for r in rows("failed")} == {1}
    assert "missed" not in run("sync")[1]
    code, out, _ = run("sync")
    assert code == 0 and "12 missed" in out, "the user hears of it while the app still has them"
    kakao.asked = []
    assert "missed" not in run("sync")[1] and not kakao.asked


def test_what_failed_by_its_address_is_tried_by_its_key(kakao, ready, run, monkeypatch):
    by_key(kakao, 101, 2, PNG, "a/b/1", ago=2 * DAY, k="a/b/1")
    good, address = dict(kakao.files), next(url for url in kakao.files if "expires" in url)
    kakao.files[address] = OSError("the network is down")
    ready()
    assert run("sync")[0] == 1 and rows("failed")
    later = kakao.now + 2 * DAY
    monkeypatch.setattr(archive.time, "time", lambda: later)
    assert run("sync", "--new")[0] == 0 and rows("failed"), "a short run leaves it to the next whole one"
    assert daily.due(), "and that one does not wait for the next day"
    kakao.files = good
    assert run("sync")[0] == 0 and list(saved().values()) == [PNG] and "Missed: 0" in run("status")[1]


def test_strangers_do_not_hold_up_what_needs_its_key(kakao, ready, run):
    for i in range(9):
        kakao.media(103, 2, PNG, ago=DAY + i, k=f"a/b/s{i}", cs="0" * 40)
    kakao.media(103, 2, PNG, ago=6 * DAY, k="a/b/s")
    by_key(kakao, 101, 2, PNG + b"late", "a/b/1", ago=6 * DAY, k="a/b/1")
    ready()
    asked = []
    real = archive.fetch
    archive.fetch = lambda item: asked.append(item["room_kind"]) or real(item)
    try:
        run("sync")
    finally:
        archive.fetch = real
    assert asked[0] == "normal" and PNG + b"late" in saved().values() and len(asked) < 11


def test_each_photo_of_a_bundle_has_its_key(kakao, ready, run):
    urls = [f"https://talk.kakaocdn.net/{i}?expires=1" for i in range(2)]
    kakao.files.update({archive.KEYED + "a/b/0": PNG + b"0", archive.KEYED + "a/b/1": PNG + b"1"})
    kakao.send(101, 27, "사진 2장", ago=5 * DAY, imageUrls=urls, kl=["a/b/0", "a/b/1"], sl=[len(PNG) + 1] * 2)
    ready()
    run("search", "--kind", "photo", "--get")
    assert sorted(saved().values()) == [PNG + b"0", PNG + b"1"]


def test_what_is_not_to_be_had_by_its_key_is_told(kakao, ready, run):
    kakao.media(101, 2, PNG, ago=5 * DAY, by=MINSU, k="a/b/gone.jpg")
    kakao.media(102, 2, PNG, ago=6 * DAY)
    kakao.media(107, 2, PNG, ago=21 * DAY, k="a/b/old.jpg")
    kakao.media(106, 2, PNG, ago=5 * DAY, k="https://a.example/x")
    ready()
    for room, why in (
        ("민수", "HTTP 410"),
        ("가족", "its address has expired"),
        ("나와의 채팅", "address has expired"),
    ):
        out = "\n".join(lines(run, "--room", room, "--kind", "photo", "--get"))
        assert "photo: not saved; the KakaoTalk app still has it until" in out and "1 could not be fetched: " in out
        assert why in out
    out = "\n".join(lines(run, "--room", "#107", "--kind", "photo", "--get"))
    assert "not saved; KakaoTalk does not give it out any more" in out and "could not be fetched" not in out
    assert not saved() and len(kakao.asked) == 1


def test_the_wrong_photo_is_not_taken(kakao, ready, run):
    by_key(kakao, 101, 2, PNG, "a/b/x.jpg", ago=5 * DAY, k="a/b/x.jpg")
    kakao.files[archive.KEYED + "a/b/x.jpg"] = PNG[:-1] + b"?"
    ready()
    assert "does not fit its checksum" in "\n".join(lines(run, "--kind", "photo", "--get")) and not saved()


def test_what_the_archive_keeps_is_forgotten_with_the_room():
    store = archive.Store()
    with_rooms = {t["name"] for t in store.all("SELECT name FROM sqlite_master WHERE type='table'")}
    source = open(os.path.join(os.path.dirname(messages.__file__), "archive.py"), encoding="utf-8").read()
    for table in with_rooms - {"runs", "people"}:
        assert f'("{table}", "chat' in source, table
