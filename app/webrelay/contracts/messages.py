"""對話訊息、回答、SSE 事件、畫面標記。

引擎只產生訊息與事件、接收回答，不知道畫面長什麼樣。
側邊欄與覆蓋對話框顯示同一串訊息；覆蓋模式只顯示最後一則需要回答的訊息與進度。
之後接 LLM 時，只換掉產生訊息的那一層，訊息格式不變。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .model import Plain

MessageKind = Literal[
    "say",        # 純說明，不用回答
    "choices",    # 選一個（options）
    "multi",      # 選多個（options，回答 values 是 {option_id: True}）
    "text",       # 打字回答
    "form",       # 填多個欄位（fields）
    "point",      # 請使用者在目標系統上點一個元素（等驅動的 watch_user）
    "confirm",    # 是／否確認（例如清空 Excel 範圍、會改資料的一步）
    "check",      # 檢查點結果（payload.table、payload.rules）
    "error",      # 出錯（payload：step、reason、screenshot）
    "progress",   # 進度（payload：step、row、total）
    "done",       # 完成（payload：outputs）
]


@dataclass
class Option(Plain):
    id: str = ""
    label: str = ""
    hint: str | None = None
    tone: Literal["primary", "default", "danger"] = "default"


@dataclass
class FormField(Plain):
    name: str = ""
    label: str = ""
    type: Literal["text", "number", "date", "choice", "textarea", "checkbox"] = "text"
    value: str | None = None
    options: list[str] = field(default_factory=list)
    required: bool = False
    pattern: str | None = None
    hint: str | None = None


@dataclass
class Message(Plain):
    id: str = ""                   # 遞增：m1、m2…
    role: Literal["relay", "user"] = "relay"
    kind: MessageKind = "say"
    text: str = ""
    options: list[Option] = field(default_factory=list)
    fields: list[FormField] = field(default_factory=list)
    step: str | None = None        # 相關的步驟 id
    payload: dict[str, Any] = field(default_factory=dict)
    answered: bool = False         # 已回答的訊息，前端把選項變成不可按
    at: str = ""                   # ISO 8601


@dataclass
class Answer(Plain):
    message: str = ""              # 回答哪一則
    option: str | None = None      # choices / confirm（"yes" / "no"）
    text: str | None = None        # text
    values: dict[str, Any] = field(default_factory=dict)   # form / multi


@dataclass
class StepState(Plain):
    id: str = ""
    title: str = ""
    system: str = "web"
    action: str = ""
    mode: str = "auto"
    status: Literal["pending", "running", "waiting", "done", "failed", "skipped"] = "pending"
    depth: int = 0                 # loop 裡的步驟為 1
    badges: list[str] = field(default_factory=list)   # "var"、"loop"、"check"、"safe"、"saves"


@dataclass
class Mark(Plain):
    """覆蓋模式在真畫面上畫的東西。box 是螢幕實體像素。"""
    id: str = ""
    kind: Literal["box", "cursor", "label"] = "box"
    box: tuple[int, int, int, int] | None = None
    text: str | None = None
    tone: Literal["accent", "success", "danger", "warning"] = "accent"


@dataclass
class SessionState(Plain):
    id: str = ""
    kind: Literal["build", "run"] = "build"
    flow: str | None = None        # 流程 id
    flow_name: str | None = None
    mode: Literal["auto", "step", "repair"] = "step"
    status: Literal["idle", "running", "waiting", "failed", "done", "stopped"] = "idle"
    view: Literal["sidebar", "overlay"] = "sidebar"
    current: str | None = None     # 目前步驟 id
    row: int | None = None         # 迴圈第幾列（從 1 起）
    rows: int | None = None


# SSE 事件：event 名稱 → data 的型別
#   state     SessionState（整個覆蓋）
#   message   Message（新訊息，或同 id 的更新）
#   steps     list[StepState]（整個覆蓋）
#   marks     list[Mark]（整個覆蓋；空清單＝清掉）
#   toast     {"text": str, "tone": "default"|"success"|"danger"}
#   view      {"view": "sidebar"|"overlay"}（引擎要求切換外觀，例如出錯時切到側邊欄）
#   progress  dict（批次計數器，每秒最多 5 次）
#   items     list[ItemResult]（有變動的列，增量更新）
#   end       {}（session 結束）
EventName = Literal["download", "state", "message", "steps", "marks", "toast", "view", "progress", "items", "end"]
