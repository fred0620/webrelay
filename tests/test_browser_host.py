"""專用視窗與工作執行緒，不需要安裝瀏覽器。"""
import threading
from unittest.mock import Mock

import pytest

from webrelay.contracts.driver import DriverError
from webrelay.drivers.browser import BrowserHost
from webrelay.engine import Engine, Session


def test_session_worker_is_reused_and_pumps_on_owner_thread(monkeypatch, tmp_path):
    calls = []
    idle = threading.Event()
    host = Mock()
    host.pump.side_effect = lambda: (calls.append(threading.get_ident()), idle.set())
    host.close.side_effect = lambda: calls.append(threading.get_ident())
    monkeypatch.setattr(Session, "_main", lambda self: calls.append(threading.get_ident()))
    engine = Engine(None, None, None, tmp_path, tmp_path, host=host)
    try:
        for _ in range(2):
            engine.start_build(lambda *_: None).wait_until_ended()
        assert idle.wait(2)
    finally:
        engine.shutdown()
        engine.shutdown()
    assert len(calls) >= 4 and len(set(calls)) == 1
    assert calls[0] != threading.get_ident()
    host.close.assert_called_once()
    with pytest.raises(RuntimeError):
        engine.start_build(lambda *_: None)


def test_reset_and_reopen(monkeypatch):
    host = BrowserHost()
    first, second = Mock(), Mock()
    a, b, c, other, popup = [Mock() for _ in range(5)]
    for page in (a, b, c, other, popup):
        page.is_closed.return_value = False
    first.pages = []
    first.new_page.side_effect = [a, b]
    blank = Mock(url="about:blank")
    blank.is_closed.return_value = False
    second.pages = [blank]
    second.new_page.return_value = c
    monkeypatch.setattr(host, "_launch", Mock(side_effect=[first, second]))
    assert host.fresh_page() is a
    first.pages = [a, other]
    host.track(popup)
    a.close.side_effect = lambda: first.new_page.call_count == 2 or pytest.fail("先開新分頁")
    assert host.fresh_page() is b
    a.close.assert_called_once()
    popup.close.assert_called_once()
    other.close.assert_not_called()
    first.on.call_args.args[1](first)
    assert host.fresh_page() is c
    blank.close.assert_called_once()
    host.close()
    host.close()
    second.close.assert_called_once()


@pytest.mark.parametrize("override", [None, "/test/browser"])
def test_persistent_launch_and_no_fallback(tmp_path, monkeypatch, override):
    monkeypatch.delenv("WEBRELAY_BROWSER", raising=False)
    if override:
        monkeypatch.setenv("WEBRELAY_BROWSER", override)
    host = BrowserHost(channel="msedge", root=tmp_path)
    host._pw = Mock()
    launch = host._pw.chromium.launch_persistent_context
    launch.side_effect = RuntimeError("profile is locked: private detail")
    with pytest.raises(DriverError, match="其他.*WebRelay") as exc:
        host.fresh_page()
    assert "private detail" not in str(exc.value)
    expected = {"executable_path": override} if override else {"channel": "msedge"}
    launch.assert_called_once_with(tmp_path / "edge", headless=False, no_viewport=True,
                                   accept_downloads=True, args=["--restore-last-session"], **expected)
    host.close()


def test_noopener_only_tracks_clicked_link(tmp_path):
    from webrelay.drivers.web import WebDriver
    import time

    host = BrowserHost(root=tmp_path)
    driver = WebDriver(host=host)
    opener = Mock()
    host.pages.add(opener)
    opener.is_closed.return_value = False
    driver._click_opener = driver._page = opener
    driver._click_time = time.monotonic()
    driver._click_href = "https://example.test/doc"
    for url in ("https://example.test/unrelated", driver._click_href):
        tab = Mock(url=url)
        tab.is_closed.return_value = False
        tab.opener.return_value = None
        driver._on_page(tab)
        assert (tab in host.pages) == (url == driver._click_href)
        assert (tab in driver._popup_openers) == (url == driver._click_href)


def test_dedicated_profile_survives_restart(tmp_path):
    """獨立設定檔與假網站，不使用個人的瀏覽器或登入資料。"""
    from webrelay.drivers.browser import installed_browsers
    import os

    if not installed_browsers() and not os.getenv("WEBRELAY_BROWSER"):
        pytest.skip("未安裝測試用瀏覽器")
    for first in (True, False, False, False):
        host = BrowserHost(root=tmp_path, headless=True)
        try:
            page = host.fresh_page()
            assert page.context.pages == [page]
            page.route("https://example.test/**", lambda route: route.fulfill(body="<p>demo</p>", content_type="text/html"))
            page.goto("https://example.test/")
            if first:
                page.evaluate("""() => {
                    document.cookie = 'session=demo; Secure'
                    document.cookie = 'remember=demo; Max-Age=3600; Secure'
                    localStorage.setItem('remember', 'yes')
                }""")
            else:
                assert set(page.evaluate("document.cookie").split("; ")) == {"session=demo", "remember=demo"}
                assert page.evaluate("localStorage.getItem('remember')") == "yes"
        finally:
            host.close()


def test_all_restored_pages_closed_but_later_user_tab_survives(monkeypatch):
    host = BrowserHost()
    context = Mock()
    restored = [Mock() for _ in range(3)]
    user, first, second = Mock(), Mock(), Mock()
    for page in restored + [user, first, second]:
        page.is_closed.return_value = False
    context.pages = restored.copy()
    context.new_page.side_effect = [first, second]
    monkeypatch.setattr(host, "_launch", lambda: context)
    host.fresh_page()
    for page in restored:
        page.close.assert_called_once()
    context.pages = [first, user]
    host.fresh_page()
    user.close.assert_not_called()


@pytest.mark.parametrize("present, expected", [
    (["chrome", "msedge"], "chrome"), (["msedge"], "msedge"), ([], "chrome")])
def test_default_browser_prefers_chrome(monkeypatch, tmp_path, present, expected):
    from webrelay.drivers import browser

    commands = {"google-chrome": "chrome", "microsoft-edge": "msedge"}
    monkeypatch.setattr(browser.sys, "platform", "linux")
    monkeypatch.setattr(browser.shutil, "which", lambda name: commands[name] in present or None)
    assert browser.installed_browsers() == present
    assert BrowserHost(root=tmp_path).settings()["browser"]["channel"] == expected


def test_saved_edge_choice_is_kept(monkeypatch, tmp_path):
    monkeypatch.setattr("webrelay.drivers.browser.installed_browsers", lambda: ["chrome", "msedge"])
    path = tmp_path / "settings.json"
    path.write_text('{"browser": {"mode": "dedicated", "channel": "msedge"}}', encoding="utf-8")
    assert BrowserHost(root=tmp_path).load(path).settings()["browser"]["channel"] == "msedge"
