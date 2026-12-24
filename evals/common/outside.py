"""What lies outside the home folder of a case: KakaoTalk's servers, launchd, the picture reader and the screen.

install.sh puts this file where Python loads it by itself (as usercustomize.py). The plugin's own code is not changed and
does not know: it asks for an address or starts a program of macOS, and the answer comes from here.
"""

import email.message
import hashlib
import io
import json
import os
import pathlib
import plistlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

HOME = pathlib.Path.home()
SERVER = HOME / "Library/Caches/talk.kakaocdn.net"
JOBS = HOME / "Library/Caches/launchd.json"
APP = HOME / ".local/share/kakaotalk/app"
run, clock = subprocess.run, time.time

# If Claude asks the real launchd after all, by its whole path, it has no job of this name.
os.environ["KAKAOTALK_PLUGIN_LABEL"] = "com.example.kakaotalk-eval"

if "DAYS_AGO" in os.environ:  # install.sh lets the plugin work on an earlier day
    time.time = lambda: clock() - 86400 * float(os.environ["DAYS_AGO"])


def server(handler, request):
    """The photos chats.py has put there, as long as their address is good."""
    headers = email.message.Message()
    found = re.search(r"/dna/\w+/(\w+)/.*[?&]expires=(\d+)", request.full_url)
    held = found and SERVER / found[1]
    if not found or not held.exists() or int(found[2]) < time.time():
        raise urllib.error.HTTPError(request.full_url, 410, "Gone", headers, io.BytesIO())
    data = held.read_bytes()
    headers["Content-Length"] = str(len(data))
    answer = urllib.request.addinfourl(io.BytesIO(data), headers, request.full_url, 200)
    answer.msg = "OK"
    return answer


def jobs(now=None):
    if now is not None:
        JOBS.write_text(json.dumps(now))
    return json.loads(JOBS.read_text()) if JOBS.exists() else {}


def launchctl(what, *args):
    """A job runs from `bootstrap` to `bootout`. Its program writes how it goes and saves once, like the real one."""
    if what == "bootstrap":
        job = plistlib.loads(pathlib.Path(args[1]).read_bytes())
        jobs({**jobs(), job["Label"]: job["ProgramArguments"]})
        allowed = "REFUSED" not in os.environ
        state = {"pid": 4242, "started": time.time(), "allowed": allowed, "full_access": False}
        (APP / "daily.json").write_text(json.dumps(state))
        if allowed:
            command = [sys.executable, APP / "kakaotalk.py", "sync", "--auto"]
            with open(APP.parent / "auto.log", "a") as log:
                subprocess.Popen(command, stdout=log, stderr=log, start_new_session=True)
        return 0, ""
    if what == "list" and not args:
        return 0, "PID\tStatus\tLabel\n" + "".join(f"4242\t0\t{name}\n" for name in jobs())
    label = args[0].split("/")[-1]
    if label not in jobs():
        return 113, ""
    if what == "bootout":
        jobs({name: program for name, program in jobs().items() if name != label})
    return 0, f"{label} = {{\n\tstate = running\n}}\n"


def picture(path):
    """What macOS reads in one of the pictures."""
    texts = json.loads((SERVER / "texts.json").read_text())
    shown = texts.get(hashlib.sha1(pathlib.Path(path).read_bytes()).hexdigest(), "")
    return json.dumps({"text": shown, "things": [] if shown else ["ocean", "sky", "sun"]}, ensure_ascii=False)


def program(command, *args, **more):
    name, *given = [os.fspath(part) for part in command]
    if name == "/bin/launchctl":
        code, text = launchctl(*given)
    elif name == "/bin/ps" and "4242" in given:
        code, text = 0, f"python3 {APP}/kakaotalk.py daily\n" if jobs() else ""
    elif os.path.basename(name).startswith("window-"):  # KakaoTalk's window: what is sent there does not arrive
        rooms = [{"title": t, "last": ""} for t in ("민수", "엄마", "솔이", "우리 가족", "마케팅팀", "태오")]
        code, text = 0, json.dumps(rooms) if given[0] == "rooms" else "done"
    elif name in ("/usr/bin/osascript", "/usr/bin/open", "/usr/bin/pgrep") or "Root" in given:  # not locked
        code, text = 0, ""
    else:
        return run(command, *args, **more)
    as_text = more.get("text") or more.get("encoding")
    return subprocess.CompletedProcess(command, code, text if as_text else text.encode(), "" if as_text else b"")


class Popen(subprocess.Popen):
    """Where the program that reads pictures is started, one starts that prints the answer."""

    def __init__(self, command, *args, **more):
        if os.path.basename(command[0]).startswith("read_media-"):
            command = ["/usr/bin/printf", "%s", picture(command[1])]
        super().__init__(command, *args, **more)


urllib.request.HTTPSHandler.https_open = server
subprocess.run, subprocess.Popen = program, Popen
