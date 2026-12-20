"""各部分之間的介面。整合（第 7 部分）在 server.py 把實作接起來。

    第 1 部分 model/    實作 FlowStore、FormSpec、ChartSpec、parse_paste
    第 2 部分 engine/   實作 Engine
    第 3、4 部分        實作 contracts.driver.Driver
    第 5 部分 shell/    實作 Shell
    第 6b 部分 outputs/ 實作 ExcelOutput
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

from .driver import DriverFactory, Table
from .messages import Answer, EventName
from .model import Cues, Element, Flow, Output, PendingUpdate, Plain, RunRecord


# ---------- 第 1 部分：流程倉庫與推導 ----------

class FlowStore(Protocol):
    def list_flows(self) -> list[Flow]: ...
    def get_flow(self, flow_id: str) -> Flow: ...           # 找不到丟 KeyError
    def save_flow(self, flow: Flow) -> Flow:
        """驗證後存檔（不合法丟 ValueError，訊息給人看），補 updated_at；回傳存好的流程。"""
    def delete_flow(self, flow_id: str) -> None: ...
    def dictionary(self) -> dict[str, Element]: ...
    def save_element(self, name: str, element: Element) -> None: ...
    def pending(self) -> list[PendingUpdate]: ...
    def propose(self, element: str, new: Cues, flow: str | None, step: str | None) -> PendingUpdate: ...
    def decide(self, update_id: str, approve: bool) -> None:
        """核准就寫進字典（保留舊線索在 note 不需要），兩者都把狀態改掉。"""
    def usage(self) -> dict[str, list[str]]:
        """元素名稱 → 用到它的流程 id。"""
    def runs(self, flow_id: str | None = None, limit: int = 20) -> list[RunRecord]: ...
    def save_run(self, record: RunRecord) -> None: ...


@dataclass
class FormSpec(Plain):
    """執行前表單：由流程的 variables 與 paste 類資料來源推導。"""
    fields: list[dict] = field(default_factory=list)       # contracts.messages.FormField 的 dict
    paste: dict | None = None      # {"source": 名稱, "columns": [欄名]}；可以貼 Excel 多列


@dataclass
class ChartNode(Plain):
    id: str = ""
    title: str = ""
    system: str = "web"
    action: str = ""
    mode: str = "auto"
    element: str | None = None
    value: str | None = None       # 給人看的值說明：固定值「ABC」、變數 {客戶}、來源 清單.客戶
    value_kind: str | None = None  # fixed / var / column / saved
    badges: list[str] = field(default_factory=list)       # var、loop、check、safe、saves、manual
    depth: int = 0


@dataclass
class ChartSpec(Plain):
    """流程圖：節點依序排列；loop 的子步驟 depth=1，edges 標出迴圈的回頭線。"""
    nodes: list[ChartNode] = field(default_factory=list)
    edges: list[dict] = field(default_factory=list)       # {"from": id, "to": id, "kind": "next"|"loop"}


# ---------- 第 2 部分：引擎 ----------

Emit = Callable[[EventName, Any], None]   # 事件出口：引擎呼叫，整合層轉成 SSE


class Session(Protocol):
    id: str

    def answer(self, answer: Answer) -> None:
        """使用者回答一則訊息。回答不合法時發一則 say 說明，不丟例外。"""

    def stop(self) -> None:
        """停止（連按兩下 Esc、停止按鈕）。已做的動作不回復。"""

    def set_view(self, view: Literal["sidebar", "overlay"]) -> None:
        """使用者切換外觀。引擎記住，並決定要不要畫標記。"""

    def snapshot(self) -> dict:
        """目前完整狀態：{"state", "messages", "steps", "marks"}，給新連上的頁面重播。"""


class Engine(Protocol):
    def start_build(self, emit: Emit, flow_id: str | None = None, step_id: str | None = None) -> Session:
        """開始建立精靈。flow_id 有值時是修改既有流程；step_id 有值時直接重新指定那一步的元素。"""

    def start_run(self, emit: Emit, flow_id: str, rows: list[dict[str, str]],
                  mode: Literal["auto", "step"] = "auto") -> Session:
        """執行。rows 是表單或貼上的每一列輸入值（至少一列）。"""


# 引擎的建構參數（整合者呼叫）：
#   Engine(store: FlowStore, drivers: DriverFactory, outputs: ExcelOutput,
#          runs_dir: Path, output_dir: Path, user: str)


# ---------- 第 6b 部分：Excel 輸出 ----------

@dataclass
class ClearPlan(Plain):
    """寫入已開的活頁簿前，要清掉的範圍（給對話裡確認用）。"""
    workbook: str = ""
    sheet: str = ""
    range: str | None = None       # 例如 A2:H120；None 代表沒有東西要清
    rows: int = 0


class ExcelOutput(Protocol):
    def write_new(self, table: Table, output: Output, folder: Path, variables: dict[str, str]) -> Path:
        """寫新的 xlsx 到 folder。檔名展開 {變數}、{date}、{time}，同名時加 (2)。回傳路徑。"""

    def open_workbooks(self) -> list[str]:
        """目前開著的活頁簿名稱（Windows Excel COM）；沒有 Excel 或非 Windows 回空清單。"""

    def plan_clear(self, output: Output) -> ClearPlan:
        """write=clear 時，算出會清掉的範圍（只清內容、保留格式）。"""

    def write_open(self, table: Table, output: Output) -> str:
        """寫到開著的活頁簿：append 接在最後一列下面；clear 先清內容再寫。回傳寫入範圍（例如 A2:H51）。
        活頁簿或工作表不存在丟 LookupError，非 Windows 丟 NotImplementedError。"""


# ---------- 第 5 部分：外殼 ----------

class Shell(Protocol):
    available: bool                # 有沒有真的桌面視窗（False＝退回瀏覽器）

    def start(self, url: str) -> None:
        """開側邊欄並進入視窗事件迴圈（會卡住目前執行緒，直到視窗全部關閉）。"""

    def set_view(self, view: Literal["sidebar", "overlay"]) -> None: ...

    def view(self) -> Literal["sidebar", "overlay"]: ...

    def set_sidebar_width(self, width: float) -> None:
        """側邊欄「展開／收合」：寬度限制在 400–720 邏輯像素（CSS 像素，外殼依縮放換算），右緣不動。沒有桌面視窗時略過。"""

    def set_marks(self, marks: list[dict]) -> None:
        """標記層現在要畫的標記（和 marks 事件相同）。外殼依此裁切標記層，沒有標記就收起來。"""

    def show_toast(self) -> None:
        """標記層要顯示一則 Toast，外殼暫時留出位置。"""

    def set_compact(self, compact: bool) -> None:
        """浮動對話框：自動執行中縮成一條，等使用者回答時展開。"""

    def info(self) -> dict:
        """{"available", "platform", "view", "clickthrough": bool, "scale": float,
            "screen": [x, y, w, h], "work_area": [x, y, w, h], "sidebar": [x, y, w, h]}
        sidebar 是側邊欄目前的位置；目標視窗可以排在 work_area 扣掉 sidebar 的地方。"""

    def on_escape_twice(self, callback: Callable[[], None]) -> None:
        """註冊連按兩下 Esc 的處理（Windows 全域鍵盤掛鉤；其他平台只在本工具視窗有焦點時）。"""

    def quit(self) -> None: ...
