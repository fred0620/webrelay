"""流程模型、執行引擎與建立精靈：用示範驅動跑過整條對話。"""
import shutil
import time

import pytest

import webrelay.engine.session as session_module
import webrelay.server as server
from webrelay import engine, model, paths


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "FLOWS", "RUNS"):
        monkeypatch.setattr(paths, name, tmp_path / name.lower())
    monkeypatch.setattr(paths, "DICTIONARY", tmp_path / "dictionary.json")
    seed = paths.EXAMPLES / "workspace"
    shutil.copytree(seed / "flows", paths.FLOWS)
    shutil.copy(seed / "dictionary.json", paths.DICTIONARY)
    monkeypatch.setattr(session_module, "STEP_DELAY", 0)
    yield


def wait_for(session, kind=None, status=None, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = session.state()
        waiting = next((m for m in state["messages"] if m["seq"] == state["waiting_seq"]), None)
        if status and state["status"] == status:
            return state
        if kind and waiting and waiting["kind"] == kind:
            return waiting
        time.sleep(0.02)
    raise AssertionError(f"等不到 kind={kind} status={status}：{session.state()['messages'][-1]}")


def test_example_flows_are_valid():
    flows = model.list_flows()
    assert {f["id"] for f in flows} == {"va05-orders", "supplier-quotes"}
    for item in flows:
        model.validate(model.get_flow(item["id"]))
    names = [v["name"] for v in model.variables(model.get_flow("va05-orders"))]
    assert names == ["客戶", "起日", "迄日"]
    with pytest.raises(model.FlowError):
        model.get_flow("../secret")


def test_run_repairs_missing_element_by_pointing():
    flow = model.get_flow("va05-orders")
    s = engine.RunSession(flow, {"客戶": "1001", "起日": "2026-12-01", "迄日": "2026-12-15"}).start()
    error = wait_for(s, kind="error")  # 示範：匯出按鈕找不到
    assert "匯出" in error["text"]
    s.reply({"value": "point"})
    wait_for(s, kind="point")
    s.reply({"value": "匯出", "box": [120, 56, 96, 28]})
    wait_for(s, kind="choices")
    s.reply({"value": "propose"})
    confirm = wait_for(s, kind="choices")  # 修復後改成逐步確認
    assert model.load_dictionary()["匯出"]["pending"]["box"] == [120, 56, 96, 28]
    assert "第 7 步" in confirm["text"]
    s.reply({"value": "go"})
    final = wait_for(s, kind="choices")
    assert "工具不會替你按" in final["text"]
    s.reply({"value": "done"})
    state = wait_for(s, status="done")
    checks = [m for m in state["messages"] if m["kind"] == "check"]
    assert checks and checks[0]["ok"] and checks[0]["data"]["筆數"] == 3


def test_build_session_writes_flow():
    s = engine.BuildSession().start()
    wait_for(s, kind="choices")
    s.reply({"value": "SAP"})
    wait_for(s, kind="input")
    s.reply({"value": "va05"})
    wait_for(s, kind="choices")
    s.reply({"value": "input"})
    wait_for(s, kind="point")
    s.reply({"box": [180, 116, 180, 26]})
    wait_for(s, kind="choices")
    s.reply({"value": "yes"})
    wait_for(s, kind="choices")
    s.reply({"value": "variable"})
    wait_for(s, kind="input")
    s.reply({"value": "客戶"})
    wait_for(s, kind="choices")
    s.reply({"value": "finish"})
    wait_for(s, kind="input")
    s.reply({"value": "測試流程"})
    state = wait_for(s, status="done")
    saved = model.get_flow(state["flow"]["id"])
    assert [st["action"] for st in saved["steps"]] == ["open", "input"]
    assert saved["steps"][1]["value"] == "{客戶}"
    assert saved["variables"][0]["name"] == "客戶"


def test_session_api_checks_inputs():
    client = server.app.test_client()
    bad = client.post("/api/sessions", json={"kind": "run", "flow_id": "va05-orders", "inputs": {"客戶": "x"}})
    assert bad.status_code == 400
    assert client.get("/api/sessions/zzz").status_code == 404
    assert client.get("/api/flows/..%2Fx").status_code == 404
    ok = client.post("/api/sessions", json={"kind": "build"})
    assert ok.status_code == 200
    sid = ok.get_json()["id"]
    assert client.post(f"/api/sessions/{sid}/reply", json={"value": "SAP", "box": "bad"}).status_code == 400
    assert client.post(f"/api/sessions/{sid}/stop").status_code == 200
