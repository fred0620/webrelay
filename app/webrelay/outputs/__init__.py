"""Excel 輸出（第 6b 部分）：實作 contracts.ports.ExcelOutput。

- write_new：寫新的 xlsx 檔（xlsx.py，任何平台都能用）。
- open_workbooks、plan_clear、write_open：寫到開著的 Excel（只在 Windows）；
  計算在 workbook.py，碰 COM 的部分在 _excel_com.py。
引擎透過 make_output() 拿到實例，只認 ExcelOutput 介面。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..contracts.driver import Table
from ..contracts.model import Output
from ..contracts.ports import ClearPlan
from . import workbook, xlsx
from ._excel_com import ExcelCom, guarded

__all__ = ["ExcelWriter", "make_output"]


class ExcelWriter:
    """ExcelOutput 的實作。connect、clock 可以換掉（測試用）。"""

    def __init__(self, connect: Callable[[], Any] | None = None,
                 clock: Callable[[], datetime] = datetime.now):
        self._excel = ExcelCom(connect)
        self._clock = clock

    def write_new(self, table: Table, output: Output, folder: Path, variables: dict[str, str]) -> Path:
        return xlsx.write_new(table, output, folder, variables, now=self._clock())

    def open_workbooks(self) -> list[str]:
        return self._excel.open_workbooks()

    def plan_clear(self, output: Output) -> ClearPlan:
        def run() -> ClearPlan:
            sheet, book, name = self._excel.sheet(output.workbook, output.sheet)
            return workbook.plan_clear(sheet, output, book, name)
        return guarded(run)

    def write_open(self, table: Table, output: Output) -> str:
        def run() -> str:
            sheet, _book, _name = self._excel.sheet(output.workbook, output.sheet)
            return workbook.write(sheet, table, output)
        return guarded(run)


def make_output() -> ExcelWriter:
    return ExcelWriter()
