"""寫到開著的 Excel 活頁簿的邏輯（純 Python，不碰 COM，可以在任何平台測試）。

真正的 Excel 由 _excel_com.py 包成下面的 SheetLike 介面；這裡只負責算：
- append：從起始儲存格那一欄往下找最後一個有值的列，接在下一列。
  起始儲存格以下（同一欄）是空的，且 output.header 為 True 時才寫標題列。
- clear：要清的範圍是「起始儲存格」到「已用範圍的右下角」，只清內容（格式保留），再從起始儲存格寫。
- 寫入一次給整個二維陣列，不逐格寫；不存檔（讓使用者自己存）。
文字值前面加單引號（Excel 的文字前綴），開頭是 = + - @ 或看起來像數字、日期的文字都維持原樣，
不會被 Excel 當成公式或自動轉型；數字欄（整欄都能轉數字）寫成數字。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Protocol

from openpyxl.utils import column_index_from_string, get_column_letter

from ..contracts.driver import Table
from ..contracts.model import Output
from ..contracts.ports import ClearPlan
from . import _values
from ..contracts.errors import UserError

log = logging.getLogger("webrelay.outputs")

MAX_ROWS = 1_048_576
MAX_COLS = 16_384
_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d{1,7})$")


@dataclass
class UsedRange:
    """工作表的已用範圍（1 起算的列與欄）。"""
    first_row: int
    first_col: int
    last_row: int
    last_col: int


class SheetLike(Protocol):
    """一張工作表需要提供的操作。"""

    def read_used_range(self) -> UsedRange | None:
        """已用範圍；整張空白回 None。"""

    def last_row(self, col: int) -> int:
        """這一欄最後一個有值的列號；整欄空白回 0。"""

    def clear_contents(self, range_a1: str) -> None:
        """只清內容，保留格式。"""

    def write(self, range_a1: str, values: list[list[object]]) -> None:
        """一次寫入整個二維陣列。"""


# ---------- 儲存格位址 ----------

def parse_cell(cell: str | None) -> tuple[int, int]:
    """'B3' → (列 3, 欄 2)。空的當 A1。"""
    text = (cell or "A1").strip()
    m = _CELL.match(text)
    if not m:
        raise UserError("起始儲存格的格式不對，請用像 A1、B3 這樣的寫法")
    col = column_index_from_string(m.group(1).upper())
    row = int(m.group(2))
    if not (1 <= row <= MAX_ROWS and 1 <= col <= MAX_COLS):
        raise UserError("起始儲存格超出 Excel 的範圍")
    return row, col


def a1(row: int, col: int) -> str:
    return f"{get_column_letter(col)}{row}"


def a1_range(row1: int, col1: int, row2: int, col2: int) -> str:
    return f"{a1(row1, col1)}:{a1(row2, col2)}"


# ---------- 值 ----------

def _excel_text(value: str) -> str:
    """文字前加單引號：Excel 會把它當成文字前綴，不會算公式或轉成數字、日期。"""
    return "'" + value


def to_values(table: Table, header: bool) -> list[list[object]]:
    """表格 → 要寫進 Excel 的二維陣列（含或不含標題列），每列一樣寬。"""
    width = _values.table_width(table.columns, table.rows)
    cols = _values.analyze(table.rows, width)
    out: list[list[object]] = []
    if header and width:
        headers = [_values.clean_text(table.columns[c]) if c < len(table.columns) else ""
                   for c in range(width)]
        out.append([_excel_text(h) if h else None for h in headers])
    for row in _values.typed_rows(table.rows, cols):
        out.append([_excel_text(v) if isinstance(v, str) else v for v in row])
    return out


# ---------- 計算 ----------

def plan_clear(sheet: SheetLike, output: Output, workbook: str, sheet_name: str) -> ClearPlan:
    """write=clear 時會清掉的範圍：起始儲存格到已用範圍的右下角。沒有東西要清時 range=None。"""
    row, col = parse_cell(output.cell)
    used = sheet.read_used_range()
    if used is None or used.last_row < row or used.last_col < col:
        return ClearPlan(workbook=workbook, sheet=sheet_name, range=None, rows=0)
    return ClearPlan(workbook=workbook, sheet=sheet_name,
                     range=a1_range(row, col, used.last_row, used.last_col),
                     rows=used.last_row - row + 1)


def append_start(sheet: SheetLike, output: Output) -> tuple[int, bool]:
    """append 的起始列，以及要不要寫標題列。"""
    row, col = parse_cell(output.cell)
    last = sheet.last_row(col)
    if last < row:
        return row, bool(output.header)
    return last + 1, False


def write(sheet: SheetLike, table: Table, output: Output) -> str:
    """依 output.write 寫入，回傳寫入範圍（A1 表示法）；沒有東西可寫時回空字串。"""
    row, col = parse_cell(output.cell)
    if output.write == "clear":
        plan = plan_clear(sheet, output, "", "")
        if plan.range:
            sheet.clear_contents(plan.range)
        start, header = row, bool(output.header)
    else:
        start, header = append_start(sheet, output)

    values = to_values(table, header)
    if not values or not values[0]:
        log.info("excel open workbook: nothing to write mode=%s", output.write)
        return ""
    height, width = len(values), len(values[0])
    if start + height - 1 > MAX_ROWS:
        raise UserError("資料超過 Excel 工作表的列數上限")
    if col + width - 1 > MAX_COLS:
        raise UserError("資料超過 Excel 工作表的欄數上限")
    target = a1_range(start, col, start + height - 1, col + width - 1)
    sheet.write(target, values)
    log.info("excel open workbook written mode=%s rows=%d cols=%d header=%s",
             output.write, len(table.rows), width, header)
    return target
