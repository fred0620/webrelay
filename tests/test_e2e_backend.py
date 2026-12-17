"""端對端（後端）：真的 Flask 服務＋真的流程倉庫＋真的引擎＋真的瀏覽器（headless Chrome）＋示範網站＋真的 Excel 輸出。

只透過 HTTP API 操作，跟前端一樣。對應 spec 第 11 節的 A2、A3（改版後 drift 送審）、A4、出錯略過。
找不到 Chrome 或 Edge 時略過（略過不算通過）。
"""
from __future__ import annotations

import shutil
import threading
import time

import pytest
from werkzeug.serving import make_server

import webrelay.server as server
from webrelay import model
from webrelay.contracts import fake
from webrelay.drivers import make_driver
from webrelay.engine import Engine
from webrelay.hub import Hub
from webrelay.outputs import make_output

pytestmark = pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("msedge")
                                     or shutil.which("chromium")), reason="找不到瀏覽器")

NEEDS_ANSWER = {"choices", "multi", "text", "form", "point", "confirm", "error"}


@pytest.fixture()
def live(tmp_path, monkeypatch):
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS", "FLOWS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    output = tmp_path / "output"
    store = model.FileStore(tmp_path / "flows", tmp_path / "dictionary.json", tmp_path / "pending.json",
                            tmp_path / "runs")
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    port = httpd.server_port
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    flow = fake.demo_flow()
    flow.start.url = f"http://127.0.0.1:{port}/demo/query"
    for name, element in fake.demo_dictionary().items():
        element.context.url = f"http://127.0.0.1:{port}/demo/*"
        store.save_element(name, element)
    store.save_flow(flow)

    engine = Engine(store, lambda system: make_driver(system, output_dir=output, headless=True), make_output(),
                    tmp_path / "runs", output, user="test")
    hub = Hub(engine, None)
    server.configure(store, engine, hub, model)
    client = server.app.test_client()
    yield type("Live", (), {"client": client, "store": store, "engine": engine, "output": output,
                            "port": port, "flow": flow})
    session = engine.current()
    if session is not None:
        session.stop()
        message = _waiting(client, timeout=10)
        if message is not None and "草稿" in message["text"]:
            _answer(client, message, "no")
        session.wait_until_ended(30)
    server.configure(None, None, None, None)
    httpd.shutdown()


def _waiting(client, timeout=60, after=None):
    """輪詢 /api/session 直到有一則等回答的訊息（回傳它）或 session 結束（回傳 None）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = client.get("/api/session").get_json()
        if snap is None:
            return None
        if snap["state"].get("status") in ("done", "stopped"):
            return None
        pending = [m for m in snap["messages"]
                   if m.get("role", "relay") == "relay" and m.get("kind") in NEEDS_ANSWER and not m.get("answered")]
        if pending and pending[-1]["id"] != after and snap["state"].get("status") in ("waiting", "failed"):
            return pending[-1]
        time.sleep(0.2)
    raise AssertionError("等太久")


def _answer(client, message, option=None, **values):
    response = client.post("/api/session/answer", json={"message": message["id"], "option": option, "values": values})
    assert response.status_code == 200, response.get_json()


def _messages(client_or_snapshot):
    return client_or_snapshot["messages"]


def _run_to_end(live, rows, answers=None, last=None):
    """執行流程，依 answers（訊息種類或文字關鍵字 → 選項）回答，回傳最後的 snapshot。"""
    response = live.client.post("/api/session", json={"kind": "run", "flow": live.flow.id, "rows": rows,
                                                      "mode": "auto"})
    assert response.status_code == 200, response.get_json()
    seen = []
    snap = None
    for _ in range(40):
        snap = live.client.get("/api/session").get_json() or snap
        message = _waiting(live.client, after=seen[-1]["id"] if seen else None)
        if message is None:
            break
        seen.append(message)
        option = None
        for key, value in (answers or {}).items():
            if key in message["text"] or key == message["kind"]:
                option = value
                break
        if option is None:
            ids = [o["id"] for o in message.get("options", [])]
            raise AssertionError(f"沒預期的訊息：{message['kind']} {message['text']} {ids}")
        _answer(live.client, message, option)
    session = live.engine._session  # noqa: SLF001 測試看最後的狀態
    session.wait_until_ended(60)
    return session.snapshot(), seen


def test_run_three_rows_produces_outputs(live):
    """A2：貼 3 列客戶（經過貼上解析），全自動跑完，產出 3 個 xlsx，檢查點都顯示。"""
    parsed = live.client.post(f"/api/flows/{live.flow.id}/parse", json={"text": "客戶\nC001\nC002\nC003\n"}).get_json()
    assert not parsed["errors"] and len(parsed["rows"]) == 3
    snap, _ = _run_to_end(live, parsed["rows"])
    done = [m for m in snap["messages"] if m["kind"] == "done"]
    assert done, [m["text"] for m in snap["messages"]][-5:]
    files = sorted(p.name for p in live.output.iterdir())
    assert len([f for f in files if f.endswith(".xlsx")]) == 3, files
    assert len([f for f in files if f.endswith(".csv")]) == 3, files
    checks = [m for m in snap["messages"] if m["kind"] == "check"]
    assert checks and all(m["payload"].get("ok") for m in checks)
    runs = live.store.runs(live.flow.id)
    assert runs and runs[0].status == "done"


def test_redesigned_page_drift_is_proposed_and_approved(live):
    flow = live.store.get_flow(live.flow.id)
    flow.start.url += "?v=2"
    live.store.save_flow(flow)
    snap, seen = _run_to_end(live, [{"客戶": "C001"}], answers={"送審": "yes", "線索": "yes"})
    assert any(m["kind"] == "done" for m in snap["messages"])
    pending = live.client.get("/api/dictionary").get_json()["pending"]
    assert pending and pending[0]["new"]["id"] == "export-v2"
    assert live.client.post(f"/api/dictionary/pending/{pending[0]['id']}", json={"approve": True}).status_code == 200
    assert live.store.dictionary()["匯出"].cues.id == "export-v2"
    # A4：核准後，同一個流程不用改就能跑，而且不會再問線索變了
    snap, seen = _run_to_end(live, [{"客戶": "C001"}])
    assert any(m["kind"] == "done" for m in snap["messages"]) and not seen


def test_missing_element_error_can_be_skipped(live):
    element = live.store.dictionary()["匯出"]
    element.cues.id, element.cues.label, element.cues.text = "gone", "不存在的按鈕", "不存在的按鈕"
    live.store.save_element("匯出", element)
    snap, seen = _run_to_end(live, [{"客戶": "C001"}], answers={"error": "skip"})
    errors = [m for m in seen if m["kind"] == "error"]
    assert errors and errors[0]["payload"]["reason"] == "not_found"
    shot = errors[0]["payload"]["screenshot"]
    assert live.client.get(shot).status_code == 200
    assert any(m["kind"] == "done" for m in snap["messages"])


BUILD_SCRIPT = [  # (等待中的訊息的關鍵字, 回答)：用「從清單選」代替在畫面上點
    ("取個名字", {"text": "查訂單"}), ("哪個系統", {"option": "web"}), ("網址", {"text": "URL"}),
    ("下一步", {"option": "auto"}), ("要我做什麼", {"option": "input"}), ("點那個", {"option": "list"}),
    ("選一個", {"label": "客戶"}), ("這個", {"option": "yes"}), ("名字", {"text": "客戶", "optional": True}),
    ("值從哪裡來", {"values": {"kind": "執行前填寫", "name": "客戶", "default": "C001"}}),
    ("看起來對嗎", {"option": "yes"}),
    ("下一步", {"option": "auto"}), ("要我做什麼", {"option": "click"}), ("點那個", {"option": "list"}),
    ("選一個", {"label": "執行"}), ("這個", {"option": "yes"}), ("名字", {"text": "執行", "optional": True}),
    ("看起來對嗎", {"option": "yes"}),
    ("下一步", {"option": "auto"}), ("要我做什麼", {"option": "copy"}), ("點那個", {"option": "list"}),
    ("選一個", {"label": "結果"}), ("這個", {"option": "yes"}), ("名字", {"text": "結果表", "optional": True}),
    ("哪些欄", {"values": {}}), ("寫到哪裡", {"option": "new_file"}), ("檔名", {"text": "訂單_{客戶}_{date}.xlsx"}),
    ("看起來對嗎", {"option": "yes"}), ("下一步", {"option": "finish"}), ("建好了", {"option": "save"}),
]


def test_build_flow_with_real_browser_then_run(live):
    """A1：在示範網站建立流程（從清單選元素），存檔後馬上執行一次。"""
    client = live.client
    assert client.post("/api/session", json={"kind": "build"}).status_code == 200
    last = None
    message = None
    for key, reply in BUILD_SCRIPT:
        if message is None or message["id"] == last:
            message = _waiting(client, after=last)
        if reply.get("optional") and (message is None or key not in message["text"]):
            continue  # 字典裡已有相同線索的元素時，引擎直接沿用名稱，不會問
        assert message is not None and key in message["text"], (key, message and message["text"])
        body = {"message": message["id"], "option": reply.get("option"), "values": reply.get("values", {})}
        if "text" in reply:
            body["text"] = reply["text"].replace("URL", f"http://127.0.0.1:{live.port}/demo/query")
        if "label" in reply:
            body["option"] = next(o["id"] for o in message["options"] if o["label"].startswith(reply["label"]))
        assert client.post("/api/session/answer", json=body).status_code == 200
        last = message["id"]
    live.engine._session.wait_until_ended(30)  # noqa: SLF001
    built = [f for f in live.store.list_flows() if f.name == "查訂單"]
    assert built and [s.action for s in built[0].steps] == ["open", "input", "click", "copy_table"]
    detail = client.get(f"/api/flows/{built[0].id}").get_json()
    assert detail["form"]["fields"][0]["name"] == "客戶" and len(detail["chart"]["nodes"]) == 4

    live.flow = built[0]
    before = {p.name for p in live.output.iterdir()} if live.output.exists() else set()
    snap, _ = _run_to_end(live, [{"客戶": "C001"}])
    assert any(m["kind"] == "done" for m in snap["messages"])
    new = {p.name for p in live.output.iterdir()} - before
    assert any(n.startswith("訂單_C001_") and n.endswith(".xlsx") for n in new), new


def test_repair_rerun_with_real_reset(live):
    """A3（修復路徑）：找不到元素 → 截圖 → 重開並重跑到出錯那一步（真的 reset 瀏覽器）→ 逐步模式再遇到 → 略過 → 完成。"""
    element = live.store.dictionary()["匯出"]
    element.cues.id, element.cues.label, element.cues.text = "gone", "不存在的按鈕", "不存在的按鈕"
    live.store.save_element("匯出", element)
    client = live.client
    assert client.post("/api/session", json={"kind": "run", "flow": live.flow.id, "rows": [{"客戶": "C001"}],
                                             "mode": "auto"}).status_code == 200
    first = _waiting(client, timeout=90)
    assert first["kind"] == "error" and first["options"][0]["id"] == "rerun"
    _answer(client, first, "rerun")
    again = _waiting(client, timeout=90, after=first["id"])
    assert again["kind"] == "error", again["text"]      # 重開後自動重跑 s2–s4，停在 s5 又找不到
    snap = client.get("/api/session").get_json()
    assert snap["state"]["mode"] in ("step", "repair")
    _answer(client, again, "skip")
    live.engine._session.wait_until_ended(60)  # noqa: SLF001
    final = live.engine._session.snapshot()  # noqa: SLF001
    assert any(m["kind"] == "done" for m in final["messages"])
    assert sum(1 for p in live.output.iterdir() if p.suffix == ".xlsx") == 2   # 第一次與重跑各複製一次
