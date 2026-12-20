"""引擎：執行、檢查點、會改資料、Excel 清空確認、線索變動、停止、回答檢查、快照。"""
from __future__ import annotations

import pytest

from webrelay.contracts import fake
from webrelay.contracts.driver import Ambiguous, Capabilities, DriverError, DriverTimeout, NotFound
from webrelay.contracts.messages import Answer
from webrelay.contracts.model import Flow
from webrelay.engine import BUSY

from test_engine_support import Harness


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path, flows=[fake.demo_flow()])
    yield harness
    harness.close()


def demo(**changes) -> Flow:
    data = fake.demo_flow().to_dict()
    data.update(changes)
    return Flow.from_dict(data)


def steps_of(flow: Flow):
    return flow.to_dict()["steps"]


def with_steps(h, steps, **extra):
    flow = Flow.from_dict({**fake.demo_flow().to_dict(), "steps": steps, **extra})
    h.store.flows[flow.id] = flow
    return flow


class BoxDriver(fake.FakeDriver):
    """記下 screen_box 的呼叫順序，檢查「先高亮再取位置」。"""

    def screen_box(self, ref):
        self.calls.append(("screen_box", ref))
        return super().screen_box(ref)


def test_run_auto_single_row(tmp_path):
    h = Harness(tmp_path, flows=[fake.demo_flow()], driver=BoxDriver())
    h.run()
    assert h.end() == "done"
    calls = h.driver.calls
    assert ("input", "customer", "C001") in calls and ("click", "run") in calls
    hi = calls.index(("highlight", "customer", True))
    assert calls.index(("screen_box", "customer")) > hi          # 先高亮（捲進畫面）再取位置
    assert calls.index(("highlight", "customer", False)) > calls.index(("input", "customer", "C001"))
    done = [m for m in h.emit.messages() if m["kind"] == "done"][0]
    assert done["payload"]["outputs"] == ["訂單_C001_20261216.xlsx", "export.csv"]
    assert (h.output / "export.csv").stat().st_size > 0
    check = [m for m in h.emit.messages() if m["kind"] == "check"][0]
    assert check["payload"]["rules"] == [{"label": "至少一筆", "ok": True, "actual": "3"}]
    assert check["payload"]["table"]["rows"] == [["結果表 筆數", "3"]]
    marks = [m for m in h.emit.of("marks") if m]
    assert any(m[1]["text"] == "客戶 ← C001" for m in marks)
    assert h.emit.of("marks")[-1] == []
    record = h.store.records[-1]
    assert record.status == "done" and record.id.endswith("-demo-orders") and record.rows == 1
    assert record.outputs == done["payload"]["outputs"]
    steps = h.emit.of("steps")[-1]
    assert [s["status"] for s in steps] == ["done"] * 5
    states = h.emit.of("state")
    assert states[0]["view"] == "overlay" and states[-1]["status"] == "done"
    assert h.driver_threads == [f"webrelay-{h.session.id}"]
    assert ("close",) in calls and h.emit.of("end") == [{}]


def test_run_multiple_rows_restart_from_safe_point(h):
    h.run(rows=[{"客戶": "C001"}, {"客戶": "C002"}, {"客戶": "C003"}])
    assert h.end() == "done"
    calls = h.driver.calls
    assert [c[0] for c in calls if c[0] in ("open", "reset")] == ["open", "reset", "reset"]
    assert [c[2] for c in calls if c[0] == "input"] == ["C001", "C002", "C003"]
    done = [m for m in h.emit.messages() if m["kind"] == "done"][0]
    assert done["payload"]["outputs"][:1] == ["訂單_C001_20261216.xlsx"]
    assert "訂單_C003_20261216.xlsx" in done["payload"]["outputs"]
    assert [t["text"] for t in h.emit.of("toast")] == ["第 1 列完成", "第 2 列完成", "第 3 列完成"]
    progress = [m for m in h.emit.messages() if m["kind"] == "progress"]
    assert len(progress) == 3 and progress[2]["text"].startswith("第 3／3 列")
    assert h.store.records[-1].rows == 3


def test_run_loop_only_repeats_inner_steps(h):
    with_steps(h, [
        {"id": "s1", "title": "開啟", "action": "open", "safe_point": True},
        {"id": "s2", "title": "對清單重複", "action": "loop", "over": "清單", "steps": [
            {"id": "s3", "title": "輸入客戶", "action": "input", "element": "客戶",
             "value": {"kind": "column", "source": "清單", "column": "客戶"}},
            {"id": "s4", "title": "按執行", "action": "click", "element": "執行"},
            {"id": "s5", "title": "返回", "action": "click", "element": "返回"}]}],
        sources=[{"name": "清單", "kind": "paste"}], variables=[])
    h.store.elements["返回"] = fake.Element(system="web", kind="button", cues=fake.Cues(id="back", label="返回"))
    h.run(rows=[{"客戶": "C001"}, {"客戶": "C002"}])
    assert h.end() == "done"
    assert [c[0] for c in h.driver.calls].count("open") == 1
    assert [c[2] for c in h.driver.calls if c[0] == "input"] == ["C001", "C002"]
    assert [(s["id"], s["depth"]) for s in h.emit.of("steps")[-1]] == [("s1", 0), ("s2", 0), ("s3", 1),
                                                                       ("s4", 1), ("s5", 1)]


def test_step_mode_do_skip_self(h):
    h.run(mode="step")
    h.reply("開啟查詢頁", option="do")
    msg = h.reply("輸入客戶", option="skip")
    assert msg.payload == {} and msg.kind == "choices"
    h.reply("按執行", option="self")
    h.wait("請你自己做")
    h.driver.screen = "result"          # 使用者自己按了執行
    h.reply("請你自己做", option="done")
    h.reply("複製結果", option="do")
    h.reply("匯出", option="do")
    assert h.end() == "done"
    assert not any(c[0] == "input" for c in h.driver.calls)
    assert not any(c == ("click", "run") for c in h.driver.calls)
    statuses = {s["id"]: s["status"] for s in h.emit.of("steps")[-1]}
    assert statuses["s2"] == "skipped" and statuses["s3"] == "done"
    assert any(s["status"] == "waiting" for s in h.emit.of("state"))


def test_check_fail_ask_continue_and_rerun(h):
    flow = h.store.flows["demo-orders"]
    flow.steps[2].check.rules[0].value = "{門檻}"
    flow.variables.append(fake.demo_flow().variables[0].__class__(name="門檻", default="10"))
    h.run()
    msg = h.wait("檢查沒過")
    check = [m for m in h.emit.messages() if m["kind"] == "check"][0]
    assert check["payload"]["ok"] is False and check["payload"]["rules"][0]["actual"] == "3"
    h.session.answer(Answer(message=msg.id, option="rerun"))
    h.reply("檢查沒過", option="continue")
    assert h.end() == "done"
    assert [c[0] for c in h.driver.calls if c[0] in ("open", "reset")] == ["open", "reset"]


def test_check_fail_on_fail_stop_ends_failed(h):
    flow = h.store.flows["demo-orders"]
    flow.steps[2].check.rules[0].value = "99"
    flow.steps[2].check.on_fail = "stop"
    h.run()
    assert h.end() == "failed"
    assert h.store.records[-1].status == "failed"
    assert not any(c[0] == "download" for c in h.driver.calls)


def test_saves_data_step_stops_for_person(h):
    flow = h.store.flows["demo-orders"]
    flow.steps[2].saves_data = True
    h.run()
    msg = h.wait("會改資料")
    assert [o.id for o in msg.options] == ["done", "stop"]
    assert ("click", "run") not in h.driver.calls
    h.driver.screen = "result"          # 使用者自己按了
    h.session.answer(Answer(message=msg.id, option="done"))
    assert h.end() == "done"
    assert ("click", "run") not in h.driver.calls


def test_saves_data_no_press_ends(h):
    h.store.flows["demo-orders"].steps[2].saves_data = True
    h.run()
    h.reply("會改資料", option="stop")
    assert h.end() == "stopped"
    assert h.store.records[-1].status == "stopped"


def test_write_open_clear_confirms_once_in_auto_and_fills_sheet(h):
    flow = h.store.flows["demo-orders"]
    flow.steps[3].output = fake.Output(kind="open_workbook", workbook="追蹤表.xlsx", write="clear")
    del flow.steps[4]
    written = []
    original = h.out.write_open
    h.out.write_open = lambda table, output: (written.append(output.sheet), original(table, output))[1]
    h.run(rows=[{"客戶": "C001"}, {"客戶": "C002"}])
    msg = h.reply("會清空", option="yes")
    assert "追蹤表.xlsx / Sheet1" in msg.text and "A1:C1" in msg.text
    assert h.end() == "done"
    assert written == ["Sheet1", "Sheet1"]             # ClearPlan.sheet 回填
    assert sum(1 for m in h.emit.messages() if m["kind"] == "confirm" or "會清空" in m["text"]) == 1
    assert h.store.flows["demo-orders"].steps[3].output.sheet is None   # 不改到流程本身


def test_write_open_clear_declined_skips(h):
    flow = h.store.flows["demo-orders"]
    flow.steps[3].output = fake.Output(kind="open_workbook", workbook="追蹤表.xlsx", sheet="Sheet1", write="clear")
    h.run(mode="auto")
    h.reply("會清空", option="no")
    assert h.end() == "done"
    assert {s["id"]: s["status"] for s in h.emit.of("steps")[-1]}["s4"] == "skipped"


def test_drift_auto_proposed_at_end(h):
    h.driver.rename("export", "export-v2")
    h.run()
    msg = h.reply("線索變了", option="yes")
    assert "「匯出」" in msg.text
    assert h.end() == "done"
    assert [(u.element, u.new.id, u.step) for u in h.store.updates] == [("匯出", "export-v2", "s5")]


def test_drift_step_mode_asks_on_the_spot(h):
    h.driver.rename("export", "export-v2")
    h.run(mode="step")
    for title in ("開啟查詢頁", "輸入客戶", "按執行", "複製結果"):
        h.reply(title, option="do")
    h.reply("好像變了", option="yes")
    h.reply("匯出", option="do")
    assert h.end() == "done"
    assert h.store.updates[0].new.id == "export-v2"


def test_repair_full_path(h):
    h.store.elements["匯出"].cues = fake.Cues(id="export")     # 只有 id：改版後找不到
    h.driver.rename("export", "export-v2")
    h.run()
    err = h.wait("找不到「匯出」", kind="error")
    run_id = h.store.records[-1].id
    assert (h.runs / run_id / "s5.png").exists()
    scan = (h.runs / run_id / "scan-s5.json").read_text(encoding="utf-8")
    assert "export-v2" in scan and '"value"' not in scan
    assert err.payload == {"step": "s5", "reason": "not_found", "screenshot": f"/api/runs/{run_id}/s5.png"}
    assert [o.id for o in err.options] == ["rerun", "retry", "rerun_to", "point", "self", "skip", "stop"]
    assert err.options[0].label == "重開並重跑到第 5 步"
    assert h.emit.of("view") == [{"view": "overlay"}, {"view": "sidebar"}]   # 開始時切覆蓋（Gemini #3），出錯切側邊欄
    assert h.store.records[-1].failed_step == "s5" and h.store.records[-1].screenshots == ["s5.png"]
    # 重開並重跑到第 5 步：reset、自動重跑 s2–s4、停在 s5 再出錯
    h.session.answer(Answer(message=err.id, option="rerun"))
    err2 = h.wait("找不到「匯出」", changed_from=err.id)
    assert [c[0] for c in h.driver.calls if c[0] in ("open", "reset")] == ["open", "reset"]
    assert [c[2] for c in h.driver.calls if c[0] == "input"] == ["C001", "C001"]
    # 指給我看 → 送審 → 這次先用新線索
    h.session.answer(Answer(message=err2.id, option="point"))
    h.point("export-v2")
    h.reply("是「匯出」", option="yes")
    h.reply("送審", option="yes")
    h.reply("匯出", option="do")
    assert h.end() == "done"
    assert [(u.element, u.new.id) for u in h.store.updates] == [("匯出", "export-v2")]
    assert h.store.elements["匯出"].cues.id == "export"         # 字典要等審核
    assert h.store.records[-1].status == "done" and h.store.records[-1].mode == "repair"


def test_repair_rerun_to_other_step_and_bad_step(h):
    h.driver.fail_on["download"] = NotFound("找不到")
    h.run()
    err = h.wait(kind="error")
    h.session.answer(Answer(message=err.id, option="rerun_to"))
    h.wait(kind="error")
    assert "請指定要重跑到哪一步" in h.emit.texts()[-1]
    h.session.answer(Answer(message=err.id, option="rerun_to", values={"step": "s3"}))
    h.reply("按執行", option="do", changed_from=err.id)
    h.reply("複製結果", option="do")
    h.reply("匯出", option="do")
    assert h.end() == "done"
    assert [c[2] for c in h.driver.calls if c[0] == "input"] == ["C001", "C001"]


def test_output_runtime_error_retry_and_skip(h):
    flow = h.store.flows["demo-orders"]
    flow.steps[3].output = fake.Output(kind="open_workbook", workbook="追蹤表.xlsx", sheet="Sheet1")
    failures = [RuntimeError("工作表有保護，寫不進去"), ValueError("起始儲存格格式不對")]
    original = h.out.write_open

    def flaky(table, output):
        if failures:
            raise failures.pop(0)
        return original(table, output)
    h.out.write_open = flaky
    h.run()
    err = h.reply("工作表有保護", option="retry", mkind="error")
    h.reply("起始儲存格格式不對", option="skip", changed_from=err.id)
    assert h.end() == "done"
    assert {s["id"]: s["status"] for s in h.emit.of("steps")[-1]}["s4"] == "skipped"


def test_repair_self_and_stop(h):
    h.driver.fail_on["download"] = DriverTimeout("逾時")
    h.run()
    err = h.reply("太久", option="self", mkind="error")
    assert err.payload["reason"] == "timeout"
    h.reply("請你自己做", option="done")
    assert h.end() == "done"
    h2 = Harness(h.runs.parent / "b", flows=[fake.demo_flow()])
    h2.driver.fail_on["click"] = Ambiguous("兩個")
    h2.run()
    h2.reply("不只一個", option="stop", mkind="error")
    assert h2.end() == "stopped"
    assert h2.store.records[-1].status == "stopped"


def test_stop_midway(h):
    h.run(mode="step")
    h.reply("開啟查詢頁", option="do")
    h.wait("輸入客戶")
    h.session.stop()
    assert h.end() == "stopped"
    assert h.emit.of("state")[-1]["status"] == "stopped" and h.emit.of("end") == [{}]
    assert ("close",) in h.driver.calls and h.store.records[-1].status == "stopped"
    assert h.engine.current() is None


def test_invalid_answers_keep_waiting(h):
    h.run(mode="step")
    msg = h.wait("開啟查詢頁")
    h.session.answer(Answer(message=msg.id, option="nope"))
    assert h.wait().id == msg.id and h.emit.texts()[-1] == "請從選項裡選一個。"
    h.session.answer(Answer(message="m999", option="do"))
    assert h.wait().id == msg.id and "已經回答過" in h.emit.texts()[-1]
    assert not [m for m in h.emit.messages() if m["id"] == msg.id][0]["answered"]
    h.session.answer(Answer(message=msg.id, option="do"))
    h.wait("輸入客戶")
    assert [m for m in h.emit.messages() if m["id"] == msg.id][0]["answered"]
    assert "做這一步" in h.emit.texts(role="user")


def test_invalid_text_and_form_answers(tmp_path):
    h = Harness(tmp_path, dictionary={})
    h.build()
    msg = h.wait("取個名字")
    h.session.answer(Answer(message=msg.id, text="  "))
    assert h.wait().id == msg.id and h.emit.texts()[-1] == "請輸入內容。"
    h.session.answer(Answer(message=msg.id, text="表單"))
    h.reply("哪個系統", option="web")
    h.reply("網址", text="http://x")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="input")
    h.point("customer")
    h.reply("是「客戶」", option="yes")
    h.reply("取個名字", text="客戶")
    form = h.wait("值從哪裡來")
    h.session.answer(Answer(message=form.id, values={"kind": "不存在"}))
    assert h.wait().id == form.id and "請從清單選" in h.emit.texts()[-1]
    h.session.answer(Answer(message=form.id, values={"kind": "固定值"}))
    assert h.wait().id == form.id and "「固定值」一定要填" in h.emit.texts()[-1]
    h.session.answer(Answer(message=form.id, values={"kind": "前面讀到的值", "name": "金額"}))
    assert h.wait().id == form.id and "還沒有讀過" in h.emit.texts()[-1]
    h.session.answer(Answer(message=form.id, values={"kind": "固定值", "value": "C1"}))
    h.wait("看起來對嗎")
    h.close()


def test_second_session_rejected_and_bad_rows(h):
    h.run(mode="step")
    h.wait("開啟查詢頁")
    with pytest.raises(RuntimeError, match=BUSY):
        h.engine.start_build(h.emit)
    with pytest.raises(RuntimeError, match=BUSY):
        h.engine.start_run(h.emit, "demo-orders", [{}])
    assert h.engine.current() is h.session
    with pytest.raises(ValueError, match="格式不對"):
        Harness(h.runs.parent / "x", flows=[fake.demo_flow()]).engine.start_run(h.emit, "demo-orders",
                                                                                 [{"客戶": "bad"}])
    with pytest.raises(KeyError):
        h.engine.start_build(h.emit, "no-such-flow")


def test_snapshot_replays_state_messages_steps_marks(h):
    h.run(mode="step")
    h.reply("開啟查詢頁", option="do")
    h.wait("輸入客戶")
    snap = h.session.snapshot()
    assert set(snap) == {"state", "messages", "steps", "marks"}
    assert snap["state"]["status"] == "waiting" and snap["state"]["current"] == "s2"
    assert [m["id"] for m in snap["messages"]] == [m["id"] for m in h.emit.messages()]
    assert snap["messages"][-1]["text"].startswith("下一步：輸入客戶")
    assert snap["steps"][0]["status"] == "done" and snap["steps"][1]["status"] == "waiting"
    assert snap["marks"][1]["text"] == "客戶 ← C001"
    h.session.set_view("sidebar")
    assert h.emit.of("state")[-1]["view"] == "sidebar" and h.session.snapshot()["state"]["view"] == "sidebar"


def test_no_marks_when_driver_cannot_report_boxes(tmp_path):
    class NoBoxes(fake.FakeDriver):
        def capabilities(self):
            return Capabilities(system="web", screen_boxes=False)
    h = Harness(tmp_path, flows=[fake.demo_flow()], driver=NoBoxes())
    h.run()
    assert h.end() == "done"
    assert all(m == [] for m in h.emit.of("marks"))


def test_stop_marks_waiting_message_answered():
    """停止時，正在等回答的訊息要標成已回答，前端才不會以為還在等。"""
    from webrelay.contracts import fake
    from webrelay.engine import Engine

    events = []
    store = fake.MemoryStore(flows=[fake.demo_flow()])
    import tempfile
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp())
    engine = Engine(store, lambda system: fake.FakeDriver(), fake.FakeOutput(), tmp / "runs", tmp / "out")
    session = engine.start_run(lambda name, data: events.append((name, data)), "demo-orders",
                               [{"客戶": "C001"}], mode="step")
    waiting = session.wait_until_waiting(5)
    assert waiting is not None
    session.stop()
    session.wait_until_ended(5)
    last = [d for n, d in events if n == "message" and d["id"] == waiting.id][-1]
    assert last["answered"] is True


# ---------- 獨立審查後補的情境 ----------

def test_reset_failure_during_rerun_asks_again(h):
    """重開也失敗（SAP 沒反應、網路斷線）：說明後再問一次，不能讓 session 崩潰。"""
    h.driver.fail_on["download"] = NotFound("找不到")
    h.run()
    err = h.wait(kind="error")
    h.driver.fail_on["reset"] = DriverError("連不上")
    h.session.answer(Answer(message=err.id, option="rerun"))
    again = h.wait(kind="error", changed_from=err.id)   # 說明後再問一次同樣的選項
    assert [o.id for o in again.options] == [o.id for o in err.options]
    assert any("重開沒有成功" in t for t in h.emit.texts())
    h.session.answer(Answer(message=again.id, option="skip"))
    assert h.end() == "done"


def test_unexpected_error_marks_run_failed(h, monkeypatch):
    """意外錯誤結束時，執行紀錄要寫成失敗並有結束時間，首頁才不會一直顯示「執行中」。"""
    h.driver.fail_on["download"] = ZeroDivisionError("bug")
    h.run()
    h.session.wait_until_ended(5)
    record = h.store.records[-1]
    assert record.status == "failed" and record.ended_at


def test_done_rows_report_skipped(h):
    h.driver.fail_on["download"] = NotFound("找不到")
    h.run(rows=[{"客戶": "C001"}])
    err = h.wait(kind="error")
    h.session.answer(Answer(message=err.id, option="skip"))
    assert h.end() == "done"
    done = [m for m in h.emit.messages() if m["kind"] == "done"][-1]
    assert done["payload"]["rows"] == [{"row": 1, "status": "skipped"}]


def test_shutdown_during_build_saves_draft_without_asking(tmp_path):
    harness = Harness(tmp_path, flows=[fake.demo_flow()])
    harness.build()
    harness.reply("取個名字", text="半成品")
    harness.reply("哪個系統", option="web")
    harness.reply("網址", text="http://127.0.0.1/demo/query")
    harness.wait("下一步")
    harness.engine.shutdown(timeout=5)
    assert harness.session.ended
    names = [f.name for f in harness.store.list_flows()]
    assert "半成品（草稿）" in names


def test_manual_step_clears_the_previous_box(tmp_path):
    """上一步的框不可以留到人工步驟：使用者要在畫面上操作，而且網頁可能已經換頁。"""
    h = Harness(tmp_path, flows=[fake.demo_flow()], driver=BoxDriver())
    steps = steps_of(fake.demo_flow())
    steps.insert(2, {"id": "me", "title": "人工：輸入帳號密碼", "action": "manual", "mode": "manual", "text": "輸入帳號密碼"})
    with_steps(h, steps)
    h.run()
    h.wait("輸入帳號密碼")
    assert any(h.emit.of("marks")) and h.emit.of("marks")[-1] == []
    h.reply("輸入帳號密碼", option="done")
    assert h.end() == "done"
    h.close()
