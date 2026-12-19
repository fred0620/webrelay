"""端對端（後端）：真的 Flask 服務＋真的流程倉庫＋真的引擎＋真的瀏覽器（headless Chrome）＋示範網站＋真的 Excel 輸出。

只透過 HTTP API 操作，跟前端一樣。對應 spec 第 11 節的 A2、A3（改版後 drift 送審）、A4、出錯略過。
找不到 Chrome 或 Edge 時略過（略過不算通過）。
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest
from werkzeug.serving import make_server

import webrelay.server as server
from webrelay import model
from webrelay.contracts import fake
from webrelay.contracts.model import Check, Context, Cues, Element, Flow, Rule, Start, Step, Value
from webrelay.drivers import make_driver
from webrelay.engine import Engine
from webrelay.hub import Hub
from webrelay.outputs import make_output

pytestmark = pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("msedge")
                                     or shutil.which("chromium")), reason="找不到瀏覽器")

NEEDS_ANSWER = {"choices", "multi", "text", "form", "point", "confirm", "error"}
EXAMPLES = Path(__file__).resolve().parent.parent / "app" / "examples" / "workspace"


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
    flow.start.url = f"http://127.0.0.1:{port}/demo/01-query.html"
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
    engine.shutdown()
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
    """執行流程，依 answers（訊息種類或文字關鍵字 → 選項或 {option, values}）回答，回傳最後的 snapshot。"""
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
        reply = None
        for key, value in (answers or {}).items():
            if key in message["text"] or key == message["kind"]:
                reply = value
                break
        if reply is None:
            ids = [o["id"] for o in message.get("options", [])]
            raise AssertionError(f"沒預期的訊息：{message['kind']} {message['text']} {ids}")
        if isinstance(reply, dict):
            _answer(live.client, message, reply.get("option"), **(reply.get("values") or {}))
        else:
            _answer(live.client, message, reply)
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
            body["text"] = reply["text"].replace("URL", f"http://127.0.0.1:{live.port}/demo/01-query.html")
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


def _load_example_workspace(live, flow_id: str | None = None) -> Flow | None:
    ex_store = model.FileStore(EXAMPLES / "flows", EXAMPLES / "dictionary.json",
                               EXAMPLES / "pending.json", EXAMPLES / "runs")
    for name, el in ex_store.dictionary().items():
        copied = Element.from_dict(el.to_dict())
        if copied.context.url and copied.context.url.startswith("/demo/"):
            copied.context.url = f"http://127.0.0.1:{live.port}{copied.context.url}"
        live.store.save_element(name, copied)
    if flow_id is None:
        return None
    flow = Flow.from_dict(ex_store.get_flow(flow_id).to_dict())
    if flow.start.url and flow.start.url.startswith("/"):
        flow.start.url = f"http://127.0.0.1:{live.port}{flow.start.url}"
    live.store.save_flow(flow)
    return flow


def test_example_workspace_flows_are_valid():
    ex_store = model.FileStore(EXAMPLES / "flows", EXAMPLES / "dictionary.json",
                               EXAMPLES / "pending.json", EXAMPLES / "runs")
    dictionary = ex_store.dictionary()
    flows = {f.id: f for f in ex_store.list_flows()}
    assert {"demo-orders", "demo-pdf-list", "demo-keyin-table"} <= set(flows)
    for fid in ("demo-orders", "demo-pdf-list", "demo-keyin-table"):
        flow = flows[fid]
        assert model.validate(flow, dictionary) == []
        form = model.form_spec(flow)
        chart = model.chart_spec(flow, dictionary)
        assert form is not None and chart.nodes


def test_scenario_2_elements_loop_pick_and_v2_drift_repair(live):
    """情境 2：元素迴圈勾選 2／3 份 PDF → 回清單頁 → 下載 2 份；改版 ?v=2 drift 送審核准後免修重跑。"""
    flow = _load_example_workspace(live, "demo-pdf-list")
    assert flow is not None
    flow.start.url = f"http://127.0.0.1:{live.port}/demo/02-list.html?count=3"
    live.store.save_flow(flow)
    live.flow = flow

    snap, seen = _run_to_end(live, [{}], answers={"multi": {"values": {"i1": True, "i3": True}}})
    multi_msgs = [m for m in seen if m["kind"] == "multi"]
    assert multi_msgs
    assert len(multi_msgs[0]["payload"]["items"]) == 3
    assert len(multi_msgs[0]["payload"]["defaults"]) == 3
    done = [m for m in snap["messages"] if m["kind"] == "done"]
    assert done
    assert done[0]["payload"]["rows"] == [{"row": 1, "status": "done"}, {"row": 2, "status": "done"}]
    pdfs = sorted(p for p in live.output.iterdir() if p.suffix == ".pdf")
    assert len(pdfs) == 2 and all(p.read_bytes().startswith(b"%PDF-") for p in pdfs)

    # 改版 ?v=2：id 換成 dl-pdf-v2，全自動跑並同意把新線索送審；核准後再跑完全不需詢問
    flow.start.url = f"http://127.0.0.1:{live.port}/demo/02-list.html?count=2&v=2"
    flow.steps[1].pick = "all"
    live.store.save_flow(flow)
    snap, _ = _run_to_end(live, [{}], answers={"送審": "yes", "線索": "yes"})
    assert any(m["kind"] == "done" for m in snap["messages"])
    pending = live.client.get("/api/dictionary").get_json()["pending"]
    pdf_pending = [u for u in pending if u["element"] == "下載 PDF"]
    assert pdf_pending and pdf_pending[0]["new"]["id"] == "dl-pdf-v2"
    assert live.client.post(f"/api/dictionary/pending/{pdf_pending[0]['id']}", json={"approve": True}).status_code == 200
    assert live.store.dictionary()["下載 PDF"].cues.id == "dl-pdf-v2"

    snap, seen2 = _run_to_end(live, [{}])
    assert any(m["kind"] == "done" for m in snap["messages"]) and not seen2
    assert sum(1 for p in live.output.iterdir() if p.suffix == ".pdf") == 6


def test_scenario_9_rows_loop_table_fill_and_add_row(live):
    """情境 9：資料迴圈＋表格逐列填 5 筆資料（超過 3 列自動按新增一列）＋檢查摘要。"""
    flow = _load_example_workspace(live, "demo-keyin-table")
    assert flow is not None
    live.flow = flow

    tsv = "料號\t數量\t備註\nA01\t2\t第一筆\nA02\t4\t第二筆\nA03\t6\t第三筆\nA04\t8\t第四筆\nA05\t10\t第五筆\n"
    parsed = live.client.post("/api/flows/demo-keyin-table/parse", json={"text": tsv}).get_json()
    assert not parsed["errors"] and len(parsed["rows"]) == 5

    snap, seen = _run_to_end(live, parsed["rows"])
    assert not seen
    done = [m for m in snap["messages"] if m["kind"] == "done"]
    assert done and done[0]["payload"]["rows"] == [{"row": i, "status": "done"} for i in range(1, 6)]
    checks = [m for m in snap["messages"] if m["kind"] == "check"]
    assert checks and checks[0]["payload"]["ok"] is True
    shown_rows = checks[0]["payload"]["table"]["rows"]
    assert any("已送出 5 筆明細，總數量 30" in str(cell) for row in shown_rows for cell in row), shown_rows


def test_scenario_10_read_and_saved_value_across_pages(live):
    """情境 10：跨頁 read 讀取憑證編號並用 saved 值貼到下一頁驗證。"""
    ctx = Context(url=f"http://127.0.0.1:{live.port}/demo/*")
    for name, kind, cues in [
        ("憑證編號", "text", Cues(id="ref-code", css="#ref-code")),
        ("前往貼上頁", "link", Cues(id="go-target", label="前往貼上頁", role="link", text="前往貼上頁")),
        ("貼上欄", "field", Cues(id="paste-code", label="憑證編號", role="textbox")),
        ("驗證鈕", "button", Cues(id="verify-code", label="驗證", role="button", text="驗證")),
        ("驗證結果", "text", Cues(id="verify-result", css="#verify-result")),
    ]:
        live.store.save_element(name, Element(system="web", kind=kind, cues=cues, context=ctx))

    flow = Flow(
        id="scenario-10",
        name="情境 10 跨頁傳值",
        system="web",
        start=Start(system="web", url=f"http://127.0.0.1:{live.port}/demo/10-source.html"),
        steps=[
            Step(id="s1", title="開啟來源頁", action="open", safe_point=True),
            Step(id="s2", title="讀憑證編號", action="read", element="憑證編號", into="憑證編號"),
            Step(id="s3", title="前往貼上頁", action="click", element="前往貼上頁", args={"wait_ready": True}),
            Step(id="s4", title="輸入憑證編號", action="input", element="貼上欄",
                 value=Value(kind="saved", name="憑證編號")),
            Step(id="s5", title="按驗證", action="click", element="驗證鈕",
                 check=Check(
                     rules=[Rule(kind="equals", element="驗證結果", op="==",
                                 value="驗證通過：{憑證編號}", label="驗證結果相符")],
                     on_fail="ask")),
        ],
    )
    live.store.save_flow(flow)
    live.flow = flow

    snap, seen = _run_to_end(live, [{}])
    assert not seen
    assert any(m["kind"] == "done" for m in snap["messages"])
    checks = [m for m in snap["messages"] if m["kind"] == "check"]
    assert checks and checks[0]["payload"]["ok"] is True
    assert checks[0]["payload"]["rules"][0]["actual"] == "驗證通過：VR-20261217-042"


# ---------- v0.3.1 驗收（§4 #1, #2, #3, #8） ----------

def _setup_pdf_flow(live, path: str) -> Flow:
    flow = _load_example_workspace(live, "demo-pdf-list")
    assert flow is not None
    flow.start.url = f"http://127.0.0.1:{live.port}{path}"
    flow.steps[1].pick = "all"
    flow.steps[1].anchor.url = f"http://127.0.0.1:{live.port}{path.split('?')[0]}"
    live.store.save_flow(flow)
    live.flow = flow
    return flow


def test_acceptance_1_demo_pdf_list_5_items_under_5s(live, monkeypatch):
    _setup_pdf_flow(live, "/demo/02-list.html")
    # 預先測過瀏覽器啟動時間：此驗收衡量執行本身（排除單次 Chromium 冷啟動）
    started_at: list[float] = []
    orig_factory = live.engine.drivers

    def timed_factory(system):
        drv = orig_factory(system)
        orig_open = drv.open

        def wrapped_open(start, timeout=30):
            orig_ensure = drv._ensure_browser  # noqa: SLF001

            def ensure_then_mark():
                b = orig_ensure()
                if not started_at:
                    started_at.append(time.monotonic())
                return b

            drv._ensure_browser = ensure_then_mark  # noqa: SLF001
            return orig_open(start, timeout=timeout)

        drv.open = wrapped_open
        return drv

    monkeypatch.setattr(live.engine, "drivers", timed_factory)
    resp = live.client.post("/api/session", json={"kind": "run", "flow": live.flow.id, "rows": [{}], "mode": "auto"})
    assert resp.status_code == 200, resp.get_json()
    session = live.engine._session  # noqa: SLF001
    session.wait_until_ended(30)
    elapsed = time.monotonic() - started_at[0]
    snap = session.snapshot()
    assert any(m["kind"] == "done" for m in snap["messages"])
    assert not any(m["kind"] in NEEDS_ANSWER for m in snap["messages"])
    pdfs = [p for p in live.output.iterdir() if p.suffix == ".pdf"]
    assert len(pdfs) == 5
    assert elapsed < 5.0, f"demo-pdf-list normal (warm) took {elapsed:.2f}s"


def test_acceptance_2_demo_pdf_list_polling_under_10s(live):
    _setup_pdf_flow(live, "/demo/11-polling.html")
    t0 = time.monotonic()
    snap, seen = _run_to_end(live, [{}])
    elapsed = time.monotonic() - t0
    assert not seen
    assert any(m["kind"] == "done" for m in snap["messages"])
    pdfs = [p for p in live.output.iterdir() if p.suffix == ".pdf"]
    assert len(pdfs) == 5
    assert elapsed < 10.0, f"demo-pdf-list polling took {elapsed:.2f}s"


def test_acceptance_3_demo_pdf_list_newtab_one_context_no_extra_tab(live, monkeypatch):
    _setup_pdf_flow(live, "/demo/13-newtab-list.html")
    seen_drivers = []
    seen_contexts = []
    reset_calls = []
    open_pages_after_run = []
    orig_factory = live.engine.drivers

    def wrapped_factory(system):
        drv = orig_factory(system)
        seen_drivers.append(drv)
        orig_reset = drv.reset
        orig_close = drv.close
        orig_open = drv.open

        def tracked_open(start, timeout=30):
            res = orig_open(start, timeout=timeout)
            seen_contexts.append(id(drv._context))  # noqa: SLF001
            return res

        def tracked_reset(start, timeout=30):
            reset_calls.append(start.url)
            res = orig_reset(start, timeout=timeout)
            seen_contexts.append(id(drv._context))  # noqa: SLF001
            return res

        def tracked_close():
            if drv._context is not None:  # noqa: SLF001
                seen_contexts.append(id(drv._context))  # noqa: SLF001
                open_pages_after_run.append(
                    len([p for p in drv._context.pages if not p.is_closed()])  # noqa: SLF001
                )
            return orig_close()

        drv.open = tracked_open
        drv.reset = tracked_reset
        drv.close = tracked_close
        return drv

    monkeypatch.setattr(live.engine, "drivers", wrapped_factory)
    snap, seen = _run_to_end(live, [{}])
    assert not seen
    assert any(m["kind"] == "done" for m in snap["messages"])
    pdfs = [p for p in live.output.iterdir() if p.suffix == ".pdf"]
    assert len(pdfs) == 5
    assert len(seen_drivers) == 1
    assert reset_calls == []
    assert len(set(seen_contexts)) == 1
    assert open_pages_after_run == [1]


def test_acceptance_8_build_on_polling_page_opens_within_3s(live):
    client = live.client
    assert client.post("/api/session", json={"kind": "build"}).status_code == 200
    msg = _waiting(client)
    assert "取個名字" in msg["text"]
    resp = client.post("/api/session/answer", json={"message": msg["id"], "text": "輪詢建立測試"})
    assert resp.status_code == 200, resp.get_json()
    msg = _waiting(client, after=msg["id"])
    assert "哪個系統" in msg["text"]
    _answer(client, msg, "web")
    msg = _waiting(client, after=msg["id"])
    assert "網址" in msg["text"]
    url = f"http://127.0.0.1:{live.port}/demo/11-polling.html"
    t0 = time.monotonic()
    resp = client.post("/api/session/answer", json={"message": msg["id"], "text": url})
    assert resp.status_code == 200
    next_msg = _waiting(client, timeout=15, after=msg["id"])
    elapsed = time.monotonic() - t0
    assert next_msg is not None and "下一步" in next_msg["text"]
    assert elapsed < 3.0, f"building on polling page took {elapsed:.2f}s"
    live.engine.current().stop()
    draft = _waiting(client, timeout=10, after=next_msg["id"])
    if draft is not None and "草稿" in draft["text"]:
        _answer(client, draft, "no")
    live.engine._session.wait_until_ended(15)  # noqa: SLF001


