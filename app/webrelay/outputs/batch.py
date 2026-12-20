"""v0.5.0 批次結果輸出：Level 0 純表格、Level 1 樣板表格與 `結果.xlsx`（docs/specs/0.5.0.md §5.1, §5.3）。

資安與一致性：
- 所有文字儲存格去掉控制字元並強制 `data_type="s"`、`number_format="@"`，防止公式注入並保留 `00123` 前導零。
- 寫樣板前會檢查：拒絕含圖表、圖片、樞紐分析表、巨集或標題列以下已有資料的檔案，並說明原因。
- 不修改原始樣板，一律先複製再寫入。
"""
from __future__ import annotations

import shutil
from copy import copy
from datetime import date, datetime
from itertools import chain
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.cell import Cell, WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from ..contracts.batch import BatchFlow, ItemResult, Level, ReadAction, walk_actions
from ..contracts.errors import UserError
from ..filenames import clean_filename, unique_path
from ..rules.clean import normalize_text
from ..rules.variables import expand_filename
from . import _values

STATUS_LABELS = {
    "pending": "等待中",
    "running": "執行中",
    "ok": "成功",
    "failed": "失敗",
    "partial": "部分完成",
    "skipped": "已略過",
    "undecided": "無法判斷",
}


def _safe_rel_template(flow_dir: Path, rel: str) -> Path:
    import re

    raw = (rel or "").strip()
    if not raw or raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw):
        raise UserError("樣板路徑必須是流程資料夾內的相對路徑")
    parts = re.split(r"[/\\]+", raw)
    if ".." in parts:
        raise UserError("樣板路徑不能跳出流程資料夾")
    base = flow_dir.resolve()
    target = (base / Path(*parts)).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise UserError("樣板路徑不能跳出流程資料夾") from None
    return target


def _write_typed_cell_ws(ws, value: Any, *, field_type: str = "text", bold: bool = False) -> WriteOnlyCell:
    if value is None or value == "":
        return None
    if field_type in ("number", "integer") and isinstance(value, (int, float)) and not isinstance(value, bool):
        cell = WriteOnlyCell(ws, value=value)
        cell.number_format = "0" if isinstance(value, int) else "#,##0.##"
        return cell
    if field_type == "date" and isinstance(value, (date, datetime)):
        d = value.date() if isinstance(value, datetime) else value
        cell = WriteOnlyCell(ws, value=d)
        cell.number_format = "yyyy-mm-dd"
        return cell
    text = _values.clean_text(value)
    cell = WriteOnlyCell(ws, value=text)
    cell.data_type = "s"
    cell.number_format = "@"
    if bold:
        cell.font = Font(bold=True)
    return cell


def _set_cell_value(cell: Cell, value: Any, *, field_type: str = "text") -> None:
    if value is None or value == "":
        cell.value = None
        return
    if field_type in ("number", "integer") and isinstance(value, (int, float)) and not isinstance(value, bool):
        cell.value = value
        return
    if field_type == "date" and isinstance(value, (date, datetime)):
        cell.value = value.date() if isinstance(value, datetime) else value
        if not cell.number_format or cell.number_format == "General":
            cell.number_format = "yyyy-mm-dd"
        return
    cell.value = _values.clean_text(value)
    cell.data_type = "s"
    cell.number_format = "@"


def _copy_row_style(src: Cell, dst: Cell) -> None:
    if src.has_style:
        dst.font = copy(src.font)
        dst.fill = copy(src.fill)
        dst.border = copy(src.border)
        dst.alignment = copy(src.alignment)
        dst.number_format = src.number_format


def _validate_level1_template(path: Path) -> None:
    import zipfile

    if not path.is_file():
        raise UserError("找不到指定的 Excel 樣板檔")
    if path.suffix.lower() != ".xlsx":
        raise UserError("樣板檔只支援 .xlsx 格式（不支援巨集或舊版格式）")
    try:
        with zipfile.ZipFile(path) as zf:
            names = [n.lower() for n in zf.namelist()]
            if any(n.endswith("vbaproject.bin") for n in names):
                raise UserError("這個樣板包含巨集，目前不支援")
            if any(n.startswith("xl/charts/") for n in names):
                raise UserError("這個樣板包含圖表，目前不支援")
            if any(n.startswith("xl/media/") for n in names):
                raise UserError("這個樣板包含圖片，目前不支援")
            if any(n.startswith("xl/pivottables/") for n in names):
                raise UserError("這個樣板包含樞紐分析表，目前不支援")
    except zipfile.BadZipFile:
        raise UserError("樣板檔不是有效的 Excel .xlsx 檔") from None
    wb = load_workbook(path)
    try:
        ws = wb.active
        if getattr(ws, "_charts", None):
            raise UserError("這個樣板包含圖表，目前不支援")
        if getattr(ws, "_images", None):
            raise UserError("這個樣板包含圖片，目前不支援")
        if getattr(ws, "_pivots", None):
            raise UserError("這個樣板包含樞紐分析表，目前不支援")
        for row in ws.iter_rows(min_row=2, values_only=True):
            if any(v is not None and str(v).strip() != "" for v in row):
                raise UserError("樣板的標題列下方已經有資料，請清成空白後再使用（第一列為標題）")
    finally:
        wb.close()


def _write_details(wb, flow, details):
    types = flow.field_types()
    for action in walk_actions(flow.each, nested=True):
        if isinstance(action, (Level, ReadAction)):
            fields = action.items.fields if isinstance(action, Level) else action.fields
            types.update({name: spec.type for name, spec in fields.items()})
    for sheet in flow.output.tables:
        ws = wb.create_sheet(sheet.sheet)
        ws.freeze_panes = "A2"
        header = dict(zip(sheet.columns, sheet.columns))
        for index, row in enumerate(chain([header], details.get(sheet.source, [])), 1):
            if wb.write_only:
                ws.append([_write_typed_cell_ws(ws, row.get(k), field_type=types.get(k, "text"), bold=index == 1)
                           for k in sheet.columns])
            else:
                for column, key in enumerate(sheet.columns, 1):
                    _set_cell_value(ws.cell(index, column), row.get(key), field_type=types.get(key, "text"))


def write_batch_table(rows: list[dict[str, Any]], flow: BatchFlow, output_dir: Path, *,
                      flow_name: str = "", flow_dir: Path | None = None,
                      inputs=None, details=None, now: datetime | None = None) -> tuple[Path, list[str]]:
    """寫入批次資料表（Level 0 或 Level 1 樣板）。回傳 `(輸出路徑, 提示清單)`。"""
    if flow.output is None or not (flow.output.table or flow.output.tables):
        raise UserError("流程沒有設定輸出表格")
    table_spec = flow.output.table
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    now = now or datetime.now()  # noqa: DTZ005
    if table_spec is None:
        target = unique_path(output_dir, "output.xlsx")
        wb = Workbook(write_only=True)
        _write_details(wb, flow, details or {})
        wb.save(target)
        return target, []
    name = expand_filename(table_spec.file or "output.xlsx", inputs, now=now, flow_name=flow_name, default_ext=".xlsx")
    if not name.lower().endswith(".xlsx"):
        name = clean_filename(name) + ".xlsx"
    target = unique_path(output_dir, name)

    field_types = flow.field_types()
    if isinstance(table_spec.columns, dict):
        col_map = list(table_spec.columns.items())  # [(src_field, dst_header), ...]
    else:
        col_map = [(c, c) for c in table_spec.columns]

    warnings: list[str] = []

    if table_spec.template:
        if flow_dir is None:
            raise UserError("找不到流程資料夾，無法讀取樣板檔")
        tmpl_path = _safe_rel_template(flow_dir, table_spec.template)
        _validate_level1_template(tmpl_path)
        shutil.copy2(tmpl_path, target)
        wb = load_workbook(target)
        try:
            ws = wb.active
            header_cells = list(ws[1])
            tmpl_headers = {normalize_text(c.value): c.column for c in header_cells if c.value is not None and str(c.value).strip()}
            matched: dict[int, tuple[str, str]] = {}
            for src_key, dst_header in col_map:
                col_idx = tmpl_headers.get(normalize_text(dst_header))
                if col_idx is not None:
                    matched[col_idx] = (src_key, field_types.get(src_key, "text"))
            for norm_h, col_idx in tmpl_headers.items():
                if col_idx not in matched:
                    raw_h = ws.cell(row=1, column=col_idx).value
                    warnings.append(f"樣板欄位「{raw_h}」沒有對應資料，將留空")
            style_snapshot = []
            for c in range(1, ws.max_column + 1):
                sc = ws.cell(row=2, column=c)
                if sc.has_style:
                    style_snapshot.append((
                        copy(sc.font), copy(sc.fill), copy(sc.border),
                        copy(sc.alignment), sc.number_format, copy(sc.protection),
                    ))
                else:
                    style_snapshot.append(None)
            for r_offset, rec in enumerate(rows):
                r_idx = 2 + r_offset
                for c_idx, snap in enumerate(style_snapshot, start=1):
                    cell = ws.cell(row=r_idx, column=c_idx)
                    if r_offset > 0 and snap is not None:
                        font, fill, border, alignment, num_fmt, protection = snap
                        cell.font = copy(font)
                        cell.fill = copy(fill)
                        cell.border = copy(border)
                        cell.alignment = copy(alignment)
                        cell.number_format = num_fmt
                        cell.protection = copy(protection)
                    if c_idx in matched:
                        src_key, f_type = matched[c_idx]
                        _set_cell_value(cell, rec.get(src_key), field_type=f_type)
            _write_details(wb, flow, details or {})
            wb.save(target)
        finally:
            wb.close()
        return target, warnings

    # Level 0：純表格（write-only，大表省記憶體）
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Data")
    headers = [dst for _src, dst in col_map]
    if headers:
        ws.freeze_panes = "A2"
        ws.append([_write_typed_cell_ws(ws, h, field_type="text", bold=True) for h in headers])
        for c_idx, h in enumerate(headers, start=1):
            ws.column_dimensions[get_column_letter(c_idx)].width = min(60, max(10, _values.display_width(h) + 4))
    for rec in rows:
        ws.append([_write_typed_cell_ws(ws, rec.get(src), field_type=field_types.get(src, "text")) for src, _dst in col_map])
    _write_details(wb, flow, details or {})
    wb.save(target)
    return target, warnings


def write_result_workbook(results: list[ItemResult], key_cols: list[str], output_dir: Path) -> Path:
    """寫出 `結果.xlsx`：鍵欄位、狀態、原因、檔名、備註、異常原本值。"""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = unique_path(output_dir, "結果.xlsx")
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("結果")
    headers = list(key_cols) + ["狀態", "原因", "檔案", "備註", "異常原本值"]
    ws.freeze_panes = "A2"
    ws.append([_write_typed_cell_ws(ws, h, field_type="text", bold=True) for h in headers])
    for c_idx, h in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(c_idx)].width = min(60, max(12, _values.display_width(h) + 4))
    for res in results:
        kv = list(res.key_values)
        kv += [""] * max(0, len(key_cols) - len(kv))
        kv = kv[:len(key_cols)]
        flagged_txt = "；".join(f"{k}={v if v != '' else '（空白）'}" for k, v in res.flagged.items())
        line = kv + [
            STATUS_LABELS.get(res.status, res.status),
            res.reason or "",
            "、".join(res.files),
            "；".join(res.notes),
            flagged_txt,
        ]
        ws.append([_write_typed_cell_ws(ws, v, field_type="text") for v in line])
    wb.save(target)
    return target
