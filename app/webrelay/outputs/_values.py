"""表格值的整理：去控制字元、判斷哪些欄是數字欄、把字串轉成數字。

驅動讀到的表格值一律是字串（畫面上看到的樣子）。寫進 Excel 前在這裡決定型別：
- 一欄裡所有非空白的值都能轉成數字，這欄就寫成數字；否則整欄都是文字。
- 數字的寫法：千分位逗號（1,234.5）、前置負號（-12）、SAP 的尾端負號（1.234- 代表 -1.234）。
- 開頭是 0 的整數（例如料號 00123）視為代碼，不轉數字，免得前面的 0 不見。
- 有效位數超過 15 位的數字（Excel 存不下）也維持文字。
新檔案（xlsx.py）與開著的活頁簿（workbook.py）共用這裡的規則，兩邊寫出來的結果一致。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# 留下 Tab、換行、歸位（儲存格內可以有），其他控制字元去掉。
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# 以這些字元開頭的文字，Excel 可能當成公式。
FORMULA_START = ("=", "+", "-", "@")

_NUMBER = re.compile(
    r"""^(?P<lead>[+-])?
        (?P<int>\d{1,3}(?:,\d{3})+|\d+)?
        (?:\.(?P<frac>\d+))?
        (?P<trail>-)?$""",
    re.VERBOSE,
)
_SPACES = re.compile(r"[\s  ]+")
MAX_DIGITS = 15


def clean_text(value: object) -> str:
    """轉成字串並去掉控制字元。"""
    return CONTROL.sub("", "" if value is None else str(value))


def parse_number(text: str) -> int | float | None:
    """把畫面上的數字字串轉成數字；不是數字回 None。"""
    s = _SPACES.sub("", text or "")
    if not s:
        return None
    m = _NUMBER.match(s)
    if not m or (m["int"] is None and m["frac"] is None):
        return None
    if m["lead"] and m["trail"]:
        return None
    whole = (m["int"] or "").replace(",", "")
    frac = m["frac"] or ""
    if len(whole) > 1 and whole.startswith("0"):
        return None                         # 00123：代碼，不是數字
    if len((whole + frac).lstrip("0")) > MAX_DIGITS:
        return None
    negative = m["lead"] == "-" or bool(m["trail"])
    if frac:
        value: int | float = float(f"{whole or '0'}.{frac}")
    else:
        value = int(whole)
    return -value if negative else value


@dataclass
class Column:
    numeric: bool = False
    decimals: int = 0          # 數字欄裡最多的小數位數
    grouped: bool = False      # 原本有千分位逗號


def analyze(rows: list[list[str]], width: int) -> list[Column]:
    """看每一欄的值，決定哪些欄是數字欄。全空白的欄當文字欄。"""
    cols: list[Column] = []
    for c in range(width):
        seen = False
        ok = True
        decimals = 0
        grouped = False
        for row in rows:
            text = clean_text(row[c]) if c < len(row) else ""
            if not text.strip():
                continue
            seen = True
            if parse_number(text) is None:
                ok = False
                break
            s = _SPACES.sub("", text)
            if "." in s:
                decimals = max(decimals, len(s.split(".", 1)[1].rstrip("-")))
            grouped = grouped or "," in s
        cols.append(Column(numeric=seen and ok, decimals=decimals, grouped=grouped))
    return cols


def number_format(col: Column) -> str:
    """數字欄的顯示格式：保留原本的千分位與小數位數。"""
    base = "#,##0" if col.grouped else "0"
    if col.decimals:
        base += "." + "0" * min(col.decimals, 10)
    return base if (col.grouped or col.decimals) else "General"


def table_width(columns: list[str], rows: list[list[str]]) -> int:
    return max([len(columns), *(len(r) for r in rows)])


def display_width(text: str) -> int:
    """估計顯示寬度：全形字算 2。多行文字取最長的一行。"""
    best = 0
    for line in text.split("\n"):
        w = sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in line)
        best = max(best, w)
    return best


def typed_rows(rows: list[list[str]], cols: list[Column]) -> list[list[object]]:
    """依欄型別轉換：數字欄給 int/float，文字欄給去掉控制字元的字串，空白給 None。"""
    out: list[list[object]] = []
    for row in rows:
        line: list[object] = []
        for c, col in enumerate(cols):
            text = clean_text(row[c]) if c < len(row) else ""
            if not text.strip():
                line.append(None)
            elif col.numeric:
                line.append(parse_number(text))
            else:
                line.append(text)
        out.append(line)
    return out
