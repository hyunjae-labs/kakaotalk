import os
import subprocess
import sys
import time
import unicodedata

import archive
import pytest
import reading
from common import Problem
from conftest import PNG, SCRIPTS, photo, saved

MAC = os.uname().sysname == "Darwin" and os.path.exists("/usr/bin/swiftc")


def texts():
    return [dict(r) for r in archive.Store().all("SELECT * FROM texts ORDER BY log_id,idx")]


def test_words_in_photos_and_files_are_found(kakao, ready, run):
    kakao.media(101, 2, photo("향긋한 보성녹차\n5kg 한 상자 " + "가나다 " * 60))
    kakao.media(102, 18, "회의는 화요일 오후 세 시".encode(), name="메모.txt")
    kakao.send(101, 1, "녹차 잘 받았어", ago=9000)
    ready()
    code, out, _ = run("sync")
    assert code == 0 and "2 photos and files read for search" in out
    pictures = {p.split("/")[0]: p for p in saved()}
    lines = run("search", "보성녹차")[1].splitlines()
    assert lines[0] == '"보성녹차": 1 found' and "민수😀: 사진" in lines[1]
    assert (
        lines[2].strip().startswith(f'saved: {pictures["photos"]}: "향긋한 보성녹차 5kg 한 상자')
        and len(lines[2]) < 150
    )
    assert f'saved: {pictures["files"]}: "회의는 화요일 오후 세 시"' in run("search", "화요일")[1]
    assert "2 found" in run("search", "녹차")[1], "in what was said, and in the photo"
    assert "1 found" in run("search", "녹차", "--kind", "photo")[1] and "1 found" in run("search", "민수", "5KG")[1]
    out = run("search", "화요일", "--room", "민수")[1]
    assert '"화요일": 0 found\nWhat 민수😀 wrote in other rooms fits too:\n' in out and pictures["files"] in out


def test_nothing_is_read_twice(kakao, ready, run):
    kakao.media(101, 2, photo("열쇠"))
    kakao.media(101, 2, PNG + b"nothing to read")
    kakao.media(101, 18, b"PK\3\4", name="a.zip")
    kakao.media(101, 5, b"\0\0\0\x18ftypM4A ", days=14)
    ready()
    assert "3 photos and files read" in run("sync")[1]
    kakao.reader.unlink()
    code, out, _ = run("sync")
    assert code == 0 and "for search" not in out


def test_reading_does_not_keep_the_next_run_from_saving(kakao, ready, run, monkeypatch):
    """Somebody can send thousands of files that take long. What the user's own people sent is read first."""
    for room in (103, 101, 102, 103):
        kakao.media(room, 2, photo(f"방 {room}"), ago=900 - len(kakao.messages))
    ready()
    with monkeypatch.context() as m:
        m.setattr(reading, "ENOUGH", -1)
        assert "\n0 photos and files read for search; 4 are left for the next `sync`\n" in run("sync")[1]
    assert "\n4 photos and files read for search\n" in run("sync")[1]
    order = [r["text"] for r in archive.Store().all("SELECT text FROM texts ORDER BY rowid")]
    assert order == ["방 102", "방 101", "방 103", "방 103"]


def test_what_cannot_be_read_is_still_saved(kakao, ready, run):
    kakao.media(101, 2, PNG + b"BROKEN")
    kakao.media(101, 2, photo("열쇠"))
    ready()
    for left in (1, 1, 1, 0, 0):  # it is tried three times
        code, out, _ = run("sync")
        assert code == 0 and out.count("1 could not be read") == left
    assert len(saved()) == 2 and [(t["tries"], bool(t["error"])) for t in texts()] == [(3, True), (1, False)]
    assert "1 found" in run("search", "열쇠")[1]


def test_saving_does_not_need_the_reader(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, photo("열쇠"))
    ready()

    def missing():
        raise Problem("no compiler")

    with monkeypatch.context() as m:
        m.setattr(reading, "reader", missing)
        code, out, _ = run("sync", "--auto")
        assert code == 0 and "could not be read for search: no compiler" in out and len(saved()) == 1
        assert kakao.told == [], "the user cannot do anything about it, and nothing is lost"
    assert "1 photos and files read" in run("sync")[1], "it is made up for later"


def test_the_text_of_a_deleted_photo_goes_with_it(kakao, ready, run):
    kakao.media(101, 2, photo("여권번호 M1234"))
    kakao.media(101, 18, "주민번호".encode(), days=14, name="a.txt")
    kakao.media(101, 2, photo("열쇠"))
    ready()
    run("sync")
    for path in saved():
        if "a.txt" in path or "여권".encode() in saved()[path]:
            os.remove(os.path.join(archive.HOME, path))
    assert run("sync")[0] == 0 and [t["text"] for t in texts()] == ["열쇠"]
    assert run("search", "여권번호")[0] == 1 and run("search", "주민번호")[0] == 1
    assert len(saved()) == 1, "what the user has deleted is not fetched again"


def test_either_of_two_words(kakao, ready, run):
    kakao.media(101, 2, photo("", "document food pizza"), ago=5000)
    kakao.media(101, 2, photo("", "motor_vehicle cart"), ago=3000)
    kakao.send(102, 1, "피자 시킬까", ago=1000)
    kakao.send(102, 1, "피곤하다", ago=900)
    ready()
    run("sync")
    out = run("search", "피자|pizza")[1]
    assert '"피자|pizza": 2 found' in out and "(shows pizza)" in out and "피자 시킬까" in out
    assert "1 found" in run("search", "피자|pizza", "가족")[1]
    assert "1 found" in run("search", "vehicle")[1] and "1 found" in run("search", "motor_vehicle")[1]
    assert run("search", "art")[0] == 1, "the name of a thing counts only as a whole"
    assert run("search", "document")[0] == 1, "that would be on most pictures"
    assert run("search", "|")[0] == 2


def test_of_many_photos_only_the_one_with_the_word_is_shown(kakao, ready, run):
    urls = []
    for i in range(6):
        url = f"https://talk.kakaocdn.net/b{i}?expires={kakao.now + 90000}"
        kakao.files[url] = photo(f"번호 {i}")
        urls.append(url)
    kakao.send(101, 27, "사진 6장", imageUrls=urls, sl=[len(kakao.files[u]) for u in urls])
    ready()
    run("sync")
    out = run("search", "번호 4")[1]
    assert "1 found" in out and out.count("saved: ") == 1 and '"번호 4"' in out and "more next to it" not in out
    out = run("search", "--kind", "photo")[1]
    assert out.count("saved: ") == 4 and "\n    ... and 2 more next to it\n" in out


def test_misread_spaces_and_other_ways_to_write_the_same_letters():
    key = (1, 2, 0)

    class Rows:
        def all(self, _):
            names = ("chat_id", "log_id", "idx", "text", "things")
            return [dict(zip(names, (1, 2, 0, "등산회 모임 안 내문\nCafé MENU", "ice_cream pizza")))]

    found = reading.Texts(Rows())
    assert found.messages(["안내문"]) == [], "a short word has to be there as it is"
    assert found.messages(["모임안내문"]) == [(1, 2)]
    assert found.where(key, ["없는말", "모임안내문"]) == (4, "") and found.where(key, ["회모임 안내"]) == (2, "")
    for word in ("CAFÉ menu", "등산회"):
        assert found.messages([unicodedata.normalize("NFD", word)]) == [(1, 2)], "the way macOS writes file names"
    assert found.messages(["ice cream"]) == found.messages(["ice_cream"]) == found.messages(["Cream"]) == [(1, 2)]
    assert found.where(key, ["없는말"]) is None and found.where((9, 9, 0), ["모임"]) is None


@pytest.mark.parametrize(
    "raw, text",
    [
        ("가나다".encode(), "가나다"),
        ("\ufeff가나다".encode(), "가나다"),
        ("가나다".encode()[:-1], "가나"),
        ("가나다".encode("cp949"), "가나다"),
        ("가나다".encode("utf-16"), "가나다"),
        (b"", ""),
    ],
)
def test_encodings(raw, text):
    assert reading.decode(raw) == text


@pytest.mark.parametrize(
    "takes", ["all = bytearray(300_000_000); print(len(all)); time.sleep(60)", "time.sleep(60)"], ids=["memory", "time"]
)
def test_a_program_that_takes_too_much_is_ended(monkeypatch, takes):
    """Somebody can send a small file that takes ten times the memory of this Mac when it is opened."""
    monkeypatch.setattr(reading, "MEMORY", 200_000_000 if "all" in takes else 10**9)
    began = time.time()
    with pytest.raises(ValueError, match="too much time or memory"):
        reading.output([sys.executable, "-c", "import time; " + takes], 60 if "all" in takes else 1)
    assert time.time() - began < 30


def test_what_a_program_prints_is_taken_whole():
    code = "import sys; print('x' * 9_999_999); print('oh', file=sys.stderr); sys.exit(3)"
    said, complaint, end = reading.output([sys.executable, "-c", code], 90)
    assert (len(said), complaint, end) == (10**7, "oh", 3)


def pdf(path, *pages):
    """A PDF with these pages: (their size, the text on them)."""
    things = ["<</Type/Catalog/Pages 2 0 R>>", "", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for size, text in pages:
        words = f"BT /F1 9 Tf 9 9 Td ({text}) Tj ET"
        things.append(f"<</Length {len(words)}>>stream\n{words}\nendstream")
        about = f"/MediaBox[0 0 {size}]/Contents {len(things)} 0 R/Resources<</Font<</F1 3 0 R>>>>"
        things.append(f"<</Type/Page/Parent 2 0 R{about}>>")
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
    things[1] = f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>"
    text = "%PDF-1.4\n" + "".join(f"{i} 0 obj{thing}endobj\n" for i, thing in enumerate(things, 1))
    path.write_text(text + "trailer<</Root 1 0 R>>\n%%EOF")


@pytest.mark.skipif(not MAC, reason="macOS only")
def test_what_macos_reads(tmp_path):
    """The real programs, with a drawn picture, a scan and two documents."""
    program, picture, scan = str(tmp_path / "read"), str(tmp_path / "a.png"), str(tmp_path / "a.pdf")
    subprocess.run(["/usr/bin/swiftc", "-o", program, SCRIPTS / "read_media.swift"], check=True)
    draw = """ObjC.import("AppKit"); function run(a) {
      const image = $.NSImage.alloc.initWithSize($.NSMakeSize(700, 200)); image.lockFocus; $.NSColor.whiteColor.set;
      $.NSRectFill($.NSMakeRect(0, 0, 700, 200));
      const look = $.NSDictionary.dictionaryWithObjectForKey($.NSFont.systemFontOfSize(48), $.NSFontAttributeName);
      $("보성녹차 3kg Apple").drawAtPointWithAttributes($.NSMakePoint(40, 80), look); image.unlockFocus;
      $.NSBitmapImageRep.imageRepWithData(image.TIFFRepresentation).representationUsingTypeProperties(4, $())
        .writeToFileAtomically(a[0], true) }"""
    subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", draw, picture], check=True, capture_output=True)
    subprocess.run(["/usr/bin/sips", "-s", "format", "pdf", picture, "--out", scan], check=True, capture_output=True)
    for path, kind in ((picture, "photo"), (scan, "file")):
        text, things = reading.read(program, path, kind)
        assert "보성녹차" in text and "Apple" in text and isinstance(things, str), path

    page = tmp_path / "a.html"
    page.write_text("<html><meta charset=utf-8><p>안녕 <b>하세요</b></p></html>", encoding="utf-8")
    assert reading.read(program, str(page), "file")[0].split() == ["안녕", "하세요"]
    subprocess.run(["/usr/bin/textutil", "-convert", "docx", str(page)], check=True)
    assert "하세요" in reading.read(program, str(tmp_path / "a.docx"), "file")[0]
    assert reading.read(program, str(tmp_path / "a.mp3"), "file") is None
    (tmp_path / "empty.docx").touch()
    assert reading.read(program, str(tmp_path / "empty.docx"), "file") == ("", "")
    pdf(tmp_path / "c.pdf", ("0 0", ""), ("300 0", ""), ("0.001 90", ""), ("300 90", "the only page that has a size"))
    assert "the only page that has a size" in reading.read(program, str(tmp_path / "c.pdf"), "file")[0]
    for bad, kind in (("b.png", "photo"), ("b.pdf", "file"), ("b.docx", "file")):
        (tmp_path / bad).write_bytes(b"PK\3\4 not one")
        with pytest.raises(ValueError):
            reading.read(program, str(tmp_path / bad), kind)
