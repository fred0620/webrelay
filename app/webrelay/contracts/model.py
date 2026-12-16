"""流程模型與元素字典的資料結構。

存檔格式就是 to_dict() 的結果（JSON，UTF-8，縮排 2），讀檔用 from_dict()。
欄位名稱是英文，給使用者看的文字（名稱、標籤、說明）是中文。
驗證規則（名稱不重複、引用的元素存在等）在第 1 部分 model/ 實作，這裡只定形狀。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any, Literal, get_args, get_type_hints

System = Literal["web", "sap"]
Mode = Literal["auto", "manual", "confirm"]
# auto：工具自己做；manual：人自己做，做完按「下一步」；confirm：工具準備好，人確認後才做
Action = Literal[
    "open",         # 開網址或交易代碼（args: url / connection, tcode）
    "input",        # 在 element 輸入 value
    "click",        # 點 element
    "key",          # 按鍵（args: key，例如 "Enter"、"F8"）
    "read",         # 讀 element 的值，存到變數 into
    "wait",         # 等 element 出現或畫面就緒（args: timeout 秒）
    "manual",       # 人自己做一段（text 寫要做什麼）
    "download",     # 點 element 觸發下載，存到 workspace/output（args: filename）
    "copy_table",   # 讀表格 element，依 output 寫到 Excel（args: columns, filter）
    "check",        # 獨立的檢查點（用 check 欄位）
    "loop",         # 對資料來源的每一列，執行 steps
    "special",      # 驅動專屬動作（args: name 與其他參數），例如 SAP 的 alv_export
]
ValueKind = Literal["fixed", "var", "column", "saved"]
ElementKind = Literal["field", "button", "table", "tab", "menu", "link", "text", "other"]


def _to_plain(value: Any) -> Any:
    if is_dataclass(value):
        out = {}
        for f in fields(value):
            item = getattr(value, f.name)
            if item is None or item == [] or item == {}:
                continue  # 存檔只留有值的欄位，比較好讀
            out[f.name] = _to_plain(item)
        return out
    if isinstance(value, list):
        return [_to_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _to_plain(v) for k, v in value.items()}
    return value


class Plain:
    """dataclass 與 JSON 互轉。不認得的欄位丟掉（向前相容），缺的欄位用預設值。"""

    def to_dict(self) -> dict:
        return _to_plain(self)

    @classmethod
    def from_dict(cls, data: dict):
        if not isinstance(data, dict):
            raise ValueError(f"{cls.__name__} 需要物件")
        hints = get_type_hints(cls)
        kwargs = {}
        for f in fields(cls):
            if f.name in data:
                kwargs[f.name] = _from_plain(hints[f.name], data[f.name])
        return cls(**kwargs)


def _from_plain(hint: Any, value: Any) -> Any:
    if value is None:
        return None
    args = get_args(hint)
    origin = getattr(hint, "__origin__", None)
    if isinstance(hint, type) and issubclass(hint, Plain):
        return hint.from_dict(value)
    if origin is list and args:
        return [_from_plain(args[0], v) for v in value]
    if origin is dict and len(args) == 2:
        return {k: _from_plain(args[1], v) for k, v in value.items()}
    for arg in args:  # Optional[X] / X | None
        if isinstance(arg, type) and issubclass(arg, Plain):
            return arg.from_dict(value)
    return value


# ---------- 元素字典 ----------

@dataclass
class Near(Plain):
    """相對位置線索：在某個標籤的哪一邊。"""
    label: str = ""
    side: Literal["right", "left", "below", "above"] = "right"


@dataclass
class Cues(Plain):
    """找元素的線索，定位器依序嘗試：id → label → role/type＋text → near。"""
    id: str | None = None          # SAP：wnd[0]/usr/ctxtVBCOM-KUNDE；網頁：#id 或 data-testid
    label: str | None = None       # 畫面上的標籤文字（SAP 的 Text/Tooltip、網頁的 label/aria-label）
    type: str | None = None        # SAP：GuiCTextField；網頁：tag 名稱
    role: str | None = None        # 網頁無障礙角色：textbox、button、table…
    text: str | None = None        # 按鈕或連結上的字
    css: str | None = None         # 網頁備用選擇器
    near: Near | None = None


@dataclass
class Context(Plain):
    """元素所在的地方。"""
    tcode: str | None = None       # SAP 交易代碼
    window: str | None = None      # SAP：wnd[0]、wnd[1]
    url: str | None = None         # 網頁：網址（可用 * 萬用字元）
    frame: str | None = None       # 網頁 iframe 選擇器


@dataclass
class Element(Plain):
    """元素字典的一筆。字典是 {名稱: Element}，流程只引用名稱。"""
    system: System = "web"
    kind: ElementKind = "other"
    cues: Cues = field(default_factory=Cues)
    context: Context = field(default_factory=Context)
    note: str | None = None
    updated_at: str | None = None  # ISO 8601
    updated_by: str | None = None


@dataclass
class PendingUpdate(Plain):
    """修復時使用者「指給我看」得到的新線索，等開發者審核後才寫進字典。"""
    id: str = ""
    element: str = ""              # 字典裡的名稱
    old: Cues | None = None
    new: Cues = field(default_factory=Cues)
    flow: str | None = None
    step: str | None = None
    created_at: str = ""
    created_by: str | None = None
    status: Literal["pending", "approved", "rejected"] = "pending"


# ---------- 流程 ----------

@dataclass
class Variable(Plain):
    """執行前表單的一個欄位。"""
    name: str = ""                 # 流程裡用 {name} 引用
    label: str | None = None
    type: Literal["text", "number", "date", "choice"] = "text"
    default: str | None = None
    options: list[str] = field(default_factory=list)   # type=choice 時
    pattern: str | None = None     # 格式檢查（正規表示式）
    required: bool = True
    hint: str | None = None


@dataclass
class Source(Plain):
    """資料來源：迴圈要跑的每一列。"""
    name: str = ""
    kind: Literal["excel", "paste"] = "paste"   # paste：執行前表單貼上的多列
    path: str | None = None        # excel：workspace 內的相對路徑
    sheet: str | None = None
    header_row: int = 1


@dataclass
class Value(Plain):
    """輸入的值從哪裡來。"""
    kind: ValueKind = "fixed"
    value: str | None = None       # fixed
    name: str | None = None        # var / saved：變數名稱
    source: str | None = None      # column：資料來源名稱
    column: str | None = None      # column：欄名


@dataclass
class Rule(Plain):
    """檢查規則。"""
    kind: Literal["count", "sum", "exists", "equals", "columns", "not_empty"] = "exists"
    element: str | None = None     # 要檢查的元素（表格或欄位）；下載檔案檢查時為空
    column: str | None = None      # sum
    op: Literal[">=", "<=", "==", "!=", ">", "<"] | None = None
    value: str | None = None       # 可以是 {變數}
    columns: list[str] = field(default_factory=list)   # columns：一定要有的欄位
    label: str | None = None       # 給人看的說明


@dataclass
class Check(Plain):
    rules: list[Rule] = field(default_factory=list)
    show: list[str] = field(default_factory=list)      # 執行時要顯示給人看的元素（篩選條件、筆數、合計）
    on_fail: Literal["stop", "ask"] = "ask"


@dataclass
class Output(Plain):
    """copy_table 的輸出位置。"""
    kind: Literal["new_file", "open_workbook", "sap_export"] = "new_file"
    filename: str | None = None    # new_file / sap_export：可含 {變數} 與 {date}、{time}
    sheet: str | None = None
    workbook: str | None = None    # open_workbook：已開啟的活頁簿名稱（例如 追蹤表.xlsx）
    cell: str | None = None        # open_workbook：起始儲存格，預設 A1
    write: Literal["append", "clear"] = "append"
    # clear 只清內容、保留格式；confirm_clear 為 True 時清之前在對話裡請人確認
    confirm_clear: bool = True
    header: bool = True            # 是否寫標題列（append 到已有資料時只在第一次寫）


@dataclass
class Step(Plain):
    id: str = ""                   # 流程內唯一，例如 s1、s2
    title: str = ""                # 給人看的一句話
    action: Action = "click"
    system: System | None = None   # 沒寫就用流程的 system
    element: str | None = None     # 元素字典的名稱
    value: Value | None = None     # input
    into: str | None = None        # read：存到哪個變數
    mode: Mode = "auto"
    text: str | None = None        # manual：要人做什麼
    args: dict[str, Any] = field(default_factory=dict)
    check: Check | None = None     # 這一步做完後的檢查點
    output: Output | None = None   # copy_table
    safe_point: bool = False       # 出錯重開時可以從這裡開始
    saves_data: bool = False       # 會改資料（存檔、過帳）：一律停下來交給人按
    over: str | None = None        # loop：資料來源名稱
    steps: list["Step"] = field(default_factory=list)  # loop 裡的步驟


@dataclass
class Start(Plain):
    system: System = "web"
    url: str | None = None
    connection: str | None = None  # SAP 連線名稱（SAP Logon 裡的描述）
    tcode: str | None = None


@dataclass
class Flow(Plain):
    schema: int = 1
    id: str = ""                   # 檔名用，小寫英數與連字號
    name: str = ""
    description: str | None = None
    system: System = "web"
    start: Start = field(default_factory=Start)
    variables: list[Variable] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    updated_at: str | None = None
    updated_by: str | None = None


@dataclass
class RunRecord(Plain):
    """一次執行的摘要，存在 workspace/runs/<id>/run.json。"""
    id: str = ""
    flow: str = ""
    kind: Literal["build", "run"] = "run"
    mode: Literal["auto", "step", "repair"] = "auto"
    status: Literal["running", "done", "failed", "stopped"] = "running"
    started_at: str = ""
    ended_at: str | None = None
    rows: int = 0
    failed_step: str | None = None
    error: str | None = None       # 一般化的錯誤說明，不含資料內容
    screenshots: list[str] = field(default_factory=list)   # runs/<id>/ 底下的檔名
    outputs: list[str] = field(default_factory=list)       # output/ 底下的檔名
