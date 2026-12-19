from unittest.mock import Mock
import pytest

from webrelay.contracts.driver import NotFound, ScannedElement, UserAction
from webrelay.contracts.model import Cues, Start
from webrelay.drivers.web import WebDriver
from webrelay.engine.actions import ActionsMixin
from webrelay.engine.build import BuildMixin
from webrelay.engine.util import Stopped


@pytest.mark.parametrize("kind", ["password", "GuiPasswordField"])
def test_password_never_becomes_step(kind):
    el = ScannedElement("x", "field", Cues(type=kind))
    assert BuildMixin()._from_action(UserAction(kind="input", element=el)) is None


def test_login_retries_only_missing_target():
    a = ActionsMixin()
    a.flow = Mock(start=Start(url="https://example.test"))
    a.overrides = {}
    a.element_of = Mock(return_value=Mock(cues=Cues(id="x")))
    a.driver = Mock()
    hit = object()
    a.driver.locate.side_effect = [NotFound("missing"), hit]
    a.driver.login_needed.side_effect = [True, True]
    a.choose = Mock(return_value="continue")
    assert a.locate("x") is hit
    a.driver.resume_login.assert_called_once_with(a.flow.start)
    a.choose.return_value = "stop"
    with pytest.raises(Stopped):
        a._login(a.flow.start)


@pytest.mark.parametrize("kind", ["same", "tab", "download", "none"])
def test_act_listens_before_click_and_detaches(kind, monkeypatch):
    driver = WebDriver()
    source, context = Mock(), Mock()
    driver._page, driver._context = source, context
    source.is_closed.return_value = False
    source.url = "https://example.test/"
    handlers = {}
    source.on.side_effect = context.on.side_effect = handlers.__setitem__
    def click(ref):
        assert set(handlers) == {"page", "framenavigated", "download"}
        if kind == "same":
            handlers["framenavigated"](source.main_frame)
        if kind == "download":
            handlers["download"](Mock())
        if kind == "tab":
            tab = Mock(url=source.url)
            tab.is_closed.return_value = False
            driver._popup_openers[tab] = (source, 1)
            handlers["page"](tab)
    driver.click = click
    if kind == "none":
        monkeypatch.setattr("webrelay.drivers.web.time.monotonic", Mock(side_effect=[0, 3]))
    assert driver.act("r").kind == kind
    assert source.remove_listener.call_count == 2
    context.remove_listener.assert_called_once()


def live_stub():
    d = WebDriver()
    d._context = Mock()
    d._page = Mock(url="https://example.test/")
    d._page.is_closed.return_value = False
    d._page.frames = []
    d._start_url = d.page.url
    d._initial = True
    return d


@pytest.mark.parametrize("redirect", [True, False])
def test_continue_accepts_checkpoint(redirect):
    d = live_stub()
    if redirect:
        d.page.url = "https://www.example.test/"
    else:
        d.page.frames = [Mock()]
        d.page.frames[0].locator.return_value.count.return_value = 1
    a = ActionsMixin()
    a.driver = d
    a.choose = Mock(side_effect=["continue", "stop"])
    assert a._login(Start(url=d._start_url))
    assert a.choose.call_count == 1
    if redirect:
        assert not d.login_needed(Start(url=d._start_url))


def test_missing_after_continue_reaches_repair():
    a = ActionsMixin()
    a.flow = Mock(start=Start(url="https://example.test/"))
    a.overrides = {}
    a.element_of = Mock(return_value=Mock(cues=Cues(id="x")))
    a.driver = Mock()
    a.driver.locate.side_effect = NotFound("missing")
    a.driver.login_needed.return_value = True
    a.choose = Mock(side_effect=["continue", "stop"])
    with pytest.raises(NotFound):
        a.locate("x")
    assert a.driver.locate.call_count == 2


@pytest.mark.parametrize("expect", [None, "tab"])
def test_quiet_click_deadline(monkeypatch, expect):
    d = live_stub()
    clock = [0]
    d.click = Mock()
    d.page.wait_for_timeout.side_effect = lambda ms: clock.__setitem__(0, clock[0] + ms)
    monkeypatch.setattr("webrelay.drivers.web.time.monotonic", lambda: clock[0] / 1000)
    assert d.act("x", expect).kind == "none"
    assert (200 <= clock[0] <= 300) if not expect else (2000 <= clock[0] <= 2040)


@pytest.mark.parametrize("target", [0, 1])
def test_second_tab_arrives_while_locating(target):
    d = live_stub()
    opener = live_stub().page
    d._click_opener = opener
    d._host.pages.add(opener)
    tabs = [d.page, live_stub().page]
    tabs[1].opener.return_value = opener
    d._popup_openers[tabs[0]] = (opener, d._click_seq)
    for tab in tabs:
        tab.main_frame.evaluate.return_value = {}
    def find(*args):
        if tabs[1] not in d._popup_openers:
            d._on_page(tabs[1])
            return None, False
        return ("hit" if d.page == tabs[target] else None), False
    d._fast_locate = find
    assert d.locate(Cues(id="x"), timeout=.35) == "hit"
    assert d.page == tabs[target]
    tabs[1-target].close.assert_called_once()


def test_resume_network_error_can_retry():
    from playwright.sync_api import Error
    a = ActionsMixin()
    a.driver = live_stub()
    a.driver.page.url = "https://www.example.test/"
    a.driver.page.goto.side_effect = [Error("network"), None]
    a.choose = Mock(side_effect=["continue", "retry"])
    assert a._login(Start(url=a.driver._start_url))
    assert a.driver.page.goto.call_count == 2
