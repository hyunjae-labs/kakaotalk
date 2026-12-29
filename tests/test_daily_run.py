import http.client
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import archive
import common
import daily
import kakao_db
import pytest
from common import Problem
from conftest import ACCOUNT, PNG, SCRIPTS, items, saved

HOUR = 3600
MAC = os.uname().sysname == "Darwin" and os.path.exists("/usr/bin/python3")
# The made-up KakaoTalk only writes down what the user would be told, and always runs.
real_notify, real_kakaotalk_runs = daily.notify, daily.kakaotalk_runs


@pytest.fixture(autouse=True)
def quiet_mac(kakao, monkeypatch):
    """KakaoTalk is signed in to the account that is searched, and nobody gave Full Disk Access."""
    monkeypatch.setattr(kakao_db, "other_account", lambda account: False)
    monkeypatch.setattr(kakao_db, "full_access", lambda: False)


@pytest.fixture
def programs():
    """Stands in for the program that stays: something that runs under its name and does nothing."""
    started = []

    def start(allowed=True, full_access=False):
        code = "import time; print('up', flush=True); time.sleep(600)"
        started.append(subprocess.Popen([sys.executable, "-c", code, daily.COPY, "daily"], stdout=subprocess.PIPE))
        started[-1].stdout.readline()  # some Pythons start themselves once more, and have no name for a moment
        daily.put_state(
            {"pid": started[-1].pid, "started": time.time(), "allowed": allowed, "full_access": full_access}
        )
        return started[-1]

    yield start
    for program in started:
        program.kill()
        program.communicate()


@pytest.fixture
def turned_on(ready, programs):
    """The automatic run is on: `turned_on(hours, program)` was `auto on`, that long ago."""
    ready()

    def make(ago=0, program=sys.executable, **said):
        daily.put_copy()
        with open(daily.PLIST, "wb") as f:
            plistlib.dump({"ProgramArguments": [program]}, f)
        os.utime(daily.PLIST, (time.time() - ago * HOUR,) * 2)
        return programs(**said)

    return make


def ran(ago, auto=1, note=""):
    store, started = archive.Store(), int(time.time() - ago * HOUR)
    with store.db:
        store.db.execute("INSERT INTO runs(started,auto,note) VALUES(?,?,?)", (started, auto, note))


def notes():
    return [r["note"] for r in archive.Store().all("SELECT note FROM runs ORDER BY started,rowid")]


@pytest.fixture
def first_line(run):
    return lambda *args: (run(*args)[1].splitlines() or [""])[0]


# ---- what is told first ----------------------------------------------------------------------------------------------


def test_saving_that_does_not_work_any_more_is_told_first(turned_on, first_line):
    assert "!" not in first_line("rooms"), "it was never turned on"
    turned_on(ago=40)
    for args in (("search", "x"), ("rooms",), ("status",)):
        assert first_line(*args).startswith("! No run has worked since 20"), args
    ran(40)
    ran(2, note="it could not begin")
    assert first_line("rooms").startswith("! No run has worked since 20")
    ran(35, auto=0)
    for args in (("search", "x"), ("rooms",), ("status",)):
        assert "!" not in first_line(*args), "a run by hand saves the same"


def test_a_clock_that_was_ahead_hides_nothing(turned_on, first_line):
    turned_on(ago=-9000)
    ran(-9000)
    assert archive.Store().worked()["started"] == 0 and daily.due()
    assert first_line("rooms").startswith("! No run has worked, and photos are lost after 3 days")
    ran(1)
    assert "!" not in first_line("rooms")
    with archive.Store().db as db:
        db.execute("DELETE FROM runs")
    ran(0.1)  # in truth it was days ago, before the next one
    ran(40)
    assert first_line("rooms").startswith("! No run has worked since 20")
    ran(0.1)  # the clock was ahead again
    ran(30, note="it could not begin")
    assert first_line("rooms").startswith("! No run has worked since 20"), "also when no later one worked"
    ran(1)
    assert "!" not in first_line("rooms")


def test_a_mac_without_space_is_told_as_long_as_it_has_none(turned_on, first_line, monkeypatch):
    turned_on()
    ran(1)
    with monkeypatch.context() as m:
        m.setattr(archive, "KEEP_FREE", 10**18)
        assert first_line("search", "x").startswith("! Saving stops when less than 1000000000 GB would stay free")
    assert "!" not in first_line("search", "x")
    ran(0, note="stopped: less than 20 GB are free on the disk")  # the videos may be on another disk
    assert first_line("search", "x").startswith("! Saving stops when")
    ran(0)
    assert "!" not in first_line("search", "x")


def test_a_program_that_cannot_work_is_told(turned_on, first_line):
    turned_on(program="/gone/python3")
    assert first_line("status") == (
        "! The automatic run cannot start, because /gone/python3 is gone. Run `auto on` again."
    )
    program = turned_on()
    assert "!" not in first_line("status")
    program.kill()
    program.wait()
    assert first_line("rooms").startswith("! The automatic run has stopped;")
    daily.put_state({**daily.state(), "pid": os.getpid()})
    assert first_line("rooms").startswith("! The automatic run has stopped;"), "its number belongs to another one now"
    turned_on()
    os.remove(daily.COPY)
    assert first_line("search", "x").startswith("! The automatic run cannot start, because " + daily.COPY)


def test_what_macos_was_told_is_told(turned_on, first_line):
    turned_on(allowed=None)
    assert first_line("rooms").startswith("! macOS is asking now") and "choose Allow" in first_line("rooms")
    turned_on(allowed=False)
    assert first_line("rooms").startswith("! macOS was told not to") and "`auto on` again" in first_line("rooms")
    assert "No run has worked since 20" in first_line("rooms"), "the user has to hear for how long"


def test_another_account_is_told(ready, run, first_line, monkeypatch):
    ready()
    monkeypatch.setattr(kakao_db, "other_account", lambda account: account == ACCOUNT)
    for args in (("search", "x"), ("rooms",), ("status",)):
        assert first_line(*args).startswith("! KakaoTalk is signed in to another account now"), args
        assert "received nothing" not in run(*args)[1], "it is signed in, and that one receives what is sent to it"

    def refused(account):
        raise Problem("macOS did not let this program read KakaoTalk's folder")

    monkeypatch.setattr(kakao_db, "other_account", refused)
    assert "!" not in first_line("status") and "Saved: " in run("status")[1], "what was saved is still told"


# ---- the code it works with ------------------------------------------------------------------------------------------


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    """An installed plugin: `plugin(version)` is what an update puts there."""
    root = tmp_path / "plugin"
    scripts = root / "skills" / "kakaotalk" / "scripts"
    shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (root / ".claude-plugin").mkdir()
    for name, value in (("HERE", scripts), ("PLUGIN", root), ("MANIFEST", root / ".claude-plugin" / "plugin.json")):
        monkeypatch.setattr(daily, name, str(value))

    def update(version, code=None):
        (root / ".claude-plugin" / "plugin.json").write_text(f'{{"name": "kakaotalk", "version": "{version}"}}')
        if code:
            with open(scripts / "archive.py", "a") as f:
                f.write(f"\n# {code}\n")
        return root

    update("0.1.9")
    return update


def used():
    """The last line of what the automatic run would load."""
    with open(os.path.join(os.path.dirname(os.path.realpath(daily.COPY)), "archive.py")) as f:
        return f.read().split("\n")[-2]


def test_the_automatic_run_keeps_its_code_until_there_is_a_new_version(turned_on, plugin, run, monkeypatch):
    monkeypatch.setattr(daily, "launchctl", lambda *args: SimpleNamespace(returncode=0))
    turned_on()
    before = used()
    assert "older code" not in run("status")[1]
    root = plugin("0.1.9", code="half-finished")
    assert "older code" in run("status")[1] and run("rooms")[0] == 0 and used() == before

    plugin("0.1.10", code="finished")
    run("search", "x")
    assert used() == "# finished" and "older code" not in run("status")[1]
    plugin("0.1.9", code="an old session still uses the version before")
    assert "older code" not in run("status")[1] and used() == "# finished"

    (root / ".git").mkdir()
    plugin("0.3.0", code="being edited")
    assert "older code" in run("status")[1] and used() == "# finished"
    daily.put_copy()
    assert used() == "# being edited" and "older code" not in run("status")[1]


def test_no_run_meets_half_a_copy(turned_on, plugin, run, monkeypatch):
    turned_on()
    before = used()
    plugin("0.2.0", code="new")
    real, files = shutil.copyfile, []

    def full(source, target):
        files.append(target)
        if len(files) > 2:
            raise OSError(28, "No space left on device")
        return real(source, target)

    with monkeypatch.context() as m:
        m.setattr(daily.shutil, "copyfile", full)
        assert run("rooms")[0] == 0 and len(files) == 3
    assert used() == before
    run("rooms")
    assert used() == "# new"
    folders = [os.path.join(daily.APP_DIR, n) for n in os.listdir(daily.APP_DIR) if n[:5] == "code-"]
    assert len(folders) == 3
    for folder in folders:
        os.utime(folder, (time.time() - 48 * HOUR,) * 2)
    daily.put_copy()
    assert len([n for n in os.listdir(daily.APP_DIR) if n[:5] == "code-"]) == 2, "the new one, the one before"
    with open(os.path.join(daily.APP_DIR, "archive.py"), "w") as f:
        f.write("raise SystemExit('not from the folder of the link')")
    done = subprocess.run([sys.executable, "-I", daily.COPY, "config"], capture_output=True, text=True)
    assert done.returncode == 0 and "Rooms: all rooms" in done.stdout, done.stderr


# ---- on and off ------------------------------------------------------------------------------------------------------


@pytest.fixture
def launchd(ready, programs, monkeypatch):
    """A launchd that starts the stand-in, which got the answer `answer` from macOS (None: not yet; "": it cannot start)."""
    ready()
    made = SimpleNamespace(asked=[], answer=True, running=None, ending=0, jobs=[], refuses="")

    def launchctl(what, *args):
        made.asked.append(what)
        if made.refuses == what:
            return SimpleNamespace(returncode=1, stdout="", stderr="Operation not permitted")
        if what == "bootout" and made.running:
            made.running.kill()
            made.running.wait()
            made.running, made.ending = None, 3  # the program takes its time
        elif what == "bootstrap":
            if made.ending:
                return SimpleNamespace(returncode=5, stdout="", stderr="Bootstrap failed: 5: Input/output error")
            with open(args[1], "rb") as f:
                made.jobs.append(plistlib.load(f))
            if made.answer != "":
                made.running = programs(allowed=made.answer)
        elif what == "print":
            made.ending = max(0, made.ending - 1)
            return SimpleNamespace(returncode=0 if made.running or made.ending else 113)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(daily, "launchctl", launchctl)
    monkeypatch.setattr(daily, "daily_program", lambda: "/usr/bin/true")
    monkeypatch.setattr(daily.time, "sleep", lambda seconds: None)
    return made


def test_turning_it_on(kakao, launchd, run, monkeypatch):
    monkeypatch.setenv("KAKAO_REST_API_KEY", "of another program")
    assert run("auto", "on", "--at", "25:00")[0] == 2 and not launchd.asked, "a mistake does not stop what is running"
    config = archive.load()
    archive.save({"account": ACCOUNT})
    assert "no rooms are chosen yet" in run("auto", "on")[2] and not launchd.asked
    archive.save(config)
    code, out, _ = run("auto", "on")
    assert code == 0 and "every day soon after 12:30" in out and os.path.islink(daily.COPY) and kakao.told == ["on"]
    (job,) = launchd.jobs
    assert job["RunAtLoad"] and job["KeepAlive"] and "StartCalendarInterval" not in job
    assert job["ExitTimeOut"] == 20, "launchd's own 5 seconds are too short to put a run away on a busy Mac"
    assert job["EnvironmentVariables"] == {
        name: os.environ[name]
        for name in os.environ
        if name.startswith(("KAKAOTALK_PLUGIN", "KAKAO_DATA", "KAKAO_MACHINE"))
    }
    assert "Automatic: on, every half hour, and a full run at login and every day soon after 12:30" in run("status")[1]

    assert run("auto", "off")[0] == 0 and not os.path.exists(daily.PLIST)
    assert "Automatic: off" in run("status")[1] and "!" not in run("status")[1]
    assert "every day soon after 12:30" in run("auto", "on")[1] and len(launchd.jobs) == 2


def test_what_macos_says_is_told_when_it_is_turned_on(kakao, launchd, run):
    code, out, _ = run("auto", "on")
    assert code == 0 and out.startswith("Automatic saving is on") and "once after each start of the Mac" in out
    assert "they have to choose Allow" in out and "Full Disk Access: /usr/bin/true (`open -R /usr/bin/true`" in out
    assert "Notifications > Script Editor" in out, "otherwise nobody hears of a problem"

    for launchd.answer, said in (
        (None, "macOS is asking now"),
        (False, "macOS was told not to"),
        ("", "did not start"),
    ):
        run("auto", "off")
        kakao.told.clear()
        code, out, _ = run("auto", "on")
        assert code == 1 and said in out and "saving is on" not in out
        assert kakao.told == (["on"] if launchd.answer is None else [])


def test_what_launchd_refuses_is_told_as_it_is(launchd, run):
    launchd.refuses = "bootstrap"
    code, _, err = run("auto", "on")
    assert code == 2 and "did not take the job" in err and not os.path.exists(daily.PLIST)
    assert "Automatic: off" in run("status")[1] and "!" not in run("status")[1]
    launchd.refuses = ""
    assert run("auto", "on")[0] == 0
    launchd.refuses = "bootout"
    for command in (("auto", "off"), ("uninstall",)):
        code, out, err = run(*command)
        assert code == 2 and not out and "still on" in err and "Operation not permitted" in err
        assert os.path.exists(daily.PLIST) and os.path.exists(daily.APP_DIR), "it goes on, and is watched"


def test_an_old_job_is_replaced(launchd, turned_on, run):
    turned_on().kill()
    with open(daily.PLIST, "wb") as f:
        plistlib.dump({"ProgramArguments": ["/usr/bin/true"], "StartCalendarInterval": {"Hour": 9, "Minute": 5}}, f)
    os.remove(daily.STATE)
    assert run("auto", "on")[0] == 0 and launchd.asked[0] == "bootout" and len(launchd.jobs) == 1
    with open(daily.PLIST, "rb") as f:
        assert "StartCalendarInterval" not in plistlib.load(f)


def test_a_program_that_works_is_not_started_anew(launchd, run):
    """After a new start macOS asks again, and the user may be far away from this Mac."""
    run("auto", "on")
    code, out, _ = run("auto", "on", "--at", "8:05")
    assert code == 0 and "every day soon after 08:05" in out and len(launchd.jobs) == 1
    assert "every day soon after 08:05" in run("auto", "on")[1], "the time stays when it is turned on again"
    assert "every day soon after 08:05" in run("status")[1] and len(launchd.jobs) == 1

    launchd.running.kill()
    launchd.running.wait()
    assert run("auto", "on")[0] == 0 and len(launchd.jobs) == 2, "it had stopped"
    launchd.answer = False
    launchd.running.kill()
    launchd.running.wait()
    assert run("auto", "on")[0] == 1 and len(launchd.jobs) == 3
    launchd.answer = True
    assert run("auto", "on")[0] == 0 and len(launchd.jobs) == 4, "macOS has to ask again when the user had refused"
    daily.put_state({**daily.state(), "started": os.path.getmtime("/usr/bin/true") - 1})
    assert run("auto", "on")[0] == 0 and len(launchd.jobs) == 5, "its program was made anew after it had started"


def test_a_sync_that_is_running_is_no_problem(kakao, launchd, run):
    with archive.only_one():
        assert run("auto", "on")[0] == 0
        code, out, err = run("sync", "--auto")
    assert code == 0 and "another sync is running" in out and not err
    assert notes() == [] and kakao.told == ["on"], "that one does the work"


def test_a_python_that_has_full_disk_access_already(launchd, run):
    archive.save({**archive.load(), "daily_python": sys.executable})
    run("auto", "on")
    assert launchd.jobs[0]["ProgramArguments"] == [sys.executable, "-I", daily.COPY, "daily"]


def test_uninstalling_leaves_only_what_was_saved(kakao, launchd, ready, run):
    kakao.media(101, 2, PNG)
    ready()
    run("sync")
    run("auto", "on")
    with open(daily.LOG, "w") as f:
        f.write("...")
    before = saved()
    code, out, _ = run("uninstall")
    assert code == 0 and f"rm -r {archive.HOME}" in out and launchd.running is None
    assert not any(os.path.exists(p) for p in (daily.PLIST, daily.APP_DIR, daily.LOG))
    assert saved() == before and len(before) == 1 and "Saved: photo 1" in run("status")[1]
    assert run("uninstall")[0] == 0, "it is no problem when there is nothing left"


# ---- one run ---------------------------------------------------------------------------------------------------------


def test_a_run_that_breaks_leaves_a_note_and_is_told(kakao, ready, run, monkeypatch):
    ready()

    def broken(**_):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as m:
        m.setattr(archive, "sync", broken)
        with pytest.raises(OSError):
            run("sync")
        assert kakao.told == [] and notes() == [], "by hand it is seen anyway"
        with pytest.raises(OSError):
            run("sync", "--auto")
    assert kakao.told == ["problem"] and notes() == ["OSError: [Errno 5] Input/output error"]
    assert "Input/output error" in run("status")[1]

    with open(os.path.join(archive.HOME, "config.json"), "w") as f:
        f.write('{"account": 12')
    code, _, err = run("sync", "--auto")
    assert code == 2 and "config.json cannot be read" in err and "run `setup`" in err
    assert kakao.told == ["problem"] * 2 and "config.json cannot be read" in notes()[-1]


def test_a_run_that_is_told_to_end_is_no_problem(kakao, ready, run, monkeypatch):
    ready()
    monkeypatch.setattr(archive, "sync", lambda **_: sys.exit(143))
    with pytest.raises(SystemExit):
        run("sync", "--auto")
    assert kakao.told == [] and notes() == []


def test_what_was_missed_is_told_once(kakao, ready, run):
    kakao.media(101, 2, PNG, ago=4 * 24 * HOUR)
    kakao.send(101, 1, "안녕")
    ready()
    for _ in range(2):
        assert run("sync", "--auto")[0] == 0
    assert kakao.told == ["missed"] and [i["status"] for i in items().values()] == ["missed"]


def test_what_was_missed_waits_when_the_user_was_told_something_else(kakao, ready, run, shown):
    kakao.media(101, 2, PNG, ago=4 * 24 * HOUR)
    kakao.send(101, 1, "안녕")
    ready()
    daily.notify("problem")

    def the_next_day():
        os.utime(os.path.join(daily.APP_DIR, "told"), (time.time() - 21 * HOUR,) * 2)
        return run("sync", "--auto")[1]

    assert "1 missed" in run("sync", "--auto")[1] and len(shown.texts) == 1
    assert "1 missed" in the_next_day() and len(shown.texts) == 2 and "1개" in shown.texts[1]
    assert "missed" not in the_next_day() and len(shown.texts) == 2


def test_messages_that_never_came_are_told_once(kakao, ready, run):
    for room in (101, 102, 105):
        for days in (19, 9):
            kakao.send(room, 1, "안녕", ago=days * 24 * HOUR)
            kakao.gap(room, ago=(days - 8) * 24 * HOUR)
            kakao.send(room, 1, "안녕", ago=(days - 7) * 24 * HOUR)
    kakao.media(101, 2, PNG, ago=4 * 24 * HOUR)
    ready()
    line = "This Mac or KakaoTalk was off, and messages of {} rooms are missing: see `status`\n"
    assert line.format(2) in run("sync", "--auto")[1] and kakao.told == ["missed"], "one thing at a time"
    run("config", "--except", "가족")
    assert line.format(1) in run("sync", "--auto")[1] and kakao.told == ["missed", "gaps"]
    assert "missing" not in run("sync", "--auto")[1] and len(kakao.told) == 2
    kakao.gap(101, ago=0)
    kakao.write()
    assert line.format(1) in run("sync")[1] and "missing" not in run("sync", "--auto")[1], "it was shown"


def test_a_gap_that_does_not_matter_is_not_told(kakao, ready, run):
    kakao.send(101, 1, "안녕", ago=9 * 24 * HOUR)
    kakao.send(102, 1, "안녕", ago=29 * 24 * HOUR)
    for room, back in ((101, 0), (102, 13 * 24)):
        kakao.gap(room, ago=(back + 1) * HOUR)
        kakao.send(room, 1, "안녕", ago=(back + 48) * HOUR)
    ready(since=kakao.now - 40 * 24 * HOUR)
    assert "messages of 1 rooms" in run("sync", "--auto")[1] and kakao.told == ["gaps"], (
        "what was sent to the other cannot be had on the phone either"
    )
    os.remove(os.path.join(archive.HOME, "archive.db"))
    ready(since=kakao.now - 47 * HOUR)  # KakaoTalk noted it later, but it all was before that
    assert "missing" not in run("sync", "--auto")[1] and len(kakao.told) == 1
    ready("none", since=kakao.now - 40 * 24 * HOUR)
    assert "missing" not in run("sync", "--auto")[1] and len(kakao.told) == 1


def test_a_kakaotalk_that_receives_nothing_is_told(kakao, ready, run):
    kakao.send(101, 1, "안녕", ago=49 * HOUR)
    ready()
    run("sync", "--auto")
    assert kakao.told == ["closed"], "it is open, but maybe the user has signed in on another computer"


def test_a_kakaotalk_that_is_not_open_is_told(kakao, ready, run, monkeypatch):
    kakao.send(101, 1, "안녕", ago=30 * HOUR)
    ready()
    run("sync", "--auto")
    assert kakao.told == [], "nobody wrote anything"
    monkeypatch.setattr(daily, "kakaotalk_runs", lambda: False)
    run("sync", "--auto")
    assert kakao.told == ["closed"]
    kakao.send(101, 1, "안녕", ago=HOUR)
    kakao.write()
    run("sync", "--auto")
    assert kakao.told == ["closed"], "it was open an hour ago"


def test_a_full_mac_and_another_account_are_told(kakao, ready, run, monkeypatch):
    kakao.media(101, 2, PNG)
    kakao.media(101, 2, PNG, ago=4 * 24 * HOUR)
    ready()
    with monkeypatch.context() as m:
        m.setattr(archive, "KEEP_FREE", 10**18)
        run("sync", "--auto")
    assert kakao.told == ["stopped"], "that one was missed can wait: more would be"
    archive.Store().told("missed")
    monkeypatch.setattr(kakao_db, "other_account", lambda account: True)
    kakao.messages = [(*m[:4], kakao.now - 72 * HOUR, *m[5:]) for m in kakao.messages]
    kakao.write()
    run("sync", "--auto")
    assert kakao.told == ["stopped", "problem"], "not that KakaoTalk receives nothing, because it does"


def test_a_run_that_could_fetch_nothing_is_told_after_a_day(kakao, ready, run, monkeypatch):
    ready()
    nothing = {
        "messages": 0,
        "kinds": {},
        "rooms": 1,
        "newest": kakao.now,
        "bytes": 0,
        "note": "nothing could be fetched",
    }
    monkeypatch.setattr(archive, "sync", lambda **_: nothing)
    ran(23)
    assert run("sync", "--auto")[0] == 1 and kakao.told == [], "it is usually the network, and only for a while"
    with archive.Store().db as db:
        db.execute("UPDATE runs SET started=started-?", (4 * HOUR,))
    assert run("sync", "--auto")[0] == 1 and kakao.told == ["problem"]


# ---- what the user is told -------------------------------------------------------------------------------------------


@pytest.fixture
def shown(monkeypatch):
    """What macOS would show; `shown.speaks` is the language of the Mac."""
    made, real = SimpleNamespace(texts=[], speaks='(\n    "ko-KR",\n    "en-KR"\n)\n'), subprocess.run

    def run(command, **how):
        if command[0] == "/usr/bin/osascript":
            made.texts.append(command[-1])
            return SimpleNamespace(returncode=0)
        if command[0] == "/usr/bin/defaults":
            return SimpleNamespace(stdout=made.speaks)
        return real(command, **how)

    monkeypatch.setattr(daily, "notify", real_notify)
    monkeypatch.setattr(daily.subprocess, "run", run)
    return made


def test_the_user_is_told_one_thing_in_20_hours(shown, monkeypatch):
    daily.notify("on")
    daily.notify("on")
    daily.notify("problem")
    daily.notify("missed", 3)
    daily.notify("problem")
    assert len(shown.texts) == 3 and "Claude에게 상태를 물어봐 주세요" in shown.texts[2]
    told = os.path.join(daily.APP_DIR, "told")
    os.utime(told, (time.time() - 21 * HOUR,) * 2)
    daily.notify("missed", 3)
    assert len(shown.texts) == 4 and "3개" in shown.texts[3] and "2주" in shown.texts[3]

    os.utime(told, (time.time() + 99 * HOUR,) * 2)
    assert daily.notify("closed") is True, "the clock of this Mac was ahead"
    assert daily.notify("closed") is False and len(shown.texts) == 5

    os.remove(told)
    shown.speaks = '(\n    "en-US"\n)\n'

    def full(path):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(daily.pathlib.Path, "touch", full)
    daily.notify("stopped")
    assert shown.texts[5] == "This Mac is low on space, so saving KakaoTalk photos has stopped."


@pytest.mark.parametrize(
    ("speaks", "words"),
    [
        (["en-US", "ko-KR"], daily.ENGLISH),
        (["ko-KR", "en-US"], daily.KOREAN),
        (["ja-JP", "ko-KR", "en-US"], daily.KOREAN),
        (["fr-FR"], daily.ENGLISH),
        (["ko"], daily.KOREAN),
        (["kok-IN"], daily.ENGLISH),
    ],
)
def test_the_language_is_the_first_of_the_two(shown, speaks, words):
    shown.speaks = "(\n" + ",\n".join(f"    {s!r}".replace("'", '"' if "-" in s else "") for s in speaks) + "\n)\n"
    assert daily.words("problem") == words["problem"]


def test_kakaotalk_is_looked_for_by_its_name(tmp_path, monkeypatch):
    real, name = subprocess.run, f"Kakao{os.getpid()}"  # the real one may be running on this Mac
    monkeypatch.setattr(daily.subprocess, "run", lambda command, **how: real([*command[:-1], name], **how))
    assert not real_kakaotalk_runs()
    os.symlink("/bin/sleep", tmp_path / name)
    with subprocess.Popen([tmp_path / name, "60"]) as running:
        assert until(real_kakaotalk_runs)
        running.kill()


def test_when_the_internet_is_there(monkeypatch):
    answers = []
    monkeypatch.setattr(
        daily.urllib.request, "build_opener", lambda: SimpleNamespace(open=lambda url, timeout: answers.pop()())
    )

    def fails(error):
        raise error

    answers[:] = [
        lambda: fails(http.client.BadStatusLine("a page to sign in to the network")),
        lambda: fails(URLError("no internet")),
        lambda: fails(HTTPError("https://www.kakao.com/", 503, "busy", None, None)),
        lambda: SimpleNamespace(close=lambda: None),
    ]
    assert [daily.online() for _ in range(4)] == [True, True, False, False]


def test_when_the_mac_was_started():
    assert MAC is False or 1_700_000_000 < daily.booted() <= time.time()


KINDS = {"problem", "stopped", "denied", "missed", "gaps", "closed", "on"}


def test_every_kind_has_words_in_both_languages():
    assert daily.KOREAN.keys() == daily.ENGLISH.keys() == KINDS
    for words in (daily.KOREAN, daily.ENGLISH):
        assert [kind for kind in words if words[kind].format(n=7) != words[kind]] == ["missed"]


# ---- the program that stays ------------------------------------------------------------------------------------------


class Enough(BaseException):
    """It never ends by itself."""


@pytest.fixture
def world(turned_on, monkeypatch):
    """Time that only passes when the program waits. `world.live("09:10", hours)` returns when a run began, "day HH:MM"."""
    turned_on().kill()
    monkeypatch.setattr(daily, "HERE", os.path.dirname(os.path.realpath(daily.COPY)))  # it works with its copy
    made = SimpleNamespace(runs=[], asleep=[], offline=[], fails=[], events={}, booted="01 00:00", newest=None)
    made.commands = []

    def at(text):
        return time.mktime(time.strptime("2026-12-" + text, "%Y-%m-%d %H:%M"))

    def label():
        return time.strftime("%d %H:%M", time.localtime(made.now))

    def sleep(seconds):
        made.now += seconds
        for begin, end in made.asleep:
            if at(begin) <= made.now < at(end):
                made.now = at(end)
        for when in [w for w in made.events if at(w) <= made.now]:
            made.events.pop(when)()
        if made.now > made.end:
            raise Enough

    def run_sync():
        made.runs.append(label())
        store = archive.Store()
        with store.db:
            store.db.execute("UPDATE items SET tries=tries+1")
            store.db.execute(
                "INSERT INTO runs(started,auto,newest,note) VALUES(?,1,?,?)",
                (int(made.now), at(made.newest) if made.newest else made.now, "x" * (label() in made.fails)),
            )

    def live(start, hours, day="01"):
        made.now = at(f"{day} {start}")
        made.end = made.now + hours * HOUR
        with pytest.raises(Enough):
            daily.cmd_daily(None)
        return made.runs

    monkeypatch.setattr(daily.time, "time", lambda: made.now)
    monkeypatch.setattr(daily.time, "sleep", sleep)
    monkeypatch.setattr(daily, "booted", lambda: at(made.booted))
    monkeypatch.setattr(daily, "online", lambda: not any(at(a) <= made.now < at(b) for a, b in made.offline))
    monkeypatch.setattr(daily, "run_sync", run_sync)
    monkeypatch.setattr(daily, "start", lambda *command: made.commands.append((label(), *command)))
    made.live, made.at = live, at
    return made


def test_it_saves_at_the_start_and_then_once_a_day(world):
    assert world.live("09:10", 52) == ["01 09:10", "01 12:40", "02 12:40", "03 12:40"]


def test_what_is_new_is_saved_every_half_hour(world, monkeypatch):
    """While KakaoTalk is closed nothing comes, and without internet nothing can be fetched."""
    world.offline = [("01 13:30", "01 14:20")]
    world.events["01 15:20"] = lambda: monkeypatch.setattr(daily, "kakaotalk_runs", lambda: False)
    assert world.live("11:10", 6) == ["01 11:10", "01 12:40"]
    assert world.commands == [(f"01 {at}", "sync", "--new") for at in ("11:40", "12:10", "13:10", "14:40", "15:10")]


def test_it_saves_at_the_start_also_when_none_is_due(world):
    world.now = world.at("01 13:00")
    daily.run_sync()  # not long ago, by hand
    assert world.live("14:00", 2)[1:] == ["01 14:00"], "nobody knows how long the Mac will be on"


def test_the_time_can_be_chosen(world):
    archive.save({**archive.load(), "at": "23:50"})
    assert world.live("09:10", 40) == ["01 09:10", "02 00:10", "03 00:10"]


def test_a_run_by_hand_counts_too(world):
    world.events["01 12:35"] = daily.run_sync
    assert world.live("09:10", 30) == ["01 09:10", "01 12:35", "02 12:40"]


def test_a_run_that_did_not_work_is_tried_again_soon(world):
    world.fails = ["01 12:40", "01 13:10"]
    assert world.live("09:10", 24) == ["01 09:10", "01 12:40", "01 13:10", "01 13:40"]


def test_without_internet_it_waits_and_then_lets_kakaotalk_go_first(world):
    world.offline = [("01 12:00", "01 15:01")]
    assert world.live("09:10", 24) == ["01 09:10", "01 15:07"], "every 5 minutes, and 2 minutes for KakaoTalk"


def test_a_run_by_hand_without_internet_is_not_the_run_of_the_day(world):
    world.offline = [("01 12:00", "01 15:01")]

    def by_hand():
        with archive.Store().db as db:
            db.execute("INSERT INTO runs(started,auto,newest,note) VALUES(?,0,?,'')", (int(world.now),) * 2)

    world.events["01 14:00"] = by_hand
    assert world.live("09:10", 24) == ["01 09:10", "01 15:07"], "what came later could not reach it"


def test_what_will_soon_be_gone_does_not_wait_for_the_next_day(world):
    """The network was away for some minutes in the middle of a run, and that run had saved something else."""
    item = {"chat_id": 1, "log_id": 1, "idx": 0, "kind": "photo", "status": "failed", "expires": 0, "tries": 0}
    archive.Store().put({**item, "sent_at": int(world.at("01 13:00")) - 2 * 24 * HOUR})
    runs = world.live("09:10", 52)
    assert runs[:9] == ["01 09:10", "01 12:40", "01 13:10", "01 13:40", "01 14:10", "01 14:40", "01 15:10", "01 15:40",
                        "01 16:10"]  # fmt: skip
    assert runs[9:] == ["02 12:40", "03 12:40"], "it was tried 9 times: that is not the network"


def test_when_the_internet_stays_away_it_is_told(world, kakao):
    os.utime(daily.PLIST, (world.at("01 09:00"),) * 2)
    world.offline = [("01 09:00", "02 13:30")]
    assert world.live("09:10", 30) == ["02 13:32"]
    # 26 hours after the last run that worked, and then every hour
    assert notes() == ["www.kakao.com cannot be reached from this Mac"] * 3 + [""] and kakao.told == ["problem"] * 3


def test_a_run_without_kakaotalk_is_made_up_for_when_it_is_opened(world, monkeypatch):
    monkeypatch.setattr(daily, "kakaotalk_runs", lambda: False)
    world.events["01 11:00"] = lambda: monkeypatch.setattr(daily, "kakaotalk_runs", lambda: True)
    assert world.live("09:10", 24) == ["01 09:10", "01 11:12", "01 12:42"], "2 minutes for it to receive what came"


def test_a_kakaotalk_that_was_signed_out_is_followed_until_messages_come(world):
    """It was open all the time. The user signs in again at 11:00, after they were told."""
    world.newest = "01 00:00"
    world.now = world.at("04 00:00")
    world.events["04 11:00"] = lambda: setattr(world, "newest", None)
    assert world.live("09:10", 24, day="04") == ["04 09:10", "04 09:42", "04 10:14", "04 10:46", "04 11:18", "04 12:48"]


def test_a_mac_that_wakes_up_does_not_wait_for_the_next_look(world):
    world.asleep = [("01 11:00", "01 20:00"), ("01 20:01", "01 22:00")]
    assert world.live("09:10", 24) == ["01 09:10", "01 22:02"], "2 minutes for KakaoTalk, without sleep in between"


def test_after_a_start_of_the_mac_kakaotalk_gets_5_minutes(world):
    world.booted = "01 09:09"
    assert world.live("09:10", 2) == ["01 09:15"]


def test_nothing_ends_it(world, kakao, monkeypatch, capsys):
    working, broken = daily.run_sync, []

    def breaks():
        broken.append(1)
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(daily, "run_sync", breaks)
    world.events["01 10:00"] = lambda: monkeypatch.setattr(daily, "run_sync", working)
    assert world.live("09:10", 2) == ["01 10:10"] and len(broken) == 2
    assert kakao.told == ["problem"] * 2 and notes()[0].startswith("OSError: ") and "OSError" in capsys.readouterr().err

    def breaks_too(kind):
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(daily, "run_sync", breaks)
    monkeypatch.setattr(daily, "notify", breaks_too)
    world.live("20:10", 2)
    assert len(broken) == 2 + 5, "not even when nobody can be told"


def test_a_full_disk_does_not_end_it_either(world, monkeypatch):
    space = os.replace

    def full(source, target):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(daily.os, "replace", full)
    monkeypatch.setattr(daily.traceback, "print_exc", lambda: full(0, 0))
    world.events["01 10:00"] = lambda: monkeypatch.setattr(daily.os, "replace", space)
    assert world.live("09:10", 2) == ["01 10:10"] and daily.state()["allowed"] is True


def test_macos_asks_before_anything_else(world, monkeypatch):
    world.booted = "01 09:09"
    real, seen = os.listdir, []

    def asking(path):
        seen.append((path, daily.state()["allowed"], len(world.runs), world.now == world.at("01 09:10")))
        return real(path)

    monkeypatch.setattr(daily.os, "listdir", asking)
    world.live("09:10", 1)
    assert seen[0] == (kakao_db.FILES, None, 0, True), "the state says that there is no answer yet"
    now = daily.state()
    assert (now["pid"], now["started"], now["allowed"], now["full_access"]) == (
        os.getpid(), world.at("01 09:10"), True, False,
    )  # fmt: skip


def test_what_macos_does_not_allow_is_told_and_nothing_is_tried(world, kakao):
    os.chmod(kakao_db.FILES, 0)  # what it looks like
    world.events["01 11:00"] = lambda: os.chmod(kakao_db.FILES, 0o700)
    try:
        assert world.live("09:10", 1) == [] and set(kakao.told) == {"denied"} and daily.state()["allowed"] is False
        assert world.live("10:20", 2) == ["01 11:20"] and daily.state()["allowed"] is True
    finally:
        os.chmod(kakao_db.FILES, 0o700)
    assert notes() == [""]


def test_new_code_is_taken_over_by_the_same_process(world, monkeypatch):
    began = []

    def execv(program, args):
        began.append((program, args, time.strftime("%H:%M", time.localtime(world.now))))
        raise Enough

    monkeypatch.setattr(daily.os, "execv", execv)
    world.events["01 09:20"] = daily.put_copy
    world.live("09:10", 24)
    assert began == [(sys.executable, [sys.executable, "-I", daily.COPY, "daily"], "09:40")]
    os.remove(daily.COPY)
    world.live("09:10", 1)
    assert len(began) == 1, "without a copy it keeps what it has"


def test_the_log_does_not_grow_without_end(ready):
    ready()
    with open(daily.LOG, "ab") as log:  # launchd holds it open like this
        for i in range(30_000):
            log.write(b"line %029d\n" % i)
        log.flush()
        daily.shorten_log()
        assert os.path.getsize(daily.LOG) == 100_000
        log.write(b"the next run\n")
    with open(daily.LOG) as f:
        lines = f.read().splitlines()
    assert lines[-2:] == ["line %029d" % 29_999, "the next run"]
    daily.shorten_log()
    assert os.path.getsize(daily.LOG) == 100_013


@pytest.fixture
def script(tmp_path, monkeypatch):
    """Another script in the place of the code: `script(text)`."""

    def put(text):
        path = tmp_path / 'a "b"' / "kakaotalk.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        monkeypatch.setattr(daily, "COPY", str(path))
        return path

    return put


TIDY = """
import signal, sys, time
signal.signal(signal.SIGTERM, lambda *_: sys.exit())
try:
    print(sys.argv[1:], sys.flags.isolated, flush=True)
    time.sleep(60)
    print("nobody told it to end", flush=True)
finally:
    time.sleep(0.3)
    print("put away", flush=True)
"""


def test_a_run_ends_with_the_program_that_started_it(script):
    path = script(TIDY)
    start = (
        f"import signal, sys; sys.path.insert(0, {str(SCRIPTS)!r}); import daily; daily.COPY = {str(path)!r};"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(143)); daily.run_sync()"
    )
    program = subprocess.Popen([sys.executable, "-c", start], stdout=subprocess.PIPE, text=True)
    assert program.stdout.readline() == "['sync', '--auto'] 1\n"
    program.send_signal(signal.SIGTERM)
    assert program.communicate(timeout=90)[0] == "put away\n" and program.returncode == 143


def test_a_run_that_ends_without_a_word_is_a_problem(ready, script):
    ready()
    script("raise SystemExit('damaged')")
    with pytest.raises(Problem, match="without a word"):
        daily.run_sync()
    script("")
    daily.run_sync()
    # one that says itself what was wrong
    script(f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import archive; archive.Store().note('x'); sys.exit(2)")
    daily.run_sync()


# ---- the program that launchd starts ---------------------------------------------------------------------------------


@pytest.fixture
def program(tmp_path):
    """The real one, but with a made-up osascript, which writes down what it should show."""
    if not MAC:
        pytest.skip("macOS only")
    told = tmp_path / "told.txt"
    (tmp_path / "osascript").write_text(f'#!/bin/sh\nfor last; do :; done\necho "$last" >> "{told}"\n')
    (tmp_path / "osascript").chmod(0o700)
    source = (SCRIPTS / "daily_run.c").read_text()

    def start(path, hours=20):
        text = source
        for old, new in (("/usr/bin/osascript", str(tmp_path / "osascript")), ("20 * 3600", str(hours * HOUR))):
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        (tmp_path / "daily_run.c").write_text(text)
        define = "-DSCRIPT=" + daily.json.dumps(str(path), ensure_ascii=False)
        command = ["cc", "-Wall", "-Wextra", "-Werror", define, "-o", tmp_path / "program", tmp_path / "daily_run.c"]
        subprocess.run(command, check=True)
        return subprocess.Popen([tmp_path / "program", "보관이 되지 않았어요"], stdout=subprocess.PIPE, text=True)

    start.told = lambda: told.read_text().splitlines() if told.exists() else []
    return start


def until(true, seconds=20):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.05)
    return true()


def test_the_program_runs_python_and_ends_with_it(program, script):
    running = program(script(TIDY))
    assert running.stdout.readline() == "['daily'] 1\n"
    running.send_signal(signal.SIGTERM)
    assert running.communicate(timeout=90)[0] == "put away\n" and running.returncode == 0 and program.told() == []


@pytest.mark.parametrize("end", ["sys.exit('damaged')", "sys.exit()", "os.kill(os.getpid(), 9)"])
def test_the_program_says_that_python_has_ended_and_stays(program, script, end):
    path = script(f"import os, sys; print('begun', flush=True); {end}")
    running = program(path)
    assert until(program.told) == ["보관이 되지 않았어요"]
    time.sleep(0.5)
    assert running.poll() is None, "a new start would make macOS ask again"
    running.send_signal(signal.SIGTERM)
    assert running.communicate(timeout=90)[0] == "begun\n" and len(program.told()) == 1
    assert program(path, hours=0).wait(20) == 0, "later it ends, and launchd starts it again"


@pytest.mark.skipif(not MAC, reason="macOS only")
def test_the_program_is_made_anew_only_when_it_has_to_be(turned_on, tmp_path, monkeypatch):
    turned_on()
    path = daily.daily_program()
    before = os.stat(path)
    daily.daily_program()
    assert os.stat(path) == before
    shown = subprocess.run(["/usr/bin/codesign", "-dv", path], capture_output=True, text=True).stderr
    assert f"Identifier={daily.LABEL}" in shown

    shutil.copytree(SCRIPTS, tmp_path / "new")
    with open(tmp_path / "new" / "daily_run.c", "a") as f:
        f.write("// changed\n")
    monkeypatch.setattr(common, "HERE", str(tmp_path / "new"))
    turned_on(full_access=True)
    daily.daily_program()
    assert os.stat(path) == before, "macOS would take the permission away, and the user would have to give it again"
    turned_on(full_access=False)
    daily.daily_program()
    assert os.stat(path).st_ino != before.st_ino
    before = os.stat(path)
    daily.daily_program()
    assert os.stat(path) == before
