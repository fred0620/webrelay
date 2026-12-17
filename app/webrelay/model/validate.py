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

from ..contracts.model import Element, Flow, ITEM, Step
from .ids import FLOW_ID, is_reserved, walk_steps

NEEDS_ELEMENT = {"input", "click", "read", "download", "copy_table"}
VALID_CUES = {"id", "label", "role", "type", "text", "css", "near"}


def _bad_name(name: str) -> bool:
    return not name or "{" in name or "}" in name


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_problems(flow: Flow, dictionary: dict[str, Element]) -> list[dict[str, str | None]]:
    """回傳 [{"step": step_id_or_None, "message": str}]。"""
    problems: list[dict[str, str | None]] = []

    def add(message: str, step: str | None = None) -> None:
        problems.append({"step": step, "message": message})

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
            add(f"步驟代號 {step.id} 重複了", step.id)
        seen.add(step.id)

    has_rows_loop = any(s.action == "loop" and s.loop == "rows" for s in flow.steps)
    saved: set[str] = set()

    def need_element(step: Step, name: str | None, what: str) -> None:
        if name and name != ITEM and name not in dictionary:
            add(f"步驟 {step.id or '?'}：{what}「{name}」不在元素字典裡", step.id or None)

    def check_args(step: Step, sid: str) -> None:
        args = step.args or {}
        if not isinstance(args, dict):
            return
        if args.get("timeout") is not None:
            v = args["timeout"]
            if not _is_num(v) or v <= 0:
                add(f"步驟 {sid}：等待逾時要填大於 0 的數字", step.id or None)
        if args.get("retries") is not None:
            v = args["retries"]
            if not _is_int(v) or v < 0:
                add(f"步驟 {sid}：重試次數要填 0 以上的整數", step.id or None)
        if args.get("min_confidence") is not None:
            v = args["min_confidence"]
            if not _is_num(v) or v < 0 or v > 1:
                add(f"步驟 {sid}：最低信心要在 0 到 1 之間", step.id or None)
        if args.get("cues") is not None:
            cues = args["cues"]
            if not isinstance(cues, list) or not all(isinstance(c, str) and c in VALID_CUES for c in cues):
                add(f"步驟 {sid}：線索種類設定不正確", step.id or None)
        if args.get("wait_ready") is not None and not isinstance(args["wait_ready"], bool):
            add(f"步驟 {sid}：等畫面就緒設定不正確", step.id or None)

    def check_value(step: Step, loop_ctx: tuple[str, str] | None) -> None:
        sid = step.id or "?"
        value = step.value
        if value is None:
            add(f"步驟 {sid}：輸入要指定值從哪裡來", step.id or None)
            return
        if value.kind == "fixed":
            if value.value is None:
                add(f"步驟 {sid}：固定值沒有填", step.id or None)
        elif value.kind == "var":
            if not value.name:
                add(f"步驟 {sid}：要指定用哪個變數", step.id or None)
            elif value.name not in var_names:
                add(f"步驟 {sid}：變數「{value.name}」不存在", step.id or None)
        elif value.kind == "column":
            if not value.source or not value.column:
                add(f"步驟 {sid}：要指定資料來源與欄名", step.id or None)
            elif value.source not in sources:
                add(f"步驟 {sid}：資料來源「{value.source}」不存在", step.id or None)
            elif loop_ctx is not None:
                if loop_ctx[0] != "rows" or value.source != loop_ctx[1]:
                    add(f"步驟 {sid}：欄位值要來自這個迴圈的資料來源", step.id or None)
            elif has_rows_loop:
                add(f"步驟 {sid}：欄位值只能用在迴圈裡", step.id or None)
            elif sources[value.source] != "paste":
                add(f"步驟 {sid}：沒有迴圈時，欄位值只能來自執行前貼上的資料", step.id or None)
        elif value.kind == "saved":
            if not value.name:
                add(f"步驟 {sid}：要指定用哪個讀到的值", step.id or None)
            elif value.name not in saved:
                add(f"步驟 {sid}：「{value.name}」要在前面的步驟先讀值存起來", step.id or None)
        elif value.kind == "item":
            if loop_ctx is None or loop_ctx[0] != "elements":
                add(f"步驟 {sid}：「項目的文字」只能用在元素迴圈裡", step.id or None)

    def check_step(step: Step, loop_ctx: tuple[str, str] | None) -> None:
        sid = step.id or "?"
        step_ref = step.id or None
        action = step.action
        if step.element == ITEM and (loop_ctx is None or loop_ctx[0] != "elements"):
            add(f"步驟 {sid}：「目前這一個項目」只能用在元素迴圈裡", step_ref)

        if action in NEEDS_ELEMENT:
            if not step.element:
                add(f"步驟 {sid}：這個動作要指定元素", step_ref)
            else:
                need_element(step, step.element, "元素")
        elif action in ("wait", "check", "special"):
            need_element(step, step.element, "元素")

        if action == "input":
            check_value(step, loop_ctx)
        if action == "read":
            if not step.into:
                add(f"步驟 {sid}：讀值要指定存成什麼名字", step_ref)
            elif _bad_name(step.into):
                add(f"步驟 {sid}：存值的名字不能有 {{ 或 }}", step_ref)
        if action == "key" and not str(step.args.get("key") or "").strip():
            add(f"步驟 {sid}：按鍵要指定哪一個鍵", step_ref)
        if action == "copy_table":
            if step.output is None:
                add(f"步驟 {sid}：複製表格要指定寫到哪裡", step_ref)
            elif step.output.kind == "open_workbook" and not step.output.workbook:
                add(f"步驟 {sid}：寫到開著的 Excel 要指定活頁簿", step_ref)
        if action == "check" and (step.check is None or not step.check.rules):
            add(f"步驟 {sid}：檢查點要有至少一條規則", step_ref)
        if step.check is not None:
            for rule in step.check.rules:
                need_element(step, rule.element, "檢查的元素")
            for name in step.check.show:
                need_element(step, name, "要顯示的元素")

        if step.table is not None:
            if action != "input":
                add(f"步驟 {sid}：只有輸入步驟可以設表格逐列", step_ref)
            else:
                t = step.table
                if not _is_int(t.start_row) or t.start_row < 0:
                    add(f"步驟 {sid}：起始列要是 0 以上的整數", step_ref)
                if not _is_int(t.every) or t.every < 0:
                    add(f"步驟 {sid}：每幾列按一次要是 0 以上的整數", step_ref)
                if t.overflow not in ("scroll", "button", "none"):
                    add(f"步驟 {sid}：表格超出可見列時的處理方式不正確", step_ref)
                need_btn = t.overflow == "button" or (_is_int(t.every) and t.every > 0)
                if need_btn and not t.button:
                    add(f"步驟 {sid}：請指定要按的新增列按鈕", step_ref)
                elif t.button:
                    need_element(step, t.button, "新增列按鈕")

        check_args(step, sid)

        if action == "loop":
            if loop_ctx is not None:
                add(f"步驟 {sid}：迴圈裡不能再放迴圈", step_ref)
            if step.loop == "elements":
                if not step.item:
                    add(f"步驟 {sid}：元素迴圈要指定代表項目", step_ref)
                else:
                    need_element(step, step.item, "代表項目")
                if step.pick not in ("ask", "all"):
                    add(f"步驟 {sid}：項目選擇方式不正確", step_ref)
                if step.back not in ("auto", "back", "reopen", "replay"):
                    add(f"步驟 {sid}：回起點頁的方式不正確", step_ref)
                if step.anchor and step.anchor.marker:
                    need_element(step, step.anchor.marker, "起點頁元素")
                if not step.steps:
                    add(f"步驟 {sid}：迴圈裡沒有步驟", step_ref)
                for child in step.steps:
                    check_step(child, ("elements", step.item or ""))
            else:
                if not step.over:
                    add(f"步驟 {sid}：迴圈要指定對哪個資料來源重複", step_ref)
                elif step.over not in sources:
                    add(f"步驟 {sid}：迴圈的資料來源「{step.over}」不存在", step_ref)
                if not step.steps:
                    add(f"步驟 {sid}：迴圈裡沒有步驟", step_ref)
                for child in step.steps:
                    check_step(child, ("rows", step.over or ""))
        elif step.steps:
            add(f"步驟 {sid}：只有迴圈可以包含步驟", step_ref)

        # read 之後的步驟才能用這個存的值
        if action == "read" and step.into:
            saved.add(step.into)

    for step in flow.steps:
        check_step(step, None)
    return problems


def validate(flow: Flow, dictionary: dict[str, Element]) -> list[str]:
    return [p["message"] for p in validate_problems(flow, dictionary)]
