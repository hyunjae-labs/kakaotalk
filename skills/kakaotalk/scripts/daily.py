"""The automatic run: a program that starts at login and stays, with its own copy of this code, and what the user hears of it.

macOS lets a program read KakaoTalk's folder when the user says so, and forgets the answer when the program ends. So there
is one that stays: launchd starts it (daily_run.c). It starts `sync --auto` once a day and `sync --new` every half hour, each
in a process of its own.
"""

from __future__ import annotations

import contextlib
import datetime
import filecmp
import glob
import http.client
import json
import os
import pathlib
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request

import archive
import kakao_db
import reading
from archive import DAY
from common import HERE, HOME, Problem, compiled, folder, megabytes, when

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
MANIFEST = os.path.join(PLUGIN, ".claude-plugin", "plugin.json")
APP_DIR = os.path.join(HOME, "app")
# What the automatic run uses: a link into a copy of this folder, because a plugin's folder changes with each version.
COPY = os.path.join(APP_DIR, "kakaotalk.py")
NAME = "kakaotalk-plugin"  # its program; the name is what macOS shows when it asks
DAILY = os.path.join(APP_DIR, NAME)
STATE = os.path.join(APP_DIR, "daily.json")
LABEL = os.environ.get("KAKAOTALK_PLUGIN_LABEL") or "com.hyunjae-labs.kakaotalk"
JOB = f"gui/{os.getuid()}/{LABEL}"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
LOG = os.path.join(HOME, "auto.log")
# what can be set from outside, and has to reach the program that launchd starts
SETTINGS = (
    "KAKAOTALK_PLUGIN_HOME",
    "KAKAOTALK_PLUGIN_LABEL",
    "KAKAOTALK_PLUGIN_KEEP_FREE_GB",
    "KAKAO_DATA",
    "KAKAO_MACHINE_ID",
)
LOOK = 30 * 60  # how often the program that stays looks whether there is something to do
LATE = 26 * 3600  # without a run that worked this is a problem: a day, and a few more tries


# ---- how it is going -------------------------------------------------------------------------------------------------


def state():
    """What the program that stays says of itself (see `cmd_daily`); empty if it never started."""
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def put_state(now):
    path = os.path.join(folder("app"), os.path.basename(STATE))
    with open(path + ".new", "w") as f:
        json.dump(now, f)
    os.replace(path + ".new", path)


def alive(now):
    """Whether the program that wrote this still runs. Its number alone is not enough: it is given to others later."""
    shown = subprocess.run(["/bin/ps", "-ww", "-o", "command=", "-p", str(now.get("pid", 0))], capture_output=True)
    return shown.stdout.rstrip().endswith(os.path.basename(COPY).encode() + b" daily")


def quiet_since():
    """Since when no run has worked. What was before `auto on` does not count."""
    turned_on = os.path.getmtime(PLIST) if os.path.exists(PLIST) else 0
    return max(archive.Store().worked()["started"], turned_on if turned_on <= time.time() else 0)


def kakaotalk_runs():
    """Whether it runs, and not only for somebody else who uses this Mac."""
    mine = ["-U", str(os.getuid())]
    return not subprocess.run(["/usr/bin/pgrep", "-x", *mine, "KakaoTalk"], capture_output=True).returncode


def behind(newest):
    """Why the latest messages may not be on this Mac, or "". When the user signs in on another computer, KakaoTalk stays
    open here and receives nothing."""
    if other_account():  # what is wrong then is another thing, and it is told as such
        return ""
    if not kakaotalk_runs():
        return (
            f"KakaoTalk is not running: what was sent after {when(newest)} is not on this Mac. The user has to open it."
        )
    if newest < time.time() - 2 * DAY:
        return f"KakaoTalk has received nothing since {when(newest)}: ask the user whether it is still signed in."
    return ""


def other_account():
    try:
        return kakao_db.other_account(archive.load()["account"])
    except Problem:  # whoever opens the database next says what is in the way
        return False


def trouble():
    """Saving can stop without anyone noticing, and photos can be lost: one line if something is wrong with it."""
    wrong = what_is_wrong()
    if wrong:
        print(f"! {wrong}")


def what_is_wrong():
    if other_account():
        return "KakaoTalk is signed in to another account now, and this still reads the one before. Run `setup`."
    if not os.path.exists(PLIST):
        return ""
    with open(PLIST, "rb") as f:
        program = plistlib.load(f)["ProgramArguments"][0]
    for path in (program, COPY):
        if not os.path.exists(path):
            return f"The automatic run cannot start, because {path} is gone. Run `auto on` again."
    now = state()
    if not alive(now):
        return f"The automatic run has stopped; the reason may be at the end of {LOG}. Run `auto on` again."
    if now["allowed"] is None:
        return asking(program)
    quiet = quiet_since()
    none = f"No run has worked{f' since {when(quiet)}' if quiet else ''}"
    if not now["allowed"]:
        return f"{REFUSED} {none}."
    last = archive.Store().all("SELECT note FROM runs ORDER BY rowid DESC LIMIT 1")
    if shutil.disk_usage(HOME).free < archive.KEEP_FREE or (last and last[0]["note"].startswith("stopped")):
        return (
            f"Saving stops when less than {archive.KEEP_FREE / 1e9:.0f} GB would stay free: the user has to make room."
        )
    if quiet < time.time() - 36 * 3600:
        return f"{none}, and photos can be lost. Run `sync`, then see `status`."
    return ""


def asking(program):
    return (
        f"macOS is asking now whether {os.path.basename(program)} may access data from other apps: the user has to "
        "choose Allow. Before that, nothing is saved automatically."
    )


REFUSED = (
    "macOS was told not to let the automatic run read KakaoTalk's data, so it saves nothing. "
    "Run `auto on` again; macOS asks again, and the user has to choose Allow."
)


def automatic():
    """What `status` says about the automatic run."""
    if launchctl("print", JOB).returncode:
        print("Automatic: off")
        return
    print(f"Automatic: on, every half hour, and a full run at login and every day soon after {daily_time()}")
    if older_copy():
        print("  It has older code than this. `auto on` gives it this one.")


KOREAN = {
    "problem": "카톡 보관이 제대로 되지 않았어요. Claude에게 상태를 물어봐 주세요.",
    "stopped": "맥의 남은 공간이 부족해서 카톡 사진 보관을 멈췄어요.",
    "denied": "macOS가 허용하지 않아서 카톡을 보관하지 못해요. Claude에게 자동 보관을 다시 켜 달라고 해 주세요.",
    "missed": "카톡 사진이나 파일 {n}개를 기한 안에 저장하지 못했어요. 보낸 지 2주까지는 카카오톡 앱에서 열 수 있어요.",
    "gaps": "맥이나 카톡이 꺼져 있던 동안 온 메시지 일부가 이 맥에 없어요. 어느 방인지는 Claude에게 물어보세요. "
    "그때 온 사진은 보낸 지 2주까지 휴대폰에서 저장할 수 있어요.",
    "closed": "맥의 카카오톡에 새 메시지가 들어오지 않아요. 켜져 있고 로그인돼 있는지 봐 주세요.",
    "on": "카톡 자동 보관이 켜졌어요. 문제가 생기면 이렇게 알려 드릴게요.",
}
ENGLISH = {
    "problem": "Something in KakaoTalk could not be saved. Ask Claude for the status.",
    "stopped": "This Mac is low on space, so saving KakaoTalk photos has stopped.",
    "denied": "macOS did not allow it, so nothing in KakaoTalk is saved. Ask Claude to turn automatic saving on again.",
    "missed": "{n} KakaoTalk photos or files expired before they could be saved. The KakaoTalk app can open them until two "
    "weeks after they were sent.",
    "gaps": "Some messages from when this Mac or KakaoTalk was off are missing here: ask Claude in which rooms. Photos among "
    "them can be saved on the phone, until two weeks after they were sent.",
    "closed": "No new KakaoTalk messages reach this Mac. Please look whether KakaoTalk is open and signed in.",
    "on": "Automatic saving of KakaoTalk is on. If something goes wrong, you will hear it like this.",
}


def words(kind, n=0):
    """What the user is told, in the first language of their Mac that is one of the two."""
    speaks = subprocess.run(
        ["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True
    ).stdout
    first = re.search(r'^\s*"?(ko|en)\b', speaks, re.M)
    return (KOREAN if first and first[1] == "ko" else ENGLISH)[kind].format(n=n)


def notify(kind, n=0):
    """The automatic run has nobody to tell but the user, and tells them one thing in 20 hours at most. Returns whether
    this was told."""
    told = pathlib.Path(folder("app"), "told")  # it was last changed when the user was last told something
    if kind != "on":
        if told.exists() and 0 <= time.time() - told.stat().st_mtime < 20 * 3600:
            return False
        with contextlib.suppress(OSError):  # that there is no space left has to be told all the same
            told.touch()
    script = 'on run a\ndisplay notification (item 1 of a) with title "KakaoTalk"\nend run'
    subprocess.run(["/usr/bin/osascript", "-e", script, words(kind, n)], capture_output=True)
    return True


# ---- one run ---------------------------------------------------------------------------------------------------------


def cmd_sync(a):
    if a.auto:
        print(when(time.time(), "== %Y-%m-%d %H:%M:%S"), flush=True)
    try:
        archive.load()
        kakao_db.database_files()  # if macOS asks for permission, wait for the answer here, before keeping others out
        with archive.only_one(0 if a.auto or a.new else 60):
            done = archive.sync(auto=a.auto, say=lambda text: print(text, flush=True), new=a.new)
            code = 0 if a.new else report(done, a.auto)
            try:
                read, failed, left = reading.read_new(archive.Store())
            except (Problem, OSError, subprocess.SubprocessError) as e:
                print(f"The text in photos and files could not be read for search: {e}")
            else:
                if read or failed or left:
                    print(
                        f"{read} photos and files read for search"
                        + (f", {failed} could not be read" if failed else "")
                        + (f"; {left} are left for the next `sync`" if left else "")
                    )
            return code
    except Exception as e:
        if a.auto and "another sync" in str(e):
            print(e)  # that one does the work
            return 0
        if a.auto:
            went_wrong(e)
        raise


def went_wrong(error):
    """Nobody is there to read an error of the automatic run: the user is told, and `status` finds a note."""
    with contextlib.suppress(Exception):  # a full disk takes no note
        notify("problem")
        archive.Store().note(str(error) if isinstance(error, Problem) else f"{type(error).__name__}: {error}"[:200])


def report(done, auto):
    store = archive.Store()
    if done["messages"]:
        print(f"messages: {done['messages']:,} new or changed")
    for kind, r in done["kinds"].items():
        if r["live"]:
            print(
                f"{kind}: {r['saved']} new, {r['have']} already saved, {r['failed']} failed"
                f" (of {r['live']} that can still be fetched)"
            )
    new = sum(r["saved"] for r in done["kinds"].values())
    print(
        f"{done['rooms']} rooms, {new} saved, {megabytes(done['bytes'])}. KakaoTalk's newest message: {when(done['newest'])}"
    )
    failed = store.all(
        "SELECT error,count(*) n FROM items WHERE status='failed' AND late=0 GROUP BY 1 ORDER BY 2 DESC LIMIT 3"
    )
    for r in failed:
        print(f"  failed, tried again next time: {r['n']} x {r['error']}")
    late = store.all("SELECT error,count(*) n FROM items WHERE status='failed' AND late>0")[0]
    if late["n"]:
        print(
            f"  {late['n']} whose address has expired did not come by their key either, and are tried again: {late['error']}"
        )
    untold = store.untold()
    if untold["missed"]:
        print(
            f"{untold['missed']} missed: they expired before they could be saved. "
            "`status` shows what the KakaoTalk app still has"
        )
    if untold["gaps"]:
        print(f"This Mac or KakaoTalk was off, and messages of {untold['gaps']} rooms are missing: see `status`")
    if done["note"]:
        print(done["note"])
    store.told(*([tell(done, untold)] if auto else untold))
    sys.stdout.flush()
    return 1 if failed or done["note"] else 0


def tell(done, untold):
    """Tell the user the most important thing about a run that is over, if there is any. Returns what they were told."""
    silent = time.time() - done["newest"]
    if done["note"].startswith("stopped"):
        kind = "stopped"
    elif done["note"] and quiet_since() < time.time() - LATE:  # before that it is not worth a word: usually the network
        kind = "problem"
    elif untold["missed"]:
        kind = "missed"
    elif untold["gaps"]:
        kind = "gaps"
    elif other_account():
        kind = "problem"
    elif silent > DAY and behind(done["newest"]):
        kind = "closed"
    else:
        return ""
    return kind if notify(kind, untold.get(kind, 0)) else ""


# ---- the program that stays ------------------------------------------------------------------------------------------


def cmd_daily(a):
    """Save once at the start, and from then on whenever the chosen time has passed. This never ends by itself."""
    begun, me = {"pid": os.getpid(), "started": time.time()}, {}
    # `closed`: at the last run KakaoTalk was closed or signed out, so there is something to save when it is not any more.
    # `offline`: how often the internet was not there when a run was due
    first, closed, offline = True, False, 0
    # KakaoTalk needs time to receive what came while the Mac was off, asleep or without internet. (The minute for which a
    # closed Mac wakes up now and then is too short for that, so it does not count as the run of the day.)
    give = 300 if time.time() - booted() < 600 else 0
    while True:
        pause = LOOK
        try:
            shorten_log()
            if os.path.exists(COPY) and os.path.dirname(os.path.realpath(COPY)) != HERE:
                # there is newer code; the process stays the same one, so macOS does not ask again
                os.execv(sys.executable, [sys.executable, "-I", COPY, "daily"])
            if not me:  # macOS may ask the user next, and that takes as long as they take
                put_state({**begun, "allowed": None, "full_access": None})
            now = {**begun, "allowed": may_read(), "full_access": kakao_db.full_access()}
            if now != me:
                put_state(now)
                me = now
                print(when(time.time(), "== %Y-%m-%d %H:%M:%S"), me, flush=True)
            if not me["allowed"]:
                notify("denied")
            elif first or offline or due() or (closed and kakaotalk_runs()):
                if not online():
                    give, pause, offline = 120, 300, offline + 1
                    if offline % 12 == 0 and quiet_since() < time.time() - LATE:  # every hour
                        raise Problem("www.kakao.com cannot be reached from this Mac")
                elif give:
                    give, pause = 0, give
                else:
                    first, closed, offline = False, not kakaotalk_runs(), 0
                    run_sync()
                    closed = closed or bool(behind(archive.Store().worked()["newest"]))
                    give = 120 if closed else 0
            elif kakaotalk_runs() and online():  # or what cannot be fetched now would have to wait for the next run
                start("sync", "--new")  # if that goes wrong, the next run will say so
        except Exception as e:  # whatever it is, the next round comes
            with contextlib.suppress(OSError):  # a full disk takes no log either
                traceback.print_exc()
            went_wrong(e)
        if wait(pause):
            give = 120


def may_read():
    """Whether macOS lets this program read KakaoTalk's folder. The first time it asks the user, and this waits."""
    try:
        os.listdir(kakao_db.FILES)
    except PermissionError:
        return False
    except FileNotFoundError:
        pass  # KakaoTalk is not here: `sync` says so
    return True


def booted():
    """When the Mac was started."""
    shown = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
    return int(re.search(r"sec = (\d+)", shown)[1])


def daily_time():
    return archive.load().get("at") or "12:30"


def due():
    """Whether the chosen time has passed since the last run that worked, or something that could not be fetched then will
    be gone before the next one, or only its key is left to try. (After 9 tries it is not the network, and it has to wait like everything else.)"""
    store = archive.Store()
    failed = store.all("SELECT * FROM items WHERE status='failed' AND tries<9 AND late=0")
    if any(archive.deadline(r) < time.time() + DAY for r in failed):
        return True
    now = datetime.datetime.fromtimestamp(time.time())
    hour, minute = map(int, daily_time().split(":"))
    passed = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if passed > now:
        passed -= datetime.timedelta(days=1)
    return store.worked()["started"] < passed.timestamp()


def online():
    try:
        # a new opener each time: it knows the proxies of the network this Mac is in now, `urlopen` those of the first one
        urllib.request.build_opener().open("https://www.kakao.com/", timeout=10).close()
    except urllib.error.HTTPError:
        return True  # an answer all the same
    except (OSError, http.client.HTTPException):
        return False
    return True


def start(*command):
    """A command in a process of its own: whatever goes wrong in it, this one goes on. Returns its exit code."""
    with subprocess.Popen([sys.executable, "-I", COPY, *command]) as run:
        try:
            run.wait()
        finally:
            run.terminate()  # when this program is told to end; a run that is over does not mind
    return run.returncode


def run_sync():
    began = int(time.time())
    if start("sync", "--auto") and not archive.Store().all("SELECT 1 FROM runs WHERE started>=?", began):
        raise Problem(f"a run ended without a word: see the end of {LOG}")


def wait(seconds):
    """Returns early, and True, when the Mac has slept in the meantime: then it may be time for something."""
    for _ in range(seconds // 60):
        before = time.time()
        time.sleep(60)
        if time.time() - before > 120:
            return True
    return False


def shorten_log():
    """Keep the end of the log. launchd holds the file open, so it has to stay the same one."""
    if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
        with open(LOG, "r+b") as f:
            f.seek(-100_000, os.SEEK_END)
            end = f.read()
            f.seek(0)
            f.write(end)
            f.truncate()


# ---- its copy of the code --------------------------------------------------------------------------------------------


def code_in(folder):
    return sorted(n for n in os.listdir(folder) if n.endswith((".py", ".swift", ".c")))


def older_copy():
    """Whether the automatic run still works with older code than this."""
    copy, names = os.path.dirname(os.path.realpath(COPY)), code_in(HERE)
    return ahead() >= 0 and filecmp.cmpfiles(HERE, copy, names, shallow=False)[0] != names


def put_copy():
    """Give this code to the automatic run. The link moves only when the new folder is complete, so no run meets half of
    it. The program that stays sees the new folder when it looks the next time."""
    before = os.path.dirname(os.path.realpath(COPY))
    new = tempfile.mkdtemp(prefix="code-", dir=folder("app"))
    for name in code_in(HERE):
        shutil.copyfile(os.path.join(HERE, name), os.path.join(new, name))
    if os.path.exists(MANIFEST):
        shutil.copyfile(MANIFEST, os.path.join(new, "plugin.json"))
    link = os.path.join(new, "link")
    os.symlink(os.path.join(os.path.basename(new), "kakaotalk.py"), link)
    os.replace(link, COPY)
    for old in glob.glob(os.path.join(glob.escape(APP_DIR), "code-*")):
        # not the one before this, which a run may still be using, and not one that is being made right now
        if os.path.realpath(old) != before and os.path.getmtime(old) < time.time() - DAY:
            shutil.rmtree(old, ignore_errors=True)


def version(manifest):
    try:
        with open(manifest) as f:
            return [int(n) for n in re.findall(r"\d+", json.load(f)["version"])]
    except (OSError, ValueError, KeyError):
        return []


def ahead():
    """How far this version is ahead of the automatic run's copy: 1 a newer version, 0 the same, -1 an older one."""
    here, there = version(MANIFEST), version(os.path.join(os.path.dirname(os.path.realpath(COPY)), "plugin.json"))
    return (here > there) - (here < there)


def update_copy():
    """After an update of the plugin, the first command that is used gives the new version to the automatic run as well.
    A git checkout may be half-edited: its code gets there only by `auto on`."""
    if os.path.exists(COPY) and not os.path.exists(os.path.join(PLUGIN, ".git")) and ahead() > 0:
        try:
            put_copy()
        except OSError:
            pass  # no reason for a search to fail; `status` tells that the automatic run has older code


# ---- on and off ------------------------------------------------------------------------------------------------------


def launchctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True)


def daily_program():
    """The program launchd starts. It is made anew when its source has changed, but not if the user gave it Full Disk
    Access: macOS ties that to this very file, so they would have to give it again."""
    if os.path.exists(DAILY) and state().get("full_access"):
        return DAILY
    made = compiled("daily_run.c", "-DSCRIPT=" + json.dumps(COPY, ensure_ascii=False))
    if not os.path.exists(DAILY) or os.path.getmtime(DAILY) < os.path.getmtime(made):
        shutil.copy(made, DAILY + ".new")
        command = ["/usr/bin/codesign", "--force", "--sign", "-", "--identifier", LABEL, DAILY + ".new"]
        signed = subprocess.run(command, capture_output=True, text=True)
        if signed.returncode:
            raise Problem("the program for the automatic run could not be signed: " + signed.stderr.strip()[:300])
        os.replace(DAILY + ".new", DAILY)
    return DAILY


def runs_already(job):
    """Whether this very job runs, and was not refused. Then it is left alone: after a new start macOS would ask again."""
    now = state()
    if not (os.path.exists(PLIST) and alive(now)) or now["allowed"] is False:
        return False
    with open(PLIST, "rb") as f:
        return plistlib.load(f) == job and os.path.getmtime(job["ProgramArguments"][0]) < now["started"]


def end_job():
    """Take the job away, and wait until its program has ended (see `ExitTimeOut`)."""
    done = launchctl("bootout", JOB)
    for _ in range(60):
        if launchctl("print", JOB).returncode:
            break
        time.sleep(0.5)
    else:  # without its file nobody would watch it any more
        raise Problem(
            "launchd did not end the automatic run (from a sandbox it never does), so it is still on and nothing was "
            f"deleted: {done.stderr.strip()}"
        )
    with contextlib.suppress(FileNotFoundError):
        os.remove(PLIST)


def cmd_auto(a):
    if a.what == "off":
        end_job()
        print("Automatic saving is off. What was saved stays.")
        return 0
    config = archive.load()
    if "rooms" not in config:
        raise Problem("no rooms are chosen yet: `config` prints what to ask the user")
    at = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", a.at or daily_time())
    if not at:
        raise Problem("--at takes a time like 12:30")
    put_copy()
    # config.json may name a Python that already has Full Disk Access; then nothing new has to be allowed
    own = config.get("daily_python")
    program = [own, "-I", COPY, "daily"] if own and os.path.exists(own) else [daily_program(), words("problem")]
    archive.save({**config, "at": f"{int(at[1]):02}:{at[2]}"})
    job = {
        "Label": LABEL,
        "ProgramArguments": program,
        "EnvironmentVariables": {name: os.environ[name] for name in SETTINGS if name in os.environ},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 600,  # if it cannot even begin, not again and again
        "ExitTimeOut": 20,  # seconds in which a run that is going on can put its things away
        "ProcessType": "Background",
        "StandardOutPath": LOG,
        "StandardErrorPath": LOG,
    }
    if not runs_already(job):
        end_job()
        with contextlib.suppress(FileNotFoundError):
            os.remove(STATE)
        os.makedirs(os.path.dirname(PLIST), exist_ok=True)
        with open(PLIST, "wb") as f:
            plistlib.dump(job, f)
        done = launchctl("bootstrap", f"gui/{os.getuid()}", PLIST)
        if done.returncode:
            os.remove(PLIST)  # or it would count as on, and launchd would start it at the next login
            raise Problem(f"launchd did not take the job (from a sandbox it never does): {done.stderr.strip()}")
    for _ in range(120):  # until it is known what macOS says
        now = state()
        if now.get("allowed") is not None:
            break
        time.sleep(0.5)
    if not alive(now):
        print(f"The automatic run did not start; the reason may be at the end of {LOG}")
        return 1
    if now["allowed"] is False:
        print(REFUSED)
        return 1
    notify("on")
    if now["allowed"]:
        print(
            "Automatic saving is on: a small program stays on this Mac. Every half hour while KakaoTalk is running, it "
            "copies the messages, photos and files that are new into a folder here, before they are gone. Now, after every "
            f"login, and every day soon after {daily_time()} (if the Mac is asleep or offline then, as soon as it can), it "
            "also tries again what could not be saved. It does not use Claude. `status` tells how it goes."
        )
    else:
        print(asking(program[0]))
    print(
        "The user should see a notification now; if anything goes wrong they are told in this way. If they see none, it "
        "has to be allowed in System Settings > Notifications > Script Editor."
    )
    if not now["full_access"]:
        print(
            f"Tell the user: once after each start of the Mac, macOS asks whether {os.path.basename(program[0])} may "
            "access data from other apps, and they have to choose Allow. If they would rather not be asked, they can drag "
            f"the program into the list in System Settings > Privacy & Security > Full Disk Access: {program[0]} "
            f"(`open -R {shlex.quote(program[0])}` shows it in Finder)."
        )
    return 0 if now["allowed"] else 1


def cmd_uninstall(a):
    end_job()
    if os.path.exists(APP_DIR):
        shutil.rmtree(APP_DIR)
    with contextlib.suppress(FileNotFoundError):
        os.remove(LOG)
    print(
        "Automatic saving is off, and its program, its copy of the code and its log are deleted. "
        f"(If System Settings still lists {NAME} under Full Disk Access, the user can remove it there.) "
        "Now the plugin itself can be removed.\n"
        f"All photos, files and messages that were saved stay in {HOME} (the messages are in archive.db). "
        f"To delete all of that too: rm -r {shlex.quote(HOME)}"
    )
