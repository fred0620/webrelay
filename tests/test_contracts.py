"""第 0 部分：介面合約。改合約時這些測試要一起改。"""
import json
from pathlib import Path

from webrelay.contracts import fake
from webrelay.contracts.driver import Driver, NotFound
from webrelay.contracts.messages import Message, Option, SessionState
from webrelay.contracts.model import Cues, Element, Flow, Output, Start

FIXTURES = Path(__file__).resolve().parent.parent / "app" / "webrelay" / "contracts" / "fixtures"


def test_flow_round_trip_keeps_shape():
    flow = fake.demo_flow()
    data = flow.to_dict()
    again = Flow.from_dict(json.loads(json.dumps(data, ensure_ascii=False)))
    assert again == flow
    assert data["steps"][1]["value"] == {"kind": "var", "name": "客戶"}
    assert "steps" not in data["steps"][0]          # 空清單不寫進檔案
    assert again.steps[3].output.kind == "new_file"


def test_unknown_fields_are_ignored():
    flow = Flow.from_dict({"id": "x", "name": "x", "future": 1, "steps": [{"id": "s1", "new": True}]})
    assert flow.steps[0].id == "s1"


def test_loop_steps_nest():
    flow = Flow.from_dict({"id": "x", "steps": [{"id": "l1", "action": "loop", "over": "清單",
                                                 "steps": [{"id": "s2", "action": "click"}]}]})
    assert flow.steps[0].steps[0].id == "s2"


def test_output_defaults_clear_contents_with_confirmation():
    out = Output.from_dict({"kind": "open_workbook", "workbook": "追蹤表.xlsx", "write": "clear"})
    assert out.confirm_clear is True and out.cell is None


def test_fake_driver_satisfies_protocol_and_simulates_redesign():
    driver = fake.FakeDriver()
    assert isinstance(driver, Driver)
    driver.open(Start(url="http://127.0.0.1/demo/query"))
    driver.input("customer", "C001")
    driver.click("run")
    assert driver.read_table("result", ["訂單"]).rows[0] == ["1001"]
    driver.rename("export", "export-v2")
    match = driver.locate(Cues(id="export", label="匯出"))
    assert match.used == "label" and match.confidence < 1 and match.drift.id == "export-v2"
    assert driver.close_popup() is False
    driver.popup_openers.append("query")
    assert driver.close_popup() is True and driver.screen == "query"
    try:
        driver.locate(Cues(id="nope"))
        raise AssertionError("應該找不到")
    except NotFound:
        pass


def test_memory_store_pending_updates():
    store = fake.MemoryStore(flows=[fake.demo_flow()])
    update = store.propose("匯出", Cues(id="export-v2", label="匯出"), "demo-orders", "s5")
    assert store.pending() == [update]
    store.decide(update.id, approve=True)
    assert store.dictionary()["匯出"].cues.id == "export-v2"
    assert store.usage()["結果表"] == ["demo-orders"]


def test_fake_output_append_and_clear():
    out = fake.FakeOutput()
    target = Output(kind="open_workbook", workbook="追蹤表.xlsx", sheet="Sheet1", write="append")
    out.write_open(fake.DEMO_TABLE, target)
    assert len(out.books["追蹤表.xlsx"]["Sheet1"]) == 4
    target.write = "clear"
    assert out.plan_clear(target).rows == 4
    out.write_open(fake.DEMO_TABLE, target)
    assert len(out.books["追蹤表.xlsx"]["Sheet1"]) == 4


def test_messages_serialize():
    msg = Message(id="m1", kind="choices", text="這一步要手動還是自動？",
                  options=[Option(id="auto", label="自動", tone="primary"), Option(id="manual", label="手動")])
    assert msg.to_dict()["options"][0]["tone"] == "primary"
    assert SessionState.from_dict({"view": "overlay"}).view == "overlay"


def test_fixtures_are_valid():
    """前端開發用的假資料要符合合約。"""
    flow = Flow.from_dict(json.loads((FIXTURES / "flow.json").read_text(encoding="utf-8")))
    assert flow.steps
    dictionary = json.loads((FIXTURES / "dictionary.json").read_text(encoding="utf-8"))
    assert all(Element.from_dict(v) for v in dictionary.values())
    names = set()
    for line in (FIXTURES / "events-build.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        names.add(event["event"])
        if event["event"] == "message":
            Message.from_dict(event["data"])
    assert {"state", "message", "steps"} <= names
