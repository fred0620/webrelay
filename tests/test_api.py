"""第 7 部分：HTTP API 與 Hub。用合約的假物件接起來，測 API 的形狀、安全與事件轉送。"""
from __future__ import annotations

import json
import threading
import types

import pytest

import webrelay.server as server
from webrelay.contracts import fake
from webrelay.contracts.messages import Message, SessionState
from webrelay.contracts.ports import ChartSpec, FormSpec
from webrelay.hub import Hub


class FakeSession:
    def __init__(self, emit, kind, flow=None, rows=None, mode="step"):
        self.id = "x1"
        self.emit = emit
        self.kind, self.flow, self.rows, self.mode = kind, flow, rows, mode
        self.answers, self.views, self.stopped = [], [], False
        self.messages = [Message(id="m1", kind="choices", text="要操作哪個系統？").to_dict()]
        emit("state", SessionState(id=self.id, kind=kind, status="waiting").to_dict())
        emit("message", self.messages[0])

    def answer(self, answer):
        self.answers.append(answer)

    def stop(self):
        self.stopped = True
        self.emit("state", SessionState(id=self.id, status="stopped").to_dict())
        self.emit("end", {})

    def set_view(self, view):
        self.views.append(view)

    def snapshot(self):
        return {"state": {"id": self.id, "status": "waiting"}, "messages": self.messages, "steps": [], "marks": []}


class FakeEngine:
    def __init__(self):
        self._current = None

    def current(self):
        return self._current

    def start_build(self, emit, flow_id=None, step_id=None):
        if self._current and not self._current.stopped:
            raise RuntimeError("已經有一個流程在進行")
        self._current = FakeSession(emit, "build", flow_id)
        self._current.step_id = step_id
        return self._current

    def start_run(self, emit, flow_id, rows, mode="auto"):
        if self._current and not self._current.stopped:
            raise RuntimeError("已經有一個流程在進行")
        self._current = FakeSession(emit, "run", flow_id, rows, mode)
        return self._current


class FakeShell:
    available = True

    def __init__(self):
        self.views, self.escape = [], None

    def set_view(self, view):
        self.views.append(view)

    def info(self):
        return {"available": True, "scale": 1.25, "screen": [0, 0, 1920, 1080], "clickthrough": True}

    def on_escape_twice(self, callback):
        self.escape = callback

    def set_sidebar_width(self, width):
        self.width = width


def _derive():
    return types.SimpleNamespace(
        form_spec=lambda flow: FormSpec(fields=[{"name": "客戶", "label": "客戶編號"}]),
        chart_spec=lambda flow, dictionary: ChartSpec(),
        parse_paste=lambda text, columns=None, variables=None: {
            "columns": columns, "rows": [dict(zip(columns, line.split("\t"))) for line in text.splitlines()[1:]],
            "errors": []},
    )


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS", "FLOWS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    store = fake.MemoryStore(flows=[fake.demo_flow()])
    engine, shell = FakeEngine(), FakeShell()
    hub = Hub(engine, shell)
    server.configure(store, engine, hub, _derive())
    yield types.SimpleNamespace(client=server.app.test_client(), store=store, engine=engine, shell=shell, hub=hub)
    server.configure(None, None, None, None)


def test_flows_list_and_detail(wired):
    flows = wired.client.get("/api/flows").get_json()
    assert flows[0]["id"] == "demo-orders" and flows[0]["steps"] == 5 and flows[0]["last_run"] is None
    detail = wired.client.get("/api/flows/demo-orders").get_json()
    assert detail["flow"]["name"] == "示範：查客戶訂單" and detail["form"]["fields"][0]["name"] == "客戶"
    assert wired.client.get("/api/flows/../x").status_code == 404
    assert wired.client.get("/api/flows/NOPE").status_code == 404


def test_parse_paste_uses_form_columns(wired):
    response = wired.client.post("/api/flows/demo-orders/parse", json={"text": "客戶\nC001\nC002"})
    assert response.get_json()["rows"] == [{"客戶": "C001"}, {"客戶": "C002"}]


def test_dictionary_and_decide(wired):
    update = wired.store.propose("匯出", fake.Cues(id="export-v2"), "demo-orders", "s5")
    data = wired.client.get("/api/dictionary").get_json()
    assert "匯出" in data["elements"] and data["pending"][0]["id"] == update.id
    assert wired.client.post(f"/api/dictionary/pending/{update.id}", json={"approve": True}).status_code == 200
    assert wired.store.dictionary()["匯出"].cues.id == "export-v2"
    assert wired.client.post("/api/dictionary/pending/nope", json={"approve": True}).status_code == 404


def test_session_start_answer_control(wired):
    client = wired.client
    assert client.get("/api/session").get_json() is None
    assert client.post("/api/session", json={"kind": "build"}).get_json() == {"id": "x1"}
    assert client.post("/api/session", json={"kind": "build"}).status_code == 409
    assert client.post("/api/session/answer", json={"message": "m1", "option": "web"}).status_code == 200
    assert wired.engine.current().answers[0].option == "web"
    assert client.post("/api/session/answer", json={"option": "web"}).status_code == 400
    assert client.post("/api/session/answer", json={"message": "m1", "values": ["x"]}).status_code == 400
    assert client.post("/api/session/control", json={"action": "view", "view": "overlay"}).status_code == 200
    assert wired.engine.current().views == ["overlay"] and wired.shell.views[-1] == "overlay"
    assert client.post("/api/session/control", json={"action": "view", "view": "big"}).status_code == 400
    assert client.post("/api/session/control", json={"action": "stop"}).status_code == 200
    assert wired.engine.current().stopped
    assert wired.shell.views[-1] == "sidebar"  # 結束後視窗切回側邊欄


def test_run_validates_rows_and_mode(wired):
    client = wired.client
    assert client.post("/api/session", json={"kind": "run", "flow": "demo-orders", "rows": "x"}).status_code == 400
    assert client.post("/api/session", json={"kind": "run", "flow": "demo-orders", "mode": "fast"}).status_code == 400
    assert client.post("/api/session", json={"kind": "run", "flow": "nope"}).status_code == 404
    ok = client.post("/api/session", json={"kind": "run", "flow": "demo-orders", "rows": [{"客戶": "C001"}]})
    assert ok.status_code == 200 and wired.engine.current().rows == [{"客戶": "C001"}]


def test_escape_twice_from_shell_stops_session(wired):
    wired.client.post("/api/session", json={"kind": "build"})
    wired.shell.escape()
    assert wired.engine.current().stopped


def test_hub_replays_snapshot_to_new_subscribers(wired):
    q = wired.hub.subscribe()
    idle = [q.get_nowait()[0] for _ in range(3)]  # 沒有 session 時是閒置狀態
    assert idle == ["state", "steps", "marks"]
    wired.client.post("/api/session", json={"kind": "build"})
    names = [q.get_nowait()[0] for _ in range(2)]
    assert names == ["state", "message"]
    late = wired.hub.subscribe()
    replay = [late.get_nowait()[0] for _ in range(4)]
    assert replay == ["state", "message", "steps", "marks"]


def test_engine_view_event_switches_shell(wired):
    wired.hub.emit("view", {"view": "sidebar"})
    wired.hub.emit("view", {"view": "overlay"})
    assert wired.shell.views[-2:] == ["sidebar", "overlay"] and wired.hub.view == "overlay"


def test_events_stream_sends_replay(wired, monkeypatch):
    monkeypatch.setattr(server, "SESSION_EVENT_PING_SECONDS", 0.05)
    response = wired.client.get("/api/session/events?client=t1")
    assert response.mimetype == "text/event-stream"
    chunks = []
    for chunk in response.response:
        chunks.append(chunk if isinstance(chunk, str) else chunk.decode())
        if len(chunks) >= 3:
            break
    response.close()
    text = "".join(chunks)
    assert "event: state" in text and json.loads(text.split("data: ", 1)[1].split("\n", 1)[0])["status"] == "idle"
    assert wired.client.get("/api/session/events?client=../x").status_code == 400


def test_run_screenshot_is_restricted(wired):
    old = server.paths.RUNS / "20261215-090000-demo-orders"
    old.mkdir(parents=True)
    (old / "s5.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    folder = server.paths.RUNS / "20261216-170000-demo-orders"
    folder.mkdir(parents=True)
    (folder / "s5.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    assert wired.client.get("/api/runs/20261215-090000-demo-orders/s5.png").status_code == 404  # 只開放最近一次
    assert wired.client.get("/api/runs/20261216-170000-demo-orders/s5.png").status_code == 200
    assert wired.client.get("/api/runs/20261216-170000-demo-orders/run.json").status_code == 404
    assert wired.client.get("/api/runs/..%2F..%2Fx/s5.png").status_code == 404
    assert wired.client.get("/api/runs/nope/s5.png").status_code == 404


def test_shell_info(wired):
    assert wired.client.get("/api/shell").get_json()["scale"] == 1.25


def test_api_rejects_cross_site_posts(wired):
    response = wired.client.post("/api/session/control", json={"action": "stop"},
                                 headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_not_configured_is_friendly():
    server.configure(None, None, None, None)
    response = server.app.test_client().get("/api/flows")
    assert response.status_code == 404 and "啟動" in response.get_json()["error"]


def test_sidebar_width_control(wired):
    assert wired.client.post("/api/session/control", json={"action": "width", "width": 720}).status_code == 200
    assert wired.shell.width == 720
    assert wired.client.post("/api/session/control", json={"action": "width", "width": "x"}).status_code == 400


def test_excel_source_rows_are_read_from_workspace(wired):
    from openpyxl import Workbook
    from webrelay import model

    server.configure(wired.store, wired.engine, wired.hub, types.SimpleNamespace(
        form_spec=model.form_spec, chart_spec=model.chart_spec, parse_paste=model.parse_paste,
        read_excel_rows=model.read_excel_rows))
    server.paths.WORKSPACE.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    book.active.append(["客戶", "備註"])
    book.active.append(["C001", "a"])
    book.active.append(["C002", None])
    book.save(server.paths.WORKSPACE / "清單.xlsx")
    flow = wired.store.get_flow("demo-orders")
    from webrelay.contracts.model import Source
    flow.sources = [Source(name="清單", kind="excel", path="清單.xlsx")]
    wired.store.save_flow(flow)
    ok = wired.client.post("/api/session", json={"kind": "run", "flow": "demo-orders", "rows": [{"日期": "1216"}]})
    assert ok.status_code == 200, ok.get_json()
    assert wired.engine.current().rows == [{"日期": "1216", "客戶": "C001", "備註": "a"},
                                           {"日期": "1216", "客戶": "C002", "備註": ""}]
    wired.engine.current().stop()
    flow.sources = [Source(name="清單", kind="excel", path="../outside.xlsx")]
    wired.store.save_flow(flow)
    bad = wired.client.post("/api/session", json={"kind": "run", "flow": "demo-orders"})
    assert bad.status_code == 400 and "workspace" in bad.get_json()["error"]


def test_put_flow_validates_and_returns_chart_and_problems(wired):
    from webrelay import model
    server.configure(wired.store, wired.engine, wired.hub, model)
    flow = wired.store.get_flow("demo-orders").to_dict()
    flow["name"] = "改名後的訂單流程"
    res = wired.client.put("/api/flows/demo-orders", json=flow)
    assert res.status_code == 200
    data = res.get_json()
    assert data["flow"]["name"] == "改名後的訂單流程"
    assert len(data["chart"]["nodes"]) == 5
    assert wired.store.get_flow("demo-orders").name == "改名後的訂單流程"

    # 驗證失敗回 400 並附 problems（含 step id）
    bad_flow = dict(flow)
    bad_flow["steps"] = list(flow["steps"]) + [{"id": "s9", "title": "壞", "action": "click", "element": "不存在"}]
    err = wired.client.put("/api/flows/demo-orders", json=bad_flow)
    assert err.status_code == 400
    err_data = err.get_json()
    assert any(p["step"] == "s9" and "不存在" in p["message"] for p in err_data["problems"])

    # 修改 id 或不存在的 id
    mismatch = dict(flow, id="other-id")
    assert wired.client.put("/api/flows/demo-orders", json=mismatch).status_code == 400
    assert wired.client.put("/api/flows/nope", json=flow).status_code == 404


def test_session_build_with_step_and_build_screenshots(wired):
    res = wired.client.post("/api/session", json={"kind": "build", "flow": "demo-orders", "step": "s3"})
    assert res.status_code == 200
    session = wired.engine.current()
    assert session.flow == "demo-orders" and session.step_id == "s3"

    # 只有 step 沒有 flow 時拒絕
    assert wired.client.post("/api/session", json={"kind": "build", "step": "s3"}).status_code == 400

    # 建立期間的 SAP 點擊截圖放 runs/<session.id>/point-1.png 可以正常讀取
    shot = server.paths.RUNS / session.id / "point-1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert wired.client.get(f"/api/runs/{session.id}/point-1.png").status_code == 200


def test_point_dir_does_not_shadow_latest_run_and_put_rejects_active_session(wired):
    # Major #1: runs/_point 資料夾存在時，最近一次執行（2026...）的截圖依然能讀取
    (server.paths.RUNS / "_point").mkdir(parents=True, exist_ok=True)
    latest = server.paths.RUNS / "20261216-170000-demo-orders"
    latest.mkdir(parents=True, exist_ok=True)
    (latest / "s5.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    assert wired.client.get("/api/runs/20261216-170000-demo-orders/s5.png").status_code == 200

    # Minor #6: 有 session 在進行時，PUT /api/flows/<id> 回 409 避免兩邊同時修改
    assert wired.client.post("/api/session", json={"kind": "build", "flow": "demo-orders"}).status_code == 200
    flow = wired.store.get_flow("demo-orders").to_dict()
    assert wired.client.put("/api/flows/demo-orders", json=flow).status_code == 409
