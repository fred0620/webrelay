"""SAP 驅動：透過 SAP GUI Scripting 操作 SAP GUI for Windows，實作 contracts.driver.Driver。

分兩層：
- _sap_com.py：唯一碰 COM 的地方（接上 SAP GUI、把 COM 錯誤翻成白話、搬視窗）。
- 這個檔案：所有邏輯（掃描、定位、輸入、ALV 讀取與匯出、存檔對話框、錄製）。
  只透過 COM 物件的屬性與方法運作（Children、FindById、Id、Type、Text、Changeable、ScreenLeft…），
  所以測試時可以用 SapDriver(com=假的 GuiApplication) 換成假的物件樹，在 Linux 上完整測試。

用語：
- ref／id：去掉 /app/con[x]/ses[y]/ 前綴的相對 id，例如 wnd[0]/usr/ctxtVBCOM-KUNDE。
  只在這次 session 內有效；字典存的是 Cues.id，也是同樣的相對 id。
- 視窗：wnd[0] 是主視窗，wnd[1]、wnd[2]… 是彈出視窗（最大的編號在最上層）。

錄製（watch_user）只用輪詢 session.ActiveWindow.GuiFocus 與畫面變化：
SAP 的 Change 事件要用 DispatchWithEvents 並在同一執行緒抽訊息（PumpWaitingMessages），
和引擎的執行緒模型綁太緊，所以先不用；輪詢能錄到「游標移到哪個元素」「欄位內容變了」「畫面換了」。

日誌只記代號與數量（元素數、列數、錯誤代碼），不記欄位值、檔名、連線描述。
"""
from __future__ import annotations

import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Iterable

from ..contracts.driver import (Ambiguous, Box, Capabilities, DriverError, DriverTimeout, Match, NotFound,
                                ScannedElement, Table, Unsupported, UserAction)
from ..contracts.model import Context, Cues, Start
from ..filenames import clean_filename
from ..filenames import unique_path as _unique_path
from . import _sap_com

log = logging.getLogger("webrelay.drivers.sap")

# ---------- 常數表 ----------

# SAP 虛擬按鍵（GuiFrameWindow.SendVKey）。0／1／2／3／4／12／81／82 已對照官方與工具文件；
# Shift／Ctrl 組合依 SAP Menu Painter 的編號慣例（13–24、25–36、37–48），請負責人照清單確認。
VKEYS: dict[str, int] = {"enter": 0}
for _n in range(1, 13):
    VKEYS[f"f{_n}"] = _n
    VKEYS[f"shift+f{_n}"] = 12 + _n
    VKEYS[f"ctrl+f{_n}"] = 24 + _n
    VKEYS[f"ctrl+shift+f{_n}"] = 36 + _n
VKEYS.update({
    "ctrl+s": 11,          # 儲存＝F11
    "save": 11,
    "back": 3,             # 返回＝F3
    "escape": 12,          # 取消＝F12
    "esc": 12,
    "cancel": 12,
    "execute": 8,          # 執行＝F8
    "pageup": 81,
    "pagedown": 82,
})

FIELD_TYPES = {"GuiTextField", "GuiCTextField", "GuiPasswordField", "GuiComboBox", "GuiOkCodeField"}
KIND_BY_TYPE = {
    **{t: "field" for t in FIELD_TYPES},
    "GuiButton": "button",
    "GuiCheckBox": "button",
    "GuiRadioButton": "button",
    "GuiGridView": "table",
    "GuiTableControl": "table",
    "GuiTab": "tab",
    "GuiMenu": "menu",
    "GuiLabel": "text",
    "GuiStatusbar": "text",
}
# 這些容器往下找，但本身不算元素
CONTAINER_TYPES = {
    "GuiMainWindow", "GuiModalWindow", "GuiFrameWindow", "GuiUserArea", "GuiToolbar", "GuiMenubar",
    "GuiTabStrip", "GuiSimpleContainer", "GuiScrollContainer", "GuiCustomControl", "GuiContainerShell",
    "GuiSplitterShell", "GuiSplitter", "GuiBox", "GuiDockShell", "GuiTitlebar",
}
# 這些不往下找（表格的格子太多；選單只列第一層）
NO_DESCEND = {"GuiTableControl", "GuiGridView", "GuiMenu", "GuiComboBox", "GuiTab"}

ID_PREFIX = re.compile(r"^/app/con\[\d+\]/ses\[\d+\]/")
WND_PREFIX = re.compile(r"^(wnd\[\d+\])")
TCODE = re.compile(r"^(/[A-Za-z0-9_]+/)?[A-Za-z0-9_][A-Za-z0-9_-]{0,19}$")   # 允許 F-02、V-01（Gemini #10）
BLOCKED_TCODES = {"EX", "END", "ENDE", "NEX", "NEND"}   # /nex、/nend 會關掉或登出 SAP

# 存檔對話框（「另存清單到檔案」）的欄位：id 依 SAP 版本可能不同，用 id 結尾與標籤雙重線索
PATH_IDS = ("DY_PATH",)
NAME_IDS = ("DY_FILENAME",)
PATH_LABELS = ("目錄", "directory", "verzeichnis", "路徑", "path")
NAME_LABELS = ("檔名", "檔案名稱", "file name", "filename", "dateiname")
GENERATE_TEXTS = ("產生", "generate", "generieren", "建立")
# 格式彈窗（%PC）的選項文字
FORMAT_SPREADSHEET = ("試算表", "spreadsheet", "tabellenkalkulation", "電子表格")
FORMAT_UNCONVERTED = ("未轉換", "unconverted", "unkonvertiert")
SPREADSHEET_WINDOW = ("試算表", "spreadsheet", "tabellenkalkulation")
SPREADSHEET_EXT = {".xls", ".xlsx", ".xlsm", ".csv", ".tsv", ".txt"}

LOGIN_TCODES = {"S000", ""}
CELL_SEP = "::"        # ALV 格子的 ref：<表格 id>::<列>::<欄 id>（只在這次 session 內有效）
TC_CELL = re.compile(r"^(?P<base>.+)\[(?P<col>\d+),(?P<row>\d+)\]$")   # 表格控制項的格子 id 結尾 [欄,列]
ROW_TOLERANCE = 6     # 同一列：上緣差距在幾個像素內


def _rel(component_id: str) -> str:
    return ID_PREFIX.sub("", component_id or "")


def _norm(text: str | None) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text.rstrip(":：").strip().casefold()


def _get(obj: Any, name: str, default: Any = None) -> Any:
    try:
        value = getattr(obj, name)
    except Exception:  # noqa: BLE001  COM 物件沒有這個屬性時會丟錯
        return default
    return default if value is None else value


def _items(coll: Any) -> list[Any]:
    """COM 集合（GuiComponentCollection／GuiCollection）轉成 list。"""
    if coll is None:
        return []
    try:
        count = int(coll.Count)
    except Exception:  # noqa: BLE001
        try:
            return list(coll)
        except Exception:  # noqa: BLE001
            return []
    out = []
    for i in range(count):
        try:
            out.append(coll.ElementAt(i))
        except Exception:  # noqa: BLE001
            try:
                out.append(coll(i))
            except Exception:  # noqa: BLE001
                out.append(coll.Item(i))
    return out


def _type_key(obj: Any) -> str:
    """元素種類代號。GuiShell 依 SubType 細分（GridView → GuiGridView）。"""
    t = str(_get(obj, "Type", "") or "")
    if t == "GuiShell":
        sub = str(_get(obj, "SubType", "") or "")
        return f"Gui{sub}" if sub else t
    return t


def unique_path(folder: Path, filename: str) -> Path:
    """清理檔名（共用 webrelay.filenames），同名檔已存在時加 (2)、(3)…，不覆蓋。"""
    name = clean_filename(filename, "export")
    try:
        return _unique_path(folder, name)
    except ValueError as exc:
        raise DriverError(str(exc)) from None


def read_landscape(path: Path | None = None) -> list[str]:
    """讀 SAP Logon 的連線清單（SAPUILandscape.xml 的 Service name）。讀不到回空清單。"""
    if path is None:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return []
        path = Path(appdata) / "SAP" / "Common" / "SAPUILandscape.xml"
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return []
    names = []
    for el in root.iter():
        if el.tag.split("}")[-1] != "Service":
            continue
        if el.get("type") not in (None, "SAPGUI"):
            continue
        name = (el.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


class _Raw:
    """掃描時讀到的一個 COM 元素的屬性（只讀一次，避免重複 COM 呼叫）。"""
    __slots__ = ("obj", "id", "type", "name", "text", "tooltip", "left", "top", "width", "height", "changeable")

    def __init__(self, obj: Any):
        self.obj = obj
        self.id = _rel(str(_get(obj, "Id", "")))
        self.type = _type_key(obj)
        self.name = str(_get(obj, "Name", "") or "")
        self.text = str(_get(obj, "Text", "") or "") if self.type not in ("GuiGridView", "GuiTableControl", "GuiPasswordField") else ""
        self.tooltip = str(_get(obj, "Tooltip", "") or "")
        self.left = int(_get(obj, "ScreenLeft", 0) or 0)
        self.top = int(_get(obj, "ScreenTop", 0) or 0)
        self.width = int(_get(obj, "Width", 0) or 0)
        self.height = int(_get(obj, "Height", 0) or 0)
        self.changeable = bool(_get(obj, "Changeable", False))

    @property
    def is_label(self) -> bool:
        """可以當作別的欄位標籤的元素：GuiLabel，或選擇畫面的說明文字（不可改的 txt%_…）。"""
        if self.type == "GuiLabel":
            return True
        return self.type == "GuiTextField" and not self.changeable and self.name.startswith("%_")

    @property
    def kind(self) -> str:
        if self.is_label:
            return "text"
        return KIND_BY_TYPE.get(self.type, "other")


class SapDriver:
    """SAP GUI Scripting 驅動。同時只操作一個 session。

    output_dir：alv_export 沒給資料夾時的預設位置（預設 workspace/output）。
    com：測試用，注入假的 GuiApplication；沒給時第一次需要時才用 _sap_com.attach() 接上 SAP。
    """
    system = "sap"

    def __init__(self, output_dir: Path | None = None, com: Any = None, *, poll: float = 0.2,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 landscape: Path | None = None):
        self.output_dir = output_dir
        self._app = com
        self._conn: Any = None
        self._session: Any = None
        self._highlighted: set[str] = set()
        self._poll_s = poll
        self._clock = clock
        self._sleep = sleep
        self._landscape = landscape
        self._watch: dict | None = None
        self._shot_no = 0
        self.shots_dir: Path | None = None     # 指元素時「點之前」的截圖放哪裡（預設 workspace/runs/_point）

    # ---------- 連線 ----------

    def _application(self) -> Any:
        if self._app is None:
            self._app = _sap_com.attach()
        return self._app

    def _sess(self) -> Any:
        if self._session is None:
            raise DriverError("還沒連上 SAP。請先開始流程（開啟交易代碼）。")
        return self._session

    def _check_server(self, conn: Any) -> None:
        if _get(conn, "DisabledByServer", False):
            raise DriverError(_sap_com.MSG_SERVER_SCRIPTING_OFF)

    def _connections(self) -> list[Any]:
        app = self._application()
        try:
            return _items(app.Children)
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "connections") from exc

    def _sessions(self, conn: Any) -> list[Any]:
        self._check_server(conn)
        try:
            return _items(conn.Children)
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "sessions") from exc

    def capabilities(self) -> Capabilities:
        return Capabilities(
            system="sap", record=True, screen_boxes=True,
            specials=["list_connections", "alv_read", "alv_export"],
            notes=[
                "需要 SAP GUI for Windows，並開啟腳本功能（本機 SAP GUI 選項與 SAP 伺服器兩邊都要開）。",
                "建議在 SAP GUI 選項裡取消「腳本附加到 SAP GUI 時通知」，否則每次連線都會跳出確認視窗。",
                "錄製用輪詢方式：只能看出游標移到哪個元素、欄位內容與畫面是否改變。",
                "同一時間只操作一個 SAP 視窗（session）。",
            ])

    def open(self, start: Start, timeout: float = 30) -> None:
        conns = self._connections()
        session = conn = None
        if start.connection:
            want = _norm(start.connection)
            for c in conns:
                if _norm(str(_get(c, "Description", ""))) == want:
                    sessions = self._sessions(c)
                    if sessions:
                        conn, session = c, sessions[0]
                        break
            if session is None:
                try:
                    conn = self._application().OpenConnection(start.connection, True)
                except Exception as exc:  # noqa: BLE001
                    err = _sap_com.translate(exc, "OpenConnection")
                    if str(err).startswith("SAP GUI 回報錯誤"):
                        err = DriverError("開不了這個 SAP 連線。請確認 SAP Logon 裡有這個連線名稱，且可以手動登入。")
                    raise err from exc
                sessions = self._sessions(conn)
                if not sessions:
                    raise DriverError("SAP 連線開了，但沒有可以操作的視窗。請手動登入後再試一次。")
                session = sessions[0]
        else:
            for c in conns:
                sessions = self._sessions(c) if not _get(c, "DisabledByServer", False) else []
                if sessions:
                    conn, session = c, sessions[0]
                    break
            if session is None:
                if any(_get(c, "DisabledByServer", False) for c in conns):
                    raise DriverError(_sap_com.MSG_SERVER_SCRIPTING_OFF)
                raise DriverError("沒有已經開著的 SAP 視窗。請先打開 SAP Logon 並登入系統。")
        self._conn, self._session = conn, session
        log.info("sap open connections=%d", len(conns))
        self._wait_login(timeout)
        if start.tcode:
            self._enter_tcode(start.tcode)
        self.wait_ready(timeout)

    def _wait_login(self, timeout: float) -> None:
        """剛開的連線停在登入畫面時，等使用者自己登入（不代填密碼）。"""
        deadline = self._clock() + timeout
        while True:
            tcode = str(_get(_get(self._session, "Info"), "Transaction", "") or "")
            if tcode not in LOGIN_TCODES:
                return
            if self._clock() >= deadline:
                raise DriverTimeout("SAP 停在登入畫面。請先在 SAP 視窗裡登入，再按重試。")
            self._sleep(self._poll_s)

    def _enter_tcode(self, tcode: str) -> None:
        code = (tcode or "").strip()
        if code.lower().startswith("/n"):
            code = code[2:]
        if not TCODE.match(code) or code.upper() in BLOCKED_TCODES:
            raise DriverError("交易代碼格式不正確（只能是英數字，例如 VA05）。")
        session = self._sess()
        self._close_popups()
        try:
            okcd = session.FindById("wnd[0]/tbar[0]/okcd")
            okcd.Text = f"/n{code}"
            session.FindById("wnd[0]").SendVKey(0)
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "tcode") from exc
        self.wait_ready(30)
        bar = session.FindById("wnd[0]/sbar", False)
        if bar is not None and str(_get(bar, "MessageType", "")) in ("E", "A"):
            raise DriverError("SAP 狀態列顯示錯誤：可能交易代碼不存在，或你沒有這個交易的權限。")
        log.info("sap tcode entered")

    def _close_popups(self, limit: int = 5) -> None:
        """關掉彈出視窗（按取消 F12），回到主視窗。"""
        session = self._sess()
        for _ in range(limit):
            top = self._top_window()
            if top == "wnd[0]":
                return
            try:
                session.FindById(top).SendVKey(12)
            except Exception as exc:  # noqa: BLE001
                raise _sap_com.translate(exc, "close_popup") from exc
            self.wait_ready(10)
        if self._top_window() != "wnd[0]":
            raise DriverError("SAP 上有關不掉的彈出視窗，請手動關掉後再試一次。")

    def reset(self, start: Start, timeout: float = 30) -> None:
        if self._session is None:
            self.open(start, timeout)
            return
        responsive = True
        try:
            self.wait_ready(min(timeout, 10))
            if start.tcode:
                self._enter_tcode(start.tcode)
            else:
                self._close_popups()
        except DriverTimeout:
            responsive = False
        except DriverError as exc:
            if "交易代碼" in str(exc) or "狀態列" in str(exc):
                raise
            responsive = False
        if responsive:
            self.wait_ready(timeout)
            return
        log.info("sap session unresponsive, creating new session")
        self._replace_session(timeout)
        if start.tcode:
            self._enter_tcode(start.tcode)
        self.wait_ready(timeout)

    def _replace_session(self, timeout: float) -> None:
        """開新 session，關掉舊的（舊的沒回應時）。"""
        old = self._sess()
        conn = self._conn if self._conn is not None else _get(old, "Parent")
        if conn is None:
            raise DriverError("SAP 視窗沒有回應，也找不到它的連線。請手動關掉 SAP 視窗後重新開始。")
        before = {_rel(str(_get(s, "Id", ""))) for s in self._sessions(conn)}
        try:
            old.CreateSession()
        except Exception as exc:  # noqa: BLE001
            raise DriverError("SAP 視窗沒有回應，也開不了新視窗（可能已達視窗數上限）。請手動關掉一個 SAP 視窗後重試。") from exc
        deadline = self._clock() + timeout
        new = None
        while new is None:
            for s in self._sessions(conn):
                if _rel(str(_get(s, "Id", ""))) not in before:
                    new = s
                    break
            if new is None:
                if self._clock() >= deadline:
                    raise DriverTimeout("等不到新的 SAP 視窗開好。")
                self._sleep(self._poll_s)
        try:
            conn.CloseSession(str(_get(old, "Id", "")))
        except Exception:  # noqa: BLE001  關不掉舊的就算了，之後只操作新的
            log.info("sap close old session failed")
        self._session = new

    def close(self) -> None:
        for ref in list(self._highlighted):
            try:
                self.highlight(ref, False)
            except Exception:  # noqa: BLE001
                pass
        self._highlighted.clear()
        self._session = None
        self._conn = None
        self._app = None   # 只放開 COM 參考，不關 SAP

    def wait_ready(self, timeout: float = 30) -> None:
        session = self._sess()
        deadline = self._clock() + timeout
        while True:
            try:
                busy = bool(session.Busy)
            except Exception as exc:  # noqa: BLE001
                raise _sap_com.translate(exc, "busy") from exc
            if not busy:
                return
            if self._clock() >= deadline:
                raise DriverTimeout("SAP 還在處理中，等太久了。可以再等一下後按重試。")
            self._sleep(self._poll_s)

    # ---------- 元素 ----------

    def _find(self, ref: str) -> Any:
        if CELL_SEP in (ref or ""):
            ref = ref.split(CELL_SEP, 1)[0]    # ALV 格子：回表格本身，格子由呼叫端處理
        session = self._sess()
        try:
            obj = session.FindById(ref, False)
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "find") from exc
        if obj is None:
            raise NotFound("SAP 畫面上找不到這個元素（可能畫面已經換了）。")
        return obj

    def _top_window(self) -> str:
        session = self._sess()
        top = "wnd[0]"
        for i in range(1, 10):
            try:
                found = session.FindById(f"wnd[{i}]", False)
            except Exception:  # noqa: BLE001
                found = None
            if found is None:
                break
            top = f"wnd[{i}]"
        return top

    def _tcode(self) -> str | None:
        return str(_get(_get(self._session, "Info"), "Transaction", "") or "") or None

    def _walk(self, obj: Any, out: list[_Raw]) -> None:
        for child in _items(_get(obj, "Children")):
            raw = _Raw(child)
            if raw.type in CONTAINER_TYPES:
                self._walk(child, out)
                continue
            if raw.type in KIND_BY_TYPE or raw.is_label:
                out.append(raw)
            if raw.type == "GuiTab" or (raw.type not in NO_DESCEND and _get(child, "Children") is not None):
                # 已選的分頁底下是它的子畫面；其他未知容器也往下找
                self._walk(child, out)

    def _raws(self, window: str) -> list[_Raw]:
        wnd = self._find(window)
        out: list[_Raw] = []
        try:
            self._walk(wnd, out)
        except DriverError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "scan") from exc
        return out

    @staticmethod
    def _label_for(raw: _Raw, labels: list[_Raw]) -> str:
        if raw.kind in ("button", "tab", "menu"):
            return raw.text.strip() or raw.tooltip.strip()
        if raw.kind == "text":
            return "狀態列" if raw.type == "GuiStatusbar" else raw.text.strip()
        tol = max(ROW_TOLERANCE, raw.height // 2)
        best, best_gap = None, None
        for lab in labels:
            if lab is raw or not lab.text.strip():
                continue
            if abs(lab.top - raw.top) > tol:
                continue
            gap = raw.left - (lab.left + lab.width)
            if gap < -4:
                continue
            if best_gap is None or gap < best_gap:
                best, best_gap = lab, gap
        if best is not None:
            return best.text.strip().rstrip(":：").strip()
        if raw.type == "GuiOkCodeField":
            return raw.tooltip.strip() or "指令欄"
        return raw.tooltip.strip()

    def _element(self, raw: _Raw, window: str, labels: list[_Raw], tcode: str | None) -> ScannedElement:
        kind = raw.kind
        label = self._label_for(raw, labels)
        is_field = kind == "field"
        value = None
        if is_field and raw.type != "GuiPasswordField":
            value = raw.text
        text = raw.text.strip() if kind in ("button", "tab", "menu") and raw.text.strip() else None
        box = (raw.left, raw.top, raw.width, raw.height) if raw.width > 0 and raw.height > 0 else None
        return ScannedElement(
            ref=raw.id, kind=kind,  # type: ignore[arg-type]
            cues=Cues(id=raw.id, label=label or None, type=raw.type or None, text=text),
            context=Context(tcode=tcode, window=window),
            label=label, box=box, enabled=raw.changeable if kind == "button" else True,
            editable=is_field and raw.changeable,
            value=value)

    def scan(self, window: str | None = None) -> list[ScannedElement]:
        self._sess()
        win = window or self._top_window()
        if not WND_PREFIX.match(win):
            raise DriverError("視窗名稱不正確（應該像 wnd[0]、wnd[1]）。")
        raws = self._raws(win)
        labels = [r for r in raws if r.is_label]
        tcode = self._tcode()
        elements = [self._element(r, win, labels, tcode) for r in raws]
        log.info("sap scan window=%s elements=%d", win, len(elements))
        return elements

    def _element_from_obj(self, obj: Any) -> ScannedElement:
        raw = _Raw(obj)
        m = WND_PREFIX.match(raw.id)
        window = m.group(1) if m else "wnd[0]"
        return self._element(raw, window, [], self._tcode())

    # ---------- 定位 ----------

    def locate(self, cues: Cues, context: Context | None = None, timeout: float = 10) -> Match:
        deadline = self._clock() + max(timeout, 0)
        while True:
            try:
                return self._locate_once(cues, context)
            except Ambiguous:
                raise
            except NotFound:
                if self._clock() >= deadline:
                    raise
            self._sleep(self._poll_s)

    def _locate_once(self, cues: Cues, context: Context | None) -> Match:
        window = context.window if context and context.window else None
        if not window and cues.id:
            m = WND_PREFIX.match(cues.id)
            window = m.group(1) if m else None
        window = window or self._top_window()
        try:
            elements = self.scan(window)
        except NotFound:
            elements = []

        if cues.id:
            hits = [e for e in elements if e.ref == cues.id]
            if hits:
                return Match(element=hits[0], used="id")
            # 掃描沒列出的元素（例如表格裡的格子、第二層選單）直接用 id 找
            try:
                obj = self._sess().FindById(cues.id, False)
            except Exception:  # noqa: BLE001
                obj = None
            if obj is not None:
                return Match(element=self._element_from_obj(obj), used="id")

        def typed(pool: list[ScannedElement]) -> list[ScannedElement]:
            if cues.type:
                narrowed = [e for e in pool if e.cues.type == cues.type]
                return narrowed
            return pool

        def finish(hits: list[ScannedElement], used: str, confidence: float) -> Match | None:
            if len(hits) > 1:
                narrowed = typed(hits)
                if len(narrowed) == 1:
                    hits = narrowed
                else:
                    raise Ambiguous("畫面上有不只一個符合的元素，請指給我看是哪一個。", hits)
            if not hits:
                return None
            found = hits[0]
            drift = found.cues if cues.id and cues.id != found.ref else None
            return Match(element=found, used=used, confidence=confidence, drift=drift)  # type: ignore[arg-type]

        if cues.label:
            want = _norm(cues.label)
            hits = [e for e in elements if e.kind != "text" and _norm(e.label) == want]
            if not hits:
                hits = [e for e in elements if _norm(e.label) == want]
            found = finish(hits, "label", 0.8)
            if found:
                return found

        if cues.text:
            want = _norm(cues.text)
            hits = typed([e for e in elements if e.kind != "text" and want in (_norm(e.cues.text), _norm(e.label))])
            found = finish(hits, "text", 0.7)
            if found:
                return found

        if cues.near and cues.near.label:
            found = finish(self._near(elements, cues), "near", 0.6)
            if found:
                return found

        raise NotFound("依線索在 SAP 畫面上找不到這個元素，畫面可能改版了。")

    def _near(self, elements: list[ScannedElement], cues: Cues) -> list[ScannedElement]:
        near = cues.near
        assert near is not None
        want = _norm(near.label)
        anchors = [e for e in elements if e.kind == "text" and _norm(e.label) == want and e.box]
        pool = [e for e in elements if e.kind != "text" and e.box]
        if cues.type:
            pool = [e for e in pool if e.cues.type == cues.type]
        results: list[ScannedElement] = []
        for a in anchors:
            ax, ay, aw, ah = a.box  # type: ignore[misc]
            scored = []
            for e in pool:
                x, y, w, h = e.box  # type: ignore[misc]
                same_row = abs(y - ay) <= max(ROW_TOLERANCE, ah // 2)
                overlap_x = x < ax + aw and ax < x + w
                if near.side == "right" and same_row and x >= ax + aw - 4:
                    scored.append((x - (ax + aw), e))
                elif near.side == "left" and same_row and x + w <= ax + 4:
                    scored.append((ax - (x + w), e))
                elif near.side == "below" and y >= ay + ah - 2:
                    scored.append(((y - ay) + (0 if overlap_x else 10_000), e))
                elif near.side == "above" and y + h <= ay + 2:
                    scored.append(((ay - y) + (0 if overlap_x else 10_000), e))
            if scored:
                scored.sort(key=lambda s: s[0])
                if scored[0][1] not in results:
                    results.append(scored[0][1])
        return results

    # ---------- 操作 ----------

    def highlight(self, ref: str, on: bool = True) -> None:
        cell = self._cell(ref)
        if cell is not None:
            if on:
                try:
                    self._find(cell[0]).SetCurrentCell(cell[1], cell[2])
                except Exception:  # noqa: BLE001 高亮只是輔助
                    pass
            return
        obj = self._find(ref)
        try:
            obj.Visualize(bool(on))
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "visualize") from exc
        if on:
            self._highlighted.add(ref)
        else:
            self._highlighted.discard(ref)

    @staticmethod
    def _cell(ref: str) -> tuple[str, int, str] | None:
        if CELL_SEP not in (ref or ""):
            return None
        grid, row, col = ref.split(CELL_SEP, 2)
        return grid, int(row), col

    def input(self, ref: str, value: str) -> None:
        cell = self._cell(ref)
        if cell is not None:
            try:
                self._find(cell[0]).ModifyCell(cell[1], cell[2], value)
            except Exception as exc:  # noqa: BLE001
                raise _sap_com.translate(exc, "input") from exc
            return
        obj = self._find(ref)
        t = _type_key(obj)
        try:
            if t == "GuiComboBox":
                entries = [(str(_get(e, "Key", "")), str(_get(e, "Value", ""))) for e in _items(_get(obj, "Entries"))]
                key = next((k for k, _ in entries if k == value), None)
                if key is None:
                    key = next((k for k, v in entries if _norm(v) == _norm(value)), None)
                if key is None:
                    raise NotFound("下拉選單裡沒有這個選項。")
                obj.Key = key
            elif t == "GuiCheckBox":
                obj.Selected = _norm(value) in ("x", "1", "true", "是", "yes", "on")
            elif t in FIELD_TYPES:
                if not _get(obj, "Changeable", True):
                    raise DriverError("這個欄位現在不能輸入（唯讀或停用）。")
                obj.Text = value
            else:
                raise DriverError("這個元素不是可以輸入的欄位。")
        except DriverError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "input") from exc
        log.info("sap input type=%s", t)

    def click(self, ref: str) -> None:
        cell = self._cell(ref)
        if cell is not None:
            grid = self._find(cell[0])
            try:
                grid.SetCurrentCell(cell[1], cell[2])
                grid.Click(cell[1], cell[2])    # 熱點（藍色連結）用單擊；請負責人照測試清單確認
            except Exception as exc:  # noqa: BLE001
                raise _sap_com.translate(exc, "click") from exc
            log.info("sap click type=GridCell")
            return
        obj = self._find(ref)
        t = _type_key(obj)
        try:
            if t == "GuiButton":
                obj.Press()
            elif t in ("GuiTab", "GuiRadioButton", "GuiMenu"):
                obj.Select()
            elif t == "GuiCheckBox":
                obj.Selected = not bool(_get(obj, "Selected", False))
            elif t in FIELD_TYPES or t == "GuiLabel":
                obj.SetFocus()
            else:
                press = getattr(obj, "Press", None)
                if press is None:
                    raise Unsupported("這種 SAP 元素不能用點的。")
                press()
        except DriverError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "click") from exc
        log.info("sap click type=%s", t)

    def key(self, name: str) -> None:
        code = VKEYS.get(re.sub(r"\s+", "", (name or "")).lower())
        if code is None:
            raise Unsupported("SAP 不支援這個按鍵（可用 Enter、F1–F12、Shift／Ctrl＋F 鍵、Ctrl+S、Escape、PageUp、PageDown）。")
        try:
            self._find(self._top_window()).SendVKey(code)
        except DriverError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "key") from exc
        log.info("sap key vkey=%d", code)

    def read(self, ref: str) -> str:
        cell = self._cell(ref)
        if cell is not None:
            return str(self._find(cell[0]).GetCellValue(cell[1], cell[2]) or "")
        obj = self._find(ref)
        t = _type_key(obj)
        if t in ("GuiGridView", "GuiTableControl"):
            return str(int(_get(obj, "RowCount", 0) or 0))
        if t == "GuiCheckBox":
            return "X" if _get(obj, "Selected", False) else ""
        if t == "GuiComboBox":
            return str(_get(obj, "Value", "") or "")
        return str(_get(obj, "Text", "") or "")

    # ---------- 表格 ----------

    def read_table(self, ref: str, columns: list[str] | None = None, max_rows: int = 100_000) -> Table:
        obj = self._find(ref)
        t = _type_key(obj)
        try:
            if t == "GuiGridView":
                table = self._read_grid(obj, columns, max_rows)
            elif t == "GuiTableControl":
                table = self._read_table_control(ref, obj, columns, max_rows)
            else:
                raise DriverError("這個元素不是表格（ALV 或表格控制項）。")
        except DriverError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "read_table") from exc
        log.info("sap read_table type=%s rows=%d cols=%d", t, len(table.rows), len(table.columns))
        return table

    @staticmethod
    def _pick(titles: list[str], columns: list[str] | None) -> list[int]:
        if not columns:
            return list(range(len(titles)))
        index = []
        normed = [_norm(t) for t in titles]
        for c in columns:
            if _norm(c) not in normed:
                raise NotFound("表格裡找不到指定的欄位，欄名可能改了。")
            index.append(normed.index(_norm(c)))
        return index

    def _read_grid(self, grid: Any, columns: list[str] | None, max_rows: int) -> Table:
        col_ids = [str(c) for c in _items(grid.ColumnOrder)]
        titles = [str(grid.GetDisplayedColumnTitle(c) or c) for c in col_ids]
        pick = self._pick(titles, columns)
        total = int(grid.RowCount or 0)
        n = min(total, max_rows)
        visible = max(1, int(_get(grid, "VisibleRowCount", 0) or 0))
        rows: list[list[str]] = []
        for start in range(0, n, visible):
            # 大表只有捲到的地方才會載入資料：每一頁先設定 FirstVisibleRow
            grid.FirstVisibleRow = start
            for r in range(start, min(start + visible, n)):
                rows.append([str(grid.GetCellValue(r, col_ids[i]) or "") for i in pick])
        if total:
            grid.FirstVisibleRow = 0
        return Table(columns=[titles[i] for i in pick], rows=rows, total_rows=total)

    def _read_table_control(self, ref: str, table: Any, columns: list[str] | None, max_rows: int) -> Table:
        titles = [str(_get(c, "Title", "") or "") for c in _items(table.Columns)]
        pick = self._pick(titles, columns)
        total = int(table.RowCount or 0)
        n = min(total, max_rows)
        got: dict[int, list[str]] = {}
        position = int(_get(table.VerticalScrollbar, "Position", 0) or 0)
        target = 0
        while len(got) < n:
            if position != target:
                # 表格控制項一次只載入看得到的列：設定捲軸位置後要重新取得表格物件
                table.VerticalScrollbar.Position = target
                self.wait_ready(30)
                table = self._find(ref)
            bar = table.VerticalScrollbar
            position = int(_get(bar, "Position", 0) or 0)
            maximum = int(_get(bar, "Maximum", 0) or 0)
            visible = max(1, int(_get(table, "VisibleRowCount", 0) or 0))
            before = len(got)
            for i in range(visible):
                absolute = position + i
                if absolute >= n:
                    break
                if absolute not in got:
                    got[absolute] = [str(_get(table.GetCell(i, c), "Text", "") or "") for c in pick]
            if len(got) == before or position >= maximum:
                break   # 捲到底或捲不動了
            target = min(position + visible, maximum)
        rows = [got[i] for i in sorted(got)]
        while rows and not any(cell.strip() for cell in rows[-1]):
            rows.pop()   # 表格控制項常有空白的輸入列
        if position:
            try:
                self._find(ref).VerticalScrollbar.Position = 0
            except Exception:  # noqa: BLE001
                pass
        return Table(columns=[titles[i] for i in pick], rows=rows, total_rows=total)

    # ---------- 下載與存檔對話框 ----------

    def download(self, ref: str, folder: Path, filename: str, timeout: float = 120) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        target = unique_path(folder, filename)
        self.click(ref)
        return self._save_dialog(target, timeout)

    def _save_dialog(self, target: Path, timeout: float) -> Path:
        """處理按下匯出／下載後出現的彈窗：格式選擇 → 存檔對話框（路徑、檔名、產生）→ 等檔案寫好。"""
        deadline = self._clock() + timeout
        handled = 0
        while True:
            self.wait_ready(max(1.0, deadline - self._clock()))
            top = self._top_window()
            if top == "wnd[0]":
                if self._clock() >= deadline:
                    raise DriverTimeout("等不到 SAP 的存檔對話框。可能這個按鈕不會下載檔案，或對話框是 Windows 的視窗（請參考測試清單回報）。")
                self._sleep(self._poll_s)
                continue
            if handled >= 6:
                raise DriverError("SAP 一直跳出彈出視窗，存檔流程沒辦法完成。請手動處理後回報。")
            handled += 1
            elements = self.scan(top)
            path_f = self._field_by(elements, PATH_IDS, PATH_LABELS)
            name_f = self._field_by(elements, NAME_IDS, NAME_LABELS)
            if path_f and name_f:
                self.input(path_f.ref, str(target.parent))
                self.input(name_f.ref, target.name)
                self._press_generate(top, elements)
                self.wait_ready(max(1.0, deadline - self._clock()))
                return self._wait_file(target, deadline)
            if self._choose_format(top, elements, target):
                continue
            title = _norm(str(_get(self._find(top), "Text", "")))
            if any(w in title for w in SPREADSHEET_WINDOW) or any(
                    e.ref.endswith("G_LISTBOX") for e in elements):
                self._press_ok(top, elements)
                continue
            log.info("sap save dialog unknown popup elements=%d", len(elements))
            raise NotFound(
                "存檔對話框裡找不到「目錄」或「檔名」欄位（不同 SAP 版本欄位不同）。"
                "請執行 run.bat sap-probe，把結果回報給工具負責人。")

    @staticmethod
    def _field_by(elements: list[ScannedElement], ids: Iterable[str], labels: Iterable[str]) -> ScannedElement | None:
        fields = [e for e in elements if e.kind == "field" and e.cues.type != "GuiOkCodeField"]
        for e in fields:
            if any(e.ref.endswith(i) for i in ids):
                return e
        for e in fields:
            if any(w in _norm(e.label) for w in labels):
                return e
        return None

    def _press_generate(self, window: str, elements: list[ScannedElement]) -> None:
        btn = next((e for e in elements if e.ref == f"{window}/tbar[0]/btn[0]"), None)
        if btn is None:
            btn = next((e for e in elements if e.kind == "button" and any(
                w in _norm(e.label) for w in GENERATE_TEXTS)), None)
        if btn is None:
            raise NotFound("存檔對話框裡找不到「產生」按鈕。請執行 run.bat sap-probe，把結果回報給工具負責人。")
        self.click(btn.ref)

    def _press_ok(self, window: str, elements: list[ScannedElement]) -> None:
        btn = next((e for e in elements if e.ref == f"{window}/tbar[0]/btn[0]"), None)
        if btn is None:
            raise NotFound("彈出視窗裡找不到「繼續」按鈕。請執行 run.bat sap-probe，把結果回報給工具負責人。")
        self.click(btn.ref)

    def _choose_format(self, window: str, elements: list[ScannedElement], target: Path) -> bool:
        """格式選擇彈窗（未轉換／試算表／RTF／HTML…）：依副檔名選，再按繼續。不是這種彈窗回 False。"""
        radios = [e for e in elements if e.cues.type == "GuiRadioButton"]
        if not radios:
            return False
        prefer = FORMAT_SPREADSHEET if target.suffix.lower() in SPREADSHEET_EXT else FORMAT_UNCONVERTED
        choice = next((e for e in radios if any(w in _norm(e.label) for w in prefer)), None)
        if choice is None:
            choice = next((e for e in radios if any(
                w in _norm(e.label) for w in FORMAT_SPREADSHEET + FORMAT_UNCONVERTED)), None)
        if choice is None:
            return False
        self.click(choice.ref)
        self._press_ok(window, elements)
        return True

    def _wait_file(self, target: Path, deadline: float) -> Path:
        """等檔案出現且大小穩定（連續兩次一樣且大於 0）。"""
        last = -1
        while True:
            try:
                size = target.stat().st_size
            except OSError:
                size = -1
            if size > 0 and size == last:
                log.info("sap download done bytes=%d", size)
                return target
            last = size
            if size <= 0:
                self._save_problem()
            if self._clock() >= deadline:
                raise DriverTimeout("SAP 說要存檔，但等不到檔案寫好。請看 SAP 狀態列的訊息，並檢查 output 資料夾。")
            self._sleep(max(self._poll_s, 0.5) if size > 0 else self._poll_s)

    def _save_problem(self) -> None:
        """等檔案時順便看 SAP 有沒有報錯（Gemini P3）：狀態列 E／A 訊息，或又跳出新的彈窗（權限、覆寫確認）。"""
        try:
            bar = self._sess().FindById("wnd[0]/sbar", False)
        except Exception:  # noqa: BLE001
            bar = None
        if bar is not None and str(_get(bar, "MessageType", "")) in ("E", "A"):
            raise DriverError("SAP 狀態列顯示錯誤，檔案沒有存成：可能沒有權限或路徑不對。請看 SAP 狀態列的訊息。")
        try:
            top = self._top_window()
        except DriverError:
            return
        if top != "wnd[0]":
            raise DriverError("存檔時 SAP 又跳出新的視窗（例如覆寫確認或錯誤），請在 SAP 上處理後按重試。")

    # ---------- 錄製 ----------

    def _focus_state(self) -> tuple[str, str, str, int]:
        session = self._sess()
        wnd = _get(session, "ActiveWindow")
        focus = _get(wnd, "GuiFocus")
        wid = _rel(str(_get(wnd, "Id", "")))
        fid = _rel(str(_get(focus, "Id", ""))) if focus is not None else ""
        if focus is not None and _type_key(focus) == "GuiPasswordField":
            return wid, "", "", 0
        ftext = str(_get(focus, "Text", "") or "") if focus is not None else ""
        if focus is not None and _type_key(focus) == "GuiGridView":   # ALV：換格子也算一個操作
            ftext = f"{_get(focus, 'CurrentCellRow', '')}:{_get(focus, 'CurrentCellColumn', '')}"
        # 畫面有沒有換：視窗、交易代碼與標題
        screen = hash((wid, self._tcode(), str(_get(wnd, "Text", ""))))
        return wid, fid, ftext, screen

    def start_watch(self, intercept: bool = False) -> None:
        """開始持續錄製（Gemini #6）：基準狀態保留到 stop_watch，兩次 watch_user 之間的操作不會漏。
        intercept=True（指元素）：SAP 攔不住點擊，改成先截「點之前的畫面」並掃描，之後用它認出元素。"""
        try:
            state = self._focus_state()
        except DriverError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "watch") from exc
        self._watch = {"state": state, "intercept": bool(intercept), "scan": {}, "shot": None}
        self._clear_shots()
        if intercept:
            self._capture_before()
        log.info("sap start_watch intercept=%s", bool(intercept))

    def stop_watch(self) -> None:
        self._watch = None

    def _clear_shots(self) -> None:
        """新的一次錄製開始時，刪掉上一次的「點之前」截圖：需要的話引擎已經複製到該次執行的資料夾，
        這裡不留（畫面可能含 SAP 資料，不能一直累積）。"""
        try:
            for old in self._shots().glob("point-*.png"):
                old.unlink(missing_ok=True)
        except OSError:
            log.warning("清除指元素截圖失敗")

    def _shots(self) -> Path:
        if self.shots_dir is None:
            from .. import paths  # noqa: PLC0415
            self.shots_dir = paths.RUNS / "_point"
        return Path(self.shots_dir)

    def _capture_before(self) -> None:
        """點之前的掃描與截圖（掃描主視窗與最上層視窗）。截圖失敗就只用掃描。"""
        watch = self._watch
        scanned: dict[str, ScannedElement] = {}
        for win in dict.fromkeys(["wnd[0]", self._top_window()]):
            try:
                for e in self.scan(win):
                    scanned[e.ref] = e
            except DriverError:
                pass
        watch["scan"] = scanned
        self._shot_no += 1
        try:
            folder = self._shots()
            folder.mkdir(parents=True, exist_ok=True)
            watch["shot"] = str(self.screenshot(folder / f"point-{os.getpid()}-{self._shot_no}.png"))
        except (DriverError, OSError):
            watch["shot"] = None

    def watch_user(self, timeout: float = 300) -> UserAction | None:
        """輪詢 GuiFocus：游標移到別的元素＝點了它；離開的欄位內容變了＝輸入；畫面換了＝按了按鍵或按鈕。
        start_watch 之後從保留的基準接著看；沒有 start_watch 時自己開始、取一個、結束。逾時回 None（不寫日誌）。"""
        own = self._watch is None
        if own:
            self.start_watch(False)
        try:
            return self._poll(timeout)
        finally:
            if own:
                self.stop_watch()

    def _poll(self, timeout: float) -> UserAction | None:
        watch = self._watch
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            self._sleep(self._poll_s)
            try:
                if bool(_get(self._session, "Busy", False)):
                    continue
                current = self._focus_state()
                action = self._diff(watch["state"], current)
            except DriverError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise _sap_com.translate(exc, "watch") from exc
            if action is None:
                continue
            watch["state"] = current
            if watch["intercept"]:
                action.before = watch["shot"]
                if action.element is not None and action.element.ref in watch["scan"]:
                    action.element = watch["scan"][action.element.ref]   # 用點之前的掃描（標籤、位置）
                self._capture_before()        # 下一個操作的「點之前」
            log.info("sap watch kind=%s", action.kind)
            return action
        return None

    def login_needed(self, start, *, missing_target=False):
        return False

    def _diff(self, before: tuple, now: tuple) -> UserAction | None:
        wid0, fid0, text0, screen0 = before
        wid, fid, text, screen = now
        if not screen or not screen0:
            return None
        if fid == fid0 and wid == wid0:
            if screen != screen0:
                # 同一個欄位打完字按 Enter 或按鈕，畫面換了
                if fid0 and text != text0:
                    obj = self._sess().FindById(fid0, False)
                    if obj is not None and _type_key(obj) in FIELD_TYPES - {"GuiPasswordField"}:
                        return UserAction(kind="input", element=self._scanned(fid0, obj), value=text)
                return UserAction(kind="key", element=None, value=None)
            if fid and text != text0:
                obj = self._sess().FindById(fid, False)
                if obj is not None and _type_key(obj) == "GuiGridView":   # 在 ALV 裡換了格子
                    return UserAction(kind="click", element=self._grid_cell(fid, obj))
            return None   # 還在同一個欄位（可能正在打字）
        if fid0 and wid == wid0:
            old = self._sess().FindById(fid0, False)
            if old is not None and _type_key(old) in FIELD_TYPES - {"GuiPasswordField"} and str(_get(old, "Text", "")) != text0:
                return UserAction(kind="input", element=self._scanned(fid0, old), value=str(_get(old, "Text", "")))
        obj = self._sess().FindById(fid, False) if fid else None
        if obj is not None:
            if _type_key(obj) == "GuiGridView":
                return UserAction(kind="click", element=self._grid_cell(fid, obj))
            return UserAction(kind="click", element=self._scanned(fid, obj))
        return UserAction(kind="click", element=None)

    def _grid_cell(self, grid_id: str, grid: Any) -> ScannedElement:
        row = int(_get(grid, "CurrentCellRow", 0) or 0)
        col = str(_get(grid, "CurrentCellColumn", "") or "")
        return self._cell_element(grid_id, grid, row, col)

    def _cell_element(self, grid_id: str, grid: Any, row: int, col: str) -> ScannedElement:
        value = str(grid.GetCellValue(row, col) or "")
        try:
            title = str(grid.GetDisplayedColumnTitle(col) or col)
        except Exception:  # noqa: BLE001
            title = col
        ref = f"{grid_id}{CELL_SEP}{row}{CELL_SEP}{col}"
        return ScannedElement(ref=ref, kind="other", cues=Cues(id=grid_id, label=title, type="GuiGridView"),
                              context=Context(tcode=self._tcode(), window=grid_id.split("/", 1)[0]),
                              label=value, box=None, value=value)

    # ---------- 元素迴圈、回上一頁、表格逐列 ----------

    def similar(self, ref: str) -> list[ScannedElement]:
        """ALV：同一欄的每一列；表格控制項：同一欄看得見的每一列；其他：同一個容器裡同類型的元素。"""
        cell = self._cell(ref)
        if cell is not None:
            grid = self._find(cell[0])
            total = int(_get(grid, "RowCount", 0) or 0)
            out = []
            for row in range(total):
                if row % max(1, int(_get(grid, "VisibleRowCount", 0) or 0) or 1) == 0:
                    grid.FirstVisibleRow = row        # 大表只有捲到的地方才會載入
                out.append(self._cell_element(cell[0], grid, row, cell[2]))
            if total:
                grid.FirstVisibleRow = 0
            log.info("sap similar kind=grid count=%d", len(out))
            return out
        m = TC_CELL.match(ref)
        obj = self._find(ref)
        parent = _get(obj, "Parent")
        if m and parent is not None and _type_key(parent) == "GuiTableControl":
            visible = int(_get(parent, "VisibleRowCount", 0) or 0)
            out = []
            for row in range(visible):
                hit = self._sess().FindById(f"{m.group('base')}[{m.group('col')},{row}]", False)
                if hit is None:
                    continue
                el = self._scanned(_rel(str(_get(hit, "Id", ""))), hit)
                el.label = str(_get(hit, "Text", "") or "").strip()
                if el.label:
                    out.append(el)
            log.info("sap similar kind=table count=%d", len(out))
            return out
        kind = _type_key(obj)
        out = []
        for sib in _items(_get(parent, "Children")) if parent is not None else [obj]:
            if _type_key(sib) != kind:
                continue
            el = self._scanned(_rel(str(_get(sib, "Id", ""))), sib)
            el.label = (str(_get(sib, "Text", "") or "").strip() or el.label)
            out.append(el)
        log.info("sap similar kind=siblings count=%d", len(out))
        return out or [self._scanned(ref, obj)]

    def back(self) -> None:
        """返回（F3）並等就緒。"""
        self.key("F3")
        self.wait_ready(30)

    def close_popup(self) -> bool:
        """SAP GUI 沒有瀏覽器新分頁，回傳 False。"""
        return False

    def page_signature(self) -> dict:
        title = str(_get(self._find("wnd[0]"), "Text", "") or "")
        return {"tcode": self._tcode(), "title": title}

    def _table_of(self, cues: Cues) -> tuple[Any, str, re.Match | None]:
        match = self.locate(cues, timeout=10)
        ref = match.element.ref
        m = TC_CELL.match(ref)
        obj = self._find(ref)
        parent = _get(obj, "Parent")
        if m and parent is not None and _type_key(parent) == "GuiTableControl":
            return parent, ref, m
        if _type_key(obj) == "GuiGridView":
            return obj, ref, None
        raise DriverError("這個欄位不在 SAP 表格裡，不能逐列填。")

    def table_slot(self, cues: Cues, row: int) -> ScannedElement | None:
        table, ref, m = self._table_of(cues)
        visible = int(_get(table, "VisibleRowCount", 0) or 0)
        if row < 0 or row >= visible:
            return None
        if m is None:   # ALV（可編輯）：用格子 ref
            cell = self._cell(ref)
            col = cell[2] if cell else str(_get(table, "CurrentCellColumn", "") or "")
            first = int(_get(table, "FirstVisibleRow", 0) or 0)
            if first + row >= int(_get(table, "RowCount", 0) or 0):
                return None
            return self._cell_element(_rel(str(_get(table, "Id", ""))), table, first + row, col)
        hit = self._sess().FindById(f"{m.group('base')}[{m.group('col')},{row}]", False)
        if hit is None:
            return None
        return self._scanned(_rel(str(_get(hit, "Id", ""))), hit)

    def scroll_table(self, cues: Cues, rows: int) -> None:
        table, ref, m = self._table_of(cues)
        try:
            if m is None:
                table.FirstVisibleRow = int(_get(table, "FirstVisibleRow", 0) or 0) + int(rows)
            else:
                bar = table.VerticalScrollbar
                bar.Position = int(_get(bar, "Position", 0) or 0) + int(rows)
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "scroll") from exc
        self.wait_ready(30)
        log.info("sap scroll_table rows=%d", int(rows))

    def _scanned(self, ref: str, obj: Any) -> ScannedElement:
        """用完整掃描找這個元素（才有標籤）；掃不到就用物件本身組。"""
        m = WND_PREFIX.match(ref)
        try:
            for e in self.scan(m.group(1) if m else None):
                if e.ref == ref:
                    return e
        except DriverError:
            pass
        return self._element_from_obj(obj)

    # ---------- 位置與截圖 ----------

    def screen_box(self, ref: str) -> Box | None:
        try:
            obj = self._find(ref)
            box = (int(obj.ScreenLeft), int(obj.ScreenTop), int(obj.Width), int(obj.Height))
        except Exception:  # noqa: BLE001
            return None
        return box if box[2] > 0 and box[3] > 0 else None

    def window_box(self) -> Box | None:
        return self.screen_box("wnd[0]")

    def move_window(self, box: Box) -> None:
        try:
            handle = int(_get(self._find("wnd[0]"), "Handle", 0) or 0)
        except Exception:  # noqa: BLE001
            return
        _sap_com.move_window(handle, box)

    def screenshot(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        wnd = self._find("wnd[0]")
        try:
            saved = wnd.HardCopy(str(path), 2)   # 2 = PNG
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "screenshot") from exc
        if saved and Path(str(saved)) != path and Path(str(saved)).exists():
            Path(str(saved)).replace(path)
        if not path.exists():
            raise DriverError("SAP 截圖失敗。")
        return path

    # ---------- 專屬動作 ----------

    def special(self, name: str, **args: Any) -> Any:
        if name == "list_connections":
            return self.list_connections()
        if name == "alv_read":
            return self.alv_read(args["ref"], args.get("columns"), args.get("max_rows", 100_000))
        if name == "alv_export":
            return self.alv_export(args["ref"], args.get("folder"), args["filename"], args.get("timeout", 120))
        raise Unsupported("SAP 驅動不支援這個動作。")

    def list_connections(self) -> list[str]:
        """已開的連線描述＋SAP Logon 清單裡的連線（不重複）。"""
        names: list[str] = []
        try:
            for c in self._connections():
                desc = str(_get(c, "Description", "") or "").strip()
                if desc and desc not in names:
                    names.append(desc)
        except DriverError:
            if self._app is not None:
                raise
        for name in read_landscape(self._landscape):
            if name not in names:
                names.append(name)
        log.info("sap list_connections count=%d", len(names))
        return names

    def alv_read(self, ref: str, columns: list[str] | None = None, max_rows: int = 100_000) -> Table:
        obj = self._find(ref)
        if _type_key(obj) != "GuiGridView":
            raise DriverError("這個元素不是 ALV 表格。")
        return self.read_table(ref, columns, max_rows)

    def alv_export(self, ref: str, folder: Path | None, filename: str, timeout: float = 120) -> Path:
        grid = self._find(ref)
        if _type_key(grid) != "GuiGridView":
            raise DriverError("這個元素不是 ALV 表格，不能用 SAP 匯出。")
        if folder is None:
            if self.output_dir is None:
                from .. import paths  # noqa: PLC0415
                self.output_dir = paths.OUTPUT
            folder = self.output_dir
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        target = unique_path(folder, filename)
        try:
            count = int(_get(grid, "ToolbarButtonCount", 0) or 0)
            buttons = {str(grid.GetToolbarButtonId(i)) for i in range(count)}
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "alv_toolbar") from exc
        if "&MB_EXPORT" not in buttons:
            raise NotFound("這個 ALV 的工具列沒有「匯出」按鈕（可能被隱藏）。可以改用「工具讀表格寫到新的 Excel」。")
        item = "&XXL" if target.suffix.lower() in (".xlsx", ".xls", ".xlsm") else "&PC"
        try:
            grid.PressToolbarContextButton("&MB_EXPORT")
        except Exception as exc:  # noqa: BLE001
            raise _sap_com.translate(exc, "alv_export_button") from exc
        try:
            grid.SelectContextMenuItem(item)
        except Exception as exc:  # noqa: BLE001
            raise DriverError("ALV 的匯出選單裡沒有需要的項目（試算表／本機檔案）。可以改用「工具讀表格寫到新的 Excel」。") from exc
        log.info("sap alv_export item=%s", item)
        return self._save_dialog(target, timeout)


def probe(com: Any = None) -> list[str]:
    """診斷（run.bat sap-probe）：連線、列出 session、掃描目前畫面前 30 個元素的 id／類型／標籤。不印欄位值。"""
    lines: list[str] = []
    driver = SapDriver(com=com)
    try:
        conns = driver._connections()
        lines.append(f"已接上 SAP GUI。連線數：{len(conns)}")
        first = None
        for i, c in enumerate(conns):
            if _get(c, "DisabledByServer", False):
                lines.append(f"連線 {i}：伺服器關閉了腳本功能（sapgui/user_scripting）")
                continue
            sessions = driver._sessions(c)
            lines.append(f"連線 {i}：視窗（session）數 {len(sessions)}")
            for s in sessions:
                info = _get(s, "Info")
                sid = re.sub(r"^/app/", "", str(_get(s, "Id", "")))
                lines.append(f"  {sid}：系統 {_get(info, 'SystemName', '?')}，"
                             f"交易代碼 {_get(info, 'Transaction', '?')}")
                if first is None:
                    first = (c, s)
        if first is None:
            lines.append("沒有可以操作的 SAP 視窗。請先登入 SAP。")
            return lines
        driver._conn, driver._session = first
        top = driver._top_window()
        elements = driver.scan(top)
        lines.append(f"目前最上層視窗：{top}，元素數：{len(elements)}（列出前 30 個：id | 類型 | 標籤）")
        for e in elements[:30]:
            lines.append(f"  {e.ref} | {e.cues.type} | {e.label}")
    except DriverError as exc:
        lines.append(f"錯誤：{exc}")
    finally:
        driver.close()
    return lines
