"""Windows Excel COM 的薄轉接層：找到開著的 Excel、活頁簿、工作表，包成 workbook.SheetLike。

只有這個檔案碰 win32com，而且延遲到真的要用時才 import。
- 非 Windows 或沒有 pywin32：open_workbooks 回空清單，寫入丟 NotImplementedError。
- 活頁簿或工作表找不到丟 LookupError（中文訊息，不含名稱）。
- COM 呼叫失敗（Excel 正在編輯儲存格、工作表被保護等）轉成一般化的 RuntimeError。
上層的計算在 workbook.py；這裡只做「讀已用範圍、找最後一列、清內容、寫二維陣列」。
"""
from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any

from .workbook import UsedRange

log = logging.getLogger("webrelay.outputs")

NOT_WINDOWS = "只有 Windows 上開著的 Excel 才能寫入"
NO_EXCEL = "找不到開著的 Excel，請先開啟要寫入的活頁簿"
NO_WORKBOOK = "找不到這個活頁簿，請確認它已經在 Excel 開著"
NO_SHEET = "活頁簿裡找不到這個工作表"
COM_FAILED = "Excel 沒有回應或拒絕寫入，請確認沒有儲存格正在編輯、對話框都已關閉後再試一次"
PROTECTED = "工作表有保護，請先取消保護再寫入"

XL_UP = -4162


class NoExcel(Exception):
    """沒有開著的 Excel。"""


def _connect() -> Any:
    """取得開著的 Excel.Application。非 Windows 丟 NotImplementedError；沒開 Excel 丟 NoExcel。"""
    if sys.platform != "win32":
        raise NotImplementedError(NOT_WINDOWS)
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise NotImplementedError(NOT_WINDOWS) from exc
    pythoncom.CoInitialize()      # 每個執行緒都要；重複呼叫無害
    try:
        return win32com.client.GetActiveObject("Excel.Application")
    except Exception:  # noqa: BLE001, S110  沒開 Excel 時這裡會失敗，改用下面的方式再試一次
        pass
    try:
        # 沒開 Excel 時 GetObject(Class=...) 也會失敗（不會偷開新的 Excel）
        return win32com.client.GetObject(Class="Excel.Application")
    except Exception as exc:
        raise NoExcel() from exc


def _items(collection: Any) -> list[Any]:
    """COM 集合（1 起算）轉成清單。"""
    return [collection.Item(i) for i in range(1, int(collection.Count) + 1)]


def _pick(items: list[Any], name: str, allow_stem: bool = False) -> Any | None:
    """依名稱找：先完全相同，再不分大小寫，最後（活頁簿）不含副檔名。"""
    for it in items:
        if str(it.Name) == name:
            return it
    low = name.casefold()
    for it in items:
        if str(it.Name).casefold() == low:
            return it
    if allow_stem:
        for it in items:
            stem = str(it.Name).rsplit(".", 1)[0]
            if stem.casefold() == low:
                return it
    return None


class ComSheet:
    """把 Excel 的 Worksheet 包成 workbook.SheetLike。"""

    def __init__(self, ws: Any):
        self.ws = ws

    def read_used_range(self) -> UsedRange | None:
        ur = self.ws.UsedRange
        rows, cols = int(ur.Rows.Count), int(ur.Columns.Count)
        first_row, first_col = int(ur.Row), int(ur.Column)
        if rows == 1 and cols == 1 and ur.Value in (None, ""):
            return None
        return UsedRange(first_row, first_col, first_row + rows - 1, first_col + cols - 1)

    def last_row(self, col: int) -> int:
        bottom = int(self.ws.Rows.Count)
        row = int(self.ws.Cells(bottom, col).End(XL_UP).Row)
        if row == 1 and self.ws.Cells(1, col).Value in (None, ""):
            return 0
        if row == bottom and self.ws.Cells(bottom, col).Value in (None, ""):
            return 0
        return row

    def clear_contents(self, range_a1: str) -> None:
        self.ws.Range(range_a1).ClearContents()

    def write(self, range_a1: str, values: list[list[object]]) -> None:
        self.ws.Range(range_a1).Value = tuple(tuple(r) for r in values)


class ExcelCom:
    """開著的 Excel。connect 可以換成假的（測試用）。"""

    def __init__(self, connect: Callable[[], Any] | None = None):
        self._connect = connect or _connect

    def open_workbooks(self) -> list[str]:
        try:
            app = self._connect()
            return [str(wb.Name) for wb in _items(app.Workbooks)]
        except (NotImplementedError, NoExcel):
            return []
        except Exception as exc:  # noqa: BLE001  列不出來就當作沒有
            log.warning("excel list workbooks failed type=%s", type(exc).__name__)
            return []

    def sheet(self, workbook: str | None, sheet: str | None) -> tuple[ComSheet, str, str]:
        """找到活頁簿與工作表；sheet 沒寫時用活頁簿目前的工作表。回傳 (工作表, 活頁簿名, 工作表名)。"""
        try:
            app = self._connect()
        except NoExcel as exc:
            raise LookupError(NO_EXCEL) from exc
        wb = _pick(_items(app.Workbooks), (workbook or "").strip(), allow_stem=True) if workbook else None
        if wb is None:
            raise LookupError(NO_WORKBOOK)
        if sheet:
            ws = _pick(_items(wb.Worksheets), sheet.strip())
        else:
            ws = wb.ActiveSheet
        if ws is None:
            raise LookupError(NO_SHEET)
        if bool(getattr(ws, "ProtectContents", False)):
            raise RuntimeError(PROTECTED)
        return ComSheet(ws), str(wb.Name), str(ws.Name)


def guarded(fn: Callable[[], Any]) -> Any:
    """執行一段 COM 操作；我們自己丟的例外照原樣往上，其他（COM 錯誤）轉成一般化的訊息。"""
    try:
        return fn()
    except (LookupError, NotImplementedError, ValueError, RuntimeError):
        raise
    except Exception as exc:
        log.warning("excel com call failed type=%s", type(exc).__name__)
        raise RuntimeError(COM_FAILED) from exc
