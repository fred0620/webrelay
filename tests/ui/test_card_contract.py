"""卡片和引擎的約定（docs/contracts.md 第 5.1 節）：用照合約寫的最小引擎，可以慢、可以改正值、可以拒絕。

假引擎（dev_collect）回得太快，測不到「引擎晚一點才回」；真的引擎是先收下、再由工作執行緒處理。
"""
from __future__ import annotations

import copy
import json
import re
import threading

import dev_mock
import pytest
from playwright.sync_api import expect

from uihelpers import wait_until


class Engine:
    def __init__(self, mock, delay=0.0, fix=None, sid="x1"):
        self.mock, self.delay, self.fix, self.sid = mock, delay, fix, sid
        self.messages, self.waiting, self.log = {}, None, []
        mock.session = dev_mock.Session("build", [])
        mock.session.collect = self
        self.state("running")

    def state(self, status):
        self.mock.emit("state", {"id": self.sid, "kind": "build", "flow": None, "flow_name": "網頁抓資料", "mode": "step", "status": status,
                                 "view": "sidebar", "current": None, "waiting": self.waiting, "guide": "collect"})

    def send(self, mid, **changes):
        base = {"id": mid, "role": "relay", "kind": "say", "text": "", "answered": False, "at": None}
        self.messages[mid] = {**self.messages.get(mid, base), **changes}
        self.mock.emit("message", copy.deepcopy(self.messages[mid]))

    def card(self, mid, card, data, *, options=("下一步", "其他作法"), wait=True, answered=False, text="題目", **payload):
        self.send(mid, kind="card", text=text, answered=answered,
                  options=[{"id": f"o{i}", "label": o, "tone": "primary" if not i else "default"} for i, o in enumerate(options)],
                  payload={"card": card, "data": data, "summary": "摘要", "level": [], "seen": {}, **payload})
        if wait:
            self.waiting = mid
            self.state("waiting")

    def answer(self, body):
        self.log.append(body)

        def handle():
            with self.mock.lock:
                message = self.messages[body["message"]]
                payload = message["payload"]
                rev = body["rev"]
                old = rev["n"] <= payload["seen"].get(rev["id"], 0)
                if body.get("draft") and old:
                    return
                payload["seen"][rev["id"]] = rev["n"]
                values = dict(body.get("values") or {})
                if "yaml" in values:
                    payload["yaml"] = values.pop("yaml")
                if body.get("draft"):
                    payload["data"].update(values)
                    if self.fix:
                        self.fix(payload["data"])
                self.send(message["id"])
        if self.delay:
            threading.Timer(self.delay, handle).start()
        else:
            handle()

    def data(self, mid="m1"):
        return self.messages[mid]["payload"]["data"]


@pytest.fixture()
def engine(mock):
    return lambda **kw: Engine(mock, **kw)


def value(**changes):
    return {"name": "資本額", "clean": [], "ops": [{"value": "digits", "label": "只留數字"}], "preview": [["甲", "1 元", "1"]], **changes}


STEP = {"id": "a", "text": "按「查詢」", "where": "once"}
CHOICE = [{"id": "all", "label": "整張表格"}]
MINIMAL = {
    "where": {"from": "page", "tabs": [], "tab": "url", "url": ""},
    "before": {},
    "steps": {"recording": False, "dropped": 0, "columns": [], "steps": [STEP]},
    "list": {"label": "公司", "choices": CHOICE, "chosen": "all"},
    "adjust": {"taken": "12/23 15:30", "choices": CHOICE, "chosen": "all", "rules": [], "items": [], "count": 0},
    "pick": {"mode": "where", "fields": [], "where": [], "counts": {"in": 0, "out": 0, "unknown": 0}, "items": []},
    "actions": {"item": "甲", "actions": [], "add": CHOICE, "more": CHOICE, "suggest": {"id": "inner", "text": "這一頁有 6 個檔案，要全部處理嗎？"}},
    "value": value(),
    "output": {"filename": None, "filename_preview": "", "vars": [], "sheets": [], "template": ""},
    "trial": {"rows": [], "notes": [], "estimate": ""},
}


def test_every_card_with_the_least_data(engine, open_page):
    """合約說可以沒有的欄位真的可以沒有；每個按鈕都有名稱。"""
    e = engine()
    page = open_page("/", height=860)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    for card, data in MINIMAL.items():
        e.card(f"m-{card}", card, data, text=f"題目 {card}")
        expect(page.get_by_role("heading", name=f"題目 {card}", exact=True)).to_be_visible()
        names = page.locator(".c-card [role=button], .c-card button").evaluate_all("all => all.map(b => (b.ariaLabel || b.textContent).trim())")
        assert all(names), (card, names)
    assert not errors


def test_choosing_from_options_sends_the_value(engine, open_page):
    e = engine()
    e.card("m1", "value", value())
    page = open_page("/")
    page.get_by_label("加一種整理方式").select_option(label="只留數字")
    wait_until(lambda: [c["op"] for c in e.data()["clean"]] == ["digits"])


def test_same_names_are_kept_apart(engine, open_page):
    e = engine()
    columns = [{"id": "c.name", "name": "名稱", "on": True, "from": "公司"}, {"id": "r.name", "name": "名稱", "on": True, "from": "報告"}]
    e.card("m1", "output", {**MINIMAL["output"], "sheets": [{"id": "s", "name": "表", "on": True, "columns": columns}]})
    page = open_page("/")
    page.locator(".c-cols .checkbox").nth(1).click()
    wait_until(lambda: [c["on"] for c in e.data()["sheets"][0]["columns"]] == [True, False])

    def adjust(*items):
        return {**MINIMAL["adjust"], "items": [{"id": i, "text": t, "state": s} for i, t, s in items]}
    e.card("m2", "adjust", adjust(("1", "王小明", "same"), ("2", "李", "same"), ("3", "王小明", "same")))
    rows = page.locator(".c-list--scroll li")
    expect(rows).to_have_count(3)
    e.card("m2", "adjust", adjust(("3", "王小明", "same")))
    expect(rows).to_have_count(1)


def test_typing_survives_a_slow_engine(engine, open_page):
    e = engine(delay=0.8)
    e.card("m1", "value", value(name=""))
    page = open_page("/")
    field = page.get_by_label("欄位名稱")
    field.focus()
    page.keyboard.type("abc")
    page.wait_for_timeout(950)
    page.keyboard.type("def")
    seen = set()
    for _ in range(25):
        seen.add(field.input_value())
        page.wait_for_timeout(100)
    assert seen == {"abcdef"} and e.data()["name"] == "abcdef"


def test_corrected_value_waits_until_the_field_is_left(engine, open_page):
    e = engine(fix=lambda data: data.update(name=data["name"].strip()))
    e.card("m1", "value", value(name=""))
    page = open_page("/")
    field = page.get_by_label("欄位名稱")
    field.focus()
    page.keyboard.type("net ")
    page.wait_for_timeout(700)
    page.keyboard.type("value ")
    wait_until(lambda: e.data()["name"] == "net value")
    expect(field).to_have_value("net value ")
    page.keyboard.press("Tab")
    expect(field).to_have_value("net value")


def test_chinese_input_is_sent_when_it_is_finished(engine, open_page):
    e = engine()
    e.card("m1", "value", value(name=""))
    page = open_page("/")
    field = page.get_by_label("欄位名稱")
    field.focus()
    ime = page.context.new_cdp_session(page)
    for text in ("ㄗ", "ㄗㄅ", "ㄗㄅㄜ"):
        ime.send("Input.imeSetComposition", {"text": text, "selectionStart": len(text), "selectionEnd": len(text)})
        page.wait_for_timeout(350)
    assert not e.log
    ime.send("Input.insertText", {"text": "資本額"})
    wait_until(lambda: e.data()["name"] == "資本額")
    assert [b["values"]["name"] for b in e.log] == ["資本額"]
    expect(field).to_have_value("資本額")


def test_failed_edit_is_kept_and_sent_again(engine, open_page):
    e = engine()
    e.card("m1", "steps", {**MINIMAL["steps"], "steps": [{**STEP, "value": "1", "source": "fixed"}]})
    page = open_page("/", offline=True)
    page.route("**/api/session/answer", lambda route: route.abort())
    source = page.locator(".c-card select")
    source.select_option("ask")
    expect(page.locator(".c-card")).to_contain_text("剛才改的還沒存進去")
    page.get_by_role("button", name=re.compile("其他選項")).click()
    page.get_by_role("menuitem", name="重新指一次").click()
    page.unroute("**/api/session/answer")
    page.wait_for_timeout(300)
    assert not e.log                                            # 編輯沒存進去，後面的動作就不做
    e.state("waiting")                                          # 重新連上後引擎會再送一次狀態
    wait_until(lambda: e.data()["steps"][0]["source"] == "ask")
    expect(source).to_have_value("ask")
    expect(page.locator(".c-card")).not_to_contain_text("還沒存進去")


def test_requests_go_one_at_a_time(engine, open_page):
    e = engine()
    e.card("m1", "value", value())
    page = open_page("/")
    held = []
    page.route("**/api/session/answer", lambda route: route.continue_() if held else held.append(route))
    field = page.get_by_label("欄位名稱")
    field.fill("第一")
    wait_until(lambda: page.wait_for_timeout(50) or len(held) == 1)
    field.fill("第一二")
    page.wait_for_timeout(500)
    assert not e.log                                            # 第一個還沒回來，第二個先等
    held[0].continue_()
    wait_until(lambda: page.wait_for_timeout(50) or e.data()["name"] == "第一二")
    expect(field).to_have_value("第一二")


def test_only_what_the_engine_waits_for_can_be_answered(engine, open_page):
    e = engine()
    e.card("m1", "list", MINIMAL["list"], wait=False, answered=True, text="前面的")
    e.card("m2", "value", value(), text="後面還沒答的")
    page = open_page("/")
    e.waiting = "m1"
    e.send("m1", answered=False)
    e.state("waiting")
    expect(page.locator(".c-card")).to_have_attribute("aria-label", "前面的")
    e.waiting = None
    e.send("m1", answered=True)
    e.state("running")
    expect(page.locator(".c-card")).to_have_count(0)
    expect(page.locator(".answer-bar")).to_contain_text("工具正在做，不用回答")


def test_new_session_with_the_same_ids(engine, open_page, mock):
    e = engine()
    e.card("m1", "value", value())
    page = open_page("/", offline=True)
    page.route("**/api/session/answer", lambda route: route.abort())
    page.get_by_label("欄位名稱").fill("舊的字")
    expect(page.locator(".c-card")).to_contain_text("還沒存進去")
    mock.emit("end", {})
    expect(page.get_by_role("button", name="修改")).to_have_count(0)
    engine(sid="x2").card("m1", "value", value(name="新的"))
    page.reload()
    expect(page.get_by_label("欄位名稱")).to_have_value("新的")


def test_buttons_stay_locked_until_this_answer_is_handled(engine, open_page):
    e = engine(delay=0.7)
    e.card("m1", "value", value(name=""))
    page = open_page("/")
    page.get_by_label("欄位名稱").fill("甲")
    wait_until(lambda: page.wait_for_timeout(50) or len(e.log) == 1)
    button = page.locator(".answer-bar").get_by_role("button", name="其他作法")
    button.click()
    page.wait_for_timeout(500)                                  # 編輯的回音已經到了，回答還沒處理
    expect(button).to_have_attribute("aria-disabled", "true")
    expect(button).not_to_have_attribute("aria-disabled", "true")
    assert len([b for b in e.log if b.get("option")]) == 1


def test_double_click_does_not_answer_the_next_question(engine, open_page):
    e = engine()
    e.card("m1", "value", value(), text="第一題")
    page = open_page("/")
    box = page.locator(".answer-bar").get_by_role("button", name="下一步").bounding_box()
    page.mouse.dblclick(box["x"] + 10, box["y"] + 10, delay=60)
    page.wait_for_timeout(300)
    assert len(e.log) == 1


def test_refusal_is_next_to_the_buttons(engine, open_page):
    e = engine()
    e.card("m1", "value", value(), error="網頁關掉了，請重新打開。")
    page = open_page("/")
    why = page.locator(".answer-bar").get_by_role("status")
    expect(why).to_have_text("網頁關掉了，請重新打開。")
    e.card("m1", "value", value(), blocked="請給這個欄位一個名稱。")
    expect(why).to_have_text("請給這個欄位一個名稱。")
    button = page.get_by_role("button", name="下一步")
    button.focus()                                             # 不能按，但到得了，也聽得到原因
    expect(button).to_be_focused()
    expect(button).to_have_accessible_description("請給這個欄位一個名稱。")
    page.keyboard.press("Enter")
    assert not e.log


@pytest.mark.parametrize("height", [600, 760, 860])
def test_opened_card_is_in_view_and_has_the_focus(engine, open_page, height):
    e = engine()
    for i in range(14):
        e.card(f"m{i}", "list", MINIMAL["list"], wait=False, answered=True, text=f"第 {i} 題", title=f"第 {i} 題")
    e.card("m14", "value", value(), text="現在這一題")
    page = open_page("/", height=height)
    expect(page.get_by_role("heading", name="現在這一題")).to_be_focused()
    e.waiting = "m1"
    e.send("m1", answered=False)
    e.state("waiting")
    expect(page.get_by_role("heading", name="第 1 題", exact=True)).to_be_in_viewport()
    expect(page.locator(".c-card")).to_be_in_viewport(ratio=0.9)
    e.send("s0", text="重播好了")                                # 有新訊息也留在正在改的卡片
    page.wait_for_timeout(200)
    expect(page.locator(".c-card")).to_be_in_viewport(ratio=0.9)
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")
    page.locator(".answer-bar").get_by_role("button", name="下一步").focus()
    e.waiting = "m14"
    e.send("m1", answered=True)
    e.state("waiting")
    expect(page.get_by_role("heading", name="現在這一題")).to_be_focused()
    e.send("s1", text="我補充一句")
    expect(page.get_by_text("我補充一句")).to_be_in_viewport()


@pytest.mark.parametrize("count", [12, 300])
def test_long_checklist_keeps_the_card_in_view(engine, open_page, count):
    items = [{"id": str(i), "text": f"項目 {i}", "state": "in", "checked": True} for i in range(count)]
    e = engine()
    e.card("m1", "pick", {**MINIMAL["pick"], "mode": "ask", "items": items}, text="要哪幾筆？")
    page = open_page("/", height=800)
    expect(page.get_by_role("heading", name="要哪幾筆？")).to_be_in_viewport()
    assert page.evaluate("(() => { const b = document.querySelector('.chat-scroll'); return b.scrollHeight - b.clientHeight })()") <= 0


def test_long_names_stay_inside(engine, open_page):
    name = "很長很長的有價證券投資信託股份有限公司二〇二六年第三季合併財務報告附件清單"
    e = engine()
    for i in range(3):
        e.card(f"m{i}", "actions", {}, wait=False, answered=True, title=f"每一份{name}要做的事", summary="https://x.example.com/" + "b" * 200)
    e.card("m9", "actions", {**MINIMAL["actions"], "item": name, "actions": [
        {"id": "1", "kind": "download", "title": "下載" + "A" * 120, "detail": "https://x.example.com/" + "c" * 200}]},
        options=(f"這一層好了，回到「{name}」",), level=["公司" * 10, name, "D" * 80])
    page = open_page("/", height=800)
    expect(page.locator(".c-card")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    out = page.evaluate("[...document.querySelectorAll('.c-card, .c-line, .level-bar li, .ss-button')]"
                        ".filter(n => n.getBoundingClientRect().right > innerWidth + 1).map(n => n.className)")
    assert not out
    for button in page.get_by_role("button", name=re.compile("^修改")).all():
        assert button.bounding_box()["x"] < 380


def test_menu_with_the_arrow_keys(engine, open_page):
    e = engine()
    e.card("m1", "steps", MINIMAL["steps"])
    page = open_page("/")
    page.get_by_role("button", name=re.compile("其他選項")).press("Enter")
    items = page.get_by_role("menuitem")
    expect(items.nth(0)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(items.nth(1)).to_be_focused()
    page.keyboard.press("End")
    expect(items.nth(2)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(items.nth(0)).to_be_focused()


def test_edits_are_not_read_out_as_a_whole_card(engine, open_page):
    e = engine()
    e.card("m1", "value", value())
    page = open_page("/")
    expect(page.locator(".c-card")).to_have_attribute("aria-live", "off")
    expect(page.locator(".chat-scroll > [role=status]")).to_have_text("摘要")
    assert json.dumps(e.log) == "[]"


def test_card_taken_away_while_composing(engine, open_page):
    e = engine()
    e.card("m1", "value", value(name=""))
    page = open_page("/")
    page.get_by_label("欄位名稱").focus()
    page.context.new_cdp_session(page).send("Input.imeSetComposition", {"text": "ㄗ", "selectionStart": 1, "selectionEnd": 1})
    e.waiting = None
    e.state("running")
    expect(page.locator(".c-card")).to_have_count(0)
    e.waiting = "m1"
    e.state("waiting")
    page.get_by_label("欄位名稱").fill("資本額")
    wait_until(lambda: page.wait_for_timeout(50) or e.data()["name"] == "資本額")


def test_action_inside_the_card_is_sent_once(engine, open_page):
    e = engine(delay=0.3)
    e.card("m1", "value", value())
    e.card("m2", "actions", {**MINIMAL["actions"], "actions": [{"id": "1", "kind": "download", "title": "下載檔案"}]})
    page = open_page("/")
    page.get_by_role("button", name="「下載檔案」的其他選項").click()
    page.get_by_role("menuitem", name="有些筆沒有").click()              # 剛編輯完
    page.evaluate("() => { const b = [...document.querySelectorAll('.c-adds [role=button]')][0]; b.click(); b.click(); }")
    wait_until(lambda: page.wait_for_timeout(50) or any(b.get("option") for b in e.log))
    page.wait_for_timeout(500)
    assert [b.get("option") for b in e.log if b.get("option")] == ["add"]


def test_refused_reopening_says_why(engine, open_page):
    e = engine()
    e.card("m1", "list", MINIMAL["list"], wait=False, answered=True, title="公司清單", error="網頁關掉了，請先重新打開。")
    e.card("m2", "value", value())
    page = open_page("/")
    expect(page.locator(".c-line")).to_contain_text("網頁關掉了，請先重新打開。")


def test_floating_dialog_leaves_the_stop_button_focused(engine, open_page):
    e = engine()
    e.card("m1", "value", value(), text="第一題")
    page = open_page("/?view=dialog", width=420, height=220)
    stop = page.get_by_role("button", name="停止")
    stop.focus()
    e.card("m2", "value", value(), text="第二題")
    expect(page.get_by_text("第二題")).to_be_visible()
    expect(stop).to_be_focused()


def test_scrolling_away_right_after_a_change_is_respected(engine, open_page):
    """換題後會對準題目一小段時間；使用者自己捲就不再拉回來。"""
    e = engine()
    for i in range(20):
        e.card(f"m{i}", "list", MINIMAL["list"], wait=False, answered=True, title=f"第 {i} 題")
    e.card("m20", "value", value(), text="這一題")
    page = open_page("/")
    e.card("m21", "value", value(), text="下一題")
    expect(page.get_by_role("heading", name="下一題")).to_be_visible()
    page.mouse.move(200, 300)
    page.mouse.wheel(0, -5000)
    page.wait_for_timeout(1200)
    assert page.evaluate("document.querySelector('.chat-scroll').scrollTop") == 0
