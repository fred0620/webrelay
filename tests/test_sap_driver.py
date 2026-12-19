"""SAP 驅動測試：用假的 SAP GUI Scripting 物件樹（GuiApplication → Connection → Session → 視窗 → 控制項）。

假物件只模擬驅動用到的屬性與方法（Children、FindById、Id、Type、Text、Changeable、ScreenLeft…、
Press、Select、SendVKey、GridView／TableControl 的方法），讓掃描、定位、ALV、存檔對話框等邏輯
不需要 Windows 與 SAP 就能測。真的 SAP 行為由負責人照 docs/sap-test-checklist.md 驗證。
"""
from __future__ import annotations

import logging
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from webrelay.contracts.driver import (Ambiguous, Driver, DriverError, DriverTimeout, NotFound, Unsupported)
from webrelay.contracts.model import Context, Cues, Near, Start
from webrelay.drivers import _sap_com
from webrelay.drivers import sap as sap_mod
from webrelay.drivers.sap import VKEYS, SapDriver, probe, read_landscape, unique_path

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


# ---------------------------------------------------------------- 假 COM 物件

class ComError(Exception):
    """模仿 pywintypes.com_error：args = (hresult, 說明, excepinfo, argerror)。"""

    def __init__(self, hresult: int, text: str = "", desc: str = ""):
        super().__init__(hresult, text, (0, "SAP Frontend Server", desc, None, 0, 0), None)


class Coll:
    def __init__(self, items):
        self.items = items

    @property
    def Count(self):
        return len(self.items)

    Length = Count

    def ElementAt(self, i):
        if not 0 <= i < len(self.items):
            raise ComError(-2147352567, "", "enumerator index")
        return self.items[i]

    Item = ElementAt

    def __call__(self, i):
        return self.ElementAt(i)


class Comp:
    """一般控制項或容器。children=None 代表不是容器（沒有 Children 屬性）。"""

    def __init__(self, local, type, text="", tooltip="", box=(0, 0, 0, 0), changeable=True, name=None,
                 children=None, **extra):
        self.local = local
        self.Type = type
        self.Text = text
        self.Tooltip = tooltip
        self.ScreenLeft, self.ScreenTop, self.Width, self.Height = box
        self.Changeable = changeable
        self.Name = name if name is not None else local.lstrip("abcdefghijklmnopqrstuvwxyz")
        self.parent = None
        self._children = None
        self.visualized = None
        self.presses = 0
        self.on_press = None
        self.on_select = None
        if children is not None:
            self.set_children(children)
        for k, v in extra.items():
            setattr(self, k, v)

    def set_children(self, children):
        self._children = list(children)
        for c in self._children:
            c.parent = self

    def add(self, child):
        child.parent = self
        self._children.append(child)

    @property
    def Id(self):
        return f"{self.parent.Id}/{self.local}"

    @property
    def Children(self):
        if self._children is None:
            raise AttributeError("Children")
        return Coll(self._children)

    @property
    def Parent(self):
        return self.parent

    def session(self):
        node = self
        while not isinstance(node, Session):
            node = node.parent
        return node

    def Visualize(self, on, inner=None):
        self.visualized = bool(on)
        return 1

    def Press(self):
        self.presses += 1
        if self.on_press:
            self.on_press()

    def Select(self):
        if self.Type == "GuiRadioButton":
            for sib in self.parent._children:
                if sib.Type == "GuiRadioButton":
                    sib.Selected = False
        self.Selected = True
        if self.on_select:
            self.on_select()

    def SetFocus(self):
        self.session().focus = self


class Combo(Comp):
    def __init__(self, local, entries, key, box):
        super().__init__(local, "GuiComboBox", box=box)
        self.entries = [SimpleNamespace(Key=k, Value=v) for k, v in entries]
        self._key = key

    @property
    def Entries(self):
        return Coll(self.entries)

    @property
    def Key(self):
        return self._key

    @Key.setter
    def Key(self, value):
        if value not in [e.Key for e in self.entries]:
            raise ComError(-2147352567, "", "bad key")
        self._key = value

    @property
    def Value(self):
        return next(e.Value for e in self.entries if e.Key == self._key)

    @property
    def Text(self):
        return self.Value

    @Text.setter
    def Text(self, value):
        pass


class Window(Comp):
    def __init__(self, local, type, text, children, box=(0, 0, 1000, 700)):
        super().__init__(local, type, text=text, box=box, children=children)
        self.Handle = 4242
        self.on_vkey = None

    def SendVKey(self, n):
        self.session().vkeys.append((self.local, n))
        if self.on_vkey:
            self.on_vkey(n)

    @property
    def GuiFocus(self):
        return self.session().focus

    def HardCopy(self, filename, image_type=0):
        self.session().hardcopy = (filename, image_type)
        Path(filename).write_bytes(PNG)
        return filename


class Grid(Comp):
    """ALV GridView（GuiShell，SubType=GridView）。只有捲到過的列會載入資料。"""

    def __init__(self, local, columns, rows, visible=10, toolbar=("&MB_EXPORT", "&SORT_ASC"), menu=("&PC", "&XXL")):
        super().__init__(local, "GuiShell", box=(20, 300, 900, 200))
        self.SubType = "GridView"
        self.col_ids = [c[0] for c in columns]
        self.titles = dict(columns)
        self.data = rows
        self.VisibleRowCount = visible
        self.loaded = set(range(min(visible, len(rows))))
        self._first = 0
        self.toolbar = list(toolbar)
        self.menu = list(menu)
        self.context_pressed = []
        self.menu_selected = []
        self.on_export = None

    @property
    def RowCount(self):
        return len(self.data)

    @property
    def ColumnOrder(self):
        return Coll(list(self.col_ids))

    def GetDisplayedColumnTitle(self, col):
        return self.titles[col]

    @property
    def FirstVisibleRow(self):
        return self._first

    @FirstVisibleRow.setter
    def FirstVisibleRow(self, value):
        self._first = value
        self.loaded.update(range(value, min(value + self.VisibleRowCount, len(self.data))))

    def GetCellValue(self, row, col):
        if row not in self.loaded:
            return ""
        return self.data[row][self.col_ids.index(col)]

    @property
    def ToolbarButtonCount(self):
        return len(self.toolbar)

    def GetToolbarButtonId(self, i):
        return self.toolbar[i]

    def PressToolbarContextButton(self, button_id):
        if button_id not in self.toolbar:
            raise ComError(-2147352567, "", "button not found")
        self.context_pressed.append(button_id)

    def SelectContextMenuItem(self, item):
        if item not in self.menu:
            raise ComError(-2147352567, "", "menu item not found")
        self.menu_selected.append(item)
        if self.on_export:
            self.on_export(item)


class TableControl(Comp):
    def __init__(self, local, titles, rows, visible=4):
        super().__init__(local, "GuiTableControl", box=(20, 520, 600, 120))
        self.cols = [SimpleNamespace(Title=t) for t in titles]
        self.data = rows
        self.VisibleRowCount = visible
        outer = self

        class Bar:
            Position = 0

            @property
            def Maximum(self):
                return max(0, len(outer.data) - outer.VisibleRowCount)

        self.bar = Bar()

    @property
    def VerticalScrollbar(self):
        return self.bar

    @property
    def RowCount(self):
        return len(self.data)

    @property
    def Columns(self):
        return Coll(self.cols)

    def GetCell(self, i, c):
        row = self.bar.Position + i
        return SimpleNamespace(Text=self.data[row][c] if row < len(self.data) else "")


class Session(Comp):
    def __init__(self, conn, index, transaction="SESSION_MANAGER"):
        super().__init__(f"ses[{index}]", "GuiSession", children=[])
        self.parent = conn
        self.Busy = False
        self.Info = SimpleNamespace(Transaction=transaction, SystemName="PRD")
        self.focus = None
        self.vkeys = []
        self.hardcopy = None
        self.created = 0
        self.busy_forever = False

    @property
    def Id(self):
        return f"{self.parent.Id}/{self.local}"

    def FindById(self, id, raise_=True):
        path = _sap_com_rel(id)
        node = self
        for seg in path.split("/"):
            kids = node._children or []
            node = next((c for c in kids if c.local == seg), None)
            if node is None:
                if raise_:
                    raise ComError(-2147352567, "", "The control could not be found by id.")
                return None
        return node

    @property
    def ActiveWindow(self):
        return self._children[-1]

    def CreateSession(self):
        self.created += 1
        self.parent.new_session()


def _sap_com_rel(id):
    import re
    return re.sub(r"^/app/con\[\d+\]/ses\[\d+\]/", "", id)


class Connection(Comp):
    def __init__(self, app, index, description, disabled=False):
        super().__init__(f"con[{index}]", "GuiConnection", children=[])
        self.parent = app
        self.Description = description
        self.DisabledByServer = disabled
        self.closed = []

    @property
    def Id(self):
        return f"/app/{self.local}"

    @property
    def Sessions(self):
        return self.Children

    def new_session(self):
        s = build_session(self, len(self._children))
        self._children.append(s)
        return s

    def CloseSession(self, sid):
        self.closed.append(sid)
        self._children = [s for s in self._children if s.Id != sid]


class App(Comp):
    def __init__(self):
        super().__init__("app", "GuiApplication", children=[])
        self.opened = []

    @property
    def Id(self):
        return "/app"

    @property
    def Connections(self):
        return self.Children

    def add_connection(self, description, sessions=1, disabled=False):
        conn = Connection(self, len(self._children), description, disabled)
        self._children.append(conn)
        for _ in range(sessions):
            conn.new_session()
        return conn

    def OpenConnection(self, description, sync=None, raise_=None):
        if description == "壞掉的連線":
            raise ComError(-2147352567, "", "connection failed")
        self.opened.append((description, sync))
        return self.add_connection(description)


# ---------------------------------------------------------------- 畫面

def main_window(session) -> Window:
    okcd = Comp("okcd", "GuiOkCodeField", box=(50, 30, 150, 20), tooltip="")
    tbar = Comp("tbar[0]", "GuiToolbar", children=[
        okcd,
        Comp("btn[0]", "GuiButton", tooltip="Enter", box=(210, 30, 20, 20)),
        Comp("btn[3]", "GuiButton", tooltip="返回 (F3)", box=(240, 30, 20, 20)),
    ])
    menu = Comp("menu[0]", "GuiMenu", text="清單", box=(10, 5, 40, 15), children=[
        Comp("menu[1]", "GuiMenu", text="匯出", box=(0, 0, 0, 0), children=[])])
    mbar = Comp("mbar", "GuiMenubar", children=[menu])
    tabs = Comp("tabsTABS", "GuiTabStrip", children=[
        Comp("tabpT1", "GuiTab", text="一般", box=(10, 280, 60, 18), children=[
            Comp("ssubSUB", "GuiSimpleContainer", children=[
                Comp("lblNOTE", "GuiLabel", text="備註", box=(10, 300, 50, 20)),
                Comp("txtNOTE", "GuiTextField", text="", box=(70, 300, 200, 20)),
            ])]),
        Comp("tabpT2", "GuiTab", text="進階", box=(80, 280, 60, 18), children=[]),
    ])
    grid = Grid("shell", [("VBELN", "訂單"), ("KUNNR", "客戶"), ("NETWR", "金額")],
                [[str(1000 + i), "C001", str(i * 10)] for i in range(25)], visible=10)
    gridbox = Comp("cntlGRID", "GuiCustomControl", children=[
        Comp("shellcont", "GuiContainerShell", children=[grid])])
    tc = TableControl("tblTC", ["物料", "數量"],
                      [["M1", "1"], ["M2", "2"], ["M3", "3"], ["M4", "4"], ["M5", "5"], ["M6", "6"],
                       ["", ""], ["", ""]], visible=4)
    usr = Comp("usr", "GuiUserArea", children=[
        Comp("lblCUST", "GuiLabel", text="客戶", box=(10, 100, 60, 20)),
        Comp("ctxtVBCOM-KUNDE", "GuiCTextField", text="", box=(100, 100, 120, 20)),
        Comp("txt%_S_DATE_%_APP_%-TEXT", "GuiTextField", text="日期起", box=(10, 130, 80, 20),
             changeable=False, name="%_S_DATE_%_APP_%-TEXT"),
        Comp("ctxtS_DATE-LOW", "GuiCTextField", text="20260101", box=(100, 130, 100, 20)),
        Comp("lblTO", "GuiLabel", text="到", box=(210, 130, 25, 20)),
        Comp("ctxtS_DATE-HIGH", "GuiCTextField", text="", box=(240, 130, 100, 20)),
        Comp("lblSTAT", "GuiLabel", text="狀態", box=(10, 160, 60, 20)),
        Combo("cmbSTATUS", [("A", "未結"), ("C", "已結")], "A", box=(100, 160, 100, 20)),
        Comp("lblPW", "GuiLabel", text="密碼", box=(400, 100, 50, 20)),
        Comp("pwdPASS", "GuiPasswordField", text="hunter2", box=(460, 100, 100, 20)),
        Comp("lblRO", "GuiLabel", text="公司", box=(400, 130, 50, 20)),
        Comp("ctxtBUKRS", "GuiCTextField", text="1000", box=(460, 130, 60, 20), changeable=False),
        Comp("chkOPEN", "GuiCheckBox", text="只顯示未結", box=(10, 190, 150, 20), Selected=False),
        Comp("radR1", "GuiRadioButton", text="明細", box=(10, 215, 80, 20), Selected=True),
        Comp("radR2", "GuiRadioButton", text="彙總", box=(100, 215, 80, 20), Selected=False),
        Comp("btnRUN", "GuiButton", text="執行", tooltip="執行 (F8)", box=(10, 250, 80, 24)),
        Comp("btnDL", "GuiButton", text="下載", box=(100, 250, 80, 24)),
        Comp("btnICON", "GuiButton", text="", tooltip="重新整理", box=(190, 250, 24, 24)),
        tabs, gridbox, tc,
    ])
    sbar = Comp("sbar", "GuiStatusbar", text="", MessageType="")
    wnd = Window("wnd[0]", "GuiMainWindow", "查詢", [mbar, tbar, usr, sbar])

    def on_vkey(n):
        if n == 0 and okcd.Text.lower().startswith("/n"):
            code = okcd.Text[2:].upper()
            okcd.Text = ""
            if code == "ZZBAD":
                sbar.MessageType = "E"
                sbar.Text = "交易 ZZBAD 不存在"
            else:
                sbar.MessageType = ""
                session.Info.Transaction = code
                wnd.Text = f"畫面 {code}"
    wnd.on_vkey = on_vkey
    return wnd


def build_session(conn, index):
    s = Session(conn, index)
    s.set_children([main_window(s)])
    s.parent = conn
    return s


def file_dialog(window_local="wnd[1]", path_id="ctxtDY_PATH", name_id="ctxtDY_FILENAME",
                path_label="目錄", name_label="檔名") -> Window:
    path = Comp(path_id, "GuiCTextField", text="C:\\old", box=(300, 300, 300, 20))
    name = Comp(name_id, "GuiCTextField", text="", box=(300, 330, 300, 20))
    gen = Comp("btn[0]", "GuiButton", text="產生", box=(300, 400, 60, 22))
    wnd = Window(window_local, "GuiModalWindow", "另存清單到檔案", [
        Comp("usr", "GuiUserArea", children=[
            Comp("lblP", "GuiLabel", text=path_label, box=(200, 300, 80, 20)), path,
            Comp("lblN", "GuiLabel", text=name_label, box=(200, 330, 80, 20)), name,
        ]),
        Comp("tbar[0]", "GuiToolbar", children=[gen, Comp("btn[12]", "GuiButton", text="取消", box=(370, 400, 60, 22))]),
    ], box=(180, 250, 500, 200))

    def generate():
        target = Path(path.Text) / name.Text
        target.write_text("訂單\t客戶\n1000\tC001\n", encoding="utf-8")
        wnd.session().generated = (path.Text, name.Text)
        close_popup(wnd)
    gen.on_press = generate
    return wnd


def format_popup(then) -> Window:
    radios = [
        Comp("radSPOPLI-SELFLAG[0,0]", "GuiRadioButton", text="未轉換", box=(200, 300, 150, 20), Selected=True),
        Comp("radSPOPLI-SELFLAG[1,0]", "GuiRadioButton", text="試算表", box=(200, 320, 150, 20), Selected=False),
        Comp("radSPOPLI-SELFLAG[2,0]", "GuiRadioButton", text="RTF 格式", box=(200, 340, 150, 20), Selected=False),
    ]
    ok = Comp("btn[0]", "GuiButton", text="", tooltip="繼續 (Enter)", box=(300, 400, 22, 22))
    wnd = Window("wnd[1]", "GuiModalWindow", "另存清單到檔案...", [
        Comp("usr", "GuiUserArea", children=[Comp("sub", "GuiSimpleContainer", children=radios)]),
        Comp("tbar[0]", "GuiToolbar", children=[ok]),
    ], box=(180, 250, 400, 200))

    def proceed():
        session = wnd.session()
        session.format = next(r.Text for r in radios if r.Selected)
        close_popup(wnd)
        session.add(then())
    ok.on_press = proceed
    return wnd


def close_popup(wnd):
    wnd.parent._children.remove(wnd)


class Clock:
    def __init__(self):
        self.t = 0.0
        self.hooks = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s
        for hook in list(self.hooks):
            hook(self.t)


@pytest.fixture
def sap(tmp_path):
    app = App()
    conn = app.add_connection("PRD - 正式機")
    clock = Clock()
    drv = SapDriver(output_dir=tmp_path / "out", com=app, clock=clock.now, sleep=clock.sleep,
                    landscape=tmp_path / "none.xml")
    drv.open(Start(system="sap"))
    ses = conn._children[0]
    return SimpleNamespace(app=app, conn=conn, ses=ses, drv=drv, clock=clock, tmp=tmp_path,
                           find=lambda i: ses.FindById(i))


# ---------------------------------------------------------------- 掃描

def _by_ref(elements):
    return {e.ref: e for e in elements}


def test_driver_satisfies_protocol():
    drv = SapDriver(com=App())
    assert isinstance(drv, Driver)
    assert drv.close_popup() is False


def test_scan_labels_from_left_label(sap):
    els = _by_ref(sap.drv.scan())
    cust = els["wnd[0]/usr/ctxtVBCOM-KUNDE"]
    assert cust.label == "客戶" and cust.kind == "field" and cust.editable
    assert cust.cues.id == "wnd[0]/usr/ctxtVBCOM-KUNDE" and cust.cues.type == "GuiCTextField"
    assert cust.box == (100, 100, 120, 20)
    assert cust.context.window == "wnd[0]" and cust.context.tcode == "SESSION_MANAGER"


def test_scan_selection_screen_text_and_nearest_label(sap):
    els = _by_ref(sap.drv.scan())
    assert els["wnd[0]/usr/ctxtS_DATE-LOW"].label == "日期起"
    assert els["wnd[0]/usr/ctxtS_DATE-HIGH"].label == "到"     # 最近的左邊標籤
    assert els["wnd[0]/usr/txt%_S_DATE_%_APP_%-TEXT"].kind == "text"


def test_scan_kinds_and_types(sap):
    els = _by_ref(sap.drv.scan())
    assert els["wnd[0]/usr/btnRUN"].kind == "button" and els["wnd[0]/usr/btnRUN"].cues.text == "執行"
    assert els["wnd[0]/usr/tabsTABS/tabpT1"].kind == "tab"
    grid = els["wnd[0]/usr/cntlGRID/shellcont/shell"]
    assert grid.kind == "table" and grid.cues.type == "GuiGridView" and grid.value is None
    assert els["wnd[0]/usr/tblTC"].kind == "table"
    assert els["wnd[0]/mbar/menu[0]"].kind == "menu"
    assert "wnd[0]/mbar/menu[0]/menu[1]" not in els            # 選單只列第一層
    assert els["wnd[0]/usr/cmbSTATUS"].kind == "field" and els["wnd[0]/usr/cmbSTATUS"].label == "狀態"
    assert els["wnd[0]/usr/chkOPEN"].kind == "button" and els["wnd[0]/usr/chkOPEN"].label == "只顯示未結"
    assert els["wnd[0]/sbar"].label == "狀態列"
    # 分頁底下的子畫面也掃得到
    assert els["wnd[0]/usr/tabsTABS/tabpT1/ssubSUB/txtNOTE"].label == "備註"


def test_scan_values_password_and_readonly(sap):
    els = _by_ref(sap.drv.scan())
    assert els["wnd[0]/usr/ctxtS_DATE-LOW"].value == "20260101"
    assert els["wnd[0]/usr/pwdPASS"].value is None                 # 密碼不回傳
    ro = els["wnd[0]/usr/ctxtBUKRS"]
    assert ro.label == "公司" and not ro.editable


def test_scan_button_label_falls_back_to_tooltip(sap):
    els = _by_ref(sap.drv.scan())
    assert els["wnd[0]/usr/btnICON"].label == "重新整理"
    assert els["wnd[0]/tbar[0]/btn[3]"].label == "返回 (F3)"


def test_scan_defaults_to_top_popup(sap):
    sap.ses.add(file_dialog())
    els = sap.drv.scan()
    assert els and all(e.ref.startswith("wnd[1]/") for e in els)
    assert {e.label for e in els if e.kind == "field"} == {"目錄", "檔名"}
    assert any(e.ref.startswith("wnd[0]/") for e in sap.drv.scan("wnd[0]"))


def test_scan_bad_window_name(sap):
    with pytest.raises(DriverError):
        sap.drv.scan("usr")
    with pytest.raises(NotFound):
        sap.drv.scan("wnd[3]")


# ---------------------------------------------------------------- 定位

def test_locate_by_id(sap):
    m = sap.drv.locate(Cues(id="wnd[0]/usr/ctxtVBCOM-KUNDE", label="客戶"))
    assert m.used == "id" and m.confidence == 1 and m.drift is None


def test_locate_drift_when_id_changed(sap):
    sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE").local = "ctxtVBCOM-KUNNR2"
    m = sap.drv.locate(Cues(id="wnd[0]/usr/ctxtVBCOM-KUNDE", label="客戶"), timeout=0)
    assert m.used == "label" and m.confidence < 1
    assert m.element.ref == "wnd[0]/usr/ctxtVBCOM-KUNNR2"
    assert m.drift is not None and m.drift.id == "wnd[0]/usr/ctxtVBCOM-KUNNR2"


def test_locate_by_type_and_text(sap):
    m = sap.drv.locate(Cues(type="GuiButton", text="下載"), timeout=0)
    assert m.used == "text" and m.element.ref == "wnd[0]/usr/btnDL"


def test_locate_by_near(sap):
    m = sap.drv.locate(Cues(near=Near(label="狀態", side="right")), timeout=0)
    assert m.used == "near" and m.element.ref == "wnd[0]/usr/cmbSTATUS" and m.confidence < 1


def test_locate_ambiguous_label(sap):
    usr = sap.find("wnd[0]/usr")
    usr.add(Comp("btnRUN2", "GuiButton", text="執行", box=(10, 600, 80, 24)))
    with pytest.raises(Ambiguous) as info:
        sap.drv.locate(Cues(label="執行"), timeout=0)
    assert len(info.value.candidates) == 2


def test_locate_ambiguous_resolved_by_type(sap):
    usr = sap.find("wnd[0]/usr")
    usr.add(Comp("lblX", "GuiLabel", text="下載", box=(500, 600, 60, 20)))
    m = sap.drv.locate(Cues(label="下載", type="GuiButton"), timeout=0)
    assert m.element.ref == "wnd[0]/usr/btnDL"


def test_locate_not_found_waits_until_timeout(sap):
    with pytest.raises(NotFound):
        sap.drv.locate(Cues(id="wnd[0]/usr/ctxtNOPE", label="不存在"), timeout=2)
    assert sap.clock.t >= 2


def test_locate_waits_for_element_to_appear(sap):
    usr = sap.find("wnd[0]/usr")
    sap.clock.hooks.append(lambda t: t >= 1 and not any(c.local == "btnLATE" for c in usr._children)
                           and usr.add(Comp("btnLATE", "GuiButton", text="稍後", box=(1, 1, 5, 5))))
    m = sap.drv.locate(Cues(id="wnd[0]/usr/btnLATE"), timeout=5)
    assert m.used == "id"


def test_locate_in_context_window(sap):
    sap.ses.add(file_dialog())
    m = sap.drv.locate(Cues(label="客戶"), Context(window="wnd[0]"), timeout=0)
    assert m.element.ref == "wnd[0]/usr/ctxtVBCOM-KUNDE"
    m = sap.drv.locate(Cues(label="檔名"), timeout=0)
    assert m.element.ref == "wnd[1]/usr/ctxtDY_FILENAME"


def test_locate_id_not_in_scan_uses_find_by_id(sap):
    m = sap.drv.locate(Cues(id="wnd[0]/mbar/menu[0]/menu[1]"), timeout=0)
    assert m.used == "id" and m.element.kind == "menu" and m.element.label == "匯出"


# ---------------------------------------------------------------- 操作

def test_input_text_field(sap):
    sap.drv.input("wnd[0]/usr/ctxtVBCOM-KUNDE", "C001")
    assert sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE").Text == "C001"


def test_input_combobox_by_key_and_by_text(sap):
    sap.drv.input("wnd[0]/usr/cmbSTATUS", "C")
    assert sap.find("wnd[0]/usr/cmbSTATUS").Key == "C"
    sap.drv.input("wnd[0]/usr/cmbSTATUS", "未結")
    assert sap.find("wnd[0]/usr/cmbSTATUS").Key == "A"
    with pytest.raises(NotFound):
        sap.drv.input("wnd[0]/usr/cmbSTATUS", "不存在的選項")


def test_input_readonly_and_unknown_ref(sap):
    with pytest.raises(DriverError, match="不能輸入"):
        sap.drv.input("wnd[0]/usr/ctxtBUKRS", "2000")
    with pytest.raises(NotFound):
        sap.drv.input("wnd[0]/usr/ctxtGONE", "x")


def test_click_button_tab_radio_checkbox(sap):
    sap.drv.click("wnd[0]/usr/btnRUN")
    assert sap.find("wnd[0]/usr/btnRUN").presses == 1
    sap.drv.click("wnd[0]/usr/tabsTABS/tabpT2")
    assert sap.find("wnd[0]/usr/tabsTABS/tabpT2").Selected
    sap.drv.click("wnd[0]/usr/radR2")
    assert sap.find("wnd[0]/usr/radR2").Selected and not sap.find("wnd[0]/usr/radR1").Selected
    sap.drv.click("wnd[0]/usr/chkOPEN")
    assert sap.find("wnd[0]/usr/chkOPEN").Selected
    sap.drv.click("wnd[0]/usr/chkOPEN")
    assert not sap.find("wnd[0]/usr/chkOPEN").Selected


def test_vkey_table():
    assert VKEYS["enter"] == 0 and VKEYS["f2"] == 2 and VKEYS["back"] == 3 and VKEYS["f8"] == 8
    assert VKEYS["ctrl+s"] == 11 and VKEYS["f12"] == 12 and VKEYS["escape"] == 12
    assert VKEYS["shift+f1"] == 13 and VKEYS["shift+f12"] == 24
    assert VKEYS["ctrl+f1"] == 25 and VKEYS["ctrl+shift+f12"] == 48
    assert VKEYS["pageup"] == 81 and VKEYS["pagedown"] == 82


def test_key_goes_to_top_window(sap):
    sap.drv.key("F8")
    sap.drv.key("Ctrl + S")
    assert sap.ses.vkeys[-2:] == [("wnd[0]", 8), ("wnd[0]", 11)]
    sap.ses.add(file_dialog())
    sap.drv.key("Enter")
    assert sap.ses.vkeys[-1] == ("wnd[1]", 0)
    with pytest.raises(Unsupported):
        sap.drv.key("Tab")


def test_read_values(sap):
    assert sap.drv.read("wnd[0]/usr/ctxtS_DATE-LOW") == "20260101"
    assert sap.drv.read("wnd[0]/usr/cmbSTATUS") == "未結"
    assert sap.drv.read("wnd[0]/usr/chkOPEN") == ""
    assert sap.drv.read("wnd[0]/usr/cntlGRID/shellcont/shell") == "25"


def test_highlight_and_close_clears(sap):
    sap.drv.highlight("wnd[0]/usr/btnRUN")
    assert sap.find("wnd[0]/usr/btnRUN").visualized is True
    sap.drv.highlight("wnd[0]/usr/btnDL", True)
    sap.drv.highlight("wnd[0]/usr/btnDL", False)
    assert sap.find("wnd[0]/usr/btnDL").visualized is False
    btn = sap.find("wnd[0]/usr/btnRUN")
    sap.drv.close()
    assert btn.visualized is False
    sap.drv.close()   # 重複呼叫不出錯
    with pytest.raises(DriverError):
        sap.drv.scan()


# ---------------------------------------------------------------- 表格

GRID = "wnd[0]/usr/cntlGRID/shellcont/shell"


def test_read_grid_scrolls_to_load_all_rows(sap):
    t = sap.drv.read_table(GRID)
    assert t.columns == ["訂單", "客戶", "金額"]
    assert len(t.rows) == 25 and t.total_rows == 25
    assert t.rows[24] == ["1024", "C001", "240"]
    assert all(r[0] for r in t.rows)             # 沒有因為沒載入而空白的列


def test_read_grid_columns_and_max_rows(sap):
    t = sap.drv.read_table(GRID, columns=["金額", "訂單"], max_rows=12)
    assert t.columns == ["金額", "訂單"] and len(t.rows) == 12 and t.total_rows == 25
    assert t.rows[11] == ["110", "1011"]
    with pytest.raises(NotFound):
        sap.drv.read_table(GRID, columns=["不存在"])


def test_read_table_control_scrolls_and_trims_blank_rows(sap):
    t = sap.drv.read_table("wnd[0]/usr/tblTC")
    assert t.columns == ["物料", "數量"]
    assert [r[0] for r in t.rows] == ["M1", "M2", "M3", "M4", "M5", "M6"]
    assert t.total_rows == 8
    assert sap.find("wnd[0]/usr/tblTC").bar.Position == 0     # 讀完捲回最上面


def test_read_table_rejects_non_table(sap):
    with pytest.raises(DriverError):
        sap.drv.read_table("wnd[0]/usr/btnRUN")


def test_alv_read_special(sap):
    t = sap.drv.special("alv_read", ref=GRID, columns=["客戶"])
    assert t.columns == ["客戶"] and len(t.rows) == 25
    with pytest.raises(DriverError):
        sap.drv.special("alv_read", ref="wnd[0]/usr/tblTC")


# ---------------------------------------------------------------- 下載與匯出

def _wire_download(sap, **dialog):
    folder = sap.tmp / "dl"
    sap.find("wnd[0]/usr/btnDL").on_press = lambda: sap.ses.add(format_popup(lambda: file_dialog(**dialog)))
    return folder


def test_download_handles_format_popup_and_save_dialog(sap):
    folder = _wire_download(sap)
    path = sap.drv.download("wnd[0]/usr/btnDL", folder, "orders.txt")
    assert path == folder / "orders.txt" and path.read_text(encoding="utf-8").startswith("訂單")
    assert sap.ses.generated == (str(folder), "orders.txt")
    assert sap.ses.format == "試算表"            # .txt 視為試算表
    assert len(sap.ses._children) == 1          # 彈窗都關了


def test_download_unconverted_for_other_extension(sap):
    folder = _wire_download(sap)
    sap.drv.download("wnd[0]/usr/btnDL", folder, "list.dat")
    assert sap.ses.format == "未轉換"


def test_download_same_name_not_overwritten(sap):
    folder = _wire_download(sap)
    folder.mkdir(parents=True)
    (folder / "orders.txt").write_text("舊的", encoding="utf-8")
    path = sap.drv.download("wnd[0]/usr/btnDL", folder, "orders.txt")
    assert path.name == "orders (2).txt"
    assert (folder / "orders.txt").read_text(encoding="utf-8") == "舊的"


def test_download_dialog_found_by_label_when_ids_differ(sap):
    folder = _wire_download(sap, path_id="ctxtRLGRAP-PATH", name_id="ctxtRLGRAP-FILE")
    path = sap.drv.download("wnd[0]/usr/btnDL", folder, "a.txt")
    assert path.exists()


def test_download_unknown_popup_asks_for_probe(sap):
    unknown = Window("wnd[1]", "GuiModalWindow", "資訊", [
        Comp("usr", "GuiUserArea", children=[Comp("lblMSG", "GuiLabel", text="沒有資料", box=(1, 1, 50, 20))])])
    sap.find("wnd[0]/usr/btnDL").on_press = lambda: sap.ses.add(unknown)
    with pytest.raises(NotFound, match="sap-probe"):
        sap.drv.download("wnd[0]/usr/btnDL", sap.tmp / "dl", "a.txt")


def test_download_times_out_without_dialog(sap):
    with pytest.raises(DriverTimeout):
        sap.drv.download("wnd[0]/usr/btnRUN", sap.tmp / "dl", "a.txt", timeout=3)


def test_download_waits_for_file_size_to_settle(sap):
    folder = sap.tmp / "dl"
    dialog = file_dialog()
    sap.find("wnd[0]/usr/btnDL").on_press = lambda: sap.ses.add(dialog)
    # 讓「產生」只建立空檔，過一會兒才寫入內容
    btn = dialog._children[1]._children[0]

    def slow():
        target = folder / "slow.txt"
        target.write_bytes(b"")
        close_popup(dialog)
        sap.clock.hooks.append(lambda t: target.stat().st_size == 0 and t > 1 and target.write_bytes(b"data"))
    btn.on_press = slow
    path = sap.drv.download("wnd[0]/usr/btnDL", folder, "slow.txt", timeout=30)
    assert path.read_bytes() == b"data"


def _wire_export(sap):
    grid = sap.find(GRID)

    def on_export(item):
        if item == "&XXL":
            sheet = Window("wnd[1]", "GuiModalWindow", "選擇試算表", [
                Comp("usr", "GuiUserArea", children=[Combo("cmbG_LISTBOX", [("31", "Excel (XLSX)")], "31",
                                                           box=(200, 300, 200, 20))]),
                Comp("tbar[0]", "GuiToolbar", children=[Comp("btn[0]", "GuiButton", tooltip="繼續", box=(1, 1, 5, 5))]),
            ])
            ok = sheet._children[1]._children[0]

            def proceed():
                close_popup(sheet)
                sap.ses.add(file_dialog())
            ok.on_press = proceed
            sap.ses.add(sheet)
        else:
            sap.ses.add(format_popup(file_dialog))
    grid.on_export = on_export
    return grid


def test_alv_export_xlsx(sap):
    grid = _wire_export(sap)
    path = sap.drv.special("alv_export", ref=GRID, folder=sap.tmp / "x", filename="訂單.xlsx")
    assert path.exists() and path.name == "訂單.xlsx"
    assert grid.context_pressed == ["&MB_EXPORT"] and grid.menu_selected == ["&XXL"]


def test_alv_export_local_file_uses_default_output_dir(sap):
    grid = _wire_export(sap)
    path = sap.drv.alv_export(GRID, None, "list.txt")
    assert path.parent == sap.tmp / "out" and grid.menu_selected == ["&PC"]


def test_alv_export_missing_toolbar_or_menu(sap):
    grid = _wire_export(sap)
    grid.menu = ["&PC"]
    with pytest.raises(DriverError, match="匯出選單"):
        sap.drv.alv_export(GRID, sap.tmp, "a.xlsx")
    grid.toolbar = ["&SORT_ASC"]
    with pytest.raises(NotFound, match="匯出"):
        sap.drv.alv_export(GRID, sap.tmp, "a.xlsx")
    with pytest.raises(DriverError):
        sap.drv.alv_export("wnd[0]/usr/tblTC", sap.tmp, "a.xlsx")


def test_unique_path(tmp_path):
    assert unique_path(tmp_path, "../a.txt") == tmp_path / "_a.txt"
    assert unique_path(tmp_path, "訂單_2026/12/17.xlsx").name == "訂單_2026_12_17.xlsx"   # Gemini #11
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "a (2).txt").write_text("x")
    assert unique_path(tmp_path, "a.txt").name == "a (3).txt"
    assert unique_path(tmp_path, "").name == "export"
    assert sap_mod.TCODE.match("F-02") and not sap_mod.TCODE.match("-F02")   # Gemini #10


# ---------------------------------------------------------------- 連線

LANDSCAPE = """<?xml version="1.0" encoding="UTF-8"?>
<Landscape updated="2026-01-01" version="1" generator="SAP GUI for Windows">
  <Services>
    <Service type="SAPGUI" uuid="1" name="PRD - 正式機" systemid="PRD" server="h:3200"/>
    <Service type="SAPGUI" uuid="2" name="QAS - 測試機" systemid="QAS" server="h:3201"/>
    <Service type="NWBC" uuid="3" name="NWBC 入口"/>
  </Services>
</Landscape>"""


def test_list_connections_open_plus_landscape(tmp_path):
    xml = tmp_path / "SAPUILandscape.xml"
    xml.write_text(LANDSCAPE, encoding="utf-8")
    app = App()
    app.add_connection("PRD - 正式機")
    app.add_connection("DEV - 開發機")
    drv = SapDriver(com=app, landscape=xml)
    assert drv.special("list_connections") == ["PRD - 正式機", "DEV - 開發機", "QAS - 測試機"]


def test_list_connections_without_landscape(tmp_path):
    app = App()
    app.add_connection("PRD - 正式機")
    assert SapDriver(com=app, landscape=tmp_path / "missing.xml").list_connections() == ["PRD - 正式機"]
    (tmp_path / "bad.xml").write_text("<not xml", encoding="utf-8")
    assert read_landscape(tmp_path / "bad.xml") == []


def test_read_landscape_from_appdata(tmp_path, monkeypatch):
    folder = tmp_path / "SAP" / "Common"
    folder.mkdir(parents=True)
    (folder / "SAPUILandscape.xml").write_text(LANDSCAPE, encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert read_landscape() == ["PRD - 正式機", "QAS - 測試機"]


def test_open_existing_connection_enters_tcode(tmp_path):
    app = App()
    app.add_connection("DEV - 開發機")
    prd = app.add_connection("PRD - 正式機")
    drv = SapDriver(com=app)
    drv.open(Start(system="sap", connection="PRD - 正式機", tcode="va05"))
    ses = prd._children[0]
    assert ses.Info.Transaction == "VA05" and ses.vkeys == [("wnd[0]", 0)]
    assert app.opened == []


def test_open_opens_new_connection(tmp_path):
    app = App()
    drv = SapDriver(com=app)
    drv.open(Start(system="sap", connection="QAS - 測試機", tcode="/nSE16N"))
    assert app.opened == [("QAS - 測試機", True)]
    assert app._children[0]._children[0].Info.Transaction == "SE16N"
    with pytest.raises(DriverError, match="開不了"):
        SapDriver(com=App()).open(Start(system="sap", connection="壞掉的連線"))


def test_open_waits_for_login(tmp_path):
    app = App()
    conn = app.add_connection("PRD")
    ses = conn._children[0]
    ses.Info.Transaction = "S000"
    clock = Clock()
    clock.hooks.append(lambda t: t > 3 and setattr(ses.Info, "Transaction", "SMEN"))
    drv = SapDriver(com=app, clock=clock.now, sleep=clock.sleep)
    drv.open(Start(system="sap", connection="PRD", tcode="VA05"), timeout=10)
    assert ses.Info.Transaction == "VA05"
    ses.Info.Transaction = "S000"
    clock.hooks.clear()
    with pytest.raises(DriverTimeout, match="登入"):
        SapDriver(com=app, clock=clock.now, sleep=clock.sleep).open(Start(system="sap"), timeout=1)


def test_open_without_sessions_or_server_disabled():
    with pytest.raises(DriverError, match="SAP Logon"):
        SapDriver(com=App()).open(Start(system="sap"))
    app = App()
    app.add_connection("PRD", disabled=True)
    with pytest.raises(DriverError, match="user_scripting"):
        SapDriver(com=app).open(Start(system="sap"))
    with pytest.raises(DriverError, match="user_scripting"):
        SapDriver(com=app).open(Start(system="sap", connection="PRD"))


def test_bad_or_dangerous_tcode_rejected(sap):
    for code in ("VA05; /nex", "EX", "/nEND", "a b"):
        with pytest.raises(DriverError, match="交易代碼"):
            sap.drv.reset(Start(system="sap", tcode=code))
    sap.drv.reset(Start(system="sap", tcode="/SAPAPO/RES01"))
    assert sap.ses.Info.Transaction == "/SAPAPO/RES01"


def test_tcode_error_in_statusbar(sap):
    with pytest.raises(DriverError, match="狀態列"):
        sap.drv.reset(Start(system="sap", tcode="ZZBAD"))


def test_wait_ready(sap):
    sap.ses.Busy = True
    sap.clock.hooks.append(lambda t: t > 1 and setattr(sap.ses, "Busy", False))
    sap.drv.wait_ready(timeout=5)
    sap.ses.Busy = True
    sap.clock.hooks.clear()
    with pytest.raises(DriverTimeout):
        sap.drv.wait_ready(timeout=2)


def test_reset_closes_popups_and_reenters_tcode(sap):
    sap.drv.reset(Start(system="sap", tcode="VA05"))
    popup = file_dialog()
    popup.on_vkey = lambda n: n == 12 and close_popup(popup)
    sap.ses.add(popup)
    sap.drv.reset(Start(system="sap", tcode="VA05"))
    assert ("wnd[1]", 12) in sap.ses.vkeys and len(sap.ses._children) == 1
    assert sap.ses.vkeys[-1] == ("wnd[0]", 0) and sap.ses.Info.Transaction == "VA05"


def test_reset_unresponsive_session_creates_new_one(sap):
    old = sap.ses
    old.Busy = True
    sap.drv.reset(Start(system="sap", tcode="VA05"), timeout=12)
    assert old.created == 1 and sap.conn.closed == ["/app/con[0]/ses[0]"]
    new = sap.conn._children[-1]
    assert new is not old and new.Info.Transaction == "VA05"
    assert old not in sap.conn._children


# ---------------------------------------------------------------- 位置、截圖

def test_screen_and_window_box(sap):
    assert sap.drv.screen_box("wnd[0]/usr/btnRUN") == (10, 250, 80, 24)
    assert sap.drv.screen_box("wnd[0]/usr/gone") is None
    assert sap.drv.screen_box("wnd[0]/sbar") is None      # 沒有大小
    assert sap.drv.window_box() == (0, 0, 1000, 700)
    sap.drv.move_window((0, 0, 800, 600))                  # 非 Windows：略過，不丟錯


def test_screenshot_uses_hardcopy_png(sap):
    path = sap.drv.screenshot(sap.tmp / "runs" / "shot.png")
    assert path.read_bytes().startswith(b"\x89PNG")
    assert sap.ses.hardcopy == (str(sap.tmp / "runs" / "shot.png"), 2)


# ---------------------------------------------------------------- 錄製

def test_watch_user_click_when_focus_moves(sap):
    sap.ses.focus = sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE")
    target = sap.find("wnd[0]/usr/btnRUN")
    sap.clock.hooks.append(lambda t: t > 1 and setattr(sap.ses, "focus", target))
    action = sap.drv.watch_user(timeout=10)
    assert action.kind == "click" and action.element.ref == "wnd[0]/usr/btnRUN" and action.element.label == "執行"


def test_watch_user_input_when_leaving_changed_field(sap):
    field = sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE")
    sap.ses.focus = field

    def user(t):
        if t > 1:
            field.Text = "C001"
        if t > 2:
            sap.ses.focus = sap.find("wnd[0]/usr/ctxtS_DATE-HIGH")
    sap.clock.hooks.append(user)
    action = sap.drv.watch_user(timeout=10)
    assert action.kind == "input" and action.value == "C001" and action.element.label == "客戶"


def test_watch_user_screen_change_and_timeout(sap):
    sap.ses.focus = sap.find("wnd[0]/usr/btnRUN")
    sap.clock.hooks.append(lambda t: t > 1 and setattr(sap.ses.Info, "Transaction", "VA03"))
    assert sap.drv.watch_user(timeout=10).kind == "key"
    sap.clock.hooks.clear()
    assert sap.drv.watch_user(timeout=2) is None


# ---------------------------------------------------------------- 其他

def test_capabilities():
    caps = SapDriver(com=App()).capabilities()
    assert caps.system == "sap" and caps.record and caps.screen_boxes
    assert caps.specials == ["list_connections", "alv_read", "alv_export"]
    assert any("腳本" in n for n in caps.notes)


def test_special_unsupported(sap):
    with pytest.raises(Unsupported):
        sap.drv.special("format_c_drive")


def test_not_connected_errors():
    drv = SapDriver(com=App())
    with pytest.raises(DriverError, match="還沒連上"):
        drv.wait_ready()


def test_logs_have_no_values(sap, caplog):
    caplog.set_level(logging.INFO, logger="webrelay")
    folder = _wire_download(sap)
    sap.drv.input("wnd[0]/usr/ctxtVBCOM-KUNDE", "SECRET-C999")
    sap.drv.download("wnd[0]/usr/btnDL", folder, "機密檔名.txt")
    sap.drv.list_connections()
    text = caplog.text
    assert "SECRET" not in text and "機密檔名" not in text and "正式機" not in text
    assert "sap input" in text


def test_probe_lists_sessions_and_elements_without_values():
    app = App()
    conn = app.add_connection("PRD - 正式機")
    conn._children[0].FindById("wnd[0]/usr/ctxtVBCOM-KUNDE").Text = "SECRET-C999"
    lines = probe(app)
    text = "\n".join(lines)
    assert "連線數：1" in text and "con[0]/ses[0]" in text and "系統 PRD" in text
    assert "wnd[0]/usr/ctxtVBCOM-KUNDE | GuiCTextField | 客戶" in text
    assert "SECRET" not in text and "hunter2" not in text and "正式機" not in text
    assert sum(1 for line in lines if line.startswith("  wnd[")) <= 30


def test_probe_reports_errors():
    app = App()
    app.add_connection("PRD", disabled=True)
    assert any("user_scripting" in line for line in probe(app))
    assert any("沒有可以操作" in line for line in probe(App()))


# ---------------------------------------------------------------- _sap_com

def test_attach_refuses_non_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(DriverError, match="Windows"):
        _sap_com.attach()
    with pytest.raises(DriverError, match="Windows"):
        SapDriver().open(Start(system="sap"))


def _fake_win32(monkeypatch, get_object):
    monkeypatch.setattr(sys, "platform", "win32")
    client = types.ModuleType("win32com.client")
    client.GetObject = get_object
    pkg = types.ModuleType("win32com")
    pkg.client = client
    monkeypatch.setitem(sys.modules, "win32com", pkg)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    monkeypatch.setitem(sys.modules, "pythoncom", None)


def test_attach_without_pywin32(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "win32com", None)
    monkeypatch.setitem(sys.modules, "win32com.client", None)
    with pytest.raises(DriverError, match="pywin32"):
        _sap_com.attach()


def test_attach_sap_not_running(monkeypatch):
    def get_object(name):
        raise ComError(_sap_com.MK_E_SYNTAX, "Invalid syntax")
    _fake_win32(monkeypatch, get_object)
    with pytest.raises(DriverError, match="SAP Logon"):
        _sap_com.attach()


def test_attach_local_scripting_disabled(monkeypatch):
    class SapGui:
        @property
        def GetScriptingEngine(self):
            raise ComError(-2147352567, "Exception occurred.")
    _fake_win32(monkeypatch, lambda name: SapGui())
    with pytest.raises(DriverError, match="啟用腳本"):
        _sap_com.attach()


def test_attach_success(monkeypatch):
    engine = App()
    _fake_win32(monkeypatch, lambda name: SimpleNamespace(GetScriptingEngine=engine))
    assert _sap_com.attach() is engine


def test_translate_com_errors():
    t = _sap_com.translate
    assert "啟用腳本" in str(t(ComError(-2147352567, "", "Scripting support is disabled")))
    assert "user_scripting" in str(t(ComError(-2147352567, "", "Scripting is disabled by the application server")))
    assert "關掉" in str(t(ComError(_sap_com.RPC_E_DISCONNECTED, "disconnected")))
    assert "忙" in str(t(ComError(_sap_com.RPC_E_CALL_REJECTED, "rejected")))
    generic = str(t(ComError(-2147352567, "", "secret detail C999")))
    assert "0x80020009" in generic and "C999" not in generic
    same = DriverError("x")
    assert t(same) is same


def test_operation_com_error_is_translated(sap):
    field = sap.find("wnd[0]/usr/ctxtVBCOM-KUNDE")

    class Broken:
        def __set__(self, obj, value):
            raise ComError(_sap_com.RPC_E_DISCONNECTED, "gone")

        def __get__(self, obj, owner=None):
            return ""
    field.__class__ = type("BrokenField", (Comp,), {"Text": Broken()})
    with pytest.raises(DriverError, match="關掉"):
        sap.drv.input("wnd[0]/usr/ctxtVBCOM-KUNDE", "x")
