"""日期解析與範圍計算（docs/specs/0.5.0.md §1.1）。

支援無歧義的西元與民國日期；`03/04/2026` 這類月／日歧義格式除非欄位明確指定 `format`，否則視為無法解析（None）。
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, datetime, timedelta

_ISO_SEP = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")
_COMPACT_8 = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_ZH_WEST = re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?(?:[T\s].*)?$")
_ROC_ZH = re.compile(r"^(?:民國|中華民國)?(\d{1,3})年(\d{1,2})月(\d{1,2})日?(?:[T\s].*)?$")
_ROC_SEP_PREFIXED = re.compile(r"^(?:民國|中華民國)\s*(\d{1,3})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")
_ROC_SEP_3DIGIT = re.compile(r"^(\d{3})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")
_ROC_COMPACT = re.compile(r"^(\d{3})(\d{2})(\d{2})$")
_WITHIN = re.compile(r"^(\d+)\s*(day|days|week|weeks|month|months)$", re.IGNORECASE)

_TOKEN_MAP = [
    ("YYYY", "%Y"),
    ("MM", "%m"),
    ("DD", "%d"),
    ("HH", "%H"),
    ("mm", "%M"),
    ("ss", "%S"),
    ("SS", "%S"),
]


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", "" if text is None else str(text)).strip()


def to_strftime(fmt: str) -> str:
    """接受 `%Y/%m/%d` 或 `YYYY/MM/DD` 兩種格式字串。"""
    if "%" in fmt:
        return fmt
    out = fmt
    for token, directive in _TOKEN_MAP:
        out = out.replace(token, directive)
    return out


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(text: str | date | datetime | None, fmt: str | None = None) -> date | None:
    """解析日期字串。解析失敗或遇到有歧義的格式時回 None。"""
    if text is None:
        return None
    if isinstance(text, datetime):
        return text.date()
    if isinstance(text, date):
        return text
    s = _normalize(text)
    if not s:
        return None
    if fmt:
        try:
            return datetime.strptime(s, to_strftime(fmt)).date()
        except ValueError:
            return None

    m = _ISO_SEP.match(s)
    if m:
        year = int(m.group(1))
        if 1000 <= year <= 2999:
            return _safe_date(year, int(m.group(2)), int(m.group(3)))
        return None

    m = _COMPACT_8.match(s)
    if m:
        year = int(m.group(1))
        if 1000 <= year <= 2999:
            return _safe_date(year, int(m.group(2)), int(m.group(3)))
        return None

    m = _ZH_WEST.match(s)
    if m:
        year = int(m.group(1))
        if 1000 <= year <= 2999:
            return _safe_date(year, int(m.group(2)), int(m.group(3)))
        return None

    m = _ROC_ZH.match(s)
    if m:
        roc = int(m.group(1))
        if 1 <= roc < 1000:
            return _safe_date(roc + 1911, int(m.group(2)), int(m.group(3)))
        return None

    m = _ROC_SEP_PREFIXED.match(s)
    if m:
        roc = int(m.group(1))
        if 1 <= roc < 1000:
            return _safe_date(roc + 1911, int(m.group(2)), int(m.group(3)))
        return None

    m = _ROC_SEP_3DIGIT.match(s)
    if m:
        roc = int(m.group(1))
        if 100 <= roc < 1000:
            return _safe_date(roc + 1911, int(m.group(2)), int(m.group(3)))
        return None

    m = _ROC_COMPACT.match(s)
    if m:
        roc = int(m.group(1))
        if 1 <= roc < 1000:
            return _safe_date(roc + 1911, int(m.group(2)), int(m.group(3)))
        return None

    return None


def subtract_months(today: date, months: int) -> date:
    """往回推 months 個月的同一天，若該月天數較短則夾到月底。"""
    total = today.year * 12 + (today.month - 1) - months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(today.day, last_day))


def parse_within(spec: str) -> tuple[int, str] | None:
    """解析 '7 days' / '2 weeks' / '3 months'（單複數皆可）。"""
    if not isinstance(spec, str):
        return None
    m = _WITHIN.match(_normalize(spec))
    if not m:
        return None
    amount = int(m.group(1))
    if amount <= 0:
        return None
    unit = m.group(2).lower().rstrip("s")
    return amount, unit


def within_range(today: date, amount: int, unit: str) -> tuple[date, date]:
    if unit == "day":
        start = today - timedelta(days=amount)
    elif unit == "week":
        start = today - timedelta(weeks=amount)
    elif unit == "month":
        start = subtract_months(today, amount)
    else:
        raise ValueError(f"unsupported unit: {unit}")
    return start, today


def this_month_range(today: date) -> tuple[date, date]:
    start = date(today.year, today.month, 1)
    end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    return start, end


def last_month_range(today: date) -> tuple[date, date]:
    first_this = date(today.year, today.month, 1)
    end = first_this - timedelta(days=1)
    start = date(end.year, end.month, 1)
    return start, end
