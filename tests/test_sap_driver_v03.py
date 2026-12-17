"""SAP 驅動 v0.3 新方法（假 COM 物件樹）：start_watch／stop_watch、指元素的點之前截圖、similar、back、
page_signature、table_slot、scroll_table、存檔時偵測錯誤。真 SAP 上要確認的項目在 docs/sap-test-checklist.md。"""
from __future__ import annotations

from pathlib import Path

import pytest

from webrelay.contracts.driver import DriverError
from webrelay.contracts.model import Cues

from test_sap_driver import Comp, Grid, file_dialog, sap  # noqa: F401  sap 是 fixture

GRID = "wnd[0]/usr/cntlGRID/shellcont/shell"


class Cell(Comp):
    pass


def add_table(sap, rows=6, visible=3):
    """加一個有格子元件的表格控制項：txtMAT[0,r]、txtQTY[1,r]，r＝看得見的第幾列。"""
    usr = sap.find("wnd[0]/usr")
    data = [[f"M{i}", str(i)] for i in range(rows)]

    class TC(Comp):
        def __init__(self):
            super().__init__("tblORDER", "GuiTableControl", box=(20, 600, 400, 90), children=[])
            self.VisibleRowCount = visible
            outer = self

            class Bar:
                _pos = 0
                Maximum = max(0, rows - visible)

                @property
                def Position(self):
                    return self._pos

                @Position.setter
                def Position(self, value):
                    self._pos = value
                    outer.render()
            self.bar = Bar()
            self.render()

        @property
        def VerticalScrollbar(self):
            return self.bar

        @property
        def RowCount(self):
            return rows

        def render(self):
            kids = []
            for r in range(visible):
                absolute = self.bar.Position + r
                mat, qty = data[absolute] if absolute < rows else ("", "")
                kids.append(Comp(f"txtMAT[0,{r}]", "GuiTextField", text=mat, box=(20, 600 + r * 30, 100, 20)))
                kids.append(Comp(f"txtQTY[1,{r}]", "GuiTextField", text=qty, box=(130, 600 + r * 30, 100, 20)))
            self.set_children(kids)
    tc = TC()
    usr.add(tc)
    return tc


def test_start_watch_keeps_baseline_between_calls(sap):
    """Gemini #6：兩次 watch_user 之間發生的操作也錄得到。"""
    field = sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE")
    sap.ses.focus = field
    sap.drv.start_watch(False)
    field.Text = "C001"                                         # 在兩次呼叫之間打字並移走
    sap.ses.focus = sap.find("wnd[0]/usr/btnRUN")
    first = sap.drv.watch_user(timeout=1)
    assert first.kind == "input" and first.value == "C001"
    sap.ses.focus = sap.find("wnd[0]/usr/btnDL")
    second = sap.drv.watch_user(timeout=1)
    assert second.kind == "click" and second.element.label == "下載"
    assert sap.drv.watch_user(timeout=1) is None
    sap.drv.stop_watch()
    sap.drv.stop_watch()                                        # 重複呼叫不出錯


def test_intercept_uses_screenshot_and_scan_from_before_click(sap, tmp_path):
    sap.drv.shots_dir = tmp_path / "shots"
    sap.ses.focus = sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE")
    sap.drv.start_watch(True)
    shot = sorted((tmp_path / "shots").glob("*.png"))
    assert len(shot) == 1 and shot[0].read_bytes().startswith(b"\x89PNG")
    button = sap.find("wnd[0]/usr/btnRUN")
    sap.ses.focus = button
    button.Text = "已改字"                                     # 點之後畫面變了：元素用點之前的掃描認
    action = sap.drv.watch_user(timeout=1)
    assert action.kind == "click" and action.before == str(shot[0])
    assert action.element.label == "執行" and action.element.box == (10, 250, 80, 24)
    assert len(list((tmp_path / "shots").glob("*.png"))) == 2   # 下一個操作的「點之前」
    sap.drv.stop_watch()
    sap.drv.start_watch(True)                                  # 新的一次錄製：上一次的截圖不留
    assert len(list((tmp_path / "shots").glob("*.png"))) == 1
    sap.drv.stop_watch()


def test_grid_cell_pick_similar_and_cell_actions(sap):
    grid = sap.find(GRID)
    grid.CurrentCellRow, grid.CurrentCellColumn = 0, "VBELN"
    grid.clicked, grid.modified = [], []
    grid.SetCurrentCell = lambda r, c: (setattr(grid, "CurrentCellRow", r), setattr(grid, "CurrentCellColumn", c))
    grid.Click = lambda r, c: grid.clicked.append((r, c))
    grid.ModifyCell = lambda r, c, v: grid.modified.append((r, c, v))
    sap.ses.focus = grid
    sap.drv.start_watch(False)
    grid.CurrentCellRow = 2                                     # 使用者點了第 3 列
    action = sap.drv.watch_user(timeout=1)
    sap.drv.stop_watch()
    assert action.kind == "click" and action.element.label == "1002"
    ref = action.element.ref
    items = sap.drv.similar(ref)
    assert [e.label for e in items][:3] == ["1000", "1001", "1002"] and len(items) == 25
    assert items[24].label == "1024"                            # 大表捲過才載入
    sap.drv.click(items[5].ref)
    assert grid.clicked == [(5, "VBELN")]
    assert sap.drv.read(items[7].ref) == "1007"
    sap.drv.input(items[1].ref, "X")
    assert grid.modified == [(1, "VBELN", "X")]
    sap.drv.highlight(items[3].ref, True)
    assert grid.CurrentCellRow == 3


def test_table_control_similar_slot_and_scroll(sap):
    tc = add_table(sap, rows=6, visible=3)
    items = sap.drv.similar("wnd[0]/usr/tblORDER/txtMAT[0,1]")
    assert [e.label for e in items] == ["M0", "M1", "M2"]
    cues = Cues(id="wnd[0]/usr/tblORDER/txtQTY[1,0]")
    assert sap.drv.table_slot(cues, 2).ref == "wnd[0]/usr/tblORDER/txtQTY[1,2]"
    assert sap.drv.table_slot(cues, 3) is None                  # 看得見的列用完
    sap.drv.scroll_table(cues, 3)
    assert tc.bar.Position == 3
    assert sap.find("wnd[0]/usr/tblORDER/txtQTY[1,0]").Text == "3"


def test_siblings_similar_and_back_and_signature(sap):
    items = sap.drv.similar("wnd[0]/usr/btnRUN")
    assert [e.label for e in items] == ["執行", "下載", "重新整理"]
    sap.drv.back()
    assert ("wnd[0]", 3) in sap.ses.vkeys
    sig = sap.drv.page_signature()
    assert sig["title"] == "查詢" and "tcode" in sig


def test_table_slot_rejects_field_outside_table(sap):
    with pytest.raises(DriverError, match="表格"):
        sap.drv.table_slot(Cues(id="wnd[0]/usr/ctxtVBCOM-KUNDE"), 0)


def test_save_dialog_reports_status_bar_error(sap):
    """Gemini P3：按產生後 SAP 狀態列報錯時，不用等到逾時。"""
    dialog = file_dialog()
    sbar = sap.find("wnd[0]/sbar")

    def fail():
        dialog.parent._children.remove(dialog)
        sbar.MessageType = "E"
    dialog.FindById = None
    gen = [c for c in dialog._children[1]._children if c.local == "btn[0]"][0]
    gen.on_press = fail
    btn = sap.find("wnd[0]/usr/btnDL")
    btn.on_press = lambda: sap.ses.add(dialog)
    with pytest.raises(DriverError, match="狀態列"):
        sap.drv.download("wnd[0]/usr/btnDL", sap.tmp / "dl", "a.txt", timeout=60)
    assert sap.clock.t < 30
