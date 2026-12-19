"""端對端（畫面）：真的前端＋真的本機服務＋真的引擎＋真的瀏覽器驅動（headless）＋示範網站。

跟同事用的方式一樣：在側邊欄按「執行」→ 填表單 → 開始 → 看到完成訊息與產出檔案；
出錯時看到截圖與選項，在畫面上按「略過這一步」繼續。
"""
from __future__ import annotations

import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import webrelay.server as server  # noqa: E402
from webrelay import model  # noqa: E402
from webrelay.contracts import fake  # noqa: E402
from webrelay.drivers.browser import BrowserHost
from webrelay.drivers import make_driver  # noqa: E402
from webrelay.engine import Engine  # noqa: E402
from webrelay.hub import Hub  # noqa: E402
from webrelay.outputs import make_output  # noqa: E402


@pytest.fixture()
def real(tmp_path, monkeypatch, browser):
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS", "FLOWS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    output = tmp_path / "output"
    store = model.FileStore(tmp_path / "flows", tmp_path / "dictionary.json", tmp_path / "pending.json",
                            tmp_path / "runs")
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    port = httpd.server_port
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    flow = fake.demo_flow()
    flow.start.url = f"http://127.0.0.1:{port}/demo/01-query.html"
    for name, element in fake.demo_dictionary().items():
        store.save_element(name, element)
    store.save_flow(flow)
    host = BrowserHost(root=tmp_path / "browser", headless=True)
    engine = Engine(store, lambda system: make_driver(system, output_dir=output, headless=True, host=host),
                    make_output(), tmp_path / "runs", output, user="test", host=host)
    server.configure(store, engine, Hub(engine, None), model)
    base = f"http://127.0.0.1:{port}"
    context = browser.new_context(viewport={"width": 400, "height": 860})
    problems: list[str] = []
    context.on("weberror", lambda error: problems.append(f"JavaScript 錯誤：{error.error}"))
    context.on("console", lambda msg: problems.append(f"console：{msg.text}") if msg.type == "error" else None)
    page = context.new_page()
    page.goto(base)
    page.wait_for_selector("body[data-ready]")
    yield type("Real", (), {"page": page, "store": store, "engine": engine, "output": output, "base": base})
    session = engine.current()
    if session is not None:
        session.stop()
        session.wait_until_ended(30)
    engine.shutdown()
    context.close()
    server.configure(None, None, None, None)
    httpd.shutdown()
    server._clients.clear()
    server._live.clear()
    assert not problems, "\n".join(problems)


def test_run_from_sidebar_until_done(real):
    page = real.page
    page.get_by_role("button", name="執行「示範：查客戶訂單」").click()
    expect(page.get_by_label("客戶編號")).to_have_value("C001")
    page.get_by_role("button", name="開始").click()
    expect(page.locator(".bar__flow")).to_have_text("示範：查客戶訂單")
    expect(page.locator(".chat-log")).to_contain_text("結果表 筆數", timeout=60_000)  # 檢查點
    expect(page.locator(".chat-log")).to_contain_text("完成，產出", timeout=60_000)
    files = sorted(p.name for p in real.output.iterdir())
    assert any(f.endswith(".xlsx") for f in files) and any(f.endswith(".csv") for f in files), files


def test_error_shows_screenshot_and_skip_continues(real):
    element = real.store.dictionary()["匯出"]
    element.cues.id, element.cues.label, element.cues.text = "gone", "不存在的按鈕", "不存在的按鈕"
    real.store.save_element("匯出", element)
    page = real.page
    page.get_by_role("button", name="執行「示範：查客戶訂單」").click()
    page.get_by_role("button", name="開始").click()
    shot = page.locator(".chat-log img").first
    expect(shot).to_be_visible(timeout=90_000)
    assert page.evaluate("(img) => img.naturalWidth", shot.element_handle()) > 0  # 截圖真的載得到
    page.get_by_role("button", name="略過這一步").click()
    expect(page.locator(".chat-log")).to_contain_text("完成，產出", timeout=60_000)


def test_overlay_pages_connect_to_real_events(real):
    page = real.page
    dialog = page.context.new_page()
    dialog.set_viewport_size({"width": 520, "height": 220})
    dialog.goto(real.base + "/?view=dialog")
    dialog.wait_for_selector("body[data-ready]")
    marks = page.context.new_page()
    marks.goto(real.base + "/?view=marks")
    marks.wait_for_selector("body[data-ready]")
    page.get_by_role("button", name="執行「示範：查客戶訂單」").click()
    page.get_by_role("radio", name="逐步確認").click()
    page.get_by_role("button", name="開始").click()
    expect(dialog.locator("body")).to_contain_text("示範：查客戶訂單", timeout=30_000)
    background = marks.evaluate("getComputedStyle(document.body).backgroundColor")
    assert background in ("rgba(0, 0, 0, 0)", "transparent")


def test_view_toggle_keeps_same_conversation(real):
    """A5：側邊欄與覆蓋切換，對話內容不變（浮動對話框顯示的是同一則最後的訊息）。"""
    page = real.page
    page.get_by_role("button", name="執行「示範：查客戶訂單」").click()
    page.get_by_role("radio", name="逐步確認").click()
    page.get_by_role("button", name="開始").click()
    expect(page.get_by_role("button", name="做這一步").first).to_be_visible(timeout=60_000)
    before = page.locator(".chat-log").inner_text()
    dialog = page.context.new_page()
    dialog.goto(real.base + "/?view=dialog")
    dialog.wait_for_selector("body[data-ready]")
    page.request.post(real.base + "/api/session/control", data={"action": "view", "view": "overlay"},
                      headers={"Origin": real.base})
    last_question = page.locator(".chat-log .ss-bubble").last.inner_text().strip().splitlines()[0]
    expect(dialog.locator("body")).to_contain_text(last_question[:6])
    page.request.post(real.base + "/api/session/control", data={"action": "view", "view": "sidebar"},
                      headers={"Origin": real.base})
    page.wait_for_timeout(500)
    assert page.locator(".chat-log").inner_text() == before


def test_edit_flow_in_sidebar_saves_and_highlights_validation_error(tmp_path, monkeypatch, browser):
    """v0.3：在真伺服器側邊欄編輯流程圖 → PUT /api/flows/<id> 成功存檔 → 驗證失敗節點標紅不寫檔。"""
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS", "FLOWS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    output = tmp_path / "output"
    store = model.FileStore(tmp_path / "flows", tmp_path / "dictionary.json", tmp_path / "pending.json",
                            tmp_path / "runs")
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    port = httpd.server_port
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    flow = fake.demo_flow()
    flow.start.url = f"http://127.0.0.1:{port}/demo/01-query.html"
    for name, element in fake.demo_dictionary().items():
        store.save_element(name, element)
    store.save_flow(flow)
    host = BrowserHost(root=tmp_path / "browser", headless=True)
    engine = Engine(store, lambda system: make_driver(system, output_dir=output, headless=True, host=host),
                    make_output(), tmp_path / "runs", output, user="test", host=host)
    server.configure(store, engine, Hub(engine, None), model)
    base = f"http://127.0.0.1:{port}"
    context = browser.new_context(viewport={"width": 400, "height": 860})
    problems: list[str] = []
    context.on("weberror", lambda error: problems.append(f"JavaScript 錯誤：{error.error}"))
    context.on("console", lambda msg: problems.append(f"console：{msg.text}")
               if msg.type == "error" and "400" not in msg.text else None)
    try:
        page = context.new_page()
        page.goto(base)
        page.wait_for_selector("body[data-ready]")
        page.get_by_role("button", name="修改「示範：查客戶訂單」").click()
        expect(page.get_by_role("region", name="步驟設定")).to_be_visible()

        page.get_by_label("步驟標題").fill("開啟測試場查詢頁")
        if not page.locator("details.editor-adv").evaluate("el => el.open"):
            page.locator("summary", has_text="進階設定").click()
        page.get_by_label("等待逾時（秒）").fill("15")
        page.get_by_role("button", name="儲存").click()
        expect(page.get_by_text("已儲存")).to_be_visible()

        saved = store.get_flow("demo-orders")
        assert saved.steps[0].title == "開啟測試場查詢頁"
        assert saved.steps[0].args["timeout"] == 15

        page.locator("[data-step-id='s2']").click()
        if not page.locator("details.editor-adv").evaluate("el => el.open"):
            page.locator("summary", has_text="進階設定").click()
        page.get_by_label("等待逾時（秒）").fill("-3")
        page.get_by_role("button", name="儲存").click()

        node = page.locator("[data-step-id='s2']")
        expect(node).to_have_attribute("data-error", "")
        expect(node).to_contain_text("等待逾時要填大於 0 的數字")
        assert store.get_flow("demo-orders").steps[1].args.get("timeout") != -3
    finally:
        session = engine.current()
        if session is not None:
            session.stop()
            session.wait_until_ended(30)
        engine.shutdown()
        context.close()
        server.configure(None, None, None, None)
        httpd.shutdown()
        server._clients.clear()
        server._live.clear()
    assert not problems, "\n".join(problems)
