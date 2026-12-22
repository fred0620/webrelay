"""0.5.0 §2.1：候選組合的排序、組別條件（A40–A43）。比對實際收集到的項目，不只比數量。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from item_pages import ALL_WEEKS, PAGES, WEEK_NAMES, WEEKS
from test_web_collect import collector, demo_url  # noqa: F401
from webrelay.contracts.batch import BatchFlow, FieldSpec, GroupSpec, Item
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


@pytest.mark.serial
@pytest.mark.parametrize("words", [["開啟"], ["下載", "檢視"], []])
def test_a42_big_page_is_fast(collector, words):
    if words:
        html = "<table class=data><tbody>" + "".join(
            f"<tr><td>{i}<td>項目{i}<td><a href=/b/{i}>{words[i % len(words)]}</a></tr>" for i in range(2000)) + "</table>"
        click = "tr:nth-child(900) a"
    else:           # 組名和項目排在同一層
        html = "<div>" + "".join(f"<h2>第{g}組</h2>" + "".join(f"<p class=d><a href=/{g}-{i}>文{g}-{i}</a></p>" for i in range(500))
                                 for g in range(4)) + "</div>"
        click = "p:nth-of-type(900) a"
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
    ({"examples": {"wanted": [1]}}, "文字清單"),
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


def _all_match(collector, html, click):
    """每個選項說的數量，都等於照著存下來真的會處理的筆數。"""
    sets = _rank(collector, html, click)
    assert sets
    for option in sets:
        checked = validate(dump_yaml(_flow(option).to_dict()))
        assert isinstance(checked, BatchFlow), checked
        rows = [r for b in collector.collect(checked.items) for r in b.rows]
        picked = evaluate_pick([Item(i, r) for i, r in enumerate(rows)], checked)
        assert len(picked.selected) == option.count, (option, [r for r in rows][:3])
        assert picked.duplicate_count == 0 or option.unclear
    return sets


def _span_table():
    rows = [("甲部", 3, "a", "pdf"), (None, 0, "b", "pdf"), (None, 0, "c", "docx"), ("乙部", 2, "d", "pdf"), (None, 0, "e", "pdf")]
    return "<table class=t><thead><tr><th>部門<th>項目<th>檔案</tr></thead><tbody>" + "".join(
        "<tr>" + (f"<td rowspan={n}>{dept}</td>" if dept else "") + f"<td>{name}</td><td><a href=/f/{name}>{name}.{ext}</a></td></tr>"
        for dept, n, name, ext in rows) + "</tbody></table>"


@pytest.mark.parametrize("name, html, click, first", [
    ("同一個空連結", "<ul>" + "".join(f"<li><strong>報表{i}</strong><a class=b href='#'>下載</a></li>" for i in range(5)) + "</ul>",
     "li:nth-child(2) a", 5),
    ("合併儲存格的第一列", _span_table(), "tbody tr:nth-child(1) a", 5),
    ("合併儲存格的續列", _span_table(), "tbody tr:nth-child(2) a", 5),
    ("大小寫不同的按鈕", "<ul>" + "".join(f"<li><b>文{i}</b><a href=/{i}>{['View', 'VIEW'][i % 2]}</a></li>" for i in range(8)) + "</ul>",
     "li:nth-child(2) a", 8),
])
def test_counts_are_what_will_be_done(collector, name, html, click, first):
    sets = _all_match(collector, html, click)
    assert sets[0].count == first and not sets[0].unclear
    if "儲存格" in name:
        assert sets[0].fields["檔案"].css.startswith("td:nth-of-type(3)")
        pdf = next(s for s in sets if s.kind == "ext")
        assert pdf.count == 4


def test_items_that_cannot_be_told_apart_are_said(collector):
    sets = _all_match(collector, "<ul>" + "".join(f"<li><span class=n>{n}</span></li>" for n in "甲甲乙丙丙") + "</ul>", "li:nth-child(1)")
    asked = offer(sets)
    assert asked.preselected is None and "另有 2 個分不出來" in asked.choices[0][0]


def test_group_names_ignore_case_like_the_condition_does(collector):
    html = "".join(f"<section class=g><h3>{g}</h3><ul>" + "".join(f"<li><a href=/{n}{i}>{n}{i}</a></li>" for i in range(3))
                   + "</ul></section>" for n, g in enumerate(("Unit A", "UNIT A", "Unit B")))
    sets = _all_match(collector, html, "section:nth-of-type(1) li:nth-child(1) a")
    assert next(s for s in sets if s.group_name).count == 6


def test_state_classes_are_not_saved(collector):
    sets = _rank(collector, "<ul class=m>" + "".join(f"<li class='unread msg'><a href=/{i}>信{i}</a></li>" for i in range(5)) + "</ul>",
                 "li:nth-child(1) a")
    assert "unread" not in sets[0].row and sets[0].count == 5


def test_only_pdf_without_groups_is_the_whole_row(collector):
    sets = _rank(collector, "<div class=files>" + "".join(f"<a class=file href=/{i}>檔{i}.{e}</a>" for i, e in enumerate(["pdf", "doc"] * 4))
                 + "</div>", "a.file")
    assert next(s for s in sets if s.kind == "ext").reach == "page"


def test_two_examples_keep_every_kind_and_the_group(collector):
    collector.page.set_content("<ul class=l>" + "".join(f"<li class='row {k}'><a href=/{i}>檔{i}</a></li>" for i, k in enumerate(["pdf", "doc"] * 6)) + "</ul>")
    assert collector.infer_row(["li:nth-child(1) a", "li:nth-child(3) a"]).count == 12
    collector.page.set_content("".join(f"<section class=g><h3>{g}</h3><ul><li><b class=t>作業</b></li><li><b class=t>講義</b></li></ul></section>" for g in "甲乙"))
    found = collector.infer_row(["section:nth-of-type(1) li:nth-child(1) b", "section:nth-of-type(2) li:nth-child(2) b"])
    assert found.count == 4 and found.key_suggestion[0] == "組別" and found.group is not None


def _grouped_flow(more="", where='pick: {mode: rules, where: [{field: 組別, op: is, value: 乙}]}'):
    flow = validate(f"""
webrelay: 1
id: k3v9q2m7x4pd
system: web
start: {{url: "https://example.com/list"}}
items:
  from: page
  row: p.item
  fields: {{名稱: {{css: a}}, 連結: {{css: a, attr: href}}}}
  group: {{css: "", name: {{css: h2}}, before: true}}
  key: [連結]
  {more}
{where}
each:
  - read: {{全文: {{css: a}}}}
""")
    assert isinstance(flow, BatchFlow), flow
    return flow


def _picked(collector, flow):
    rows = [r for b in collector.collect(flow.items) for r in b.rows]
    return evaluate_pick([Item(i, r) for i, r in enumerate(rows)], flow), rows


def test_rows_without_a_group_name_are_not_dropped_silently(collector):
    """換頁後沒有重印組名：列為無法判斷，不能當成不是這一組。"""
    collector.page.set_content("<p class=item><a href=/1>續1</a></p><h2>乙</h2><p class=item><a href=/2>乙2</a></p>")
    picked, _ = _picked(collector, _grouped_flow())
    assert [e.item.raw["名稱"] for e in picked.selected] == ["乙2"]
    assert [e.reason for e in picked.undecided] == ["讀不到這一筆是哪一組，無法判斷"]
    picked, _ = _picked(collector, _grouped_flow(where="pick: {mode: all}"))
    assert len(picked.selected) == 2 and not picked.undecided


def _virtual(collector, rows, size=16):
    """只畫出看得到的那一段。rows：("h", 組名) 或 ("p", 名稱, 連結)。"""
    collector.page.set_content("""<div id=box style="height:200px;overflow:auto;position:relative"><div id=pad></div></div>""")
    collector.page.evaluate("""([rows, size]) => {
        const all = rows.map(([t, name, href]) => t === "h" ? `<h2 style="height:20px;margin:0">${name}</h2>`
          : `<p class=item style="height:20px;margin:0"><a href="${href}">${name}</a></p>`);
        const draw = () => {
          const from = Math.max(0, Math.floor(box.scrollTop / 20) - 2);
          pad.style.cssText = `height:${all.length * 20 - from * 20}px;padding-top:${from * 20}px`;
          pad.innerHTML = all.slice(from, from + size).join("");
        };
        box.addEventListener("scroll", draw); draw();
    }""", [rows, size])


def _rows(**groups):
    return [r for g, n in groups.items() for r in [("h", g), *(("p", f"{g}{i}", f"/{g}{i}") for i in range(n))]]


def test_virtual_list_keeps_the_group_after_its_heading_is_gone(collector):
    _virtual(collector, _rows(甲=5, 乙=30, 丙=30))
    picked, rows = _picked(collector, _grouped_flow("more: {scroll: true}"))
    assert len(rows) == 65 and all(r["組別"] == r["名稱"][0] for r in rows)
    assert len(picked.selected) == 30 and not picked.undecided


@pytest.mark.parametrize("at", [14, 16, 22, 29])
def test_same_link_in_two_groups_does_not_move_the_group(collector, at):
    """同一份講義列在兩組：後面的項目不能跟著變成前一組。"""
    rows = _rows(甲=30, 乙=30, 丙=30)
    rows[5] = ("p", "共用", "/shared")
    rows[32 + at] = ("p", "共用", "/shared")
    _virtual(collector, rows)
    _, got = _picked(collector, _grouped_flow("more: {scroll: true}"))
    assert len(got) == 89                       # 共用的那筆辨認欄相同，只算一次
    assert all(r["組別"] == r["名稱"][0] for r in got if r["名稱"] != "共用")


@pytest.mark.parametrize("groups", [dict(甲=17, 乙=15), dict(甲=5, 乙=40, 丙=30), dict(甲=3, 乙=4, 丙=30)])
def test_empty_heading_is_still_a_border(collector, groups):
    """第二組有標題但沒有字：讀不到組名，不能沿用前一組。"""
    rows = _rows(**groups)
    rows[1 + groups["甲"]] = ("h", "")
    _virtual(collector, rows)
    flow = _grouped_flow("more: {scroll: true}")
    flow.pick.where[0].value = "甲"
    picked, got = _picked(collector, flow)
    assert len(got) == sum(groups.values())
    assert all(r["組別"] == ("" if r["名稱"][0] == "乙" else r["名稱"][0]) for r in got)
    assert len(picked.selected) == groups["甲"] and len(picked.undecided) == groups["乙"]


def test_box_without_a_heading_stays_blank(collector):
    collector.page.set_content("".join(f"<section class=g>{h}<p class=item><a href=/{n}>{n}</a></p></section>"
                                       for n, h in (("甲0", "<h2>甲</h2>"), ("沒標題", ""), ("丙0", "<h2>丙</h2>"))))
    flow = _grouped_flow("more: {scroll: true}", where="pick: {mode: all}")
    flow.items.group = GroupSpec(css="section.g", name=FieldSpec(css="h2"))
    _, rows = _picked(collector, flow)
    assert [r["組別"] for r in rows] == ["甲", "", "丙"]


@pytest.mark.parametrize("match, name, status", [("any", "續1", "selected"), ("any", "別的", "undecided"),
                                                   ("all", "續1", "undecided"), ("all", "別的", "excluded")])
def test_blank_group_follows_the_match_rule(match, name, status):
    flow = _grouped_flow(where=f"pick: {{mode: rules, match: {match}, where: [{{field: 組別, op: is, value: 乙}}, "
                               f"{{field: 名稱, op: is, value: {name}}}]}}")
    picked = evaluate_pick([Item(0, {"名稱": "續1", "連結": "https://x/1", "組別": ""})], flow)
    assert len(getattr(picked, status)) == 1


def test_similar_but_different_rows_are_asked(collector):
    """商品裡夾著廣告，只共用一個版面 class：不能自己決定全部都要。"""
    html = "<div>" + "".join(f"<div class='col {'banner' if i in (2, 6) else 'product'}'><a href=/{i}>品{i}</a></div>" for i in range(9)) + "</div>"
    asked = offer(_all_match(collector, html, ".product a"))
    assert asked.preselected is None and {o.count for _, o in asked.choices} >= {7, 9}


@pytest.mark.parametrize("shared", ["col", "col tile", "col tile box"])
@pytest.mark.parametrize("ad", ["<button>廣告</button>", "<a href=/2>廣告</a>"])
def test_ads_between_products_are_never_preselected(collector, shared, ad):
    html = "<div>" + "".join(f"<div class='{shared} {kind}'>{inner}</div>" for kind, inner in (
        ("product", "<a href=/1>品1</a>"), ("banner", ad), ("product", "<a href=/3>品3</a>"))) + "</div>"
    asked = offer(_all_match(collector, html, ".product a"))
    assert 2 in {o.count for _, o in asked.choices}
    assert asked.preselected is None or asked.preselected.count == 2
    if "button" in ad and shared != "col tile box":
        assert 3 not in {o.count for _, o in asked.choices}


def test_a_question_called_group_is_fine_without_groups():
    data = {"webrelay": 1, "id": "k3v9q2m7x4pd", "system": "web", "start": {"url": "https://example.com/list"},
            "inputs": {"組別": {"label": "哪一組？"}},
            "items": {"from": "page", "row": "li", "fields": {"名稱": {"css": "a"}}, "key": ["名稱"]},
            "each": [{"read": {"內容": {"css": "p"}}}]}
    assert isinstance(validate(dump_yaml(data)), BatchFlow)
    data["items"]["group"] = {"css": "div", "name": {"css": "h2"}}
    assert isinstance(validate(dump_yaml(data)), list)


def test_inner_list_may_have_its_own_groups():
    flow = _grouped_flow().to_dict()
    flow["each"] = [{"for_each": {"name": "附件", "items": {**flow["items"]}, "each": [{"download": {"css": "a"}}]}}]
    flow["each"][0]["for_each"]["items"]["fields"] = {"檔名": {"css": "a"}}
    flow["each"][0]["for_each"]["items"]["key"] = ["組別", "檔名"]
    checked = validate(dump_yaml(json.loads(json.dumps(flow))))      # 各層各寫一份，不共用物件
    assert isinstance(checked, BatchFlow), checked


@pytest.mark.parametrize("how", ["style=display:none", "class=tpl", "hidden"])
def test_hidden_template_group_does_not_hide_the_groups(collector, how):
    """最後有一整組藏起來的空白範本（只有外框是隱藏的），仍然認得出分組。"""
    group = "<section class=w {}><h2>{}</h2><ul>{}</ul></section>"
    html = "<style>.tpl{display:none}</style>" + "".join(
        group.format("", f"第 {w} 週", "".join(f"<li class=i><a href=/{w}{i}>講義{w}{i}</a></li>" for i in range(3))) for w in (1, 2)
    ) + group.format(how, "", "<li class=i><a href=#></a></li>").replace("class=w class=tpl", "class='w tpl'")
    found = [o for _, o in offer(_rank(collector, html, "section:nth-of-type(2) li:nth-child(2) a")).choices]
    week = next(o for o in found if o.group_name)
    rows = [r for b in collector.collect(week.items()) for r in b.rows]
    picked = evaluate_pick([Item(i, r) for i, r in enumerate(rows)], _flow(week))
    assert week.group_name == "第 2 週" and [e.item.index for e in picked.selected] == [3, 4, 5]
