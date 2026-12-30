"""Tiny natural-language helpers (Korean + English, no dependencies).

Turns lines like these into structured data:

    두부 1모 냉장 +1d
    계란 6개 냉장 1/5
    김치 500g 냉장 2027-01-20
    대파 한 단 냉장고 12/31
    tofu 1 pack fridge 2026-12-31
    타이머 9분 김치찌개
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

STORAGE_WORDS: dict[str, str] = {
    "냉장": "fridge",
    "냉장고": "fridge",
    "냉장실": "fridge",
    "fridge": "fridge",
    "chilled": "fridge",
    "냉동": "freezer",
    "냉동실": "freezer",
    "freezer": "freezer",
    "팬트리": "pantry",
    "실온": "pantry",
    "찬장": "pantry",
    "pantry": "pantry",
    "shelf": "pantry",
}

STORAGE_LABEL = {"fridge": "냉장", "freezer": "냉동", "pantry": "팬트리"}

# Units we accept right after a number. Longest first so "kg" beats "g".
_UNITS = [
    "kg", "ml", "pcs", "pack", "box", "공기", "조각", "박스", "포기", "마리",
    "개", "모", "g", "l", "봉", "팩", "판", "단", "컵", "줄", "망", "쪽", "장", "알", "통", "병",
]
_UNIT_ALT = "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
_QTY_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(" + _UNIT_ALT + r")(?=$|[\s,])",
    re.IGNORECASE,
)
_BARE_NUM_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(?=$|[\s,])")

_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})[-./](\d{1,2})[-./](\d{1,2})(?!\d)")
_MD_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[/.](\d{1,2})(?!\d)")
_KR_DATE_RE = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_REL_DATE_RE = re.compile(r"\+\s*(\d+)\s*(?:d|D|일)")

_KR_QTY_WORDS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}

# Words ignored when reading a timer, and prefixes stripped from an "add" line.
_ADD_PREFIXES = ("추가", "add", "넣어", "넣기", "사줘", "샀어", "샀다")


def _strip_matches(text: str, pattern: re.Pattern[str]) -> tuple[str, re.Match[str] | None]:
    m = pattern.search(text)
    if not m:
        return text, None
    return (text[: m.start()] + " " + text[m.end():]).strip(), m


def parse_expiry_token(text: str, today: date) -> tuple[str, date | None]:
    """Find one expiry expression in text, return (cleaned_text, date)."""
    work = text

    work, m = _strip_matches(work, _ISO_DATE_RE)
    if m:
        y, mo, d = (int(g) for g in m.groups())
        try:
            return work, date(y, mo, d)
        except ValueError:
            raise ValueError(f"날짜가 올바르지 않아요: {m.group(0)}")

    work, m = _strip_matches(work, _REL_DATE_RE)
    if m:
        return work, today + timedelta(days=int(m.group(1)))

    work, m = _strip_matches(work, _KR_DATE_RE)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        return work, _guess_year(today, mo, d)

    work, m = _strip_matches(work, _MD_DATE_RE)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        return work, _guess_year(today, mo, d)

    return text, None


def _guess_year(today: date, month: int, day: int) -> date:
    """Year-less dates: if the date is more than 60 days in the past, it's next year."""
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        raise ValueError(f"날짜가 올바르지 않아요: {month}/{day}")
    if (today - candidate).days > 60:
        return date(today.year + 1, month, day)
    return candidate


def parse_item_text(text: str, today: date | None = None) -> dict[str, Any]:
    """Parse one free-form 'add to pantry' line into an item dict.

    Returns keys: name, qty, unit, storage, expires (ISO date or None), note.
    """
    today = today or date.today()
    raw = (text or "").strip()
    if not raw:
        raise ValueError("빈 줄이에요. 예: '두부 1모 냉장 +1d'")

    work = raw

    # Drop a leading verb like "추가", "add".
    for prefix in _ADD_PREFIXES:
        if work.lower().startswith(prefix + " "):
            work = work[len(prefix) + 1:].strip()
            break

    # 1) expiry
    work, exp = parse_expiry_token(work, today)

    # 2) storage keyword (whole word-ish match)
    storage = "fridge"
    tokens = work.split()
    kept_tokens = []
    for tok in tokens:
        key = tok.strip(",.").lower()
        if key in STORAGE_WORDS:
            storage = STORAGE_WORDS[key]
        else:
            kept_tokens.append(tok)
    work = " ".join(kept_tokens)

    # 3) quantity + unit
    qty: float = 1.0
    unit: str = "개"
    m = _QTY_RE.search(work)
    if m:
        qty = float(m.group(1))
        unit = m.group(2)
        if unit.lower() == "l":
            unit = "L"
        work = (work[: m.start()] + " " + work[m.end():]).strip()
    else:
        # "계란 한 단" style Korean numbers
        for word, num in _KR_QTY_WORDS.items():
            pat = re.compile(r"(?<!\S)" + word + r"\s+(" + _UNIT_ALT + r")")
            mw = pat.search(work)
            if mw:
                qty = float(num)
                unit = mw.group(1)
                work = (work[: mw.start()] + " " + work[mw.end():]).strip()
                break
        if qty == 1.0 and not m:
            mb = _BARE_NUM_RE.search(work)
            if mb:
                qty = float(mb.group(1))
                work = (work[: mb.start()] + " " + work[mb.end():]).strip()

    # 4) what's left is the name
    name = re.sub(r"\s+", " ", work).strip(" ,.")
    if not name:
        raise ValueError("재료 이름을 찾지 못했어요. 예: '두부 1모 냉장 +1d'")

    return {
        "name": name,
        "qty": qty,
        "unit": unit,
        "storage": storage,
        "expires": exp.isoformat() if exp else None,
    }


_DUR_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(시간|시간반|h|hr|hour|분|m|min|초|s|sec)", re.IGNORECASE
)


def parse_duration_seconds(text: str) -> tuple[int | None, str]:
    """Extract a duration ('9분', '1시간 30분', '90s') from text.

    Returns (seconds or None, text with the duration removed).
    """
    total = 0.0
    found = False
    work = text or ""

    for m in list(_DUR_RE.finditer(work)):
        val = float(m.group(1))
        unit = m.group(2).lower()
        if unit in ("시간", "h", "hr", "hour"):
            total += val * 3600
        elif unit == "시간반":
            total += val * 3600 + 1800
        elif unit in ("분", "m", "min"):
            total += val * 60
        elif unit in ("초", "s", "sec"):
            total += val
        found = True

    if not found:
        return None, work

    cleaned = _DUR_RE.sub(" ", work)
    cleaned = re.sub(r"\b(타이머|timer|타이머 걸어|set)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-")
    return int(total), cleaned
