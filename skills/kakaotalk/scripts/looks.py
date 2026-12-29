"""What addresses, account numbers and phone numbers look like. Whoever sends one seldom says what it is: of the messages in
which there is an address, 5 % have the word. So a search for the word finds what looks like one as well."""

from __future__ import annotations

import re

from kakao_db import lit
from messages import EVERY, WRITTEN

COUNTED = "개|명|시|분|초|번(?![지길])|회|장|원|일|월|년|주|박|잔|병|권|대|만|천|배|%"
HOUSE = rf"(?![\d-]|{COUNTED}| (?:{COUNTED})(?![가-힣]))"  # what comes behind the number of a house: not `3개`
# For each: a sieve for SQLite, which knows only simple patterns, and what is really meant.
ADDRESS = (
    ["*[시군구읍면] *[로길동읍면리] [0-9산]*", "*[시군구읍면] *[로길][0-9]*", "*[0-9]동*[0-9]호*"],
    rf"[가-힣](?:시|군|구|읍|면) (?:\S+ )?\S*[가-힣\d]{{2}}(?:로|길) ?\d[\d-]*{HOUSE}"  # 마포구 새창로 12
    rf"|[가-힣](?:시|군|구|읍|면) (?:\S+ )?\S*[가-힣](?:동|읍|면|리) (?:산 ?)?\d+(?:-\d+)?(?:번지|{HOUSE})"
    r"|(?<!\d)\d{1,4}동 ?\d{1,4}호",
)
ACCOUNT = (
    ["*[0-9][0-9][0-9]*[0-9][0-9][0-9][0-9][0-9]*", "*[0-9][0-9][0-9]-[0-9]*-[0-9]*-[0-9]*"],
    r"(?<![\w.=/-])(?:\d{3,6}-\d{2,6}-\d{5,8}|\d{3}-\d{4}-\d{4}-\d{2}|\d{3}-\d{6}-\d{2}-\d{3})(?![\w-])"
    r"|(?:은행|뱅크|농협|신협|수협|금고|우체국|증권)\D{0,15}\d{10,14}(?!\d)",
)
PHONE = (
    ["*0[1-7]*[0-9][0-9][0-9][0-9]*", "*+82*[0-9][0-9][0-9][0-9]*"],
    # from abroad +82 stands in place of the first 0
    r"(?<![\w.=/-])(?:0|\+82[-. ]?0?)(?:1[016789][-. ]?\d{3,4}|(?:2|[3-6]\d|70)[-. )]\d{3,4})[-. ]?\d{4}(?![\w-])",
)
WORDS = {
    **dict.fromkeys(("주소", "집주소", "배송지", "address"), [ADDRESS]),
    **dict.fromkeys(("계좌", "계좌번호", "통장", "통장번호", "account", "accountnumber"), [ACCOUNT]),
    **dict.fromkeys(
        ("전화번호", "연락처", "핸드폰", "핸드폰번호", "휴대폰", "휴대폰번호", "phone", "phonenumber"), [PHONE]
    ),
    **dict.fromkeys(("번호", "number"), [ACCOUNT, PHONE]),
}


def meant(words):
    """The patterns of what is asked for with one of these words."""
    return [look for w in words for look in WORDS.get("".join(w.casefold().split()), [])]


def place(text, words):
    """Where in a text something is that looks like what these words ask for; None if nowhere."""
    found = [m.start() for _, look in meant(words) if (m := re.search(look, text))]
    return min(found, default=None)


def alike(db, words):
    """The messages in which there is something that looks like it: {(room, number), ...}."""
    sieves = [f"message GLOB {lit(sieve)}" for look in meant(words) for sieve in look[0]]
    if not sieves:
        return set()
    rows = db.query(
        f"SELECT chatId chat,logId log,message text FROM {EVERY} WHERE ({' OR '.join(sieves)}) AND {WRITTEN};"
    )
    return {(r["chat"], r["log"]) for r in rows if place(r["text"], words) is not None}
