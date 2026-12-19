import json
from unittest.mock import Mock

import pytest

from webrelay import server
from webrelay.contracts.driver import DriverError
from webrelay.drivers.browser import BrowserHost
from webrelay.drivers.login_import import LIMIT, parse
from webrelay.engine import Engine


def test_netscape_filter_and_limits():
    raw = b"#HttpOnly_.one.test\tTRUE\t/\tTRUE\t0\tkey\tdemo\nother.test\tFALSE\t/\tTRUE\t1\told\tbad"
    assert parse(raw) == [dict(name="key", value="demo", domain=".one.test", path="/",
                               secure=True, httpOnly=True, expires=-1)]
    for value in (b"x" * (LIMIT + 1), b"[]", b'[{"domain":"bad/test","name":"k","value":"v"}]',
                  b'[{"domain":"-a.test","name":"k","value":"v"}]', b"invalid"):
        with pytest.raises(DriverError):
            parse(value)


def test_file_only_selected_host_and_no_leak(tmp_path, monkeypatch, caplog):
    host = BrowserHost(root=tmp_path)
    host.context = Mock()
    page = host.context.new_page.return_value
    page.url = "https://two.test/"
    page.frames = []
    engine = Engine(None, None, None, tmp_path, tmp_path, host=host)
    monkeypatch.setattr(server.services, "engine", engine)
    client = server.app.test_client()
    base = "/api/browser/cookies/"
    raw = json.dumps([dict(domain=h + ".test", name="fake", value="private-placeholder",
                           secure=True, httpOnly=True, sameSite="lax") for h in ("one", "two", "three")])
    try:
        preview = client.post(base + "inspect", data=raw, content_type="application/octet-stream")
        assert len(preview.json["hosts"]) == 3
        request = dict(token=preview.json["token"], hosts=["two.test"])
        result = client.post(base + "import", json=request)
        assert result.json == {"needs_login": []}
        assert client.post(base + "import", json=request).status_code == 400
        assert "private-placeholder" not in str(preview.json) + str(result.json) + caplog.text
        assert not list(tmp_path.iterdir())
        rows = host.context.add_cookies.call_args.args[0]
        assert len(rows) == 1 and rows[0]["domain"] == "two.test" and rows[0]["sameSite"] == "Lax"
        assert not host.login_import.rows
    finally:
        engine.shutdown()


def test_expiry_and_live_import(tmp_path):
    host = BrowserHost(channel="chrome", root=tmp_path)
    host.context = Mock()
    host._pw = Mock()
    source = Mock()
    connection = host._pw.chromium.connect_over_cdp.return_value
    connection.contexts = [source]
    page = Mock(url="https://one.test/home", context=source)
    page.is_closed.return_value = False
    source.pages = [page, Mock(url="chrome://settings")]
    source.cookies.return_value = [dict(domain=".one.test", name="key", value="fake")]
    manager = host.login_import
    preview = manager.inspect(host)
    source.cookies.assert_not_called()
    manager.deadline = 0
    with pytest.raises(DriverError):
        manager.apply(host, preview["token"], ["one.test"])
    connection.close.assert_called_once()
    preview = manager.inspect(host)
    target = host.context.new_page.return_value
    target.url = "https://login.test/"
    result = manager.apply(host, preview["token"], ["one.test"])
    assert result["needs_login"] == ["one.test"]
    source.cookies.assert_called_once_with(page.url)
    assert connection.close.call_count == 2
    page.close.assert_not_called()
    assert host.context.add_cookies.call_args.args[0][0]["domain"] == ".one.test"


def test_file_scope_and_same_site_redirect(tmp_path):
    host = BrowserHost(root=tmp_path)
    host.context = Mock()
    page = host.context.new_page.return_value
    page.url = "https://www.one.test/"
    page.frames = []
    raw = json.dumps([dict(name=str(i), value="demo", **attrs) for i, attrs in enumerate([
        {"domain": ".one.test"}, {"domain": "one.test", "hostOnly": False},
        {"domain": ".one.test", "hostOnly": True}, {"domain": "other.test"}])]).encode()
    preview = host.login_import.inspect(host, raw)
    assert preview["hosts"][0] == {"host": "one.test", "count": 3}
    result = host.login_import.apply(host, preview["token"], ["one.test"])
    assert result["needs_login"] == []
    assert [r["domain"] for r in host.context.add_cookies.call_args.args[0]] == [
        ".one.test", ".one.test", "one.test"]
    raw = b"one.test\tTRUE\t/\tTRUE\t0\ta\t1\n.one.test\tFALSE\t/\tTRUE\t0\tb\t2"
    assert [c["domain"] for c in parse(raw)] == [".one.test", "one.test"]


def test_network_error_is_not_login_rejection(tmp_path):
    host = BrowserHost(root=tmp_path)
    host.context = Mock()
    host.context.new_page.return_value.goto.side_effect = TimeoutError()
    preview = host.login_import.inspect(host, b"one.test\tTRUE\t/\tTRUE\t0\ta\t1")
    assert host.login_import.apply(host, preview["token"], ["one.test"]) == {
        "needs_login": [], "unverified": ["one.test"]}
