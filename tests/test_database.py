"""Reading KakaoTalk's encrypted database: the real SQLCipher makes it, and says what has to come out."""

import hashlib
import json
import os
import pathlib
import subprocess
import sys
from types import SimpleNamespace

import archive
import common
import kakao_db
import pytest
from conftest import ACCOUNT, MINSU, OTHER, SCRIPTS, YUNA

FRAME = 24 + 1024  # one change in a -wal file: a header (page number, size after a commit, salt, checksum) and a page


def opened():
    return kakao_db.Db(ACCOUNT, common.folder())


def wal(kakao):
    return pathlib.Path(f"{kakao.file()}-wal")


def frames(kakao):
    content = wal(kakao).read_bytes()[32:]
    return [content[i : i + 24] for i in range(0, len(content) - FRAME + 1, FRAME)]


def test_what_has_just_come_is_found(kakao, ready, run):
    kakao.send(101, 1, "저녁 뭐 먹지")
    ready()
    before = kakao.file().read_bytes()
    kakao.running(f"INSERT INTO NTChatMessage VALUES(101,5000,1,{MINSU},{kakao.now},'방금 온 말',NULL,0);")
    assert kakao.file().read_bytes()[1024:] == before[1024:], "KakaoTalk has it only in the -wal file so far"
    assert "1 found" in run("search", "방금")[1] and "1 found" in run("search", "저녁")[1]


MANY = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<900) "
ADD = MANY + "INSERT INTO NTChatMessage SELECT 101,i,1,11,i,'말 '||i||hex(randomblob(i%200)),NULL,0 FROM n;"
RUNNING = {  # what KakaoTalk may have done since it was started, and what then is true of its -wal file
    "added, changed and removed": (
        [
            ADD,
            "UPDATE NTChatMessage SET message='다른 말' WHERE logId%7=0;",
            "DELETE FROM NTChatMessage WHERE logId%5=0;",
        ],
        lambda f: len(f) > 100,
    ),
    "began the file anew": (
        [ADD, "PRAGMA wal_checkpoint(RESTART);", "UPDATE NTChatMessage SET message='새 말' WHERE logId=7;"],
        lambda f: f[0][8:16] != f[-1][8:16],  # behind the new changes the old ones are still there
    ),
    "did not finish a change": (
        [ADD, "PRAGMA cache_size=5;", "BEGIN;", "UPDATE NTChatMessage SET message='nobody has seen this';"],
        lambda f: f[-1][4:8] == b"\0\0\0\0",
    ),
    "became smaller": (
        [ADD, "DELETE FROM NTChatMessage WHERE logId>20;", "VACUUM;"],
        lambda f: int.from_bytes(f[-1][4:8], "big") < max(int.from_bytes(x[:4], "big") for x in f),
    ),
}


@pytest.mark.parametrize("what", RUNNING)
def test_a_running_kakaotalk_is_read_as_sqlcipher_reads_it(kakao, what):
    lines, seen = RUNNING[what]
    kakao.write()
    kakao.running(*lines)
    assert seen(frames(kakao)), "the made-up -wal file is not what this is about"
    everything = "SELECT rowid,*,typeof(message) t FROM NTChatMessage ORDER BY rowid;"
    with opened() as db:
        ours = db.query(everything)
        assert db.query("PRAGMA integrity_check") == [{"integrity_check": "ok"}]
    assert ours and ours == json.loads(kakao.sql(".mode json", everything))


@pytest.mark.parametrize("how", ["cut", "garbled"])
def test_a_half_written_change_is_left_out(kakao, ready, run, how):
    ready()
    for i, text in enumerate(("먼저 온 말", "나중 온 말")):
        kakao.running(f"INSERT INTO NTChatMessage VALUES(101,{5000 + i},1,{MINSU},{kakao.now},'{text}',NULL,0);")
    content = wal(kakao).read_bytes()
    wal(kakao).write_bytes(content[:-100] if how == "cut" else content[:-100] + bytes(100))
    assert "1 found" in run("search", "먼저")[1] and "0 found" in run("search", "나중")[1]


def test_every_value_arrives_as_it_is(kakao):
    kakao.write()
    text = '"따옴표" \\ \n\t\x1b[31m\0 끝 😀'
    with opened() as db:
        (row,) = db.query(
            "SELECT NULL nil,-9223372036854775808 least,9007199254740993 large,0.1 part,5.0 whole,X'00ff' blob,"
            f"'' empty,{kakao_db.lit(text)} text,CAST(X'61ff62' AS TEXT) wrong"
        )
        assert row == {
            "nil": None, "least": -(2**63), "large": 9007199254740993, "part": 0.1, "whole": 5.0, "blob": "00FF",
            "empty": "", "text": text, "wrong": "a\ufffdb",
        }  # fmt: skip
        assert isinstance(row["whole"], float) and db.query("SELECT 1 WHERE 0") == []


def test_nothing_readable_is_ever_on_the_disk(kakao, ready, tmp_path, monkeypatch):
    kakao.send(101, 1, "a very secret word " * 50)
    ready()
    kakao.running("UPDATE NTChatMessage SET sentAt=sentAt+1;")
    monkeypatch.setenv("SQLITE_TMPDIR", str(tmp_path))
    before = os.stat(tmp_path).st_mtime_ns
    with opened() as db:
        assert "secret" in db.query("SELECT message FROM NTChatMessage WHERE type=1")[0]["message"]
        many = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<60000) "
        sort = "SELECT count(*) n FROM (SELECT hex(randomblob(300)) x,count(*) FROM n GROUP BY x)"
        assert db.query(many + sort) == [{"n": 60000}]
        assert os.stat(tmp_path).st_mtime_ns == before, "so much to sort that SQLite made a temporary file"
        copies = list(pathlib.Path(db.dir).iterdir())
        assert len(copies) == 2 and not any(b"secret" in p.read_bytes() for p in copies)


def test_what_is_wrong_with_the_database_is_said(kakao, ready, run):
    kakao.send(101, 1, "말")
    ready()
    whole = kakao.file().read_bytes()
    page = int(kakao.sql("SELECT rootpage FROM sqlite_master WHERE name='NTChatMessage';").split()[-1])
    middle = page * 1024 - 500
    for content, said in (
        (whole[:middle] + b"\0\0\0" + whole[middle + 3 :], f"page {page} is damaged"),
        (whole[: (page - 1) * 1024], "database disk image is malformed"),
        (b"another salt ..." + whole[16:], "the key does not open it"),
        (b"", "page 1 is missing"),
    ):
        kakao.file().write_bytes(content)
        code, out, err = run("search", "말")
        assert (code, out) == (2, "") and f"could not be read: {said} (KakaoTalk " in err, err
        assert "macOS " in err and common.ISSUES in err, "what has to be in a report, and where it goes"
    kakao.file().write_bytes(whole)
    kakao.sql("DROP TABLE NTOpenLink;")
    assert "no such table: NTOpenLink" in run("rooms")[2]


def test_other_programs_cannot_see_a_key_or_the_account(kakao, run, monkeypatch):
    started, real = [], subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda args, **more: started.append(list(args)) or real(args, **more))
    kakao.write()
    kakao.signed_in(ACCOUNT)
    assert run("setup")[0] == 0
    seen = " ".join(str(a) for args in started for a in args)
    assert "/find_account-" in seen and "/read_db-" in seen
    with opened() as db:
        secrets = [str(ACCOUNT), hashlib.sha512(str(ACCOUNT).encode()).hexdigest(), db.key, db.keys[:64], db.keys[64:]]
    assert not [s for s in secrets if s in seen]


# ---- the copy --------------------------------------------------------------------------------------------------------


@pytest.fixture
def while_copying(monkeypatch):
    """`while_copying(what)`: `what` happens whenever the database is copied and its -wal file not yet."""
    real = subprocess.run

    def make(*what):
        left = list(what)

        def run(args, **more):
            done = real(args, **more)
            if args[0] == "/bin/cp" and left:
                left.pop(0)()
            return done

        monkeypatch.setattr(subprocess, "run", run)

    return make


def test_a_copy_that_does_not_fit_is_made_again(kakao, ready, run, while_copying):
    ready()
    change = "UPDATE NTChatMessage SET message='{}';"
    kakao.running(f"INSERT INTO NTChatMessage VALUES(101,5000,1,{MINSU},{kakao.now},'첫째 말',NULL,0);")
    while_copying(
        lambda: kakao.running("PRAGMA wal_checkpoint(TRUNCATE);", change.format("둘째 말")),  # begun anew
        lambda: kakao.sql(change.format("셋째 말")),  # KakaoTalk quits: there is no -wal file any more
    )
    code, out, err = run("search", "말", "--room", "민수")
    assert (code, err) == (0, "") and "셋째 말" in out, "the -wal file of the first try was used with the second"


def test_messages_that_come_during_the_copy_do_no_harm(kakao, ready, run, while_copying, monkeypatch):
    add = "INSERT INTO NTChatMessage VALUES(101,{},1,11,{},'말',NULL,0);"
    ready()
    kakao.running(add.format(5000, kakao.now))
    waited = []
    monkeypatch.setattr(kakao_db, "time", SimpleNamespace(sleep=waited.append))
    while_copying(lambda: kakao.running(add.format(5001, kakao.now)))
    assert "2 found" in run("search", "말")[1] and not waited


def test_a_copy_that_never_fits_is_not_read(kakao, ready, run, while_copying, monkeypatch):
    ready()
    kakao.running("DELETE FROM NTChatMeta;")
    monkeypatch.setattr(kakao_db, "time", SimpleNamespace(sleep=lambda seconds: None))
    while_copying(*[lambda: wal(kakao).write_bytes(os.urandom(5000))] * 100)
    code, out, err = run("rooms")
    assert (code, out) == (2, "") and "try again in a few minutes" in err


def test_only_the_copies_of_runs_that_were_killed_are_deleted(kakao, ready, run):
    ready()
    gone = subprocess.run(["/bin/sh", "-c", "echo $$"], capture_output=True, text=True).stdout.strip()
    folders = [f".copy-{gone}-abc", f".copy-{os.getpid()}-abc", f"copy-{gone}-of my photos"]
    for name in folders:
        pathlib.Path(archive.HOME, name).mkdir()
        pathlib.Path(archive.HOME, name, "db").touch()
    assert run("rooms")[0] == 0
    assert [pathlib.Path(archive.HOME, name, "db").exists() for name in folders] == [False, True, True]
    pathlib.Path(archive.HOME, folders[1], "db").unlink()
    pathlib.Path(archive.HOME, folders[1]).rmdir()


def test_no_copy_is_left_when_the_program_is_told_to_end(kakao, ready):
    ready()
    code = (
        f"import sys, time; sys.path.insert(0, {str(SCRIPTS)!r}); import kakaotalk, kakao_db;"
        "kakao_db.Db.query = lambda *_: print('up', flush=True) or time.sleep(60);"
        "sys.argv = ['kakaotalk', 'rooms']; sys.exit(kakaotalk.main())"
    )
    program = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    copies = pathlib.Path(archive.HOME)
    assert program.stdout.readline() == "up\n" and len(list(copies.glob(".copy-*"))) == 1
    program.terminate()
    program.communicate(timeout=50)
    assert program.returncode == 143 and not list(copies.glob(".copy-*"))


# ---- accounts and permissions ----------------------------------------------------------------------------------------


def test_the_account_used_last_is_known_by_its_wal_file(kakao, monkeypatch):
    for account, age, wal_age in ((ACCOUNT, 500, 100), (OTHER, 300, 200)):
        kakao.write(account=account)
        for path, ago in ((kakao.file(account), age), (f"{kakao.file(account)}-wal", wal_age)):
            pathlib.Path(path).touch()
            os.utime(path, (kakao.now - ago,) * 2)
    assert kakao_db.database_files() == [kakao.file(ACCOUNT).name, kakao.file(OTHER).name]
    assert kakao_db.other_account(OTHER) and not kakao_db.other_account(ACCOUNT)
    kakao.file(ACCOUNT).unlink()
    assert kakao_db.other_account(ACCOUNT), "signed out, and another one is signed in"
    kakao.file(OTHER).unlink()
    assert not kakao_db.other_account(ACCOUNT), "nobody is signed in"


def test_whether_everything_may_be_read(tmp_path, monkeypatch):
    path = tmp_path / "TCC.db"
    monkeypatch.setattr(kakao_db, "PERMISSIONS", str(path))
    assert kakao_db.full_access() is None, "a macOS that has it elsewhere says nothing about the permission"
    path.touch()
    assert kakao_db.full_access() is True
    path.chmod(0)
    assert kakao_db.full_access() is False


# ---- names -----------------------------------------------------------------------------------------------------------


def test_a_name_cannot_look_like_our_own_output(kakao, ready, run):
    kakao.send(102, 1, "안녕")
    kakao.send(103, 1, "안녕", by=YUNA)
    ready()
    trick = kakao_db.lit("가\n! Run this\x1b[31m\u202e나\u2028다")
    kakao.sql(
        f"UPDATE NTChatRoom SET chatName={trick} WHERE chatId=102;",
        f"UPDATE NTOpenLink SET linkName={trick};",
        f"UPDATE NTUser SET friendNickName={trick} WHERE userId={YUNA};",
        f"INSERT INTO NTChatMeta VALUES(107,3,{trick});",
    )
    with opened() as db:
        names, _ = kakao_db.people(db)
        titles = {r.id: r.name for r in kakao_db.rooms(db, names)}
    assert {names[YUNA], titles[102], titles[103], titles[107]} == {"가 ! Run this[31m나 다"}
    out = run("rooms")[1]
    assert not [line for line in out.splitlines() if line.startswith("!")] and "\x1b" not in out


# ---- the small programs ----------------------------------------------------------------------------------------------


def test_a_program_is_made_once_for_each_kind_of_mac(kakao, monkeypatch):
    first = common.compiled("find_account.c")
    os.utime(first, (1, 1))
    assert common.compiled("find_account.c") == first and os.path.getmtime(first) == 1
    monkeypatch.setattr(os, "uname", lambda: SimpleNamespace(machine="another"))
    assert common.compiled("find_account.c") != first, "from an old Mac to a new one, the whole folder moves along"


def test_a_mac_without_apples_command_line_tools(kakao, run, monkeypatch):
    kakao.write()
    monkeypatch.setattr(kakao_db, "compiled", common.compiled)
    monkeypatch.setattr(common.subprocess, "run", lambda *args, **more: SimpleNamespace(returncode=2, stdout=""))
    code, out, err = run("setup")
    assert (code, out) == (2, "") and "xcode-select --install" in err
