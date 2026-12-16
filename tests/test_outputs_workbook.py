"""第 6b 部分：寫到開著的 Excel（計算邏輯、COM 轉接層、非 Windows 行為）。

用假工作表測 workbook.py 的計算；用假的 COM 物件（Workbooks、Worksheets、Range、UsedRange、Value）
測 _excel_com.py 的轉接。真的 Excel 行為列在 Windows 手動測試清單。
"""
import logging
import sys

import pytest
from openpyxl.utils import range_boundaries
from webrelay.contracts.driver import Table
from webrelay.contracts.model import Output
from webrelay.contracts.ports import ClearPlan
from webrelay.outputs import ExcelWriter, _excel_com, workbook
from webrelay.outputs.workbook import UsedRange

# ---------- 假工作表（SheetLike） ----------

class FakeSheet:
    def __init__(self, cells: dict[tuple[int, int], object] | None = None):
        self.cells = dict(cells or {})
        self.formats: dict[tuple[int, int], str] = {}
        self.calls: list[tuple] = []

    def read_used_range(self):
        if not self.cells:
            return None
        rows = [r for r, _ in self.cells]
        cols = [c for _, c in self.cells]
        return UsedRange(min(rows), min(cols), max(rows), max(cols))

    def last_row(self, col):
        rows = [r for (r, c), v in self.cells.items() if c == col and v not in (None, "")]
        return max(rows, default=0)

    def clear_contents(self, rng):
        self.calls.append(("clear", rng))
        c1, r1, c2, r2 = range_boundaries(rng)
        for key in list(self.cells):
            if r1 <= key[0] <= r2 and c1 <= key[1] <= c2:
                del self.cells[key]

    def write(self, rng, values):
        self.calls.append(("write", rng, values))
        c1, r1, _, _ = range_boundaries(rng)
        for i, row in enumerate(values):
            for j, v in enumerate(row):
                if v is not None:
                    self.cells[(r1 + i, c1 + j)] = v


TABLE = Table(columns=["訂單", "金額"], rows=[["A01", "1,200"], ["A02", "35.5-"]])


def out(**kw) -> Output:
    base = {"kind": "open_workbook", "workbook": "追蹤表.xlsx", "sheet": "Sheet1"}
    return Output(**{**base, **kw})


# ---------- 儲存格位址 ----------

@pytest.mark.parametrize("cell, expected", [
    (None, (1, 1)), ("", (1, 1)), ("A1", (1, 1)), ("b3", (3, 2)), ("$C$10", (10, 3)), ("XFD1048576", (1048576, 16384)),
])
def test_parse_cell(cell, expected):
    assert workbook.parse_cell(cell) == expected


@pytest.mark.parametrize("cell", ["1A", "A0", "XFE1", "A1048577", "A1:B2", "=A1"])
def test_parse_cell_rejects(cell):
    with pytest.raises(ValueError):
        workbook.parse_cell(cell)


# ---------- append ----------

def test_append_to_empty_sheet_writes_header_once():
    sheet = FakeSheet()
    rng = workbook.write(sheet, TABLE, out())
    assert rng == "A1:B3"
    assert sheet.calls == [("write", "A1:B3", [["'訂單", "'金額"], ["'A01", 1200], ["'A02", -35.5]])]
    assert not any(c[0] == "clear" for c in sheet.calls)


def test_append_below_existing_data_without_header():
    sheet = FakeSheet({(1, 1): "訂單", (1, 2): "金額", (2, 1): "X", (3, 1): "Y", (5, 2): "只在 B 欄"})
    rng = workbook.write(sheet, TABLE, out())
    assert rng == "A4:B5"                       # 依 A 欄的最後一列（3），不看 B 欄
    assert sheet.calls[-1][2][0] == ["'A01", 1200]  # 沒有標題列


def test_append_header_false_on_empty_sheet():
    sheet = FakeSheet()
    assert workbook.write(sheet, TABLE, out(header=False)) == "A1:B2"


def test_append_with_start_cell_not_a1():
    sheet = FakeSheet({(1, 1): "表頭說明", (2, 1): "其他資料", (2, 3): "說明在 C2"})
    rng = workbook.write(sheet, TABLE, out(cell="C5"))
    assert rng == "C5:D7"                       # C 欄在 C5 以下是空的 → 從 C5 開始並寫標題
    assert sheet.cells[(5, 3)] == "'訂單"
    rng = workbook.write(sheet, TABLE, out(cell="C5"))
    assert rng == "C8:D9"                       # 第二次接在後面、不再寫標題


def test_append_start_cell_column_data_above_start_is_ignored():
    sheet = FakeSheet({(1, 2): "B1", (2, 2): "B2"})
    start, header = workbook.append_start(sheet, out(cell="B4"))
    assert (start, header) == (4, True)


# ---------- clear ----------

def test_plan_clear_range_from_start_cell_to_used_corner():
    sheet = FakeSheet({(1, 1): "標題", (2, 1): "a", (40, 6): "z"})
    plan = workbook.plan_clear(sheet, out(cell="A2", write="clear"), "追蹤表.xlsx", "Sheet1")
    assert plan == ClearPlan(workbook="追蹤表.xlsx", sheet="Sheet1", range="A2:F40", rows=39)


def test_plan_clear_nothing_to_clear():
    assert workbook.plan_clear(FakeSheet(), out(write="clear"), "b", "s").range is None
    sheet = FakeSheet({(1, 1): "x"})
    plan = workbook.plan_clear(sheet, out(cell="A2", write="clear"), "b", "s")
    assert plan.range is None and plan.rows == 0
    sheet = FakeSheet({(5, 1): "x"})
    assert workbook.plan_clear(sheet, out(cell="C1", write="clear"), "b", "s").range is None


def test_clear_only_clears_contents_then_writes_from_start():
    sheet = FakeSheet({(1, 1): "保留的標題", (2, 1): "舊", (3, 2): "舊", (9, 2): "舊"})
    sheet.formats[(2, 1)] = "yellow"
    rng = workbook.write(sheet, TABLE, out(cell="A2", write="clear"))
    assert [c[0] for c in sheet.calls] == ["clear", "write"]
    assert sheet.calls[0] == ("clear", "A2:B9")
    assert rng == "A2:B4"                       # clear 一律從起始儲存格寫，header=True 寫標題
    assert sheet.cells[(1, 1)] == "保留的標題"
    assert (9, 2) not in sheet.cells
    assert sheet.formats == {(2, 1): "yellow"}  # 只呼叫 clear_contents，不動格式


def test_clear_on_empty_sheet_skips_clear_call():
    sheet = FakeSheet()
    workbook.write(sheet, TABLE, out(write="clear", header=False))
    assert [c[0] for c in sheet.calls] == ["write"]


# ---------- 值 ----------

def test_values_protect_text_and_convert_numbers():
    table = Table(columns=["值", "代碼", "數"],
                  rows=[["=SUM(A1)", "007", "1,000"], ["@x", "2026/12/16", "2-"], ["", "\x07a", ""]])
    values = workbook.to_values(table, header=False)
    assert values == [["'=SUM(A1)", "'007", 1000], ["'@x", "'2026/12/16", -2], [None, "'a", None]]


def test_write_is_one_call_with_whole_array():
    sheet = FakeSheet()
    big = Table(columns=["n"], rows=[[str(i)] for i in range(500)])
    workbook.write(sheet, big, out())
    writes = [c for c in sheet.calls if c[0] == "write"]
    assert len(writes) == 1 and writes[0][1] == "A1:A501" and len(writes[0][2]) == 501


def test_row_limit_is_checked():
    sheet = FakeSheet({(workbook.MAX_ROWS - 1, 1): "x"})
    with pytest.raises(ValueError):
        workbook.write(sheet, TABLE, out())


def test_nothing_to_write_returns_empty():
    sheet = FakeSheet()
    assert workbook.write(sheet, Table(columns=[], rows=[]), out()) == ""
    assert sheet.calls == []


# ---------- 假 COM 物件 ----------

class ComCollection:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Count(self):
        return len(self._items)

    def Item(self, i):
        return self._items[i - 1]


class ComRange:
    def __init__(self, ws, r1, c1, r2, c2):
        self.ws, self.r1, self.c1, self.r2, self.c2 = ws, r1, c1, r2, c2

    # UsedRange 需要的
    @property
    def Row(self):
        return self.r1

    @property
    def Column(self):
        return self.c1

    @property
    def Rows(self):
        return ComCollection(range(self.r2 - self.r1 + 1))

    @property
    def Columns(self):
        return ComCollection(range(self.c2 - self.c1 + 1))

    @property
    def Value(self):
        if (self.r1, self.c1) == (self.r2, self.c2):
            return self.ws.grid.get((self.r1, self.c1))
        return tuple(tuple(self.ws.grid.get((r, c)) for c in range(self.c1, self.c2 + 1))
                     for r in range(self.r1, self.r2 + 1))

    @Value.setter
    def Value(self, values):
        if self.ws.fail:
            raise OSError("(-2147418111, 'Call was rejected by callee.')")
        assert isinstance(values, tuple) and all(isinstance(r, tuple) for r in values)
        assert len(values) == self.r2 - self.r1 + 1
        self.ws.value_sets += 1
        for i, row in enumerate(values):
            assert len(row) == self.c2 - self.c1 + 1
            for j, v in enumerate(row):
                if v is None:
                    self.ws.grid.pop((self.r1 + i, self.c1 + j), None)
                else:
                    self.ws.grid[(self.r1 + i, self.c1 + j)] = v

    def ClearContents(self):
        self.ws.cleared.append((self.r1, self.c1, self.r2, self.c2))
        for key in list(self.ws.grid):
            if self.r1 <= key[0] <= self.r2 and self.c1 <= key[1] <= self.c2:
                del self.ws.grid[key]

    def End(self, direction):
        assert direction == _excel_com.XL_UP
        rows = [r for (r, c) in self.ws.grid if c == self.c1 and r < self.r1]
        return ComRange(self.ws, max(rows, default=1), self.c1, max(rows, default=1), self.c1)


class ComSheetObj:
    def __init__(self, name, grid=None, protected=False):
        self.Name = name
        self.grid = dict(grid or {})
        self.ProtectContents = protected
        self.cleared = []
        self.value_sets = 0
        self.fail = False
        self.Rows = ComCollection(range(1_048_576))

    @property
    def UsedRange(self):
        if not self.grid:
            return ComRange(self, 1, 1, 1, 1)
        rows = [r for r, _ in self.grid]
        cols = [c for _, c in self.grid]
        return ComRange(self, min(rows), min(cols), max(rows), max(cols))

    def Cells(self, r, c):
        return ComRange(self, r, c, r, c)

    def Range(self, a1):
        c1, r1, c2, r2 = range_boundaries(a1)
        return ComRange(self, r1, c1, r2, c2)


class ComBook:
    def __init__(self, name, sheets):
        self.Name = name
        self.Worksheets = ComCollection(sheets)
        self.ActiveSheet = sheets[0]


class ComApp:
    def __init__(self, books):
        self.Workbooks = ComCollection(books)


@pytest.fixture
def excel():
    s1 = ComSheetObj("Sheet1", {(1, 1): "訂單", (1, 2): "金額", (2, 1): "舊1", (2, 2): 10})
    s2 = ComSheetObj("彙整")
    app = ComApp([ComBook("追蹤表.xlsx", [s2, s1]), ComBook("Book2", [ComSheetObj("工作表1")])])
    return app, s1, s2


def test_com_open_workbooks(excel):
    app, *_ = excel
    assert ExcelWriter(connect=lambda: app).open_workbooks() == ["追蹤表.xlsx", "Book2"]


def test_com_append_writes_through_range_value(excel):
    app, s1, _ = excel
    rng = ExcelWriter(connect=lambda: app).write_open(TABLE, out())
    assert rng == "A3:B4"
    assert s1.value_sets == 1
    assert s1.grid[(3, 1)] == "'A01" and s1.grid[(4, 2)] == -35.5
    assert s1.grid[(1, 1)] == "訂單"


def test_com_used_range_and_clear(excel):
    app, s1, _ = excel
    s1.grid[(8, 4)] = "遠處"
    w = ExcelWriter(connect=lambda: app)
    plan = w.plan_clear(out(cell="A2", write="clear"))
    assert plan == ClearPlan(workbook="追蹤表.xlsx", sheet="Sheet1", range="A2:D8", rows=7)
    rng = w.write_open(TABLE, out(cell="A2", write="clear", header=False))
    assert s1.cleared == [(2, 1, 8, 4)]
    assert rng == "A2:B3" and (8, 4) not in s1.grid and s1.grid[(1, 2)] == "金額"


def test_com_empty_sheet_used_range_is_none(excel):
    _, _, s2 = excel
    sheet = _excel_com.ComSheet(s2)
    assert sheet.read_used_range() is None
    assert sheet.last_row(1) == 0
    s2.grid[(1, 1)] = "x"
    assert sheet.read_used_range() == UsedRange(1, 1, 1, 1)
    assert sheet.last_row(1) == 1


def test_com_names_match_case_insensitive_and_without_extension(excel):
    app, s1, _ = excel
    w = ExcelWriter(connect=lambda: app)
    w.write_open(TABLE, Output(kind="open_workbook", workbook="追蹤表", sheet="sheet1"))
    assert s1.value_sets == 1


def test_com_sheet_defaults_to_active_sheet(excel):
    app, *_ = excel
    plan = ExcelWriter(connect=lambda: app).plan_clear(Output(kind="open_workbook", workbook="追蹤表.xlsx",
                                                              write="clear"))
    assert plan.sheet == "彙整" and plan.range is None


def test_com_missing_workbook_or_sheet_raise_lookup_error(excel):
    app, *_ = excel
    w = ExcelWriter(connect=lambda: app)
    with pytest.raises(LookupError, match="活頁簿"):
        w.write_open(TABLE, out(workbook="不存在.xlsx"))
    with pytest.raises(LookupError, match="工作表"):
        w.plan_clear(out(sheet="不存在"))
    with pytest.raises(LookupError):
        w.write_open(TABLE, Output(kind="open_workbook", workbook=None))


def test_com_no_excel_running():
    def connect():
        raise _excel_com.NoExcel()
    w = ExcelWriter(connect=connect)
    assert w.open_workbooks() == []
    with pytest.raises(LookupError, match="Excel"):
        w.write_open(TABLE, out())


def test_com_failure_becomes_general_runtime_error(excel, caplog):
    app, s1, _ = excel
    s1.fail = True
    caplog.set_level(logging.WARNING, logger="webrelay")
    with pytest.raises(RuntimeError) as err:
        ExcelWriter(connect=lambda: app).write_open(TABLE, out())
    assert "rejected" not in str(err.value) and "Excel" in str(err.value)
    assert "OSError" in caplog.text and "A01" not in caplog.text


def test_com_protected_sheet(excel):
    app, s1, _ = excel
    s1.ProtectContents = True
    with pytest.raises(RuntimeError, match="保護"):
        ExcelWriter(connect=lambda: app).write_open(TABLE, out())
    assert s1.value_sets == 0


def test_com_bad_start_cell_is_value_error(excel):
    app, *_ = excel
    with pytest.raises(ValueError, match="起始儲存格"):
        ExcelWriter(connect=lambda: app).write_open(TABLE, out(cell="A0"))


# ---------- 非 Windows ----------

@pytest.mark.skipif(sys.platform == "win32", reason="只在非 Windows 檢查")
def test_non_windows_behaviour():
    w = ExcelWriter()
    assert w.open_workbooks() == []
    with pytest.raises(NotImplementedError, match="只有 Windows 上開著的 Excel 才能寫入"):
        w.write_open(TABLE, out())
    with pytest.raises(NotImplementedError, match="只有 Windows"):
        w.plan_clear(out(write="clear"))


def test_windows_without_pywin32(monkeypatch):
    monkeypatch.setattr(_excel_com.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "win32com", None)
    monkeypatch.setitem(sys.modules, "win32com.client", None)
    monkeypatch.setitem(sys.modules, "pythoncom", None)
    w = ExcelWriter()
    assert w.open_workbooks() == []
    with pytest.raises(NotImplementedError):
        w.write_open(TABLE, out())


def test_win32com_not_imported_at_module_level():
    import webrelay.outputs  # noqa: F401
    assert "win32com" not in sys.modules or sys.modules["win32com"] is None
