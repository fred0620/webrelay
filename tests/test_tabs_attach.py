import json
from unittest.mock import Mock

import pytest

from webrelay import server
from webrelay.contracts.driver import DriverError
from webrelay.drivers.browser import BrowserHost
from webrelay.drivers.web import WebDriver
from webrelay.engine import Engine


def test_tab_scope_and_disconnect(tmp_path):
    host = BrowserHost(channel="chrome", root=tmp_path)
    host.mode = "attached"
    host._pw = Mock()
    with pytest.raises(DriverError):
        host.connect()
    browser = host._pw.chromium.connect_over_cdp.return_value
    context = Mock()
    browser.contexts = [context]
    tabs = [Mock(url=f"https://example.test/{i}") for i in range(6)]
    for t in tabs:
        t.title.return_value = "Private title"
        t.is_closed.return_value = False
        t.frames = []
    context.pages = tabs + [Mock(url="chrome://settings"), Mock(url="devtools://devtools/")]
    host.connect(True)
    driver = WebDriver(host=host)
    choices = driver.list_tabs()
    assert len(choices) == 6
    assert driver.select_tab(choices[0]["id"]) == tabs[0].url
    driver.start_watch()
    driver.move_window((0, 0, 100, 100))
    driver.close()
    host.close()
    context.close.assert_not_called()
    context.new_cdp_session.assert_not_called()
    context.add_init_script.assert_not_called()
    tabs[0].expose_binding.assert_called_once()
    for tab in tabs:
        tab.goto.assert_not_called()
        tab.close.assert_not_called()
    for tab in tabs[1:]:
        assert [c[0] for c in tab.method_calls] == ["title"]
    browser.close.assert_called_once()


def test_settings_worker_and_clear_guard(tmp_path, monkeypatch):
    monkeypatch.setattr("webrelay.drivers.browser.installed_browsers", lambda: ["chrome"])
    host = BrowserHost(root=tmp_path).load(tmp_path / "settings.json")
    engine = Engine(None, None, None, tmp_path, tmp_path, host=host)
    monkeypatch.setattr(server.services, "engine", engine)
    client = server.app.test_client()
    try:
        assert client.get("/api/settings").json["installed"] == ["chrome"]
        assert client.put("/api/settings", json={"browser": {"mode": "attached", "channel": "msedge"}}).status_code == 400
        assert client.post("/api/browser/clear", json={}).status_code == 400
        assert client.get("/api/tabs").json == []
        for i in range(23):
            engine.browser_call(lambda h: h.remember(f"https://h{i}.test/private?q=secret"))
        stored = host.settings_file.read_text()
        assert len(json.loads(stored)["recent_hosts"]) == 20 and "secret" not in stored
        assert client.put("/api/settings", json={"recent_hosts": []}).json["recent_hosts"] == []
        engine._session = Mock(ended=False)
        assert client.post("/api/browser/clear", json={"confirm": True}).status_code == 409
    finally:
        engine.shutdown()

def test_attached_ignores_late_or_unrelated_tabs(tmp_path):
    import time

    host = BrowserHost(root=tmp_path)
    host.mode = "attached"
    driver = WebDriver(host=host)
    host.selected = driver._click_opener = Mock()
    host.selected.is_closed.return_value = False
    old = Mock()
    host.pages.add(old)
    tab = Mock()
    tab.is_closed.return_value = False
    tab.opener.return_value = old
    driver._click_time = time.monotonic()
    driver._on_page(tab)
    assert tab not in host.pages
    tab.opener.return_value = host.selected
    driver._click_time -= 20
    driver._on_page(tab)
    assert tab not in host.pages
    driver._click_time = time.monotonic()
    driver._on_page(tab)
    assert tab in host.pages
