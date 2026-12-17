"""從流程推導給畫面用的資料：執行前表單、流程圖、步驟分頁的狀態列。

- form_spec：variables 轉成表單欄位；有 paste 類資料來源時，附上貼上區要的欄名
  （流程裡 column 值用到的欄，依出現順序）。
- chart_spec：節點依步驟順序排，迴圈裡的步驟 depth=1；邊有 next（下一步）與 loop（迴圈回頭線）。
- step_states：步驟分頁的初始狀態（全部待做），徽章與縮排和流程圖一致。

徽章：var（值來自變數或資料欄）、loop、check、safe、saves、manual。
"""
from __future__ import annotations

from typing import Iterable

from ..contracts.messages import FormField, StepState
from ..contracts.model import Element, Flow, Step, Value
from ..contracts.ports import ChartNode, ChartSpec, FormSpec
from .ids import walk_steps


def form_spec(flow: Flow) -> FormSpec:
    fields = [FormField(name=v.name, label=v.label or v.name, type=v.type, value=v.default,
                        options=list(v.options), required=v.required, pattern=v.pattern,
                        hint=v.hint).to_dict()
              for v in flow.variables]
    paste = None
    source = next((s for s in flow.sources if s.kind == "paste"), None)
    if source is not None:
        columns: list[str] = []
        for step in walk_steps(flow.steps):
            v = step.value
            if v and v.kind == "column" and v.source == source.name and v.column and v.column not in columns:
                columns.append(v.column)
        paste = {"source": source.name, "columns": columns}
    elif flow.variables and not any(s.kind == "excel" for s in flow.sources):
        # 沒有迴圈的流程也能貼多列：每一列跑一次（Gemini #5）。欄名＝變數名稱，非必貼
        paste = {"source": None, "columns": [v.name for v in flow.variables], "optional": True}
    return FormSpec(fields=fields, paste=paste)


def value_text(value: Value | None) -> str | None:
    """給人看的值說明：固定值「ABC」、變數 {客戶}、來源 清單.客戶、讀值 {訂單號}、目前項目文字。"""
    if value is None:
        return None
    if value.kind == "fixed":
        return f"固定值「{value.value or ''}」"
    if value.kind == "var":
        return f"變數 {{{value.name or ''}}}"
    if value.kind == "column":
        return f"來源 {value.source or ''}.{value.column or ''}"
    if value.kind == "saved":
        return f"讀值 {{{value.name or ''}}}"
    if value.kind == "item":
        return "目前項目文字"
    return None


def badges(step: Step) -> list[str]:
    out = []
    if step.value is not None and step.value.kind in ("var", "column", "item"):
        out.append("var")
    if step.action == "loop":
        out.append("loop")
    if step.action == "check" or (step.check is not None and step.check.rules):
        out.append("check")
    if step.safe_point:
        out.append("safe")
    if step.saves_data:
        out.append("saves")
    if step.mode == "manual" or step.action == "manual":
        out.append("manual")
    return out


def _flat(steps: list[Step]) -> Iterable[tuple[Step, int]]:
    for step in steps:
        yield step, 0
        if step.action == "loop":
            for child in step.steps:
                yield child, 1


def _system(step: Step, flow: Flow, dictionary: dict[str, Element] | None) -> str:
    if step.system:
        return step.system
    if dictionary and step.element in dictionary:
        return dictionary[step.element].system
    return flow.system


def _mode(step: Step) -> str:
    return "manual" if step.action == "manual" else step.mode


def chart_spec(flow: Flow, dictionary: dict[str, Element] | None = None) -> ChartSpec:
    nodes = [ChartNode(id=s.id, title=s.title, system=_system(s, flow, dictionary), action=s.action,
                       mode=_mode(s), element=s.element, value=value_text(s.value),
                       value_kind=s.value.kind if s.value else None, badges=badges(s), depth=depth)
             for s, depth in _flat(flow.steps)]
    edges: list[dict] = []
    prev: str | None = None   # 上一個頂層步驟（或迴圈本身）
    for step in flow.steps:
        if prev is not None:
            edges.append({"from": prev, "to": step.id, "kind": "next"})
        if step.action == "loop" and step.steps:
            children = step.steps
            edges.append({"from": step.id, "to": children[0].id, "kind": "next"})
            for a, b in zip(children, children[1:]):
                edges.append({"from": a.id, "to": b.id, "kind": "next"})
            loop_label = (f"對「{step.item or ''}」同一排每個項目重複"
                          if step.loop == "elements" else f"對「{step.over or ''}」的每一列重複")
            edges.append({"from": children[-1].id, "to": step.id, "kind": "loop", "label": loop_label})
        prev = step.id
    return ChartSpec(nodes=nodes, edges=edges)


def step_states(flow: Flow, dictionary: dict[str, Element] | None = None) -> list[StepState]:
    return [StepState(id=s.id, title=s.title, system=_system(s, flow, dictionary), action=s.action,
                      mode=_mode(s), status="pending", depth=depth, badges=badges(s))
            for s, depth in _flat(flow.steps)]
