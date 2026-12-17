"""第 1 部分：流程驗證與代號。"""
from datetime import datetime

from webrelay.contracts import fake
from webrelay.contracts.model import Flow
from webrelay.model import new_flow_id, new_step_id, validate, validate_problems

DICT = fake.demo_dictionary()


def make(steps, **extra):
    return Flow.from_dict({"id": "f", "name": "測試", "steps": steps, **extra})


def errs(flow):
    return "\n".join(validate(flow, DICT))


def test_demo_flow_is_valid():
    assert validate(fake.demo_flow(), DICT) == []


def test_flow_id_format_and_reserved_names():
    assert "流程代號" in errs(Flow.from_dict({"id": "Has Space", "name": "x"}))
    assert "流程代號" in errs(Flow.from_dict({"id": "a" * 65, "name": "x"}))
    assert "保留名稱" in errs(Flow.from_dict({"id": "con", "name": "x"}))
    assert validate(Flow.from_dict({"id": "ok-1", "name": "x"}), DICT) == []


def test_duplicate_step_ids_including_loop_children():
    flow = make([{"id": "s1", "action": "open"},
                 {"id": "s2", "action": "loop", "over": "清單", "steps": [{"id": "s1", "action": "open"}]}],
                sources=[{"name": "清單"}])
    assert "s1 重複" in errs(flow)


def test_elements_must_exist_in_dictionary():
    flow = make([{"id": "s1", "action": "click", "element": "不存在"},
                 {"id": "s2", "action": "click"},
                 {"id": "s3", "action": "wait", "element": "也不存在"},
                 {"id": "s4", "action": "wait"},
                 {"id": "s5", "action": "check", "check": {"rules": [{"kind": "count", "element": "沒有"}]}}])
    text = errs(flow)
    assert "s1：元素「不存在」不在元素字典" in text
    assert "s2：這個動作要指定元素" in text
    assert "s3：元素「也不存在」" in text
    assert "s4" not in text
    assert "s5：檢查的元素「沒有」" in text


def test_input_value_rules():
    flow = make([
        {"id": "s1", "action": "input", "element": "客戶"},
        {"id": "s2", "action": "input", "element": "客戶", "value": {"kind": "var", "name": "沒有"}},
        {"id": "s3", "action": "input", "element": "客戶", "value": {"kind": "saved", "name": "單號"}},
        {"id": "s4", "action": "read", "element": "客戶"},
        {"id": "s5", "action": "read", "element": "客戶", "into": "單號"},
        {"id": "s6", "action": "input", "element": "客戶", "value": {"kind": "saved", "name": "單號"}},
        {"id": "s7", "action": "input", "element": "客戶", "value": {"kind": "fixed"}},
    ])
    text = errs(flow)
    assert "s1：輸入要指定值" in text
    assert "s2：變數「沒有」不存在" in text
    assert "s3：「單號」要在前面的步驟先讀值" in text      # 讀值在後面
    assert "s4：讀值要指定存成什麼名字" in text
    assert "s6" not in text
    assert "s7：固定值沒有填" in text


def test_column_value_needs_loop_or_paste_source():
    col = {"kind": "column", "source": "清單", "column": "客戶"}
    # 沒有迴圈、來源是 paste：整個流程對每列跑 → 合法
    ok = make([{"id": "s1", "action": "input", "element": "客戶", "value": col}], sources=[{"name": "清單"}])
    assert validate(ok, DICT) == []
    # 沒有迴圈、來源是 excel → 不行
    excel = make([{"id": "s1", "action": "input", "element": "客戶", "value": col}],
                 sources=[{"name": "清單", "kind": "excel"}])
    assert "貼上的資料" in errs(excel)
    # 有迴圈但這一步在迴圈外 → 不行
    outside = make([{"id": "s1", "action": "input", "element": "客戶", "value": col},
                    {"id": "s2", "action": "loop", "over": "清單", "steps": [{"id": "s3", "action": "open"}]}],
                   sources=[{"name": "清單"}])
    assert "s1：欄位值只能用在迴圈裡" in errs(outside)
    # 來源不存在
    missing = make([{"id": "s1", "action": "input", "element": "客戶", "value": col}])
    assert "資料來源「清單」不存在" in errs(missing)


def test_loop_rules_and_no_nesting():
    flow = make([{"id": "s1", "action": "loop", "over": "清單", "steps": [
                    {"id": "s2", "action": "loop", "over": "清單", "steps": [{"id": "s3", "action": "open"}]}]},
                 {"id": "s4", "action": "loop"},
                 {"id": "s5", "action": "loop", "over": "別的"}],
                sources=[{"name": "清單"}])
    text = errs(flow)
    assert "s2：迴圈裡不能再放迴圈" in text
    assert "s4：迴圈要指定對哪個資料來源" in text and "s4：迴圈裡沒有步驟" in text
    assert "s5：迴圈的資料來源「別的」不存在" in text


def test_copy_table_output_and_key_and_check():
    flow = make([{"id": "s1", "action": "copy_table", "element": "結果表"},
                 {"id": "s2", "action": "copy_table", "element": "結果表", "output": {"kind": "open_workbook"}},
                 {"id": "s3", "action": "key"},
                 {"id": "s4", "action": "check"}])
    text = errs(flow)
    assert "s1：複製表格要指定寫到哪裡" in text
    assert "s2：寫到開著的 Excel 要指定活頁簿" in text
    assert "s3：按鍵要指定" in text
    assert "s4：檢查點要有至少一條規則" in text


def test_variable_rules():
    flow = make([], variables=[{"name": "客戶"}, {"name": "客戶"}, {"name": "{x}"},
                               {"name": "狀態", "type": "choice"}, {"name": "號", "pattern": "(["}])
    text = errs(flow)
    assert "變數「客戶」重複" in text
    assert "第 3 個變數的名稱" in text
    assert "「狀態」是下拉選單" in text
    assert "「號」的格式" in text
    assert "([" not in text           # 訊息不含使用者寫的值


def test_new_flow_id():
    now = datetime(2026, 12, 16, 9, 5)
    assert new_flow_id("Order Report!", []) == "order-report"
    assert new_flow_id("Order Report", ["order-report", "order-report-2"]) == "order-report-3"
    assert new_flow_id("查客戶訂單", [], now=now) == "flow-20261216-0905"
    assert new_flow_id("查客戶訂單", ["flow-20261216-0905"], now=now) == "flow-20261216-0905-2"
    assert new_flow_id("CON", []) == "flow-con"
    long = new_flow_id("a" * 80, ["a" * 64])
    assert len(long) <= 64 and long.endswith("-2")


def test_new_step_id_counts_loop_children():
    assert new_step_id(make([])) == "s1"
    flow = make([{"id": "s1", "action": "open"},
                 {"id": "s2", "action": "loop", "steps": [{"id": "s7", "action": "open"}]},
                 {"id": "custom", "action": "open"}])
    assert new_step_id(flow) == "s8"


def test_validate_problems_elements_loop_and_item():
    bad = make([
        {"id": "s1", "action": "click", "element": "@item"},
        {"id": "s2", "action": "input", "element": "客戶", "value": {"kind": "item"}},
        {"id": "s3", "action": "loop", "loop": "elements", "anchor": {"marker": "缺元素"}},
        {"id": "s4", "action": "loop", "loop": "elements", "item": "匯出", "steps": [
            {"id": "s5", "action": "click", "element": "@item"},
            {"id": "s6", "action": "input", "element": "客戶", "value": {"kind": "item"}},
        ]},
    ])
    probs = validate_problems(bad, DICT)
    by_step = {(p["step"], p["message"]) for p in probs}
    assert any(s == "s1" and "元素迴圈" in m for s, m in by_step)
    assert any(s == "s2" and "項目的文字" in m for s, m in by_step)
    assert any(s == "s3" and "代表項目" in m for s, m in by_step)
    assert any(s == "s3" and "缺元素" in m for s, m in by_step)
    assert not any(s in ("s4", "s5", "s6") for s, _ in by_step)


def test_validate_table_fill_and_step_args():
    bad = make([
        {"id": "s1", "action": "click", "element": "執行", "table": {"overflow": "scroll"}},
        {"id": "s2", "action": "input", "element": "客戶", "value": {"kind": "fixed", "value": "A"},
         "table": {"start_row": -1, "overflow": "button", "every": 2}},
        {"id": "s3", "action": "input", "element": "客戶", "value": {"kind": "fixed", "value": "B"},
         "args": {"timeout": 0, "retries": -1, "min_confidence": 1.5, "cues": ["bogus"], "wait_ready": "yes"}},
        {"id": "s4", "action": "input", "element": "客戶", "value": {"kind": "fixed", "value": "C"},
         "table": {"start_row": 0, "overflow": "button", "every": 2, "button": "執行"},
         "args": {"timeout": 5, "retries": 2, "min_confidence": 0.7, "cues": ["id", "label"], "wait_ready": True}},
    ])
    probs = validate_problems(bad, DICT)
    steps_with_errs = {p["step"] for p in probs}
    assert steps_with_errs == {"s1", "s2", "s3"}
    assert "新增列按鈕" in errs(bad)
