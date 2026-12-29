"""Reads the text in saved photos and files, so that `search` finds it. All of it happens on this Mac.

A photo also gets the English names macOS has for what it shows (pizza, dress, snow ...). The names it gives are mostly
right, but about half of the photos get none that helps: a passport or an earring, for example.
"""

from __future__ import annotations

import codecs
import contextlib
import ctypes
import json
import os
import re
import subprocess
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import archive
from common import compiled

MOST = 20_000  # characters of one file
MEMORY = 10**9  # bytes to open one file with: somebody can make a small one that takes many times as much
ENOUGH = (
    3600  # seconds of reading in one run: nothing is saved meanwhile, and somebody can send thousands of slow files
)
PLAIN = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".srt"}
RICH = {".doc", ".docx", ".rtf", ".odt", ".html", ".htm", ".webarchive"}  # what macOS's textutil opens
# names that are on most pictures and would bury what was said: a search for "document" is about the word
COMMON = {
    "adult", "document", "material", "people", "printed_page", "screenshot", "structure", "textile", "wood_processed",
}  # fmt: skip


def reader():
    """The program that reads photos and PDFs."""
    return compiled("read_media.swift")


def decode(raw):
    """Text from a plain file: UTF-8, UTF-16, or the older Korean encoding. The end may be cut in mid-letter."""
    codings = ["utf-16"] if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else ["utf-8-sig", "cp949"]
    for coding in codings:
        try:
            return codecs.getincrementaldecoder(coding)().decode(raw)
        except UnicodeDecodeError:
            continue
    raise ValueError("the text is in an unknown encoding")


def memory(pid):
    """How many bytes of memory a program takes now, as Activity Monitor counts it."""
    facts = (ctypes.c_uint64 * 64)()  # struct rusage_info_v0: 16 bytes of something else, then numbers
    ctypes.CDLL(None).proc_pid_rusage(pid, 0, facts)
    return facts[9]  # ri_phys_footprint


def output(command, seconds):
    """What a program prints that opens a file somebody sent, and what it complains of."""
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as program:
        for _ in range(seconds * 10):
            with contextlib.suppress(subprocess.TimeoutExpired):
                said, complaint = program.communicate(timeout=0.1)
                return said, complaint.decode(errors="replace").strip(), program.returncode
            if memory(program.pid) > MEMORY:
                break
        program.kill()
    raise ValueError("it takes too much time or memory")


def read(program, path, kind):
    """The text and the names of things in one saved item, or None if its format is not one that can be read."""
    end = os.path.splitext(path)[1].lower()
    if kind == "photo" or end == ".pdf":
        said, complaint, code = output([program, path], 300)
        if code:
            raise ValueError(complaint or f"it ended with {code}")
        found = json.loads(said)
        return found["text"], " ".join(t for t in found["things"] if t not in COMMON)
    if end in PLAIN:
        with open(path, "rb") as f:
            return decode(f.read(4 * MOST))[:MOST], ""
    if end in RICH:
        command = ["/usr/bin/textutil", "-convert", "txt", "-stdout", "-noload", "-encoding", "UTF-8", path]
        said, complaint, _ = output(command, 180)
        if complaint and not said:  # its exit code is 0 all the same
            raise ValueError(complaint)
        return said.decode(errors="replace")[:MOST], ""
    return None


def forget(store):
    """When the user has deleted a saved file, the text that was read from it goes too."""
    read = store.all("SELECT chat_id,log_id,idx,path FROM texts LEFT JOIN items USING(chat_id,log_id,idx)")
    gone = [r[:3] for r in read if not (r["path"] and os.path.exists(os.path.join(archive.HOME, r["path"])))]
    with store.db:
        store.db.executemany("DELETE FROM texts WHERE chat_id=? AND log_id=? AND idx=?", gone)


def read_new(store, workers=3):
    """Read what was saved but not read yet, open chats last. Returns how many were read, how many could not be, and how
    many are left for the next run."""
    forget(store)
    todo = store.all(
        "SELECT i.chat_id,i.log_id,i.idx,i.kind,i.path,coalesce(t.tries,0) tries FROM items i "
        "LEFT JOIN texts t USING(chat_id,log_id,idx) WHERE i.status='saved' AND i.kind IN ('photo','file') "
        "AND (t.tries IS NULL OR (t.error!='' AND t.tries<3)) ORDER BY i.room_kind='open',i.sent_at DESC"
    )
    todo = [r for r in todo if os.path.exists(os.path.join(archive.HOME, r["path"]))]
    if not todo:
        return 0, 0, 0
    program, end = reader(), time.time() + ENOUGH

    def work(r):
        if time.time() > end:
            return None
        try:
            return r, read(program, os.path.join(archive.HOME, r["path"]), r["kind"]) or ("", ""), ""
        except Exception as e:
            return r, ("", ""), f"{type(e).__name__}: {e}"[:200]

    good, bad = 0, 0
    pool = ThreadPoolExecutor(workers)
    try:
        for r, (text, things), error in filter(None, pool.map(work, todo)):
            good, bad = good + (not error), bad + bool(error)
            with store.db:
                store.db.execute(
                    "INSERT OR REPLACE INTO texts(chat_id,log_id,idx,text,things,error,tries) VALUES(?,?,?,?,?,?,?)",
                    (r["chat_id"], r["log_id"], r["idx"], text, things, error, r["tries"] + 1),
                )
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return good, bad, len(todo) - good - bad


# ---- finding ---------------------------------------------------------------------------------------------------------


def folded(text):
    return unicodedata.normalize("NFC", text).casefold()


class Texts:
    """What was read, ready to be searched."""

    def __init__(self, store):
        self.rows, self.alike = {}, {}  # alike: which messages fit a word although nobody wrote it (see looks.py)
        for r in store.all("SELECT * FROM texts WHERE text!='' OR things!=''"):
            text = unicodedata.normalize("NFC", " ".join(r["text"].split()))
            things = r["things"].split()  # macOS writes `ice_cream`
            names = {*re.split(r"[ _]", r["things"]), *things, *(t.replace("_", " ") for t in things)}
            self.rows[r["chat_id"], r["log_id"], r["idx"]] = (text, text.casefold(), names)

    def where(self, key, words):
        """Where one of the words is: (place in the text, "") or (-1, the name of a thing in the photo), or None."""
        _, low, names = self.rows.get(key, ("", "", ()))
        for word in map(folded, words):
            if word in low:
                return low.index(word), ""
            if word in names:  # the whole name: `art` is not in `cart`
                return -1, word
            # a line break or a misread space can split a long word; for a short one this would find too much
            word = word.replace(" ", "")
            if len(word) >= 4 and word in low.replace(" ", ""):
                letters = [i for i, c in enumerate(low) if c != " "]
                return letters[low.replace(" ", "").index(word)], ""
        return None

    def messages(self, words):
        """The messages that have one of these words in their photos or files, or what it asks for."""
        return sorted({key[:2] for key in self.rows if self.where(key, words)} | self.alike.get(tuple(words), set()))
