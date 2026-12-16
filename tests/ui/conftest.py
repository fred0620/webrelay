"""畫面測試：在本機啟動工具，用電腦上已有的 Edge 或 Chrome 實際操作。

執行：uv run --project app --group ui pytest tests/ui
沒有安裝 playwright 或找不到瀏覽器時整組跳過（CI 映像檔沒有瀏覽器），跳過不算通過。
指定瀏覽器：設定環境變數 UI_TEST_BROWSER 為瀏覽器執行檔路徑。

依工具的需要調整：準備測試資料、改成多個 fixture、加上截圖等。
保留的原則：用暫存資料夾、頁面有任何 JavaScript 錯誤就失敗、等待條件用 expect（CSP 不允許 eval）。
"""
from __future__ import annotations

import os
import threading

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

    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    monkeypatch.setattr(server.paths, "FLOWS", tmp_path / "workspace" / "flows")
    monkeypatch.setattr(server.paths, "DICTIONARY", tmp_path / "workspace" / "dictionary.json")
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
    page.wait_for_selector("#version:not(:empty)")
    yield page
    context.close()
    assert not errors, f"頁面發生錯誤：{errors}"
