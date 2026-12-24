"""Writes a database the way KakaoTalk for Mac stores its own (SQLCipher 3), with nothing but Python and macOS."""

import ctypes
import hashlib
import hmac
import os
import sqlite3

PAGE, RESERVE = 1024, 48  # at the end of each page: 16 bytes to start the cipher, 20 of checksum, 12 unused


def aes(key, start, text):
    """AES-256-CBC, by macOS."""
    out, moved = ctypes.create_string_buffer(len(text)), ctypes.c_size_t()
    encrypt = ctypes.CDLL(None).CCCrypt
    encrypt.argtypes = [ctypes.c_uint32] * 3 + [
        ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p,
        ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    ]  # fmt: skip
    done = encrypt(0, 0, 0, key, len(key), start, text, len(text), out, len(text), ctypes.byref(moved))
    assert done == 0 and moved.value == len(text)
    return out.raw


def write(path, passphrase, fill):
    """`fill(connection)` makes the tables; what it wrote is then encrypted in place."""
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA page_size={PAGE}")
    db.execute("PRAGMA user_version=1")  # so that there is a first page
    db.commit()
    db.close()
    with open(path, "r+b") as f:  # that page, changed to leave the end of every page free
        f.seek(20)
        f.write(bytes([RESERVE]))
        f.seek(105)
        f.write((PAGE - RESERVE).to_bytes(2, "big"))
    db = sqlite3.connect(path)
    fill(db)
    db.commit()
    db.close()

    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha1", passphrase.encode(), salt, 64000, 32)
    check = hashlib.pbkdf2_hmac("sha1", key, bytes(b ^ 0x3A for b in salt), 2, 32)
    with open(path, "r+b") as f:
        plain = f.read()
        f.seek(0)
        for at in range(0, len(plain), PAGE):
            first = 16 if at == 0 else 0  # instead of its first 16 bytes the file has the salt
            start = os.urandom(16)
            hidden = aes(key, start, plain[at + first : at + PAGE - RESERVE]) + start
            number = (at // PAGE + 1).to_bytes(4, "little")
            f.write(salt[:first] + hidden + hmac.digest(check, hidden + number, "sha1") + os.urandom(12))
