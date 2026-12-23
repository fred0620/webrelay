"""畫面測試：用電腦上已有的 Edge 或 Chrome 實際操作。

兩種伺服器：
- app_url／page：真正的本機服務（保留給整合者的端對端測試）。
- mock／mock_url／open_page：scripts/dev_mock.py 的假伺服器（第 6 部分的前端測試），在背景執行緒跑在隨機埠。
  open_page 開的頁面在測試結束時檢查：沒有 JavaScript 錯誤、沒有 console error（含 CSP 違規）、沒有對外部網址的請求。
截圖：設定環境變數 UI_SCREENS=1 時，screens fixture 會把截圖存到 tests/ui/screens/。

執行：uv run --project app --group ui pytest tests/ui
沒有安裝 playwright 或找不到瀏覽器時整組跳過（CI 映像檔沒有瀏覽器），跳過不算通過。
指定瀏覽器：設定環境變數 UI_TEST_BROWSER 為瀏覽器執行檔路徑。

依工具的需要調整：準備測試資料、改成多個 fixture、加上截圖等。
保留的原則：用暫存資料夾、頁面有任何 JavaScript 錯誤就失敗、等待條件用 expect（CSP 不允許 eval）。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="沒有安裝 playwright（uv sync --project app --group ui）")

import webrelay.server as server  # noqa: E402


def _launch(playwright):
    """用電腦上已有的瀏覽器，不另外下載（公司網路常擋 Playwright 的瀏覽器下載）。"""
    attempts = []
    if os.environ.get("UI_TEST_BROWSER"):
        attempts.append({"executable_path": os.environ["UI_TEST_BROWSER"]})
    attempts += [{"channel": "msedge"}, {"channel": "chrome"}, {}]
    for options in attempts:
        try:
            return playwright.chromium.launch(**options)
        except Exception:  # noqa: BLE001 這個瀏覽器不在，換下一個
            continue
    pytest.skip("找不到 Edge 或 Chrome，可設定 UI_TEST_BROWSER")


@pytest.fixture(scope="session")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        yield browser
        browser.close()


@pytest.fixture()
def app_url(tmp_path, monkeypatch):
    """啟動真正的本機服務，使用者資料都放在暫存資料夾，不碰開發者自己的 workspace。"""
    from werkzeug.serving import make_server

    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    server.paths.prepare()
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    server._clients.clear()
    server._live.clear()


@pytest.fixture()
def page(browser, app_url):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    errors: list[str] = []
    context.on("weberror", lambda error: errors.append(str(error.error)))
    page = context.new_page()
    page.goto(app_url)
    page.wait_for_selector("body[data-ready]")
    yield page
    context.close()
    assert not errors, f"頁面發生錯誤：{errors}"


# ---------- 假伺服器（scripts/dev_mock.py） ----------

SCREENS = Path(__file__).resolve().parent / "screens"


@pytest.fixture(scope="session")
def mock_server():
    import logging

    from werkzeug.serving import make_server

    import dev_mock

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    mock = dev_mock.Mock(delay=0.02, point_delay=0.4, run_pause=0)
    httpd = make_server("127.0.0.1", 0, dev_mock.make_app(mock), threaded=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield mock, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture()
def mock(mock_server):
    """每個測試從乾淨的假資料開始：事件間隔 0.02 秒、point 0.4 秒後自動「點好」、執行不暫停。"""
    state, _url = mock_server
    state.reset(delay=0.02, point_delay=0.4)
    state.run_pause = 0
    yield state
    state.release()


@pytest.fixture()
def mock_url(mock_server, mock):
    return mock_server[1]


@pytest.fixture()
def open_page(browser, mock_url):
    """open_page(path="/", width=400, height=760) → 已載入完成的頁面。結束時檢查錯誤與對外請求。offline：這個測試會故意斷線。"""
    contexts = []
    problems: list[str] = []

    def opener(path: str = "/", width: int = 400, height: int = 760, offline: bool = False):
        context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2)
        contexts.append(context)
        context.on("weberror", lambda error: problems.append(f"JavaScript 錯誤：{error.error}"))
        context.on("console", lambda msg: problems.append(f"console {msg.type}：{msg.text}")
                   if msg.type == "error" and not (offline and "Failed to load resource" in msg.text) else None)
        context.on("request", lambda req: problems.append(f"對外請求：{req.url}")
                   if not req.url.startswith(mock_url) and not req.url.startswith("data:") else None)
        page = context.new_page()
        page.goto(mock_url + path)
        page.wait_for_selector("body[data-ready]")
        return page

    yield opener
    for context in contexts:
        context.close()
    assert not problems, "\n".join(problems)


@pytest.fixture()
def screens():
    """screens(page, "名稱")：UI_SCREENS=1 時存 tests/ui/screens/名稱.png。"""
    def save(page, name: str, **options):
        if os.environ.get("UI_SCREENS"):
            SCREENS.mkdir(exist_ok=True)
            if "marks" not in name and page.locator(".ss-toast[data-show]").count():
                page.locator(".ss-toast[data-show]").first.wait_for(state="detached", timeout=4000)
            page.wait_for_timeout(600)  # 等動畫（泡泡進場、分頁底線、Segmented、toast 淡出）結束
            page.screenshot(path=str(SCREENS / f"{name}.png"), **options)
    return save

