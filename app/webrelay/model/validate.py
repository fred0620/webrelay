"""流程驗證：存檔前檢查流程模型是否完整、引用是否都對得到。

validate(flow, dictionary) 回傳給人看的中文錯誤清單（空清單代表沒問題）。
訊息只提步驟 id、元素與變數名稱，不含輸入值、檔名或路徑。

檢查的規則：
- 流程 id 只能小寫英數與連字號 1–64 字、不是 Windows 保留名稱；流程要有名稱。
- 步驟 id 全流程（含迴圈裡的步驟）唯一且不能空。
- 需要元素的動作（input、click、read、download、copy_table）要有元素；wait 有元素時、
  檢查規則與要顯示的元素，都要在字典裡。
- input 要有值；var 要對到 variables；column 要對到 sources，而且在對同一個來源的迴圈裡
  （流程沒有迴圈時，對到 paste 類來源，代表整個流程對每列跑一次）；saved 要在前面某個 read 的 into。
- read 要有 into；key 要有 args.key；check 動作要有規則；copy_table 要有 output，
  open_workbook 要有 workbook。
- loop 要有 over（對到 sources）與 steps，loop 不能巢狀。
- variables 名稱唯一、不能空、不含 { }；choice 要有選項；pattern 要是合法正規表示式。
- sources 名稱唯一、不能空。
"""
from __future__ import annotations

import re

from ..contracts.model import Element, Flow, Step
from .ids import FLOW_ID, is_reserved, walk_steps

NEEDS_ELEMENT = {"input", "click", "read", "download", "copy_table"}


def _bad_name(name: str) -> bool:
    return not name or "{" in name or "}" in name


def validate(flow: Flow, dictionary: dict[str, Element]) -> list[str]:
    errors: list[str] = []
    add = errors.append

    if not FLOW_ID.match(flow.id or ""):
        add("流程代號只能用小寫英文、數字與連字號，長度 1 到 64 字")
    elif is_reserved(flow.id):
        add("流程代號不能用 Windows 保留名稱")
    if not (flow.name or "").strip():
        add("流程要有名稱")

    # 變數
    var_names: set[str] = set()
    for i, var in enumerate(flow.variables, 1):
        if _bad_name(var.name):
            add(f"第 {i} 個變數的名稱不能空白，也不能有 {{ 或 }}")
            continue
        if var.name in var_names:
            add(f"變數「{var.name}」重複了")
        var_names.add(var.name)
        if var.type == "choice" and not var.options:
            add(f"變數「{var.name}」是下拉選單，要有選項")
        if var.pattern:
            try:
                re.compile(var.pattern)
            except re.error:
                add(f"變數「{var.name}」的格式（正規表示式）寫法不對")

    # 資料來源
    sources: dict[str, str] = {}
    for i, src in enumerate(flow.sources, 1):
        if not src.name:
            add(f"第 {i} 個資料來源沒有名稱")
            continue
        if src.name in sources:
            add(f"資料來源「{src.name}」重複了")
        sources[src.name] = src.kind

    # 步驟 id
    seen: set[str] = set()
    for step in walk_steps(flow.steps):
        if not step.id:
            add("有步驟沒有代號")
        elif step.id in seen:
            add(f"步驟代號 {step.id} 重複了")
        seen.add(step.id)

    has_loop = any(s.action == "loop" for s in flow.steps)
    saved: set[str] = set()

    def need_element(step: Step, name: str | None, what: str) -> None:
        if name and name not in dictionary:
            add(f"步驟 {step.id}：{what}「{name}」不在元素字典裡")

    def check_step(step: Step, loop_over: str | None) -> None:
        sid = step.id or "?"
        action = step.action
        if action in NEEDS_ELEMENT:
            if not step.element:
                add(f"步驟 {sid}：這個動作要指定元素")
            else:
                need_element(step, step.element, "元素")
        elif action in ("wait", "check", "special"):
            need_element(step, step.element, "元素")

        if action == "input":
            check_value(step, loop_over)
        if action == "read":
            if not step.into:
                add(f"步驟 {sid}：讀值要指定存成什麼名字")
            elif _bad_name(step.into):
                add(f"步驟 {sid}：存值的名字不能有 {{ 或 }}")
        if action == "key" and not str(step.args.get("key") or "").strip():
            add(f"步驟 {sid}：按鍵要指定哪一個鍵")
        if action == "copy_table":
            if step.output is None:
                add(f"步驟 {sid}：複製表格要指定寫到哪裡")
            elif step.output.kind == "open_workbook" and not step.output.workbook:
                add(f"步驟 {sid}：寫到開著的 Excel 要指定活頁簿")
        if action == "check" and (step.check is None or not step.check.rules):
            add(f"步驟 {sid}：檢查點要有至少一條規則")
        if step.check is not None:
            for rule in step.check.rules:
                need_element(step, rule.element, "檢查的元素")
            for name in step.check.show:
                need_element(step, name, "要顯示的元素")

        if action == "loop":
            if loop_over is not None:
                add(f"步驟 {sid}：迴圈裡不能再放迴圈")
            if not step.over:
                add(f"步驟 {sid}：迴圈要指定對哪個資料來源重複")
            elif step.over not in sources:
                add(f"步驟 {sid}：迴圈的資料來源「{step.over}」不存在")
            if not step.steps:
                add(f"步驟 {sid}：迴圈裡沒有步驟")
            for child in step.steps:
                check_step(child, step.over or "")
        elif step.steps:
            add(f"步驟 {sid}：只有迴圈可以包含步驟")

        # read 之後的步驟才能用這個存的值
        if action == "read" and step.into:
            saved.add(step.into)

    def check_value(step: Step, loop_over: str | None) -> None:
        sid = step.id or "?"
        value = step.value
        if value is None:
            add(f"步驟 {sid}：輸入要指定值從哪裡來")
            return
        if value.kind == "fixed":
            if value.value is None:
                add(f"步驟 {sid}：固定值沒有填")
        elif value.kind == "var":
            if not value.name:
                add(f"步驟 {sid}：要指定用哪個變數")
            elif value.name not in var_names:
                add(f"步驟 {sid}：變數「{value.name}」不存在")
        elif value.kind == "column":
            if not value.source or not value.column:
                add(f"步驟 {sid}：要指定資料來源與欄名")
            elif value.source not in sources:
                add(f"步驟 {sid}：資料來源「{value.source}」不存在")
            elif loop_over is not None:
                if value.source != loop_over:
                    add(f"步驟 {sid}：欄位值要來自這個迴圈的資料來源")
            elif has_loop:
                add(f"步驟 {sid}：欄位值只能用在迴圈裡")
            elif sources[value.source] != "paste":
                add(f"步驟 {sid}：沒有迴圈時，欄位值只能來自執行前貼上的資料")
        elif value.kind == "saved":
            if not value.name:
                add(f"步驟 {sid}：要指定用哪個讀到的值")
            elif value.name not in saved:
                add(f"步驟 {sid}：「{value.name}」要在前面的步驟先讀值存起來")

    for step in flow.steps:
        check_step(step, None)
    return errors
