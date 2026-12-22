"""只供 verify/ 分支：強制使用 WEBRELAY_VERIFY_CHANNEL 指定的瀏覽器，並印出實際用到的版本。"""
import os

from webrelay.drivers import browser

CHANNEL = os.environ["WEBRELAY_VERIFY_CHANNEL"]
_init = browser.BrowserHost.__init__
used = set()


def _forced(self, channel=None, **kw):
    _init(self, channel or CHANNEL, **kw)


browser.BrowserHost.__init__ = _forced


def pytest_runtest_teardown(item):
    collector = getattr(item, "funcargs", {}).get("collector")
    try:
        if collector is not None:
            used.add(collector.page.evaluate("navigator.userAgent.match(/(Edg|Chrome)\\/[\\d.]+/g).join(' ')"))
    except Exception:  # noqa: BLE001
        pass


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"VERIFY channel={CHANNEL} used={sorted(used)}")
