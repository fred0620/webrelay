"""解析從 Excel 複製貼上的多列資料（TSV），並檢查每列的值。

Excel 複製出來的格式：欄用 Tab 分隔、列用換行（\\r\\n）分隔；儲存格裡有換行、Tab 或引號時
整格用雙引號包住，裡面的引號寫成兩個。第一列是標題。尾端空列與完全空白的列會略過。

parse_paste 回傳 {columns, rows: [{欄名: 值}], errors: [{row, column, message}]}。
row 是資料列的序號（1＝標題下第一列，對應 rows[0]）；0 代表整份資料的問題（標題、列數）。
訊息只說哪裡不對，不含貼上的值。
"""
from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path
from datetime import datetime

from ..contracts.model import Variable
from ..logs import log
from ..contracts.errors import UserError

MAX_ROWS = 5000
MAX_CHARS = 5_000_000
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d")


def _error(row: int, column: str, message: str) -> dict:
    return {"row": row, "column": column, "message": message}


def _result(columns: list[str], rows: list[dict], errors: list[dict]) -> dict:
    return {"columns": columns, "rows": rows, "errors": errors}


def parse_paste(text: str, columns: list[str] | None = None,
                variables: list[Variable] | None = None) -> dict:
    if not isinstance(text, str) or not text.strip():
        return _result([], [], [_error(0, "", "沒有貼上任何資料")])
    if len(text) > MAX_CHARS:
        return _result([], [], [_error(0, "", "貼上的資料太大，請分批貼")])
    text = text.lstrip("﻿")

    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", quotechar='"')
    try:
        lines = [row for row in reader if any(cell.strip() for cell in row)]
    except csv.Error:
        return _result([], [], [_error(0, "", "資料格式看不懂，請從 Excel 直接複製再貼一次")])
    if not lines:
        return _result([], [], [_error(0, "", "沒有貼上任何資料")])

    header = [h.strip() for h in lines[0]]
    while header and not header[-1]:
        header.pop()
    errors: list[dict] = []
    for i, name in enumerate(header, 1):
        if not name:
            errors.append(_error(0, "", f"第 {i} 欄沒有標題"))
    dupes = sorted({h for h in header if h and header.count(h) > 1})
    for name in dupes:
        errors.append(_error(0, name, f"標題「{name}」重複了"))
    for name in columns or []:
        if name not in header:
            errors.append(_error(0, name, f"貼上的資料缺少「{name}」欄"))

    body = lines[1:]
    if len(body) > MAX_ROWS:
        errors.append(_error(0, "", f"最多 {MAX_ROWS} 列，這次貼了 {len(body)} 列，請分批執行"))
        log.info("貼上資料超過上限 rows=%d", len(body))
        return _result(header, [], errors)
    if not body:
        errors.append(_error(0, "", "只有標題，沒有資料列"))

    rows: list[dict] = []
    for n, cells in enumerate(body, 1):
        extra = [c for c in cells[len(header):] if c.strip()]
        if extra:
            errors.append(_error(n, "", "這一列的欄數比標題多"))
        row = {}
        for i, name in enumerate(header):
            if name:
                row[name] = cells[i].strip() if i < len(cells) else ""
        rows.append(row)

    if variables:
        present = [v for v in variables if v.name in header]
        errors.extend(validate_rows(rows, present))
    log.info("解析貼上資料 rows=%d columns=%d errors=%d", len(rows), len(header), len(errors))
    return _result(header, rows, errors)


def _is_number(value: str) -> bool:
    try:
        return math.isfinite(float(value.replace(",", "").replace("，", "")))
    except ValueError:
        return False


def _is_date(value: str) -> bool:
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(value, fmt)
            return True
        except ValueError:
            continue
    return False


def validate_rows(rows: list[dict], variables: list[Variable]) -> list[dict]:
    """依變數設定檢查每列（必填、格式、數字、日期、下拉選項）。表單的單列也用這個。"""
    errors: list[dict] = []
    for n, row in enumerate(rows, 1):
        for var in variables:
            raw = row.get(var.name)
            value = "" if raw is None else str(raw).strip()
            label = var.label or var.name
            if not value:
                if var.required:
                    errors.append(_error(n, var.name, f"「{label}」必填"))
                continue
            if var.type == "number" and not _is_number(value):
                errors.append(_error(n, var.name, f"「{label}」要是數字"))
                continue
            if var.type == "date" and not _is_date(value):
                errors.append(_error(n, var.name, f"「{label}」要是日期，例如 2026-12-16"))
                continue
            if var.type == "choice" and var.options and value not in var.options:
                errors.append(_error(n, var.name, f"「{label}」要從選項裡選"))
                continue
            if var.pattern:   # number／date 也檢查格式（Gemini #13）
                try:
                    ok = re.fullmatch(var.pattern, value) is not None
                except re.error:
                    ok = True   # 格式設定本身有錯，存檔驗證會擋；這裡不怪使用者的值
                if not ok:
                    hint = f"（{var.hint}）" if var.hint else ""
                    errors.append(_error(n, var.name, f"「{label}」格式不對{hint}"))
    return errors


def read_excel_rows(workspace: Path, relative: str, sheet: str | None = None, header_row: int = 1,
                    limit: int = MAX_ROWS) -> list[dict[str, str]]:
    """讀 workspace 裡的 xlsx，第 header_row 列是標題，回每一列 {欄名: 文字}。

    路徑只能在 workspace 裡（擋 .. 與絕對路徑）；檔案不在、格式不對、超過上限時丟 ValueError（白話）。
    """
    from openpyxl import load_workbook

    base = Path(workspace).resolve()
    target = (base / str(relative or "").strip().replace("\\", "/")).resolve()
    if base not in target.parents or target.suffix.lower() not in (".xlsx", ".xlsm"):
        raise UserError("Excel 檔要放在 workspace 資料夾裡，而且是 .xlsx")
    if not target.is_file():
        raise UserError("找不到流程設定的 Excel 檔，請確認它還在 workspace 裡")
    try:
        book = load_workbook(target, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 壞檔或被鎖住
        raise UserError("Excel 檔打不開，請確認檔案沒有損壞、也沒有被設密碼") from None
    try:
        if sheet and sheet not in book.sheetnames:
            raise UserError("Excel 檔裡找不到流程設定的工作表")
        ws = book[sheet] if sheet else book.active
        header: list[str] = []
        rows: list[dict[str, str]] = []
        for index, values in enumerate(ws.iter_rows(values_only=True), start=1):
            if index < header_row:
                continue
            cells = ["" if v is None else str(v).strip() for v in values]
            if index == header_row:
                header = cells
                continue
            if not any(cells):
                continue
            if len(rows) >= limit:
                raise UserError(f"資料超過 {limit} 列，請分批執行")
            rows.append({h: (cells[i] if i < len(cells) else "") for i, h in enumerate(header) if h})
        return rows
    finally:
        book.close()
