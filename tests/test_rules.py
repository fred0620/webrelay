"""v0.5.0 PR 1：rules 純函式層、flow-spec.md 範例驗證與資安測試。"""
from __future__ import annotations

import ast
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from webrelay import paths
from webrelay.contracts.batch import BatchFlow, Condition, Item
from webrelay.contracts.errors import UserError
from webrelay.rules import (
    RegexTimeoutError,
    apply_clean,
    dump_yaml,
    eval_condition,
    evaluate_pick,
    expand_filename,
    expand_template,
    expand_url,
    key_hash,
    parse_date,
    safe_search,
    subtract_months,
    validate,
)
from webrelay.rules.conditions import build_key_text


def _valid_page_yaml() -> str:
    return """\
webrelay: 1
id: k3v9q2m7x4pd
description: 每週下載課程講義
system: web
start: {url: "https://example.com/course/101"}
items:
  from: page
  row: "table#files tbody tr"
  fields:
    名稱: {css: "td:nth-of-type(2) a"}
    日期: {css: "td:nth-of-type(3)", type: date}
    連結: {css: "td:nth-of-type(2) a", attr: href}
  more: {next: "a.next", max_pages: 50}
  key: [連結]
pick:
  mode: rules
  match: all
  where:
    - {field: 名稱, op: starts_with, value: A}
    - {field: 日期, op: within, value: 3 months}
  order: {by: 日期, desc: true}
  limit: 10
  only_new: {retry_failed: true}
each:
  - open: {field: 連結, then: tab}
  - read:
      金額: {css: "#total", clean: [{after: "NT$"}, digits], type: number}
  - download: {css: "a.pdf", filename: "{原檔名}_{日期時間}", then: download}
output:
  table: {file: "課程檔案_{日期}.xlsx", columns: [名稱, 日期, 金額], template: null}
run: {trial: 3, stop_after_failures: 3, delay_ms: 0}
"""


def test_rules_has_no_forbidden_imports_or_file_io():
    rules_dir = Path(paths.APP) / "webrelay" / "rules"
    forbidden = {"playwright", "flask", "openpyxl", "webview", "win32com", "webrelay.drivers"}
    for py_file in rules_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{py_file.name}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{py_file.name}: {node.module}"
                assert not node.module.startswith("webrelay.drivers"), f"{py_file.name}: {node.module}"
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "open", f"{py_file.name} should not perform file I/O"


def test_validate_and_round_trip():
    flow = validate(_valid_page_yaml())
    assert isinstance(flow, BatchFlow)
    assert flow.items.from_kind == "page"
    assert flow.pick.only_new.retry_failed is True
    again = validate(dump_yaml(flow))
    assert isinstance(again, BatchFlow)
    assert again.to_dict() == flow.to_dict()


def test_flow_spec_examples_all_valid():
    spec_text = paths.FLOW_SPEC.read_text(encoding="utf-8")
    blocks = re.findall(r"```yaml\n(.*?)```", spec_text, flags=re.DOTALL)
    assert len(blocks) == 3, f"expected 3 YAML examples in flow-spec.md, got {len(blocks)}"
    for i, block in enumerate(blocks, start=1):
        res = validate(block)
        assert isinstance(res, BatchFlow), f"Example {i} failed validation: {res}"


def test_a11_reports_all_five_errors_with_exact_lines():
    bad_yaml = """\
webrelay: 2
id: BAD
descripton: test
system: web
start: {url: "ftp://example.com/list"}
items:
  from: page
  row: "tr"
  fields:
    名稱: {css: "td"}
  key: [名稱]
each:
  - download: {css: "a.pdf", filename: "{未知變數}"}
"""
    problems = validate(bad_yaml)
    assert isinstance(problems, list)
    assert len(problems) == 5, problems
    lines = {p.path: p.line for p in problems}
    assert lines["webrelay"] == 1
    assert lines["id"] == 2
    assert lines["descripton"] == 3
    assert lines["start.url"] == 5
    assert lines["each[0].download.filename"] == 13
    typo_problem = next(p for p in problems if p.path == "descripton")
    assert typo_problem.suggestion and "description" in typo_problem.suggestion


def test_yaml_rejects_anchors_aliases_tags_duplicates_and_oversize():
    anchor = "webrelay: 1\na: &ref\n  x: 1\nb: *ref\n"
    probs = validate(anchor)
    assert isinstance(probs, list) and any("錨點" in p.message or "別名" in p.message for p in probs)

    tag = "webrelay: !!int 1\nid: k3v9q2m7x4pd\nsystem: web\n"
    probs = validate(tag)
    assert isinstance(probs, list) and any("標籤" in p.message for p in probs)

    dup = "webrelay: 1\nid: k3v9q2m7x4pd\nid: aaaaaaaaaaaa\nsystem: web\n"
    probs = validate(dup)
    assert isinstance(probs, list) and any("重複" in p.message and p.line == 3 for p in probs)

    huge = "webrelay: 1\n" + ("# " + "a" * 100 + "\n") * 2200
    probs = validate(huge)
    assert isinstance(probs, list) and any("200 KB" in p.message for p in probs)


def test_path_traversal_and_host_variable_rejected():
    bad = """\
webrelay: 1
id: k3v9q2m7x4pd
system: web
items:
  from: list
  source: {kind: excel, path: "../secret.xlsx"}
  url: "https://{host}/item/{code}"
  key: [code]
each:
  - read:
      val: {css: "#v"}
output:
  table: {file: "out.xlsx", columns: [code, val], template: "C:\\\\temp\\\\t.xlsx"}
"""
    probs = validate(bad)
    assert isinstance(probs, list)
    paths_hit = {p.path for p in probs}
    assert "items.source.path" in paths_hit
    assert "items.url" in paths_hit
    assert "output.table.template" in paths_hit


def test_dates_western_roc_ambiguous_and_within():
    assert parse_date("2026-01-05") == date(2026, 1, 5)
    assert parse_date("2026/1/5") == date(2026, 1, 5)
    assert parse_date("20260105") == date(2026, 1, 5)
    assert parse_date("2026年1月5日") == date(2026, 1, 5)
    assert parse_date("115/01/05") == date(2026, 1, 5)
    assert parse_date("115年1月5日") == date(2026, 1, 5)
    assert parse_date("民國115年1月5日") == date(2026, 1, 5)
    assert parse_date("1150105") == date(2026, 1, 5)
    # 歧義格式必須指定 format 才能解析
    assert parse_date("03/04/2026") is None
    assert parse_date("03/04/2026", fmt="%d/%m/%Y") == date(2026, 4, 3)
    # 月底夾取
    assert subtract_months(date(2026, 5, 31), 3) == date(2026, 2, 28)
    assert subtract_months(date(2024, 5, 31), 3) == date(2024, 2, 29)
    # 條件運算
    assert eval_condition(Condition("d", "within", "3 months"), "2026-02-28", field_type="date", today=date(2026, 5, 31)) is True
    assert eval_condition(Condition("d", "within", "3 months"), "2026-02-27", field_type="date", today=date(2026, 5, 31)) is False
    assert eval_condition(Condition("d", "this_month"), "2026-05-01", field_type="date", today=date(2026, 5, 31)) is True
    assert eval_condition(Condition("d", "last_month"), "2026-04-15", field_type="date", today=date(2026, 5, 31)) is True


def test_a12_undecided_dates_not_dropped_and_match_any():
    flow = validate("""\
webrelay: 1
id: k3v9q2m7x4pd
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    名稱: {css: "td:nth-of-type(1)"}
    日期: {css: "td:nth-of-type(2)", type: date}
  key: [名稱]
pick:
  mode: rules
  match: all
  where:
    - {field: 名稱, op: starts_with, value: A}
    - {field: 日期, op: within, value: 3 months}
each:
  - read:
      val: {css: ".v"}
""")
    assert isinstance(flow, BatchFlow)
    items = [
        Item(0, {"名稱": "Ａ1", "日期": "2026-12-01"}),      # 全形 A，符合
        Item(1, {"名稱": "A2", "日期": "03/04/2026"}),      # 歧義日期 → 無法判斷
        Item(2, {"名稱": "A3", "日期": "剛剛"}),             # 無法解析 → 無法判斷
        Item(3, {"名稱": "B1", "日期": "03/04/2026"}),      # 第一個條件 False → match:all 直接排除
        Item(4, {"名稱": "", "日期": "2026-12-01"}),        # 空 key → 無法判斷
    ]
    res = evaluate_pick(items, flow, today=date(2026, 12, 19))
    assert [e.item.raw["名稱"] for e in res.selected] == ["Ａ1"]
    assert [e.item.raw["名稱"] for e in res.undecided] == ["A2", "A3", ""]
    assert [e.item.raw["名稱"] for e in res.excluded] == ["B1"]

    # match: any 時，只要另一條件為 True，仍然選中
    flow.pick.match = "any"
    res_any = evaluate_pick(items, flow, today=date(2026, 12, 19))
    assert [e.item.raw["名稱"] for e in res_any.selected] == ["Ａ1", "A2", "A3"]


def test_pick_order_dedup_only_new_stable_sort_and_limit():
    flow = validate("""\
webrelay: 1
id: k3v9q2m7x4pd
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    代碼: {css: "td:nth-of-type(1)"}
    金額: {css: "td:nth-of-type(2)", type: number}
  key: [代碼]
pick:
  mode: all
  order: {by: 金額, desc: true}
  limit: 2
  only_new: {retry_failed: true}
each:
  - read:
      val: {css: ".v"}
""")
    assert isinstance(flow, BatchFlow)
    items = [
        Item(0, {"代碼": "001", "金額": "100"}),
        Item(1, {"代碼": "001", "金額": "999"}),   # 重複 key：保留第一筆
        Item(2, {"代碼": "002", "金額": "N/A"}),   # 無法解析：永遠排最後
        Item(3, {"代碼": "003", "金額": "500"}),
        Item(4, {"代碼": "004", "金額": "300"}),   # 上次 ok：跳過
        Item(5, {"代碼": "005", "金額": "200"}),   # 上次 failed，retry_failed=true：納入
    ]
    history = {key_hash("004"): "ok", key_hash("005"): "failed"}
    res = evaluate_pick(items, flow, history=history)
    assert res.duplicate_count == 1
    assert [e.item.raw["代碼"] for e in res.skipped_seen] == ["004"]
    assert [e.item.raw["代碼"] for e in res.selected] == ["003", "005"]
    # 若取消 limit，無法解析的 002 排在最後（不論 desc）
    flow.pick.limit = None
    res_all = evaluate_pick(items, flow, history=history)
    assert [e.item.raw["代碼"] for e in res_all.selected] == ["003", "005", "001", "002"]


def test_clean_pipeline_and_leading_zeros():
    val, flagged, orig = apply_clean("  NT$ 1,234 元 ", [{"after": "NT$"}, {"before": "元"}, "digits"], "number")
    assert val == 1234 and not flagged and orig is None

    val, flagged, orig = apply_clean("00123", [], "text")
    assert val == "00123" and isinstance(val, str) and not flagged

    val, flagged, orig = apply_clean("order-PO42-done", [{"regex": r"(PO\d+)"}], "text")
    assert val == "PO42" and not flagged

    val, flagged, orig = apply_clean("no match", [{"after": "NT$"}], "text")
    assert val == "" and flagged and orig == "no match"

    val, flagged, orig = apply_clean("abc", [], "integer")
    assert val == "" and flagged and orig == "abc"


def test_variables_escaping_and_safe_url():
    now = datetime(2026, 12, 19, 16, 4, 5)
    assert expand_template("{{literal}} {日期:YYYY-MM} {序號:3} {流程名}", {}, now=now, seq=7, flow_name="課程") == (
        "{literal} 2026-12 007 課程"
    )
    assert expand_filename("{原檔名}_{空欄}_{日期時間}", {"空欄": ""}, now=now, orig_filename="report.pdf") == (
        "report_無_20261219160405.pdf"
    )
    assert expand_filename("{date}_{time}", {}, now=now, orig_filename="a.xlsx") == "20261219_160405.xlsx"
    assert expand_url("https://example.com/fund/{代碼}", {"代碼": "A B/1"}) == "https://example.com/fund/A%20B%2F1"
    with pytest.raises(UserError):
        expand_url("https://{host}/a", {"host": "evil.com"})


def test_regex_safety_limit_and_timeout():
    with pytest.raises(UserError, match="500"):
        safe_search("a" * 501, "abc", rule_name="測試規則")
    with pytest.raises(RegexTimeoutError) as exc:
        safe_search(r"^(a|aa)+$", "a" * 40 + "b", rule_name="危險規則")
    assert "危險規則" in str(exc.value)


def test_between_date_and_number_and_reject_text():
    flow = validate("""\
webrelay: 1
id: k3v9q2m7x4pd
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    名稱: {css: "td:nth-of-type(1)"}
    日期: {css: "td:nth-of-type(2)", type: date}
    金額: {css: "td:nth-of-type(3)", type: number}
  key: [名稱]
pick:
  mode: rules
  match: all
  where:
    - {field: 日期, op: between, value: ["2026-01-01", "2026-06-30"]}
    - {field: 金額, op: between, value: [100, 500]}
each:
  - read: {val: {css: ".v"}}
""")
    assert isinstance(flow, BatchFlow), flow
    assert eval_condition(Condition("金額", "between", [100, 500]), "250", field_type="number") is True
    assert eval_condition(Condition("金額", "between", [100, 500]), "600", field_type="number") is False
    assert eval_condition(Condition("日期", "between", ["2026-01-01", "2026-06-30"]), "2026-03-15", field_type="date") is True
    assert eval_condition(Condition("日期", "between", ["2026-01-01", "2026-06-30"]), "2026-09-01", field_type="date") is False

    bad = validate("""\
webrelay: 1
id: k3v9q2m7x4pd
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    名稱: {css: "td"}
  key: [名稱]
pick:
  mode: rules
  where:
    - {field: 名稱, op: between, value: [1, 2]}
each:
  - read: {val: {css: ".v"}}
""")
    assert isinstance(bad, list) and any("between 只能用在日期或數字欄位" in p.message for p in bad)

    with pytest.raises(RegexTimeoutError) as exc:
        eval_condition(Condition("標題", "regex", r"^(a|aa)+$"), "a" * 40 + "b", field_type="text")
    assert "標題.regex" in str(exc.value)


def test_audit_regressions_rules():
    # Major #4：未知 YAML tag（!!foo）不可丟出未處理 ConstructorError
    probs = validate("webrelay: 1\nid: !!foo abcdefghijkl\nsystem: web\n")
    assert isinstance(probs, list) and any("標籤" in p.message for p in probs)

    # Major #5：複合 key 的前後空白欄位不可造成雜湊碰撞
    assert key_hash(build_key_text(["", "foo"])) != key_hash(build_key_text(["foo", ""]))
    assert key_hash(build_key_text(["", "foo"])) != key_hash(build_key_text(["foo"]))
    assert key_hash(build_key_text(["foo", ""])) != key_hash(build_key_text(["foo"]))

    # Minor：不可雜湊值與 webrelay: true 不可讓 validator 崩潰或誤過
    bad_types = validate("""\
webrelay: true
id: k3v9q2m7x4pd
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    名稱: {css: "td", type: []}
  key: [名稱]
pick:
  mode: rules
  where:
    - {field: 名稱, op: [], value: x}
each:
  - read: {val: {css: ".v"}}
output:
  table: {file: "../evil.xlsx", columns: [名稱]}
""")
    assert isinstance(bad_types, list)
    bad_paths = {p.path for p in bad_types}
    assert "webrelay" in bad_paths
    assert "items.fields.名稱.type" in bad_paths
    assert "pick.where[0].op" in bad_paths
    assert "output.table.file" in bad_paths

    # Minor：open/download 允許 css: ""（列本身），from: list 的 items.fields 可省略 css，output.table.file 允許 {日期:YYYY-MM}
    ok_list = validate("""\
webrelay: 1
id: k3v9q2m7x4pd
system: web
items:
  from: list
  source: {kind: paste}
  url: "https://example.com/item/{代碼}"
  fields:
    金額: {type: number}
  key: [代碼]
each:
  - open: {css: "", then: same}
  - download: {css: "", filename: "doc_{日期:YYYY-MM}"}
output:
  table: {file: "報表_{日期:YYYY-MM}.xlsx", columns: [代碼, 金額]}
""")
    assert isinstance(ok_list, BatchFlow), ok_list

    # Minor：兩位數年份 03/04/05 視為歧義回 None；明寫民國前綴與三位數仍可解析
    assert parse_date("03/04/05") is None
    assert parse_date("01/02/03") is None
    assert parse_date("民國115/01/05") == date(2026, 1, 5)
    assert parse_date("115/01/05") == date(2026, 1, 5)

    # Minor：{date: fmt} 優先套用明確格式，不被自動解析搶走
    val, flagged, _orig = apply_clean("20260501", [{"date": "%Y%d%m"}], "text")
    assert val == "2026-01-05" and not flagged


