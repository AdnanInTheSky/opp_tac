"""Find a deadline in free text (English or Bangla) and return it as YYYY-MM-DD.

Only dates next to a deadline word count ("Deadline:", "closing date", "last date of submission",
"apply by", "on or before", "শেষ তারিখ" ...), so a published date is never taken for a deadline.
Numeric dates are read day-first (15/12/2026), as in Bangladesh and the UN, unless that is impossible.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
BN_MONTHS = {"জানুয়ারি": "January", "জানুয়ারী": "January", "ফেব্রুয়ারি": "February", "ফেব্রুয়ারী": "February",
             "মার্চ": "March", "এপ্রিল": "April", "মে": "May", "জুন": "June", "জুলাই": "July", "আগস্ট": "August",
             "সেপ্টেম্বর": "September", "অক্টোবর": "October", "নভেম্বর": "November", "ডিসেম্বর": "December"}

KEYWORD = (r"(?:deadline(?:\s+for\s+(?:submission|applications?))?|closing\s+date(?:\s+and\s+time)?|closing|"
           r"close\s+date|closes(?:\s+on)?|last\s+date(?:\s+(?:of|for)\s+(?:submission|application|receipt)s?)?|"
           r"submission\s+(?:deadline|date)|due\s+(?:date|on|by)|apply\s+(?:by|before)|expiry\s+date|end\s+date|"
           r"applications?\s+(?:must|should)\s+(?:be\s+)?(?:received|submitted)\s+(?:by|before)|"
           r"on\s+or\s+before|not\s+later\s+than|no\s+later\s+than|"
           r"শেষ\s*তারিখ|দাখিলের\s*শেষ\s*(?:তারিখ|সময়)|জমাদানের\s*শেষ\s*তারিখ)")
MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DATE = (rf"(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.,]*(?:of\s+)?(?P<m1>{MON})[\s\-/.,]*(?P<y1>\d{{4}}|\d{{2}})(?!\d)"
        rf"|(?P<m2>{MON})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>\d{{4}})"
        r"|(?P<y3>\d{4})[\-/.](?P<m3>\d{1,2})[\-/.](?P<d3>\d{1,2})"
        r"|(?P<a4>\d{1,2})[\-/.](?P<b4>\d{1,2})[\-/.](?P<y4>\d{4}|\d{2})(?!\d)")
FIND_RE = re.compile(rf"{KEYWORD}[^0-9A-Za-z]{{0,6}}(?:[^\n]{{0,40}}?)(?:{DATE})", re.I)
DATE_RE = re.compile(DATE, re.I)


def _year(y: str) -> int:
    n = int(y)
    return n + 2000 if n < 100 else n


def _iso(m: re.Match) -> Optional[str]:
    g = m.groupdict()
    try:
        if g.get("d1"):
            y, mo, d = _year(g["y1"]), MONTHS[g["m1"][:3].lower()], int(g["d1"])
        elif g.get("d2"):
            y, mo, d = _year(g["y2"]), MONTHS[g["m2"][:3].lower()], int(g["d2"])
        elif g.get("y3"):
            y, mo, d = int(g["y3"]), int(g["m3"]), int(g["d3"])
        else:
            a, b, y = int(g["a4"]), int(g["b4"]), _year(g["y4"])
            d, mo = (a, b) if b <= 12 else (b, a)  # day-first unless the second number cannot be a month
        if not 2000 <= y <= 2100:
            return None
        return date(y, mo, d).isoformat()
    except (ValueError, KeyError):
        return None


def to_english(text: str) -> str:
    text = (text or "").translate(BN_DIGITS)
    for bn, en in BN_MONTHS.items():
        text = text.replace(bn, en)
    return text


def parse_date(text: str) -> Optional[str]:
    """First date in `text` as YYYY-MM-DD ('18-Dec-26 12:00 PM' -> 2026-12-18)."""
    m = DATE_RE.search(to_english(text))
    return _iso(m) if m else None


def find_deadline(text: str) -> Optional[str]:
    """The first date that follows a deadline word, as YYYY-MM-DD; None when there is none."""
    t = " ".join(to_english(text).split())
    for m in FIND_RE.finditer(t):
        iso = _iso(m)
        if iso:
            return iso
    return None
