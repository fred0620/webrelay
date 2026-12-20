"""引擎：建立精靈的對話腳本（用假驅動、記憶體倉庫、假輸出）。"""
from __future__ import annotations

import pytest

from webrelay.contracts import fake
from webrelay.contracts.messages import Answer

from test_engine_support import Harness


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path, flows=[fake.demo_flow()], dictionary={})
    yield harness
    harness.close()


def start_web(h, name="查客戶訂單"):
    h.build()
    h.reply("取個名字", text=name)
    h.reply("哪個系統", option="web")
    h.reply("網址", text="http://127.0.0.1/demo/query")


def pick(h, ref, name=None):
    """指一個元素、確認、（需要時）取名。"""
    h.point(ref)
    h.reply("嗎？", option="yes")
    if name is not None:
        h.reply("取個名字", text=name)


def build_demo(h):
    start_web(h)
    # 輸入（變數）
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="input")
    pick(h, "customer", "")              # 空白＝用預設名稱（標籤「客戶」）
    h.reply("值從哪裡來", mkind="form", values={"kind": "執行前填寫", "name": "客戶", "default": "C001",
                                                  "pattern": r"^C\d{3}$"})
    h.reply("看起來對嗎", option="yes")
    # 點
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    pick(h, "run", "執行")
    h.reply("看起來對嗎", option="yes")
    # 檢查點
    h.reply("下一步", option="check")
    pick(h, "result", "結果表")
    h.reply("要檢查什麼", count=True)
    h.reply("規則", count_op=">=", count_value="1")
    h.reply("顯示", v1=True)
    h.reply("看起來對嗎", option="yes")
    # 複製表格到新檔
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="copy")
    pick(h, "result")                    # 字典裡已經有，直接重用
    h.reply("要哪些欄")                   # 都不選＝全部
    h.reply("寫到哪裡", option="new_file")
    h.reply("檔名", text="訂單_{客戶}_{date}.xlsx")
    h.reply("看起來對嗎", option="yes")
    # 下載
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="download")
    pick(h, "export", "匯出")
    h.reply("檔名", text="export.csv")
    h.reply("看起來對嗎", option="yes")


def test_build_complete_web_flow_and_save(h):
    build_demo(h)
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"
    flow = next(f for f in h.store.flows.values() if f.name == "查客戶訂單")
    assert flow.id.startswith("flow-") and flow.system == "web"
    assert flow.start.url == "http://127.0.0.1/demo/query"
    assert [s.action for s in flow.steps] == ["open", "input", "click", "check", "copy_table", "download"]
    assert [s.id for s in flow.steps] == ["s1", "s2", "s3", "s4", "s5", "s6"]
    assert flow.steps[0].safe_point
    assert flow.steps[1].element == "客戶" and flow.steps[1].value.kind == "var"
    assert flow.variables[0].name == "客戶" and flow.variables[0].default == "C001"
    rule = flow.steps[3].check.rules[0]
    assert (rule.kind, rule.element, rule.op, rule.value) == ("count", "結果表", ">=", "1")
    assert flow.steps[3].check.show == ["結果表"]
    assert flow.steps[4].output.kind == "new_file" and flow.steps[4].output.filename == "訂單_{客戶}_{date}.xlsx"
    assert flow.steps[5].args == {"filename": "export.csv"}
    assert flow.updated_by == "tester"
    assert set(h.store.elements) == {"客戶", "執行", "結果表", "匯出"}
    assert h.store.elements["執行"].cues.id == "run"
    # 當場做過一次：有輸入、點擊、下載；試做的檔案在 output
    assert ("input", "customer", "C001") in h.driver.calls
    assert (h.output / "export.csv").exists()
    # 所有 driver 呼叫都在 session 的工作執行緒上
    assert h.driver_threads == [f"webrelay-{h.session.id}"]
    # 步驟即時更新、回答會顯示成 user 訊息、已回答的訊息標成 answered
    last_steps = h.emit.of("steps")[-1]
    assert [s["id"] for s in last_steps] == ["s1", "s2", "s3", "s4", "s5", "s6"]
    assert last_steps[1]["badges"] == ["var"] and last_steps[0]["badges"] == ["safe"]
    assert "查客戶訂單" in h.emit.texts(role="user")
    assert all(m["answered"] for m in h.emit.messages() if m["kind"] in ("choices", "text", "form", "multi"))
    assert h.emit.of("end") == [{}]
    assert any(t["text"] == "已記錄「客戶」到元素字典" for t in h.emit.of("toast"))


def test_point_confirm_again_and_list(h):
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    # 指錯：重新指
    h.point("customer")
    h.reply("是「客戶」", option="again")
    # 這次從清單選
    msg = h.reply("請在畫面上點", option="list", mkind="point")
    listed = h.wait("從畫面上的元素選")
    labels = {o.id: o.label for o in listed.options}
    run_id = next(k for k, v in labels.items() if v.startswith("執行"))
    h.session.answer(Answer(message=listed.id, option=run_id))
    # 確認時再從清單選一次也可以，最後選「對」
    h.reply("是「執行」", option="list")
    listed = h.wait("從畫面上的元素選")
    h.session.answer(Answer(message=listed.id, option=run_id))
    h.reply("是「執行」", option="yes")
    h.reply("取個名字", text="執行鈕")
    h.reply("看起來對嗎", option="yes")
    assert h.store.elements["執行鈕"].cues.id == "run"
    assert ("highlight", "run", True) in h.driver.calls
    marks = h.emit.of("marks")
    assert any(m and tuple(m[1]["box"]) == (120, 250, 90, 30) for m in marks)
    assert msg.kind == "point"


def test_point_cancel_returns_to_menu(h):
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    h.reply("請在畫面上點", option="cancel")
    h.wait("下一步")
    assert len(h.emit.of("steps")[-1]) == 1


def test_existing_element_reused_and_name_taken(h):
    h.store.elements["執行"] = fake.demo_dictionary()["執行"]
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="input")
    pick(h, "customer", "執行")         # 名字已被用
    h.wait("幫它取個名字")
    assert any("已經有叫「執行」" in t for t in h.emit.texts())
    h.reply("取個名字", text="客戶欄")
    h.reply("值從哪裡來", values={"kind": "固定值", "value": "C009"})
    h.reply("看起來對嗎", option="yes")
    assert ("input", "customer", "C009") in h.driver.calls
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    pick(h, "run")
    h.reply("看起來對嗎", option="yes")
    assert any("叫「執行」，直接用它" in t for t in h.emit.texts())


def test_manual_recording_converted_to_auto(h):
    start_web(h)
    h.reply("下一步", option="manual")
    msg = h.wait("我做完了")
    h.driver.push_user("customer", kind="input", value="C002")
    h.driver.push_user("run")
    import time
    deadline = time.monotonic() + 3
    while h.driver.user_queue and time.monotonic() < deadline:
        time.sleep(0.01)
    h.session.answer(Answer(message=msg.id, option="done"))
    listed = h.wait("改成自動")
    assert [o.label for o in listed.options] == ["在「客戶」輸入 C002", "點「執行」"]
    h.session.answer(Answer(message=listed.id, values={"a2": True}))
    h.reply("提醒", text="輸入客戶編號")
    h.reply("取個名字", text="執行")
    h.wait("下一步")
    steps = h.emit.of("steps")[-1]
    assert [(s["action"], s["mode"]) for s in steps] == [("open", "auto"), ("manual", "manual"), ("click", "auto")]
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    h.end()
    flow = next(iter(f for f in h.store.flows.values() if f.id != "demo-orders"))
    assert flow.steps[1].text == "輸入客戶編號" and flow.steps[2].element == "執行"


def test_manual_without_actions_becomes_manual_step(h):
    start_web(h)
    h.reply("下一步", option="manual")
    h.reply("我做完了", option="done")
    h.reply("提醒", text="登入")
    h.wait("下一步")
    assert h.emit.of("steps")[-1][1]["action"] == "manual"


def test_loop_rows_build_at_start_and_end_loop(h):
    start_web(h)
    h.reply("下一步", option="loop_rows")
    h.reply("對什麼重複", option="paste")
    h.reply("清單取個名字", text="客戶清單")
    # 迴圈裡有「這一輪結束」，且不能再建巢狀迴圈
    nxt = h.wait("下一步")
    opt_ids = [o.id for o in nxt.options]
    assert "end_loop" in opt_ids and "loop_rows" not in opt_ids and "loop_elements" not in opt_ids
    h.session.answer(Answer(message=nxt.id, option="auto"))
    h.reply("要我做什麼", option="input")
    pick(h, "customer", "客戶")
    h.reply("值從哪裡來", values={"kind": "清單的某一欄", "source": "客戶清單", "column": "客戶"})
    h.reply("表格的下一列", option="no")
    h.reply("試做時「客戶」要填什麼", text="C001")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    pick(h, "run", "執行")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="end_loop")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"
    flow = next(f for f in h.store.flows.values() if f.id != "demo-orders")
    assert [s.action for s in flow.steps] == ["open", "loop"]
    assert flow.steps[1].loop == "rows" and flow.steps[1].over == "客戶清單"
    assert [s.action for s in flow.steps[1].steps] == ["input", "click"]
    assert [(s.name, s.kind) for s in flow.sources] == [("客戶清單", "paste")]


def test_loop_elements_can_take_the_whole_page(h):
    h.driver.screens["query"].extend([
        fake._el(f"pdf-{i}", "link", f"訂單{i}.pdf", (50, 300 + 40 * i, 120, 24), role="link", text=f"訂單{i}.pdf")
        for i in (1, 2)])
    h.driver.similar_page = lambda ref: [object()] * 60
    start_web(h)
    h.reply("下一步", option="loop_elements")
    msg = h.wait("請在畫面上點其中一個項目")
    h.driver.push_user("pdf-1")
    found = h.wait("找得對嗎", changed_from=msg.id)
    assert ("page", "整頁共 60 個都要") in [(o.id, o.label) for o in found.options]
    h.session.answer(Answer(message=found.id, option="page"))
    h.reply("取個名字", text="講義")
    h.reply("執行時要怎麼選", option="ask")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    h.reply("請在畫面上點", option="use_item")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="end_loop")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"
    flow = next(f for f in h.store.flows.values() if f.id != "demo-orders")
    assert flow.steps[1].args["scope"] == "page"


def test_loop_elements_build_and_no_nesting(h):
    h.driver.screens["query"].extend([
        fake._el("pdf-1", "link", "訂單甲.pdf", (50, 300, 120, 24), role="link", text="訂單甲.pdf"),
        fake._el("pdf-2", "link", "訂單乙.pdf", (50, 340, 120, 24), role="link", text="訂單乙.pdf"),
    ])
    start_web(h)
    h.reply("下一步", option="loop_elements")
    msg = h.wait("請在畫面上點其中一個項目")
    h.driver.push_user("pdf-1")
    similar_msg = h.wait("找得對嗎", changed_from=msg.id)
    assert "2 個項目" in similar_msg.text and "訂單甲.pdf" in similar_msg.text and "訂單乙.pdf" in similar_msg.text
    marks = [m for m in h.emit.of("marks") if len(m) == 2 and m[0]["text"] == "1"]
    assert marks and marks[0][1]["text"] == "2"
    h.session.answer(Answer(message=similar_msg.id, option="yes"))
    h.reply("取個名字", text="PDF連結")
    h.reply("執行時要怎麼選", option="ask")
    # 在元素迴圈內指元素可選「目前這一個項目」，且選單裡不能有巢狀迴圈
    nxt = h.wait("下一步")
    assert "loop_elements" not in [o.id for o in nxt.options] and "end_loop" in [o.id for o in nxt.options]
    h.session.answer(Answer(message=nxt.id, option="auto"))
    h.reply("要我做什麼", option="input")
    h.reply("請在畫面上點", option="use_item")
    val_form = h.wait("值從哪裡來")
    assert "項目的文字" in val_form.fields[0].options
    h.session.answer(Answer(message=val_form.id, values={"kind": "項目的文字"}))
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="end_loop")
    h.reply("下一步", option="finish")
    assert any("已經在起點頁" in t for t in h.emit.texts())
    h.reply("流程建好了", option="save")
    assert h.end() == "done"
    flow = next(f for f in h.store.flows.values() if f.id != "demo-orders")
    loop = flow.steps[1]
    assert loop.loop == "elements" and loop.item == "PDF連結" and loop.pick == "ask"
    assert loop.anchor and loop.anchor.marker == "PDF連結"
    assert loop.steps[0].element == "@item" and loop.steps[0].value.kind == "item"


class SapDriver(fake.FakeDriver):
    def special(self, name, **args):
        if name == "list_connections":
            self.calls.append(("special", name))
            return ["PRD 正式機", "QAS 測試機"]
        return super().special(name, **args)


def test_sap_connection_choice_and_tcode(tmp_path):
    h = Harness(tmp_path, dictionary={}, driver=SapDriver(system="sap"))
    h.build()
    h.reply("取個名字", text="sap 訂單")
    h.reply("哪個系統", option="sap")
    msg = h.wait("哪個 SAP 連線")
    assert [o.label for o in msg.options] == ["PRD 正式機", "QAS 測試機", "用已經開著的 SAP"]
    h.reply("連線", option="c2")
    h.reply("交易代碼", text="VA05")
    h.reply("下一步", option="auto")
    menu = h.wait("要我做什麼")
    assert "alv_export" in [o.id for o in menu.options]
    old = h.stop()
    h.reply("草稿", option="yes", changed_from=old)
    assert h.end() == "stopped"
    flow = next(f for f in h.store.flows.values() if f.start.tcode == "VA05")
    assert flow.start.connection == "QAS 測試機" and flow.start.tcode == "VA05"
    assert flow.name.endswith("（草稿）") and flow.steps[0].title == "進入 VA05"


def test_sap_without_connection_list_offers_current_only(tmp_path):
    driver = fake.FakeDriver(system="sap")
    h = Harness(tmp_path, dictionary={}, driver=driver)
    h.build()
    h.reply("取個名字", text="sap")
    h.reply("哪個系統", option="sap")
    msg = h.wait("哪個 SAP 連線")
    assert [o.id for o in msg.options] == ["current"]
    h.reply("連線", option="current")
    h.reply("交易代碼", text="VA05")
    h.wait("下一步")
    old = h.stop()
    h.reply("草稿", option="no", changed_from=old)
    assert h.end() == "stopped"
    assert "sap" not in h.store.flows


def test_copy_to_open_workbook_clear_confirm_in_build(h):
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    pick(h, "run", "執行")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="copy")
    pick(h, "result", "結果表")
    cols = h.wait("要哪些欄")
    assert [o.label for o in cols.options] == ["訂單", "客戶", "金額"]
    h.reply("要哪些欄", c1=True, c3=True)
    h.reply("寫到哪裡", option="open_workbook")
    form = h.wait("哪個活頁簿")
    assert form.fields[0].options == ["追蹤表.xlsx"]
    h.reply("哪個活頁簿", workbook="追蹤表.xlsx", sheet="Sheet1", cell="a2")
    h.reply("每次怎麼寫", option="clear")
    h.reply("會清空", option="yes")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    h.end()
    flow = next(f for f in h.store.flows.values() if f.id != "demo-orders")
    out = flow.steps[2].output
    assert (out.kind, out.workbook, out.cell, out.write) == ("open_workbook", "追蹤表.xlsx", "A2", "clear")
    assert flow.steps[2].args["columns"] == ["訂單", "金額"]
    assert h.out.books["追蹤表.xlsx"]["Sheet1"][0] == ["訂單", "金額"]


def test_redo_and_delete_last_step(h):
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    pick(h, "date_from", "日期起")
    h.reply("看起來對嗎", option="redo")
    pick(h, "run", "執行")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="key")
    h.reply("哪個鍵", option="Enter")
    h.reply("看起來對嗎", option="delete")
    h.wait("下一步")
    steps = h.emit.of("steps")[-1]
    assert [(s["id"], s["title"]) for s in steps] == [("s1", "開啟網頁"), ("s2", "按「執行」")]


def test_saves_data_button_detected_and_not_pressed(h):
    h.driver.screens["query"].append(fake._el("save", "button", "儲存", (10, 10, 50, 20), role="button", text="儲存"))
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    pick(h, "save", "儲存")
    h.wait("下一步")
    texts = h.emit.texts()
    assert any("會改資料" in t for t in texts)
    assert ("click", "save") not in h.driver.calls
    assert "saves" in h.emit.of("steps")[-1][1]["badges"]


def test_stop_midway_saves_draft(h):
    start_web(h, name="半途")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    h.wait("請在畫面上點")
    old = h.stop()
    h.reply("草稿", option="yes", changed_from=old)
    assert h.end() == "stopped"
    flow = next(f for f in h.store.flows.values() if f.id != "demo-orders")
    assert flow.name == "半途（草稿）"
    assert h.emit.of("state")[-1]["status"] == "stopped" and h.emit.of("end") == [{}]
    assert ("close",) in h.driver.calls


def test_save_validation_error_lets_user_fix(h):
    calls = {"n": 0}
    original = h.store.save_flow

    def picky(flow):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("流程至少要有兩步")
        return original(flow)
    h.store.save_flow = picky
    start_web(h)
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    h.wait("下一步")
    assert "還不能存檔：流程至少要有兩步" in h.emit.texts()
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"


def test_edit_existing_flow_insert_change_remove(tmp_path):
    h = Harness(tmp_path, flows=[fake.demo_flow()])
    h.build("demo-orders")
    first = h.wait("要怎麼改")
    assert "示範：查客戶訂單" in h.emit.texts()[0] and "5. 匯出" in h.emit.texts()[0]
    # 刪掉 s5
    h.reply("要怎麼改", option="remove")
    h.reply("哪一步", option="s5")
    # 改 s3：改成按「執行」以外的東西 → 按鍵 Enter
    h.reply("要怎麼改", option="change")
    h.reply("哪一步", option="s4")
    pick(h, "result")                    # 開啟後畫面在查詢頁：讀不到欄名，試做會失敗，仍可保留
    h.reply("寫到哪裡", option="new_file")
    h.reply("檔名", text="新檔_{date}.xlsx")
    h.reply("沒做成", option="yes")
    # 在 s2 之後加一步
    h.reply("要怎麼改", option="after")
    h.reply("哪一步", option="s2")
    h.reply("好了", option="done")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="key")
    h.reply("哪個鍵", option="Tab")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    h.end()
    flow = h.store.flows["demo-orders"]
    assert [s.id for s in flow.steps] == ["s1", "s2", "s5", "s3", "s4"]
    assert flow.steps[2].args == {"key": "Tab"}
    assert flow.steps[4].output.filename == "新檔_{date}.xlsx"
    assert first.kind == "choices"


def test_try_run_after_build_runs_in_step_mode(h):
    build_demo(h)
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="try")
    asked = 0
    while (msg := h.session.wait_until_waiting(5)) is not None:
        assert "要做嗎" in msg.text
        h.session.answer(Answer(message=msg.id, option="do"))
        asked += 1
    assert asked == 6 and h.end() == "done"
    run_state = h.emit.of("state")[-1]
    assert run_state["kind"] == "run" and run_state["mode"] == "step"
    assert h.store.records[-1].status == "done"


def test_point_unknown_element_then_pick_from_list(h):
    from webrelay.contracts.driver import UserAction
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    msg = h.wait("請在畫面上點", kind="point")
    h.driver.user_queue.append(UserAction(kind="click", element=None))
    import time
    deadline = time.monotonic() + 3
    while not any("沒認出" in t for t in h.emit.texts()) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert h.wait().id == msg.id                       # 還在等，沒有當掉
    h.session.answer(Answer(message=msg.id, option="list"))
    listed = h.wait("從畫面上的元素選")
    h.session.answer(Answer(message=listed.id, option="e3"))
    h.reply("是「執行」", option="yes")
    h.reply("取個名字", text="執行")
    h.wait("看起來對嗎")


def test_recorded_element_without_ref(h):
    start_web(h)
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    # 點完就換頁：ref 空白，但線索還找得到 → 重新 locate 後照常確認
    msg = h.wait("請在畫面上點", kind="point")
    h.driver.push_user("run")
    h.driver.user_queue[-1].element.ref = ""
    confirm = h.wait("是「執行」", changed_from=msg.id)
    assert ("locate", "run") in h.driver.calls and ("highlight", "run", True) in h.driver.calls
    h.session.answer(Answer(message=confirm.id, option="yes"))
    h.reply("取個名字", text="執行")
    h.reply("看起來對嗎", option="yes")
    # 線索也找不到 → 直接用錄到的線索並說明
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    msg = h.wait("請在畫面上點", kind="point")
    h.driver.push_user("back")
    gone = h.driver.user_queue[-1].element
    gone.ref, gone.cues.id, gone.cues.label, gone.cues.text = "", "next-page", "下一頁", None
    h.reply("取個名字", text="下一頁", changed_from=msg.id)
    h.wait("沒做成")                     # 換頁後試做找不到，屬正常
    assert any("畫面已經換頁" in t for t in h.emit.texts())
    assert h.store.elements["下一頁"].cues.id == "next-page"


class LoginSap(fake.FakeDriver):
    def __init__(self):
        super().__init__(system="sap")
        self.timeouts = []

    def open(self, start, timeout=30):
        self.timeouts.append(timeout)
        if start.tcode in ("EX", "END"):
            raise ValueError("交易代碼不能用 EX、END")
        super().open(start, timeout)

    def special(self, name, **args):
        if name == "list_connections":
            return [{"name": "PRD"}]
        return super().special(name, **args)


def test_sap_open_waits_for_login_and_bad_tcode_asks_again(tmp_path):
    h = Harness(tmp_path, dictionary={}, driver=LoginSap())
    h.build()
    h.reply("取個名字", text="sap")
    h.reply("哪個系統", option="sap")
    h.reply("連線", option="c1")
    h.reply("交易代碼", text="EX")
    h.reply("連線", option="c1")
    assert any("交易代碼不能用" in t for t in h.emit.texts())
    h.reply("交易代碼", text="VA05")
    h.wait("下一步")
    assert h.driver.timeouts == [180, 180]
    assert sum("請在 SAP 視窗登入" in t for t in h.emit.texts()) == 2
    h.close()


def test_draft_drops_incomplete_steps_and_reports_failure(h):
    from webrelay.contracts.model import Step
    start_web(h, name="草稿測試")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="key")
    h.reply("哪個鍵", option="Enter")
    h.reply("看起來對嗎", option="yes")
    h.wait("下一步")
    h.session.flow.steps.append(Step(id="s9", title="壞掉", action="click"))   # 缺 element
    old = h.stop()
    h.reply("草稿", option="yes", changed_from=old)
    assert h.end() == "stopped"
    draft = next(f for f in h.store.flows.values() if f.id != "demo-orders")
    assert draft.name == "草稿測試（草稿）" and [s.id for s in draft.steps] == ["s1", "s2"]

    h2 = Harness(h.runs.parent / "b", dictionary={})
    def refuse(flow):
        raise ValueError("缺少必要欄位")
    h2.store.save_flow = refuse
    start_web(h2, name="存不了")
    h2.wait("下一步")
    old = h2.stop()
    h2.reply("草稿", option="yes", changed_from=old)
    assert h2.end() == "stopped"
    assert "草稿沒有存成功：缺少必要欄位" in h2.emit.texts()
