"""寫新的 xlsx 檔（openpyxl）。

- 檔名：展開 {變數}、{date}（YYYYMMDD）、{time}（HHMMSS），再清掉 Windows 不允許的字元、
  控制字元與保留名稱，限制長度，補 .xlsx；同名時加「 (2)」「 (3)」，不覆蓋。
  檔案一定寫在指定的資料夾裡（檔名不能帶路徑或 ..）。
- 內容：文字儲存格去控制字元、強制文字格式（不會被當成公式）；整欄都是數字的欄寫成數字；
  標題列粗體、凍結首列、欄寬依內容（最多 60）。
日誌只記列數與欄數，不記檔名與內容。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from ..contracts.driver import Table
from ..contracts.model import Output
from . import _values

log = logging.getLogger("webrelay.outputs")

DEFAULT_NAME = "output"
DEFAULT_SHEET = "Data"
MAX_STEM = 120                 # 檔名主體的上限（Windows 路徑全長 260，留空間給資料夾）
MAX_COPIES = 999
MAX_COL_WIDTH = 60
MIN_COL_WIDTH = 8

_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
_BAD_FILE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\\x00-\x1f\x7f]")
WINDOWS_RESERVED = {"con", "prn", "aux", "nul",
                    *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


# ---------- 檔名 ----------

def expand_name(template: str, variables: dict[str, str], now: datetime) -> str:
    """展開 {名稱}。{date}、{time} 是內建的；不認得的名稱維持原樣。"""
    builtins = {"date": now.strftime("%Y%m%d"), "time": now.strftime("%H%M%S")}

    def repl(m: re.Match) -> str:
        key = m.group(1)
        if key in variables and variables[key] is not None:
            return str(variables[key])
        if key in builtins:
            return builtins[key]
        return m.group(0)

    return _PLACEHOLDER.sub(repl, template or "")


def safe_filename(name: str) -> str:
    """把展開後的名稱變成可以安全用在 Windows 的單一檔名（不含資料夾），一定以 .xlsx 結尾。"""
    name = _BAD_FILE_CHARS.sub("_", name or "").strip()
    if name.lower().endswith(".xlsx"):
        name = name[:-5]
    name = name.strip().rstrip(". ").strip()
    if not name.strip("._ "):
        name = DEFAULT_NAME
    if name.split(".")[0].strip().lower() in WINDOWS_RESERVED:
        name = "_" + name
    name = name[:MAX_STEM].rstrip(". ") or DEFAULT_NAME
    return name + ".xlsx"


def unique_path(folder: Path, filename: str) -> Path:
    """folder 裡還沒被用的路徑：同名時加「 (2)」「 (3)」…。確認結果在 folder 之內。"""
    base = folder.resolve()
    stem, suffix = filename[: -len(".xlsx")], ".xlsx"
    for n in range(1, MAX_COPIES + 1):
        candidate = base / (filename if n == 1 else f"{stem} ({n}){suffix}")
        if candidate.resolve().parent != base:
            raise ValueError("輸出檔名不能指到輸出資料夾以外的地方")
        if not candidate.exists():
            return candidate
    raise ValueError("同名的輸出檔太多了，請整理輸出資料夾或改用含 {date}、{time} 的檔名")


def safe_sheet_name(name: str | None) -> str:
    """工作表名稱：去掉 Excel 不允許的字元，最多 31 個字，不能以單引號開頭或結尾。"""
    text = _BAD_SHEET_CHARS.sub("", name or "").strip().strip("'").strip()
    text = text[:31].strip().strip("'")
    if not text or text.lower() == "history":
        return DEFAULT_SHEET if not text else text + "_"
    return text


# ---------- 內容 ----------

def _text_cell(ws, value: str, bold: bool = False) -> WriteOnlyCell:
    cell = WriteOnlyCell(ws, value=value)
    cell.data_type = "s"           # 強制當文字：= + - @ 開頭也不會變成公式
    cell.number_format = "@"
    if bold:
        cell.font = Font(bold=True)
    return cell


def build_workbook(table: Table, output: Output) -> Workbook:
    """把表格轉成記憶體裡的活頁簿（write-only，大表也省記憶體）。"""
    width = _values.table_width(table.columns, table.rows)
    cols = _values.analyze(table.rows, width)
    rows = _values.typed_rows(table.rows, cols)
    headers = [_values.clean_text(table.columns[c]) if c < len(table.columns) else "" for c in range(width)]

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(safe_sheet_name(output.sheet))

    for c in range(width):
        w = _values.display_width(headers[c]) if output.header else 0
        for row in rows:
            v = row[c]
            if v is None:
                continue
            text = f"{v:,}" if isinstance(v, (int, float)) and cols[c].grouped else str(v)
            w = max(w, _values.display_width(text))
            if w >= MAX_COL_WIDTH:
                break
        ws.column_dimensions[get_column_letter(c + 1)].width = min(MAX_COL_WIDTH, max(MIN_COL_WIDTH, w + 2))

    if output.header and width:
        ws.freeze_panes = "A2"
        ws.append([_text_cell(ws, h, bold=True) for h in headers])

    formats = [_values.number_format(col) for col in cols]
    for row in rows:
        line = []
        for c, v in enumerate(row):
            if v is None:
                line.append(None)
            elif cols[c].numeric:
                cell = WriteOnlyCell(ws, value=v)
                cell.number_format = formats[c]
                line.append(cell)
            else:
                line.append(_text_cell(ws, v))
        ws.append(line)
    return wb


def write_new(table: Table, output: Output, folder: Path, variables: dict[str, str],
              now: datetime | None = None) -> Path:
    """寫新的 xlsx 到 folder，回傳實際寫入的路徑。"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_filename(expand_name(output.filename or DEFAULT_NAME, variables or {}, now or datetime.now()))  # noqa: DTZ005  檔名用本機時間
    wb = build_workbook(table, output)
    for _ in range(5):                         # 別人剛好搶先建了同名檔：換下一個名字
        path = unique_path(folder, name)
        try:
            with open(path, "xb") as fh:
                wb.save(fh)
            break
        except FileExistsError:
            continue
    else:
        raise ValueError("無法建立輸出檔，請再試一次")
    log.info("excel new file written rows=%d cols=%d", len(table.rows),
             _values.table_width(table.columns, table.rows))
    return path
