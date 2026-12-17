"""第 1 部分：表單、流程圖、步驟狀態的推導。"""
from webrelay.contracts import fake
from webrelay.contracts.model import Flow
from webrelay.model import chart_spec, form_spec, step_states


def loop_flow():
    return Flow.from_dict({
        "id": "f", "name": "迴圈", "system": "web",
        "variables": [{"name": "狀態", "type": "choice", "options": ["開", "關"], "default": "開"}],
        "sources": [{"name": "清單", "kind": "paste"}],
        "steps": [
            {"id": "s1", "action": "open", "title": "開", "safe_point": True},
            {"id": "s2", "action": "loop", "over": "清單", "title": "每列", "steps": [
                {"id": "s3", "action": "input", "element": "客戶", "system": "sap",
                 "value": {"kind": "column", "source": "清單", "column": "客戶"}},
                {"id": "s4", "action": "input", "element": "日期起",
                 "value": {"kind": "column", "source": "清單", "column": "日期"}},
                {"id": "s5", "action": "input", "element": "客戶",
                 "value": {"kind": "column", "source": "清單", "column": "客戶"}},
                {"id": "s6", "action": "read", "element": "結果表", "into": "筆數",
                 "check": {"rules": [{"kind": "count", "element": "結果表"}]}}]},
            {"id": "s7", "action": "input", "element": "客戶", "value": {"kind": "saved", "name": "筆數"}},
            {"id": "s8", "action": "input", "element": "客戶", "value": {"kind": "fixed", "value": "ABC"}},
            {"id": "s9", "action": "manual", "text": "請按儲存", "saves_data": True},
        ]})


def test_form_spec_fields_and_paste_columns_in_order():
    spec = form_spec(loop_flow())
    assert spec.fields == [{"name": "狀態", "label": "狀態", "type": "choice", "value": "開",
                            "options": ["開", "關"], "required": True}]
    assert spec.paste == {"source": "清單", "columns": ["客戶", "日期"]}


def test_form_spec_without_paste_source_still_offers_paste():
    """Gemini #5：有變數、沒有 Excel 來源時也能貼多列（每列跑一次），欄名＝變數名稱，不是必貼。"""
    spec = form_spec(fake.demo_flow())
    assert spec.paste == {"source": None, "columns": ["客戶"], "optional": True}
    assert spec.fields[0]["label"] == "客戶編號" and spec.fields[0]["pattern"] == "^C\\d{3}$"


def test_form_spec_no_variables_no_paste():
    flow = fake.demo_flow()
    flow.variables = []
    flow.steps = flow.steps[:1]
    assert form_spec(flow).paste is None


def test_chart_nodes_values_badges_depth():
    chart = chart_spec(loop_flow(), fake.demo_dictionary())
    nodes = {n.id: n for n in chart.nodes}
    assert [n.id for n in chart.nodes] == [f"s{i}" for i in range(1, 10)]
    assert nodes["s1"].badges == ["safe"] and nodes["s1"].depth == 0
    assert nodes["s2"].badges == ["loop"]
    assert nodes["s3"].depth == 1 and nodes["s3"].badges == ["var"] and nodes["s3"].system == "sap"
    assert nodes["s3"].value == "來源 清單.客戶" and nodes["s3"].value_kind == "column"
    assert nodes["s6"].badges == ["check"]
    assert nodes["s7"].value == "讀值 {筆數}" and nodes["s7"].badges == [] and nodes["s7"].depth == 0
    assert nodes["s8"].value == "固定值「ABC」"
    assert nodes["s9"].badges == ["saves", "manual"] and nodes["s9"].mode == "manual"
    demo = chart_spec(fake.demo_flow(), fake.demo_dictionary())
    assert demo.nodes[1].value == "變數 {客戶}" and demo.nodes[1].badges == ["var"]


def test_chart_edges_next_and_loop_back():
    edges = chart_spec(loop_flow()).edges
    simple = [(e["from"], e["to"], e["kind"]) for e in edges]
    assert simple == [("s1", "s2", "next"), ("s2", "s3", "next"), ("s3", "s4", "next"), ("s4", "s5", "next"),
                      ("s5", "s6", "next"), ("s6", "s2", "loop"), ("s2", "s7", "next"), ("s7", "s8", "next"),
                      ("s8", "s9", "next")]
    assert "清單" in edges[5]["label"]


def test_step_states_match_chart():
    flow = loop_flow()
    states = step_states(flow)
    chart = chart_spec(flow)
    assert [(s.id, s.depth, s.badges) for s in states] == [(n.id, n.depth, n.badges) for n in chart.nodes]
    assert all(s.status == "pending" for s in states)


def test_element_loop_and_item_value_in_chart():
    flow = Flow.from_dict({
        "id": "f-el", "name": "元素迴圈", "system": "web",
        "steps": [
            {"id": "s1", "action": "open", "title": "開清單"},
            {"id": "s2", "action": "loop", "loop": "elements", "item": "結果表", "title": "逐項",
             "steps": [
                 {"id": "s3", "action": "input", "element": "客戶", "value": {"kind": "item"}},
                 {"id": "s4", "action": "click", "element": "@item"},
             ]},
        ],
    })
    chart = chart_spec(flow, fake.demo_dictionary())
    nodes = {n.id: n for n in chart.nodes}
    assert nodes["s3"].value == "目前項目文字" and nodes["s3"].value_kind == "item"
    assert nodes["s3"].badges == ["var"]
    assert nodes["s4"].element == "@item"
    loop_edge = next(e for e in chart.edges if e["kind"] == "loop")
    assert "結果表" in loop_edge["label"] and "項目" in loop_edge["label"]
