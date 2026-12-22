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
