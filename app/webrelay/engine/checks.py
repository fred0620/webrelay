"""檢查點規則的比對：純函式，不碰驅動。

呼叫端提供讀值的函式（讀欄位、讀表格、元素在不在），這裡只負責把規則算成「對／錯＋實際值」。
規則種類：count（筆數）、sum（某欄合計）、exists（存在）、equals（等於）、columns（欄位都在）、
not_empty（不能空）。值可以含 {變數}，由呼叫端先展開。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..contracts.driver import Table
from ..contracts.model import Rule
from .util import parse_number

OPS = {
    ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b, ">": lambda a, b: a > b, "<": lambda a, b: a < b,
}
DEFAULT_OP = {"count": ">=", "sum": "==", "equals": "=="}


@dataclass
class Reader:
    """取值的方法：依元素名稱讀。table(name) 回 Table；value(name) 回字串；exists(name) 回 bool。
    is_table(name) 說這個元素是不是表格。file_columns() 回最近下載檔案的欄名（沒有時 None）。"""
    table: Callable[[str], Table]
    value: Callable[[str], str]
    exists: Callable[[str], bool]
    is_table: Callable[[str], bool]
    file_columns: Callable[[], list[str] | None] = lambda: None


@dataclass
class Result:
    label: str
    ok: bool
    actual: str


def compare(actual, op: str, expected: str | None) -> bool:
    fn = OPS.get(op or "==", OPS["=="])
    a, b = parse_number(actual), parse_number(expected)
    if a is not None and b is not None:
        return fn(a, b)
    if op in ("==", "!="):
        return fn(str(actual).strip(), str(expected or "").strip())
    return False


def describe(rule: Rule) -> str:
    if rule.label:
        return rule.label
    what = rule.element or "下載的檔案"
    op = rule.op or DEFAULT_OP.get(rule.kind, "==")
    return {
        "count": f"{what} 筆數 {op} {rule.value}",
        "sum": f"{what} 的「{rule.column}」合計 {op} {rule.value}",
        "exists": f"{what} 存在",
        "not_empty": f"{what} 不能空",
        "equals": f"{what} {op} {rule.value}",
        "columns": f"{what} 有欄位：{'、'.join(rule.columns)}",
    }.get(rule.kind, what)


def _fmt(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


def evaluate(rule: Rule, reader: Reader) -> Result:
    """算一條規則。讀不到值時算「不通過」，實際值寫「讀不到」。"""
    label = describe(rule)
    op = rule.op or DEFAULT_OP.get(rule.kind, "==")
    name = rule.element
    try:
        if rule.kind == "exists":
            ok = bool(name) and reader.exists(name)
            return Result(label, ok, "有" if ok else "沒有")
        if rule.kind == "columns":
            cols = reader.table(name).columns if name else reader.file_columns()
            if cols is None:
                return Result(label, False, "讀不到")
            missing = [c for c in rule.columns if c not in cols]
            return Result(label, not missing, "缺 " + "、".join(missing) if missing else "都有")
        if rule.kind == "count":
            if reader.is_table(name):
                count = len(reader.table(name).rows)
            else:
                count = parse_number(reader.value(name))
                if count is None:
                    return Result(label, False, "不是數字")
            return Result(label, compare(count, op, rule.value), _fmt(count))
        if rule.kind == "sum":
            table = reader.table(name)
            if rule.column not in table.columns:
                return Result(label, False, "沒有這個欄位")
            i = table.columns.index(rule.column)
            total = sum(parse_number(r[i]) or 0 for r in table.rows if i < len(r))
            return Result(label, compare(total, op, rule.value), _fmt(total))
        if rule.kind == "not_empty":
            if reader.is_table(name):
                n = len(reader.table(name).rows)
                return Result(label, n > 0, _fmt(n))
            value = reader.value(name)
            return Result(label, bool(str(value).strip()), str(value))
        if rule.kind == "equals":
            value = reader.value(name)
            return Result(label, compare(value, op, rule.value), str(value))
    except Exception:
        return Result(label, False, "讀不到")
    return Result(label, False, "不認得的規則")


def csv_columns(path) -> list[str] | None:
    """下載的文字檔（CSV、TSV）第一列的欄名；不是文字檔回 None。"""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            first = fh.readline().rstrip("\r\n")
    except (OSError, UnicodeDecodeError):
        return None
    sep = "\t" if "\t" in first else ","
    return [c.strip().strip('"') for c in first.split(sep)]
