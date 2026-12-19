"""文字正規化、清理步驟與型別轉換（docs/specs/0.5.0.md §1.2）。"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date
from typing import Any

from .dates import parse_date, to_strftime
from .regex_safe import safe_search

_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_DIGITS_RE = re.compile(r"\d+")
CLEAN_SIMPLE_OPS = {"trim", "digits"}
CLEAN_DICT_OPS = {"after", "before", "replace", "regex", "date"}


def normalize_text(text: Any) -> str:
    """比較用正規化：全半形一致（NFKC）、去頭尾空白、不分大小寫。"""
    if text is None:
        return ""
    return unicodedata.normalize("NFKC", str(text)).strip().casefold()


def parse_typed_number(text: Any, *, integer: bool = False) -> int | float | None:
    """明確要求轉成 number / integer 時才呼叫；`00123` 若欄位型別為 text 不會經過這裡。"""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, int):
        return text
    if isinstance(text, float):
        if not math.isfinite(text):
            return None
        if integer:
            return int(text) if text.is_integer() else None
        return text
    s = unicodedata.normalize("NFKC", str(text)).strip()
    if not s:
        return None
    s = re.sub(r"[\s,\u00a0\u202f]+", "", s)
    if not _NUMBER_RE.match(s):
        return None
    try:
        num = float(s)
    except ValueError:
        return None
    if not math.isfinite(num):
        return None
    if integer:
        if "." in s:
            return None
        return int(s)
    if "." not in s:
        return int(s)
    return num


def _apply_step(text: str, step: Any, field_name: str) -> tuple[str, bool]:
    if isinstance(step, str):
        if step == "trim":
            return text.strip(), False
        if step == "digits":
            return "".join(_DIGITS_RE.findall(text)), False
        return text, False
    if not isinstance(step, dict) or len(step) != 1:
        return text, False
    op, arg = next(iter(step.items()))
    if op == "after":
        needle = "" if arg is None else str(arg)
        idx = text.find(needle)
        if idx < 0:
            return "", True
        return text[idx + len(needle):], False
    if op == "before":
        needle = "" if arg is None else str(arg)
        idx = text.find(needle)
        if idx < 0:
            return "", True
        return text[:idx], False
    if op == "replace":
        if isinstance(arg, (list, tuple)) and len(arg) == 2:
            old, new = str(arg[0]), str(arg[1])
            return text.replace(old, new), False
        return text, False
    if op == "regex":
        pattern = "" if arg is None else str(arg)
        match = safe_search(pattern, text, rule_name=field_name or "clean.regex")
        if match is None:
            return "", True
        if match.lastindex and match.lastindex >= 1:
            return match.group(1) or "", False
        return match.group(0) or "", False
    if op == "date":
        fmt = None if arg is None else str(arg)
        if fmt:
            parsed = parse_date(text, fmt=fmt)
            if parsed is not None:
                return parsed.isoformat(), False
            parsed = parse_date(text, fmt=None)
            if parsed is None:
                return "", True
            return parsed.strftime(to_strftime(fmt)), False
        parsed = parse_date(text, fmt=None)
        if parsed is None:
            return "", True
        return parsed.isoformat(), False
    return text, False


def apply_clean(raw: Any, steps: list[Any] | None = None, field_type: str = "text",
                date_format: str | None = None, *, field_name: str = "") -> tuple[Any, bool, str | None]:
    """依序套用清理步驟再轉型。

    回傳 `(value, flagged, raw_if_flagged)`：
    - 清理步驟沒配到或轉型失敗時，`value` 為 `""`、`flagged=True`、`raw_if_flagged` 為原本的字串。
    - 原本是空白時視為空值，不算失敗（`flagged=False`）。
    """
    original = "" if raw is None else str(raw)
    text = original
    flagged = False
    for step in steps or []:
        text, failed = _apply_step(text, step, field_name)
        if failed:
            return "", True, original

    if field_type == "text" or not field_type:
        return text, flagged, original if flagged else None

    if not text.strip():
        return "", flagged, original if flagged else None

    if field_type == "number":
        num = parse_typed_number(text, integer=False)
        if num is None:
            return "", True, original
        return num, False, None

    if field_type == "integer":
        num = parse_typed_number(text, integer=True)
        if num is None:
            return "", True, original
        return num, False, None

    if field_type == "date":
        parsed = parse_date(text, fmt=date_format)
        if parsed is None:
            return "", True, original
        return parsed, False, None

    return text, flagged, original if flagged else None


def format_value_for_display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)
