"""前端開發用假伺服器（scripts/dev_mock.py）的 API：形狀要和 docs/contracts.md 第 6 節一致，前端才能拿它開發與測試。"""
from __future__ import annotations

import time

import pytest

import dev_mock
import webrelay.server as server


@pytest.fixture()
def mock():
    state = dev_mock.Mock(delay=0, point_delay=0.05, run_pause=0)
    yield state
    state.release()


@pytest.fixture()
def client(mock):
    return dev_mock.make_app(mock).test_client()


def wait_until(check, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("條件一直沒有成立")


def test_page_has_same_csp_as_server(client):
    assert dev_mock.CSP == server.CSP
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["Content-Security-Policy"] == server.CSP
    assert b'type="module" src="/web/js/main.js"' in response.data
    assert client.get("/web/js/main.js").status_code == 200


def test_flows_list_and_detail(client):
    flows = client.get("/api/flows").get_json()
    ids = {f["id"] for f in flows}
    assert {"demo-orders", "sap-open-orders", "monthly-report", "k3v9q2m7x4pd", "f8m2c4p9q1xw", "d4r7t2n8b5yk", "b1x9k3v7m2zq"} <= ids
    demo = next(f for f in flows if f["id"] == "demo-orders")
    assert set(demo) == {"id", "name", "kind", "system", "steps", "updated_at", "updated_by", "last_run"}
    assert demo["kind"] == "legacy" and demo["steps"] == 5 and demo["last_run"]["status"] == "done"
    broken = next(f for f in flows if f["id"] == "b1x9k3v7m2zq")
    assert broken["broken"] is True and broken["error"] == "這個流程檔有問題" and len(broken["problems"]) == 2

    detail = client.get("/api/flows/sap-open-orders").get_json()
    assert detail["flow"]["name"] == "SAP：未清訂單匯出"
    assert [f["name"] for f in detail["form"]["fields"]] == ["日期起", "銷售組織"]
    nodes = {n["id"]: n for n in detail["chart"]["nodes"]}
    assert nodes["s3"]["depth"] == 1 and nodes["s3"]["value_kind"] == "column"
    assert {"from": "s5", "to": "s3", "kind": "loop"} in detail["chart"]["edges"]
    assert "saves" in nodes["s6"]["badges"]
    assert client.get("/api/flows/nope").status_code == 404


def test_parse_reads_tsv_and_checks_format(client):
    result = client.post("/api/flows/demo-orders/parse", json={"text": "客戶\r\nC001\nX9\n\nC003\n"}).get_json()
    assert result["columns"] == ["客戶"]
    assert result["rows"] == [{"客戶": "C001"}, {"客戶": "X9"}, {"客戶": "C003"}]
    assert result["errors"] == [{"row": 2, "column": "客戶", "message": "格式不對，例如 C001"}]
    assert client.post("/api/flows/demo-orders/parse", json={"text": "客戶"}).get_json()["errors"]


def test_dictionary_pending_decision(client, mock):
    data = client.get("/api/dictionary").get_json()
    assert data["pending"][0]["element"] == "匯出"
    assert data["usage"]["客戶"] == ["demo-orders", "monthly-report"]
    assert client.post("/api/dictionary/pending/u1", json={"approve": True}).get_json() == {"ok": True}
    data = client.get("/api/dictionary").get_json()
    assert data["pending"] == []
    assert data["elements"]["匯出"]["cues"]["id"] == "export-v2"
    assert client.post("/api/dictionary/pending/u9", json={"approve": True}).status_code == 404


def test_build_session_waits_for_answers(client, mock):
    assert client.get("/api/session").get_json() is None
    assert client.post("/api/session", json={"kind": "build"}).get_json() == {"id": "x1"}
    assert client.post("/api/session", json={"kind": "build"}).status_code == 409
    wait_until(lambda: mock.session.waiting == "m2")
    snap = client.get("/api/session").get_json()
    assert snap["state"]["status"] == "waiting"
    assert [m["id"] for m in snap["messages"]] == ["m1", "m2"]

    assert client.post("/api/session/answer", json={"message": "m1"}).status_code == 400
    assert client.post("/api/session/answer", json={"message": "m2", "option": "web"}).status_code == 200
    wait_until(lambda: mock.session.waiting == "m4")
    client.post("/api/session/answer", json={"message": "m4", "text": "http://x"})
    wait_until(lambda: mock.session.waiting == "m6")
    assert mock.session.steps[0]["id"] == "s1"
    client.post("/api/session/answer", json={"message": "m6", "option": "auto"})
    wait_until(lambda: mock.session.waiting == "m8")   # point 自動「點好」
    texts = [m["text"] for m in mock.session.messages.values() if m["role"] == "user"]
    assert texts[-2:] == ["自動：我來做", "（在畫面上點了「客戶」欄位）"]


def test_run_session_reaches_error_and_done(client, mock):
    body = {"kind": "run", "flow": "demo-orders", "rows": [{"客戶": "C001"}], "mode": "step"}
    assert client.post("/api/session", json={**body, "rows": []}).status_code == 400
    assert client.post("/api/session", json=body).get_json() == {"id": "r1"}
    wait_until(lambda: mock.session.waiting == "m3")
    assert mock.session.state["status"] == "failed" and mock.session.state["view"] == "sidebar"
    assert mock.session.state["mode"] == "step"
    answer = {"message": "m3", "option": "rerun_to", "values": {"step": "s4"}}
    client.post("/api/session/answer", json=answer)
    wait_until(lambda: mock.session.ended)
    assert mock.answers == [answer]
    assert mock.session.messages["m5"]["payload"]["outputs"]
    assert client.get("/api/session").get_json() is None


def test_control_stop_view_width(client, mock):
    assert client.post("/api/session/control", json={"action": "width", "width": 720}).get_json() == {"ok": True}
    assert client.post("/api/session/control", json={"action": "stop"}).status_code == 409
    client.post("/api/session", json={"kind": "build"})
    wait_until(lambda: mock.session.waiting)
    assert client.post("/api/session/control", json={"action": "view", "view": "overlay"}).status_code == 200
    assert mock.session.state["view"] == "overlay"
    assert client.post("/api/session/control", json={"action": "fly"}).status_code == 400
    assert client.post("/api/session/control", json={"action": "stop"}).status_code == 200
    assert mock.session.ended and mock.session.state["status"] == "stopped"


def test_events_replay_snapshot(client, mock):
    client.post("/api/session", json={"kind": "build"})
    wait_until(lambda: mock.session.waiting == "m2")
    response = client.get("/api/session/events?client=t1", buffered=False)
    chunks = response.response
    text = ""
    while text.count("event: ") < 5:
        chunk = next(chunks)
        text += chunk.decode() if isinstance(chunk, bytes) else chunk
    response.close()
    names = [line[7:] for line in text.splitlines() if line.startswith("event: ")]
    assert names == ["state", "message", "message", "steps", "marks"]


def test_shell_screenshot_output(client, mock):
    shell = client.get("/api/shell").get_json()
    assert shell["available"] is False and shell["scale"] == 1 and shell["escape"] == "window"
    png = client.get("/api/runs/r1/s5.png")
    assert png.mimetype == "image/png" and png.data.startswith(b"\x89PNG")
    assert client.get("/api/runs/r1/..%2Fx.png").status_code == 404
    assert client.post("/api/output/open").get_json() == {"ok": True}
    assert mock.opened_output == 1


def test_put_flow_validates_and_saves(client, mock):
    detail = client.get("/api/flows/sap-open-orders").get_json()
    flow = detail["flow"]
    flow["name"] = "SAP：已更新流程"
    flow["steps"][0]["args"] = {"timeout": 15, "retries": 2}
    res = client.put("/api/flows/sap-open-orders", json=flow)
    assert res.status_code == 200
    saved = res.get_json()
    assert saved["flow"]["name"] == "SAP：已更新流程"
    assert mock.flows["sap-open-orders"].steps[0].args["retries"] == 2

    bad = dict(flow)
    bad["steps"] = list(flow["steps"])
    bad["steps"][0] = dict(flow["steps"][0], args={"timeout": -5})
    err = client.put("/api/flows/sap-open-orders", json=bad)
    assert err.status_code == 400
    body = err.get_json()
    assert any(p["step"] == "s1" for p in body["problems"])
    assert client.put("/api/flows/nope", json=flow).status_code == 404


def test_build_session_accepts_step(client, mock):
    res = client.post("/api/session", json={"kind": "build", "flow": "demo-orders", "step": "s3"})
    assert res.status_code == 200
    assert mock.session.flow == "demo-orders" and mock.session.step == "s3"



def test_browser_management(client):
    assert client.get("/api/settings").json["browser"]["mode"] == "dedicated"
    assert client.get("/api/tabs").json == []
    choice = {"mode": "attached", "channel": "chrome"}
    assert client.put("/api/settings", json={"browser": choice}).json["browser"] == choice
    assert client.post("/api/browser/connect", json={"consent": True}).json["connected"]
    assert client.get("/api/tabs").json[0]["host"] == "example.test"
    assert client.post("/api/browser/clear", json={"confirm": True}).status_code == 200


def test_no_host_service(monkeypatch, tmp_path):
    from webrelay.engine import Engine
    engine = Engine(None, None, None, tmp_path, tmp_path)
    monkeypatch.setattr(server.services, "engine", engine)
    try:
        assert server.app.test_client().get("/api/settings").status_code == 503
    finally:
        engine.shutdown()
