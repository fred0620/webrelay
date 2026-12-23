"""5c2 後半：建立流程時用候選組合挑「同一種的項目」，試做、存檔、讀回、正式執行都照同一份清單。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from test_item_steps import web  # noqa: F401
from test_web_collect import query_site  # noqa: F401
from webrelay.contracts.driver import DriverError, NotFound, UserAction
from webrelay.contracts.model import Cues, Element, Flow, ITEM, Start, Step
from webrelay.engine import Engine, Session, text as T

KINDS = ["pdf", "pptx", "quiz", "pdf"]


def course(weeks=3, item="context_module_item", box="context_module", name="name"):
    """課程頁：每週一組、class 混著編號、種類混合，另有藏起來的範本與選單。"""
    out, n = [], 100000
    for w in range(1, weeks + 1):
        rows = ""
        for i, kind in enumerate(KINDS, 1):
            n += 1
            title = f"第{w}週{'測驗' if kind == 'quiz' else '講義'}{i}" + ("" if kind == "quiz" else f".{kind}")
            rows += (f'<li class="{item} {"quiz" if kind == "quiz" else "attachment"} K_{n}"><span class=icon>圖</span>'
                     f'<a class="ig-title item_link" download="{title}" href="data:application/octet-stream,W{w}I{i}">{title}</a></li>')
        out.append(f'<div class="{box}" id="m_{n}"><h3 class="{name}">第 {w} 週</h3><ul class="items">{rows}</ul></div>')
    return ('<nav><ul><li><a href="/n1">首頁</a></li><li><a href="/n2">公告</a></li></ul></nav>'
            '<style>.tpl{display:none}</style><div id=all>' + "".join(out)
            + f'</div><div class="{box} tpl"><ul class="items"><li class="{item}"><a class="ig-title item_link" href="#">範本</a></li></ul></div>')


def names(week=None, kind=None):
    return [f"W{w}I{i}" for w in (range(1, 4) if week is None else [week]) for i, k in enumerate(KINDS, 1)
            if kind is None or k == kind]


class Builder:
    """照對話的順序回答，走真正的建立流程。clicks：依序點的元素；replies：依序選的選項文字開頭。"""

    def __init__(self, web, tmp_path, url, clicks, replies):  # noqa: F811
        self.web, self.tmp, self.url = web, tmp_path, url
        self.clicks, self.replies, self.asked, self.said = list(clicks), list(replies), [], []
        self.saved_flows = {}
        self.store = SimpleNamespace(dictionary=lambda: self.words, save_run=lambda r: None,
                                     get_flow=lambda i: Flow.from_dict(self.saved_flows[i]),
                                     save_flow=lambda f: self.saved_flows.update({f.id: f.to_dict()}))
        self.words = {}
        s = self.s = Session(SimpleNamespace(store=self.store, output_dir=tmp_path / "trial", user=""), lambda *_: None, "build")
        s.driver = web
        s.flow = Flow(id="course", name="課程", start=Start(system="web", url=url), steps=[])
        s.saved, s.try_values, s.overrides, s.outputs, s.status = {}, {}, {}, [], {}
        s.active_loop = s.active_item = s.current_item = s.insert_at = None
        s.pending_safe = False
        s.clear_confirmed, s.drifts, s._item_args, s._defining = {}, [], {}, None
        s._highlight = s.mark_element = s.unlight = s.emit_steps = lambda *a, **kw: None
        self.marks = []
        s.set_marks = lambda marks: self.marks.append(marks)
        s.say = lambda text, **kw: self.said.append(text)
        s.ask_point = lambda *a, **kw: UserAction(kind="click", element=self.el(self.clicks.pop(0)))
        s.choose = self.choose
        s.name_element = self.name

    def el(self, css):
        return self.web.locate(Cues(css=css)).element

    def name(self, el, **kw):
        self.words["入口"] = Element(cues=el.cues)
        return "入口"

    def choose(self, text, options, **kw):
        labels = [o.label for o in options]
        self.asked.append((text, labels))
        assert self.replies, ("沒料到的問題", text, labels, self.said, getattr(self, "errors", []))
        want = self.replies.pop(0)
        hit = next((o.id for o in options if o.label.startswith(want)), None)
        assert hit, (want, text, labels)
        return hit

    def build(self, step=None):
        self.s._start_elements_loop()
        loop = self.s.active_loop
        assert loop is not None and not self.replies and not self.clicks, (self.asked, self.replies)
        loop.steps = [step or Step(id="s9", action="download", element=ITEM, args={"filename": "{項目}"})]
        demo = loop.steps[0]
        self.s.do_action(demo, self.s.find(demo, "build", {}), {}, "build")
        self.s._demo[demo.id] = self.s._trial_result(demo)
        assert self.s._prove_items(loop), self.said
        self.saved_flows["course"] = self.s.flow.to_dict()
        return loop

    def run(self, repair=None):
        """讀回存檔後執行，回傳每個下載檔的內容。"""
        flow = Flow.from_dict(json.loads(json.dumps(self.saved_flows["course"])))
        self.web.page.reload()
        engine = Engine(self.store, None, None, self.tmp / "runs", self.tmp / "out", host=self.web._host)
        events = []
        run = engine._session = Session(engine, lambda *a: events.append(a), "run", flow=flow)
        run.driver = self.web
        self.errors = []

        def ask(step, exc, *rest):
            self.errors.append(str(exc))
            if repair is None:
                raise exc
            return repair(run)
        run._ask_repair_question = ask
        run.choose = self.choose
        run.say = lambda text, **kw: self.said.append(text)
        run.main_run(flow, [{}], "auto")
        return [engine.files.files[d["id"]].read_bytes().decode() for kind, d in events if kind == "download"]


@pytest.fixture
def make(web, query_site, tmp_path):  # noqa: F811
    def _make(html, clicks, replies):
        query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + html
        web.page.reload()
        return Builder(web, tmp_path, str(query_site), clicks, replies)
    return _make


FIRST = "#all > div:nth-of-type(2) li:nth-of-type(1) a"


@pytest.mark.parametrize("pick, count, expected", [
    ("「第 2 週」的", 4, names(2)), ("整頁共", 12, names()), ("只要 PDF，「第 2 週」", 2, names(2, "pdf")),
])
def test_choose_a_set_and_run_exactly_it(make, pick, count, expected):
    b = make(course(), [FIRST], [pick, "對", "全部自動做"])
    loop = b.build()
    question, options = b.asked[0]
    assert question.startswith("有幾種可能") and options[-1] == "其他…" and len(options) == 4
    assert any(f"{count} 個" in label for label in options)
    assert "選單" not in str(b.asked) and "首頁" not in str(b.asked) and "範本" not in str(b.asked)
    assert b.asked[1][0].startswith("找到" + pick) and "找得對嗎？\n1. " in b.asked[1][0]
    assert max(len(m) for m in b.marks) == count
    assert "set" in loop.args and "scope" not in loop.args
    assert b.run() == expected and not b.errors


def test_switch_choice_before_saying_yes(make):
    """選了以後看到框起來的不對，直接換另一種，不用重點。"""
    b = make(course(), [FIRST], ["「第 2 週」的", "整頁共", "對", "全部自動做"])
    b.build()
    assert b.run() == names()


def test_every_combination_can_be_reached(make):
    """最多列三種，但選項跟著目前這一種變：整頁 → 整頁的 PDF → 第 2 週的 PDF → 第 2 週全部。"""
    b = make(course(), [FIRST], ["整頁共", "只要 PDF，整頁共 6", "只要 PDF，「第 2 週」的 2", "「第 2 週」的 4", "整頁共 12", "只要 PDF，整頁共 6",
                                 "對", "全部自動做"])
    b.build()
    assert all(len(labels) <= 4 for _, labels in b.asked)
    assert b.run() == names(kind="pdf")


def test_one_more_and_one_not_wanted(make):
    b = make(course(), [FIRST, "#all > div:nth-of-type(3) li:nth-of-type(2) a", "#all > div:nth-of-type(1) li:nth-of-type(3) a"],
             ["其他…", "再點一個", "其他…", "點一個不要的", "對", "全部自動做"])
    loop = b.build()
    assert b.run() == [n for n in names() if not n.endswith("I3")]
    examples = loop.args["set"]["items"]["examples"]
    assert examples["wanted"] == ["第2週講義1.pdf", "第3週講義2.pptx"] and examples["unwanted"] == ["第1週測驗3"]


def test_contradicting_clicks_go_back_to_the_last_choices(make):
    b = make(course(), [FIRST, FIRST], ["其他…", "點一個不要的", "「第 2 週」的", "對", "全部自動做"])
    b.build()
    assert T.SET_NONE in b.said and b.run() == names(2)


def test_plain_table_is_one_question(make):
    rows = "".join(f"<tr><td>2026-12-0{i}</td><td>報告{i}</td><td><a download=r href='data:text/plain,R{i}'>下載</a></td></tr>" for i in range(1, 6))
    b = make(f"<table><thead><tr><th>日期<th>標題<th>檔案</tr></thead><tbody>{rows}</tbody></table>",
             ["tbody tr:nth-of-type(3) a"], ["對", "全部自動做"])
    b.build()
    assert len(b.asked) == 2 and "1. 2026-12-01" in b.asked[0][0]
    assert b.run() == [f"R{i}" for i in range(1, 6)]


def test_button_beside_the_item(make, web):  # noqa: F811
    """項目是標題，要按的是同一列的下載：每一列都按到自己的。"""
    rows = "".join(f"<li class=doc><b class=t>合約{i}</b> <button onclick=x()>預覽</button> "
                   f"<a class=dl download=c href='data:text/plain,C{i}'>下載</a></li>" for i in range(1, 5))
    b = make(f"<ul class=docs>{rows}</ul>", ["li:nth-of-type(2) .t"], ["對", "全部自動做"])
    b.s._start_elements_loop()
    b.s._item_args, b.s._defining = {}, None
    assert b.s._element_name(b.el("li:nth-of-type(2) .dl")) == ITEM
    args = b.s._item_args
    assert "合約2" not in str(args)
    b2 = make(f"<ul class=docs>{rows}</ul>", ["li:nth-of-type(2) .t"], ["對", "全部自動做"])
    b2.build(Step(id="s9", action="download", element=ITEM, args={**args, "filename": "{項目}"}))
    assert b2.run() == [f"C{i}" for i in range(1, 5)]


def test_typed_text_can_be_the_group(make):
    b = make(course(), [FIRST], ["整頁共", "對", "全部自動做"])
    b.s._start_elements_loop()
    assert b.s.active_item.fields["組別"] == "第 2 週"
    value = b.s._literal("第 2 週")
    assert (value.kind, value.column) == ("item", "組別")


def test_same_names_in_two_groups_can_be_told_apart(make):
    html = "".join(f"<section class=u><h3>{g}</h3><ul>" + "".join(f"<li class=d><a download=a href='data:text/plain,{g}{i}'>作業{i}</a></li>" for i in (1, 2))
                   + "</ul></section>" for g in "AB")
    b = make(html, ["section:nth-of-type(2) li:nth-of-type(1) a"], ["整頁共", "對", "全部自動做"])
    b.build()
    assert "A 作業1" in b.asked[1][0] and "B 作業1" in b.asked[1][0]
    assert b.run() == ["A1", "A2", "B1", "B2"]


def test_new_items_and_new_weeks_are_included_next_time(make, query_site):  # noqa: F811
    b = make(course(), [FIRST], ["整頁共", "對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + course(4)
    assert len(b.run()) == 16


@pytest.mark.parametrize("save", ["是", "不是"])
def test_redesign_point_again_keeps_the_same_kind(make, query_site, save):  # noqa: F811
    """改版後 class 全換：請使用者指一次，仍然是「第 2 週的 PDF」，即使指的是別週的項目。"""
    b = make(course(), [FIRST], ["只要 PDF，「第 2 週」", "對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + course(item="row-entry", box="week-box", name="title")

    def repair(run):
        run.pick_element = lambda *a, **kw: b.el("#all > div:nth-of-type(3) li:nth-of-type(1) a")
        return SimpleNamespace(option=T.POINT, values={})
    b.replies = [save, "做這一步", "做這一步"]
    assert b.run(repair) == names(2, "pdf")
    assert b.errors == ["找不到清單，網頁可能改版了"]
    assert "改用你指的這一個，找到只要 PDF，「第 2 週」的 2 個。" in b.said
    kept = b.saved_flows["course"]["steps"][0]["args"]["set"]["items"]["row"]
    assert ("row-entry" in kept) == (save == "是")


def test_recording_uses_the_same_list(make, web):  # noqa: F811
    """手動錄製時點別的項目：只認得這份清單裡的。"""
    b = make(course(), [FIRST], ["「第 2 週」的", "對", "全部自動做"])
    b.s._start_elements_loop()
    items = web.items_in_set(b.s.active_loop.args["set"])
    web.record_list(b.s.active_item.ref)
    web.start_watch(intercept=True)
    try:
        seen = []
        for week, item in ((2, 3), (3, 1)):
            web.page.locator(f"#all > div:nth-of-type({week}) li:nth-of-type({item}) a").click()
            action = web.watch_user(timeout=5)
            got = action.element.recorded_item if hasattr(action.element, "recorded_item") else None
            seen.append(items[got["index"]].label if got else None)
    finally:
        web.stop_watch()
        web.record_list()
    assert seen == ["第2週測驗3", None]


def test_list_inside_an_iframe(make, web, query_site):  # noqa: F811
    from webrelay.contracts.model import Context
    query_site.pages["/in"] = "<!doctype html><meta charset=utf-8>" + course()
    b = make('<h1>外框</h1><iframe id=fr src="/in" width=900 height=700></iframe>', ["x"], ["整頁共", "對", "全部自動做"])
    b.el = lambda css: web.locate(Cues(css=FIRST), Context(frame="#fr")).element
    b.s._start_elements_loop()
    saved = b.s.active_loop.args["set"]
    assert saved["items"]["frame"] == "#fr"
    assert [e.label for e in web.items_in_set(saved, 5)][:2] == ["第1週講義1.pdf", "第1週講義2.pptx"]


def test_missing_list_is_an_error_but_an_empty_week_is_not(make, web):  # noqa: F811
    b = make(course(), [FIRST], ["「第 2 週」的", "對", "全部自動做"])
    b.s._start_elements_loop()
    saved = b.s.active_loop.args["set"]
    web.page.evaluate("document.querySelectorAll('#all > div')[1].remove()")
    assert web.items_in_set(saved, 1) == []
    web.page.evaluate("document.body.innerHTML = '<h1>登入</h1>'")
    with pytest.raises(NotFound, match="改版"):
        web.items_in_set(saved, .5)


def test_items_on_different_frames_are_refused(make, web):  # noqa: F811
    b = make(course(), [], [])
    first = b.el(FIRST)
    web._ref_frames["w9999"] = "#other"
    with pytest.raises(DriverError, match="不同的框架"):
        web.item_choices([first.ref, "w9999"])


def test_old_way_when_the_page_has_no_other_like_it(make):
    """只有一個的東西沒有組合可選：照原本的做法問。"""
    b = make("<h1>唯一</h1><a id=only href=/x>只有一個</a>", ["#only"], ["對", "全部自動做"])
    b.s._start_elements_loop()
    assert b.asked[0][0].startswith("在畫面上找到這 1 個") and "set" not in (b.s.active_loop.args or {})


def link(text, content, cls=""):
    return f"<a class='{cls}' download=f href='data:text/plain,{content}'>{text}</a>"


def rows_of(cells):
    return "<table><thead><tr><th>名稱<th>操作<th>其他</tr></thead><tbody>" + "".join(f"<tr>{c}</tr>" for c in cells) + "</tbody></table>"


ICON = '<svg width=12 height=12><path d="{}"/></svg>'


@pytest.mark.parametrize("name, html, click, expected, said", [
    ("有一列沒有下載", "<ul>" + "".join(f"<li class=r><b>合約{i}</b> {link('下載', f'D{i}', 'dl') if i != 3 else ''} {link('刪除', f'X{i}', 'del')}</li>"
                                    for i in range(1, 5)) + "</ul>", "li:nth-of-type(1) a.dl", ["D1", "D2", "D4"], True),
    ("沒有下載而且樣式一樣", "<ul>" + "".join(f"<li class=r><b>合約{i}</b> {link('下載', f'D{i}', 'btn') if i != 3 else ''} {link('刪除', f'X{i}', 'btn')}</li>"
                                       for i in range(1, 5)) + "</ul>", "li:nth-of-type(1) a:nth-of-type(1)", ["D1", "D2", "D4"], True),
    ("表格的下載格是空的", rows_of(f"<td>合約{i}</td><td>{link('檢視', f'V{i}')}</td><td>{link('下載', f'D{i}') if i != 3 else ''}</td>"
                             for i in range(1, 5)), "tbody tr:nth-of-type(1) td:nth-of-type(3) a", ["D1", "D2", "D4"], True),
    ("同一格第二個按鈕", rows_of(f"<td>合約{i}</td><td>{link('檢視', f'V{i}', 'btn')} {link('下載', f'D{i}', 'btn')}</td><td></td>"
                            for i in range(1, 5)), "tbody tr:nth-of-type(2) a:nth-of-type(2)", ["D1", "D2", "D3", "D4"], False),
    ("有一列前面多一個", "<ul>" + "".join(f"<li class=r><b>合約{i}</b> {link('刪除', f'X{i}', 'btn') if i == 4 else ''} "
                                     f"{link('下載', f'D{i}', 'btn')} {link('分享', f'S{i}', 'btn')}</li>" for i in range(1, 5)) + "</ul>",
     "li:nth-of-type(1) a:nth-of-type(1)", ["D1", "D2", "D3", "D4"], False),
    ("按鈕帶檔名", "<ul>" + "".join(f"<li class=r><b>合約{i}</b> {link(f'刪除 r{i}.pdf', f'X{i}', 'btn') if i > 2 else ''} "
                                 f"{link(f'下載 r{i}.pdf', f'D{i}', 'btn')} {link(f'分享 r{i}.pdf', f'S{i}', 'btn')}</li>" for i in range(1, 5)) + "</ul>",
     "li:nth-of-type(1) a:nth-of-type(1)", ["D1", "D2", "D3", "D4"], False),
    ("只有圖示", "<ul>" + "".join(f"<li class=r><b>合約{i}</b> {link(ICON.format('M0 0H9'), f'X{i}', 'btn') if i == 2 else ''} "
                                f"{link(ICON.format('M5 0V9'), f'D{i}', 'btn')}</li>" for i in range(1, 5)) + "</ul>",
     "li:nth-of-type(1) a:nth-of-type(1)", ["D1", "D2", "D3", "D4"], False),
    ("合併儲存格", rows_of((f"<td rowspan=3>部門{d}</td>" if k == 1 else "") + f"<td>報告{d}{k}</td><td>{link('預覽', f'V{d}{k}')}</td>"
                       f"<td>{link('下載', f'D{d}{k}')}</td><td>{link('刪除', f'X{d}{k}')}</td>" for d in (1, 2) for k in (1, 2, 3)),
     "tbody tr:nth-of-type(1) td:nth-of-type(4) a", ["D11", "D12", "D13", "D21", "D22", "D23"], False),
    ("合併儲存格點續列", rows_of((f"<td rowspan=3>部門{d}</td>" if k == 1 else "") + f"<td>{link(f'報告{d}{k}', f'D{d}{k}')}</td>"
                          f"<td>{link('刪除', f'X{d}{k}')}</td>" for d in (1, 2) for k in (1, 2, 3)),
     "tbody tr:nth-of-type(2) td:nth-of-type(1) a", ["D11", "D12", "D13", "D21", "D22", "D23"], False),
])
def test_never_presses_another_button_in_the_row(make, name, html, click, expected, said):
    """每一列都按到同一種按鈕；沒有的那一列不做，而且建立與執行時都要說。"""
    b = make(html, [click], ["全部自動做"])
    choose = b.s.choose

    def pick(text, options, **kw):
        """有幾種可能時選第一個（個數最合理的那一種），之後都說對。"""
        if text.startswith(T.ASK_PICK_MODE):
            return choose(text, options, **kw)
        b.asked.append((text, [o.label for o in options]))
        if text.startswith("有幾種"):
            return next(o.id for o in options if str(len(expected)) + " 個" in o.label)
        return "yes"
    b.s.choose = pick
    b.build()
    line = "有 1 列認不出要按哪一個，沒有列進來。"
    assert (line in b.asked[-2][0]) == said
    assert "第 1 個" not in b.asked[-2][0]       # 每一列都叫「下載」時，用那一列的名稱稱呼
    b.said.clear()
    assert b.run() == expected
    assert (line in b.said) == said


def test_items_left_out_are_said_when_running(make, web, query_site):  # noqa: F811
    b = make(course(), [FIRST], ["整頁共", "對", "全部自動做"])
    b.build()
    query_site.pages["/page"] += "<style>#all > div:first-of-type ul{display:none}</style>"
    assert len(b.run()) == 8 and "有 4 個目前看不見（可能收合起來了），沒有列進來。" in b.said


def test_repoint_with_the_users_own_choice(make, query_site):  # noqa: F811
    """改版後點到別種：使用者自己選「整頁共 12 個」，就要做 12 個，不套回原來那一組。"""
    b = make(course(), [FIRST], ["只要 PDF，「第 2 週」", "對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + course(item="row-entry", box="week-box", name="title")

    def repair(run):
        run.pick_element = lambda *a, **kw: b.el("#all > div:nth-of-type(3) li:nth-of-type(3) a")
        return SimpleNamespace(option=T.POINT, values={})
    b.replies = ["整頁共 12", "不是", *["做這一步"] * 12]
    assert b.run(repair) == names()


def test_repoint_from_the_step_list_changes_the_list(make):
    """從步驟按「重新指定」：真的換成新選的清單。"""
    b = make(course(), [FIRST], ["「第 2 週」的", "對", "全部自動做"])
    loop = b.build()
    s = b.s
    s.make_driver, s.open_start = (lambda system: b.web), (lambda: b.web.page.reload())
    s.pick_element = lambda *a, **kw: b.el("#all > div:nth-of-type(3) li:nth-of-type(1) a")
    s._save = lambda flow: b.saved_flows.update(course=flow.to_dict()) or True
    b.replies = ["「第 3 週」的", "對"]
    s._repoint_step(loop.id)
    assert b.run() == names(3)


def test_page_changes_while_asking(make, web):  # noqa: F811
    """問的時候登入過期：說明後請使用者重新點，不能整個結束。"""
    b = make(course(), [FIRST, FIRST], [])
    html = web.page.content()
    count = [0]

    def choose(text, options, **kw):
        count[0] += 1
        if count[0] == 1:
            web.page.evaluate("document.body.innerHTML = '登入逾時'")
            return "s0"
        b.replies = b.replies or ["「第 2 週」的", "對", "全部自動做"]
        return Builder.choose(b, text, options, **kw)
    b.s.choose = choose
    point = b.s.ask_point
    b.s.ask_point = lambda *a, **kw: (web.page.set_content(html) if count[0] else None, point(*a, **kw))[1]
    b.s._start_elements_loop()
    assert any("請再點一次項目" in t for t in b.said) and b.s.active_loop.args["set"]


def test_identical_items_are_all_done(make):
    """四個一模一樣的「下載」，沒有名稱可以分：四個都要做到。"""
    b = make("<ul>" + "".join(f"<li class=r>{link('下載', f'D{i}')}</li>" for i in range(1, 5)) + "</ul>",
             ["li:nth-of-type(1) a"], ["對", "全部自動做"])
    b.build()
    assert b.run() == ["D1", "D2", "D3", "D4"]


@pytest.mark.serial
def test_two_thousand_rows_are_rescanned_quickly(make, web):  # noqa: F811
    import time
    b = make(rows_of(f"<td>合約{i}</td><td>{link('下載', f'D{i}', 'btn')} {link('刪除', f'X{i}', 'btn')}</td><td>{i}</td>" for i in range(2000)),
             ["tbody tr:nth-of-type(5) td:nth-of-type(2) a:nth-of-type(1)"], [])
    saved = web.item_choices([b.el("tbody tr:nth-of-type(5) td:nth-of-type(2) a:nth-of-type(1)").ref])[0].saved()
    times = []
    for _ in range(3):
        start = time.perf_counter()
        assert len(web.items_in_set(saved, 10)) == 2000
        times.append(time.perf_counter() - start)
    assert sorted(times)[1] < .7, times
