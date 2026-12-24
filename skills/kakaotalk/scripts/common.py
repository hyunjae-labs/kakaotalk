"""What every part needs: where the archive is, how a problem is told, the small programs, and how things are written."""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))
HOME = os.environ.get("KAKAOTALK_PLUGIN_HOME") or os.path.expanduser("~/.local/share/kakaotalk")
ISSUES = "https://github.com/hyunjae-labs/kakaotalk/issues"  # where something that only we can mend is reported


class Problem(Exception):
    """Something the user has to know or do; the text says what."""


def folder(*parts):
    """A folder of the archive that only the user can open."""
    path = HOME
    for part in ("", *parts):
        path = os.path.join(path, part) if part else path
        os.makedirs(path, exist_ok=True)
        os.chmod(path, 0o700)
    return path


def compiled(source, *flags):
    """The program made from a source file next to this one. It is made once, and again when its source has changed or
    the archive has moved to a Mac with another kind of processor."""
    path = os.path.join(HERE, source)
    with open(path, "rb") as f:
        version = hashlib.sha1(f.read() + repr((flags, os.uname().machine)).encode()).hexdigest()[:8]
    program = os.path.join(folder("app"), f"{os.path.splitext(source)[0]}-{version}")
    if not os.path.exists(program):
        if subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True).returncode:
            raise Problem("Apple's command line tools are missing: run `xcode-select --install`, then try again")
        new = f"{program}.{os.getpid()}"
        compiler = ["/usr/bin/swiftc", "-O"] if source.endswith(".swift") else ["/usr/bin/cc", "-O2"]
        made = subprocess.run([*compiler, "-o", new, path, *flags], capture_output=True, text=True, timeout=300)
        if made.returncode:
            raise Problem(f"{source} could not be compiled: {made.stderr.strip()[:300]}")
        os.replace(new, program)
    return program


BLANK = dict.fromkeys(map(ord, "\u115f\u1160\u3164\uffa0\u2800"), " ")  # they count as letters and show nothing


def one_line(text):
    """Words that other people wrote, on one line and without invisible signs: they cannot look like our own output."""
    kept = (
        c if c == "\u200d" or c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp") else ""
        for c in unicodedata.normalize("NFC", (text or "").translate(BLANK))
    )
    return " ".join("".join(kept).split())


def when(seconds, form="%Y-%m-%d %H:%M"):
    return time.strftime(form, time.localtime(seconds)) if seconds else "never"


def megabytes(size):
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"
