"""驅動介面：真正操作 SAP 或網頁的那一層。

引擎只認識這個 Protocol，永遠不直接碰 Playwright 或 COM。
所有方法都是同步的；會等待的方法都有 timeout（秒），超過就丟 DriverTimeout。
座標一律是「螢幕實體像素」，原點是主螢幕左上角；外殼負責換算成視窗裡的 CSS 像素。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from .model import Context, Cues, ElementKind, Start, System

Box = tuple[int, int, int, int]   # x, y, width, height（螢幕實體像素）


class DriverError(Exception):
    """驅動出錯。訊息給人看，不含資料內容。"""


class QueryTimeout(DriverError):
    """查詢之後一直沒有出現要讀的內容，可能是查無資料。"""


class PageLoadError(DriverError):
    """下一頁未穩定，可重試或只使用已收集的資料。"""


class NotFound(DriverError):
    """依線索找不到元素。"""


class Ambiguous(DriverError):
    """線索對到不只一個元素，又分不出哪個才對。candidates 是候選。"""

    def __init__(self, message: str, candidates: list["ScannedElement"] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


class DriverTimeout(DriverError):
    """等待逾時。"""


class Unsupported(DriverError):
    """這個驅動不支援這個動作。"""


@dataclass
class ScannedElement:
    """掃描畫面得到的一個可操作元素。ref 只在這次連線（session）內有效，不能存進字典。"""
    ref: str
    kind: ElementKind
    cues: Cues
    context: Context = field(default_factory=Context)
    label: str = ""                # 給人看的名稱（標籤、按鈕字、欄位名）
    box: Box | None = None         # 螢幕位置；看不見時為 None
    enabled: bool = True
    editable: bool = False
    value: str | None = None       # 目前的值（欄位）；表格為 None
    fields: dict[str, str] | None = None   # 本次的欄位快照，換頁後仍可取值
    recorded_item: dict | None = None     # 錄製當下的項目位置，只供建立時使用


@dataclass
class Match:
    """locate 的結果。"""
    element: ScannedElement
    used: Literal["id", "label", "role", "text", "css", "near"]   # 實際對到的是哪一條線索
    confidence: float = 1.0        # 0–1；不是用 id 對到時應低於 1，引擎據此決定要不要請人確認
    drift: Cues | None = None      # 對到了但其他線索已經變了（例如 id 改了）：新的線索，供更新字典


@dataclass
class Table:
    """讀到的表格。值一律是字串（畫面上看到的樣子）；轉型由 Excel 輸出決定。"""
    columns: list[str]
    rows: list[list[str]]
    total_rows: int | None = None  # 畫面上顯示的總筆數（若讀得到），用來檢查有沒有漏讀


@dataclass
class UserAction:
    """watch_user 錄到的一個使用者操作。"""
    kind: Literal["click", "input", "key"]
    element: ScannedElement | None
    value: str | None = None       # input 的內容、key 的按鍵
    intercepted: bool = False      # 這一下點擊被攔下來了（頁面沒有反應，需要工具自己再做一次）
    before: str | None = None      # SAP：點之前的截圖路徑（攔不住時用它請人確認）


@dataclass
class Capabilities:
    system: System
    record: bool = True            # 能不能錄製使用者操作
    screen_boxes: bool = True      # 能不能回報螢幕座標（不能時覆蓋模式只顯示對話，不畫框）
    specials: list[str] = field(default_factory=list)   # 專屬動作名稱，例如 ["alv_export", "alv_read"]
    notes: list[str] = field(default_factory=list)      # 給人看的限制說明


@runtime_checkable
class Driver(Protocol):
    system: System

    def capabilities(self) -> Capabilities: ...

    def open(self, start: Start, timeout: float = 30) -> None:
        """開到起點：網頁開網址並等渲染完成；SAP 連到 connection 並進入 tcode。"""

    def reset(self, start: Start, timeout: float = 30) -> None:
        """回到乾淨狀態：網頁先開新分頁再關閉工具開的舊分頁，保留 cookies、localStorage，捨棄 sessionStorage；SAP 用 /n＋交易代碼，必要時開新 session 關舊的。"""

    def close(self) -> None:
        """結束並釋放資源。重複呼叫不會出錯。"""

    def wait_ready(self, timeout: float = 30) -> None:
        """等畫面穩定（網頁 domcontentloaded＋DOM 無增刪節點 300 ms、上限 2 秒；SAP session.Busy 為 False）。"""

    def scan(self, window: str | None = None) -> list[ScannedElement]:
        """列出目前畫面所有可操作元素。SAP 可指定 wnd[1] 掃彈出視窗；預設掃最上層視窗。"""

    def locate(self, cues: Cues, context: Context | None = None, timeout: float = 10) -> Match:
        """依線索找元素（id → label → role/type＋text → css → near）。找不到丟 NotFound，分不出來丟 Ambiguous。"""

    def highlight(self, ref: str, on: bool = True) -> None:
        """在目標系統上標示元素（SAP Visualize；網頁加外框）。覆蓋模式另外由前端畫框。"""

    def input(self, ref: str, value: str) -> None: ...

    def click(self, ref: str) -> None: ...

    def key(self, name: str) -> None:
        """按鍵：Enter、Tab、Escape、F1–F12、Ctrl+S 等。"""

    def read(self, ref: str) -> str: ...

    def read_table(self, ref: str, columns: list[str] | None = None, max_rows: int = 100_000) -> Table:
        """讀表格。columns 指定時只回這些欄（依顯示名稱）。"""

    def download(self, ref: str, folder: Path, filename: str, timeout: float = 120) -> Path:
        """點 ref 觸發下載並存到 folder/filename（SAP 會處理存檔對話框）。回傳實際存檔的路徑。"""

    def watch_user(self, timeout: float = 300) -> UserAction | None:
        """等使用者在目標系統上做一個操作（錄製、「指給我看」）。逾時回 None。
        在 start_watch 之後呼叫時，從持續累積的佇列取下一個（不漏事件）；沒有 start_watch 時自己開始、取一個、結束。"""

    def start_watch(self, intercept: bool = False) -> None:
        """開始持續錄製使用者操作，事件累積在佇列直到 stop_watch。
        intercept=True（指元素）：網頁在 capture 階段攔下點擊，不讓頁面換頁；SAP 攔不住，改為先截圖並掃描，
        之後 watch_user 回的 UserAction.before 帶著點之前的截圖路徑，element 用點之前的掃描結果認出。"""

    def stop_watch(self) -> None:
        """結束錄製，清空佇列。重複呼叫不會出錯。"""

    def similar(self, ref: str) -> list[ScannedElement]:
        """找和 ref 同一排的相似元素（同一表格同一欄、同一清單同層、相同結構），依畫面順序，包含 ref 自己。
        回傳的每個元素 label 是辨認用的文字。"""

    def back(self) -> None:
        """回上一頁：網頁 history.back 並等就緒；SAP F3（VKey 3）並等就緒。"""

    def close_popup(self) -> bool:
        """若目前分頁是工具點擊開出來的新分頁且原分頁仍開著，一併關掉同一次點擊開啟的所有新分頁、切回原分頁並回傳 True；否則回傳 False。"""

    def page_signature(self) -> dict:
        """目前頁面的特徵：{"url"|"tcode", "title"}，用來比對 Anchor。"""

    def table_slot(self, cues: Cues, row: int) -> ScannedElement | None:
        """cues 指向表格某一欄的一個格子；回傳同一欄第 row 個**可見**列的格子（0 起），超出可見範圍回 None。"""

    def scroll_table(self, cues: Cues, rows: int) -> None:
        """把 cues 所在的表格往下捲 rows 列（SAP VerticalScrollbar.Position；網頁捲動）。"""

    def screen_box(self, ref: str) -> Box | None:
        """元素目前在螢幕上的位置；看不見時 None。"""

    def window_box(self) -> Box | None:
        """目標系統視窗在螢幕上的位置。"""

    def move_window(self, box: Box) -> None:
        """把目標系統視窗搬到指定位置（側邊欄模式把它排到左邊）。做不到就略過，不丟錯。"""

    def screenshot(self, path: Path) -> Path:
        """擷取目標系統視窗畫面存成 PNG。"""

    def special(self, name: str, **args: Any) -> Any:
        """驅動專屬動作；不支援丟 Unsupported。"""


class DriverFactory(Protocol):
    def __call__(self, system: System) -> Driver: ...
