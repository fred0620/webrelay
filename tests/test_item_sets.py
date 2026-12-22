"""0.5.0 §2.1：候選組合的排序、組別條件（A40–A43）。比對實際收集到的項目，不只比數量。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from item_pages import ALL_WEEKS, PAGES, WEEK_NAMES, WEEKS
from test_web_collect import collector, demo_url  # noqa: F401
from webrelay.contracts.batch import BatchFlow, Item
from webrelay.engine.batch_run import BatchRunner
from webrelay.rules import dump_yaml, evaluate_pick, offer, validate


def _collected(collector, option, text):
    """照存進流程的寫法真的收集、篩選，回傳每一筆的文字。"""
    spec = option.items()
    flow = _flow(option)
    checked = validate(dump_yaml(flow.to_dict()))
    assert isinstance(checked, BatchFlow), checked
    spec = checked.items
    rows = [r for batch in collector.collect(spec) for r in batch.rows]
    entries = [Item(index=i, raw=r, row_ref=i) for i, r in enumerate(rows)]
    picked = evaluate_pick(entries, checked)
    assert picked.duplicate_count == 0 and not picked.undecided
    texts = collector.page.evaluate(
        """([row, css]) => window.__webrelayCollect.queryAllDeep(row).filter(window.__webrelayCollect.isDataRow)
           .map(r => ((css && r.querySelector(css)) || r).textContent.trim())""", [spec.row, text])
    assert len(texts) == len(rows)
    return [texts[e.item.index] for e in picked.selected]


def _flow(option, url="https://example.com/list"):
    flow = BatchFlow(id="k3v9q2m7x4pd")
    flow = BatchFlow.from_dict({**flow.to_dict(), "start": {"url": url}, "items": option.items().to_dict(),
                                "pick": option.pick().to_dict(),
                                "each": [{"read": {"測試用內容": {"css": ""}}}]})
    return flow


@pytest.fixture(autouse=True)
def opened(collector, demo_url):  # noqa: F811
    collector.open_url(f"{demo_url}/demo/02-list.html")


def _rank(collector, html, yes, no=()):
    collector.page.set_content("<!doctype html><meta charset=utf-8>" + html)
    return collector.rank_items([yes] if isinstance(yes, str) else yes, list(no))


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_a42_first_choice_and_alternatives(collector, page):
    sets = _rank(collector, page.html, page.click)
    offered = [option for _, option in offer(sets).choices]
    got = [_collected(collector, o, page.text) for o in offered]
    assert got[0] == page.expected, [(o.row, o.reach, o.kind, o.count, round(o.probability, 2)) for o in offered]
    for other in page.alternatives:
        assert other in got
    assert [o.count for o in offered] == [len(g) for g in got]
    assert not any("選單" in t for g in got for t in g)
    assert abs(sum(s.probability for s in sets) - 1) < 1e-6 and len(sets) <= 30
    again = collector.rank_items([page.click])
    assert [(s.row, s.count) for s in again] == [(s.row, s.count) for s in sets]


@pytest.mark.parametrize("words", [["開啟"], ["下載", "檢視"]])
def test_a42_big_page_is_fast(collector, words):
    html = "<table class=data><tbody>" + "".join(
        f"<tr><td>{i}<td>項目{i}<td><a href=/b/{i}>{words[i % len(words)]}</a></tr>" for i in range(2000)) + "</table>"
    click = "tr:nth-child(900) a"
    _rank(collector, html, click)
    times = collector.page.evaluate("""css => [1, 2, 3].map(() => {
        const t = performance.now(); window.__webrelayItems.rank([css], []); return performance.now() - t; })""", click)
    assert sorted(times)[1] <= 200, times


def _texts(option_flow, collector, values=None):
    checked = validate(dump_yaml(option_flow.to_dict()))
    assert isinstance(checked, BatchFlow), checked
    rows = [r for batch in collector.collect(checked.items) for r in batch.rows]
    items = [Item(index=i, raw=r, row_ref=i) for i, r in enumerate(rows)]
    picked = evaluate_pick(items, BatchRunner._selection(SimpleNamespace(_inputs=values or {}), checked))
    title = next(k for k in checked.items.fields if not k.endswith("連結") and "title" in k)
    return [e.item.raw[title] for e in picked.selected]


def test_a41_two_groups_and_not_wanted(collector):
    first, second = "#context_module_33005 li:nth-child(5) a", "#context_module_33007 li:nth-child(2) a"
    sets = _rank(collector, WEEKS, [first, second])
    assert _collected(collector, offer(sets).choices[0][1], "a") == ALL_WEEKS
    assert all(s.group_name is None for s in sets)
    # 點了一個測驗說不要：含測驗的組合都消失
    quiz = "#context_module_33001 li:nth-child(4) a"
    got = [_collected(collector, s, "a") for s in _rank(collector, WEEKS, [first], [quiz])]
    assert got and not any("第1週 講義4" in g for g in got)
    # 兩個範例都是 PDF：「只要 PDF」和「所有附件」都說得通，兩種都要列出來
    both = [_collected(collector, o, "a") for _, o in offer(_rank(collector, WEEKS, [first, second], [quiz])).choices]
    assert [t for t in ALL_WEEKS if "." in t] in both and [t for t in ALL_WEEKS if t.endswith(".pdf")] in both


def test_two_examples_in_different_groups_are_items_not_groups(collector):
    collector.page.set_content(WEEKS)
    found = collector.infer_row(["#context_module_33005 li:nth-child(5) a", "#context_module_33007 li:nth-child(2) a"])
    assert found.count == len(ALL_WEEKS) and "li" in found.row


def test_a43_group_is_a_field(collector):
    """只要第 5 週 → 每一週 → 執行時才問：都不用重新點選。"""
    option = _rank(collector, WEEKS, "#context_module_33005 li:nth-child(5) a")[0]
    flow = _flow(option)
    data = flow.to_dict()
    assert _texts(flow, collector) == WEEK_NAMES[5]
    data["pick"] = {"mode": "all"}
    assert _texts(BatchFlow.from_dict(data), collector) == ALL_WEEKS
    data["inputs"] = {"週": {"label": "要抓哪一週？"}}
    data["pick"] = {"mode": "rules", "where": [{"field": "組別", "op": "is", "value": "{週}"}]}
    asked = BatchFlow.from_dict(data)
    for week in (2, 7):
        assert _texts(asked, collector, {"週": f"第 {week} 週"}) == WEEK_NAMES[week]


@pytest.mark.parametrize("change, message", [
    ({"group": "x"}, "必須是物件"),
    ({"group": {"css": "div"}}, "組名在哪裡"),
    ({"group": {"name": {"css": "h2"}}}, "整組的 CSS"),
    ({"group": {"css": "div", "name": {"css": "h2"}, "script": "x"}}, "script"),
    ({"group": {"css": "div", "name": {"css": "h2"}}, "fields": {"組別": {"css": "a"}}, "key": ["組別"]}, "不能再有"),
    ({"group": {"css": "div", "name": {"css": "input", "attr": "value"}}}, "不支援的屬性"),
    ({"examples": {"yes": [1]}}, "文字清單"),
])
def test_group_and_examples_are_checked(change, message):
    data = {"webrelay": 1, "id": "k3v9q2m7x4pd", "start": {"url": "https://example.com/list"},
            "items": {"from": "page", "row": "li", "fields": {"名稱": {"css": "a"}}, "key": ["名稱"], **change},
            "each": [{"read": {"內容": {"css": "p"}}}]}
    problems = validate(dump_yaml(data))
    assert isinstance(problems, list) and any(message in p.message for p in problems), problems


@pytest.mark.parametrize("trial", [True, False])
def test_group_in_the_key_finds_the_right_row(collector, tmp_path, trial):
    """兩組裡有同名、沒有連結的項目：辨認欄要帶組別，讀的時候也要回到對的那一列。"""
    html = "<!doctype html><meta charset=utf-8>" + "".join(
        f"<section class=unit><h3>{g}</h3><ul>" + "".join(f"<li><b class=t>{n}</b><i>{g}{n}</i></li>" for n in ("作業", "講義"))
        + "</ul></section>" for g in ("上學期", "下學期"))
    collector.page.set_content(html)
    option = next(s for s in collector.rank_items(["section:nth-of-type(2) li:nth-child(2) b"]) if s.reach == "page")
    assert option.count == 4 and [f for f in option.fields if f != "組別"]
    option.fields = {"名稱": option.fields.pop("t", None) or next(iter(option.fields.values()))}
    option.key = ["組別", "名稱"]
    flow = _flow(option, collector.page.url)
    flow = validate(dump_yaml({**flow.to_dict(), "each": [{"read": {"全名": {"css": "i"}}}]}))
    assert isinstance(flow, BatchFlow), flow
    collector.page.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html"))
    result = BatchRunner(collector).run(flow, run_id="g", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out", trial=trial)
    assert result.status == "done", result.stop_reason
    want = ["上學期作業", "上學期講義", "下學期作業", "下學期講義"]
    assert [r.values["全名"] for r in result.results] == want[:len(result.results)] and len(result.results) >= 3
