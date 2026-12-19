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
    a.driver.login_needed.side_effect = [True, False, True]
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
