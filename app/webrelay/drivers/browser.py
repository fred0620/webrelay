"""專用視窗的生命週期。所有 Playwright 呼叫只在引擎工作執行緒執行。"""
from __future__ import annotations

import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path

from .. import paths
from ..contracts.driver import DriverError


def installed_browsers() -> list[str]:
    names = {"msedge": "Microsoft Edge", "chrome": "Google Chrome"}
    found = []
    for channel, name in names.items():
        if sys.platform == "darwin":
            installed = (Path("/Applications") / f"{name}.app/Contents/MacOS" / name).is_file()
        elif sys.platform == "win32":
            folder = "Microsoft/Edge" if channel == "msedge" else "Google/Chrome"
            installed = any((Path(os.environ[k]) / folder / "Application" / f"{channel}.exe").is_file()
                            for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(k))
        else:
            installed = shutil.which("microsoft-edge" if channel == "msedge" else "google-chrome")
        if installed:
            found.append(channel)
    return found


class BrowserHost:
    def __init__(self, channel=None, *, root=None, headless=False, browser=None):
        if channel not in (None, "msedge", "chrome"):
            raise DriverError("請選擇 Edge 或 Chrome")
        self.channel = channel
        self.root = root or paths.BROWSER
        self._temporary = headless and root is None
        self.headless = headless
        self.browser = browser
        self.context = self._pw = None
        self.pages = set()

    def _launch(self):
        from playwright.sync_api import sync_playwright

        if self.browser is not None and not isinstance(self.browser, (str, os.PathLike)):
            return self.browser.new_context(accept_downloads=True)
        executable = os.getenv("WEBRELAY_BROWSER") or self.browser
        if not self.channel:
            self.channel = next(iter(installed_browsers()), "chrome" if executable else None)
        if not self.channel:
            raise DriverError("找不到瀏覽器，請先安裝 Edge 或 Chrome")
        name = "edge" if self.channel == "msedge" else "chrome"
        options = {"executable_path": str(executable)} if executable else {"channel": self.channel}
        try:
            if self._pw is None:
                self._pw = sync_playwright().start()
            return self._pw.chromium.launch_persistent_context(
                "" if self._temporary else self.root / name, headless=self.headless, accept_downloads=True,
                no_viewport=not self.headless, args=["--restore-last-session"], **options)
        except Exception:
            raise DriverError(f"無法開啟 {name.title()} 專用視窗。請確認已安裝，並關閉其他使用同一份登入資料的 WebRelay。") from None

    def _closed(self, context):
        if context is self.context:
            self.context = None
            self.pages.clear()

    def fresh_page(self):
        if self.context is not None:
            self.pump()
        if self.context is None:
            self.context = self._launch()
            self.context.on("close", self._closed)
            initial = self.context.pages
            if len(initial) == 1 and initial[0].url == "about:blank":
                self.track(initial[0])
        context = self.context
        old = self.pages.copy()
        try:
            page = context.new_page()  # 先開再關，避免關掉最後一個分頁
        except Exception:
            if self.context is context and context.browser and context.browser.is_connected():
                raise
            self._closed(context)
            self.context = self._launch()
            self.context.on("close", self._closed)
            page = self.context.new_page()
            old.clear()
        self.track(page)
        for previous in old:
            if not previous.is_closed():
                previous.close()
        return page

    def track(self, page):
        if page in self.pages or page.is_closed():
            return
        self.pages.add(page)
        page.on("close", self.pages.discard)
        page.on("popup", self.track)

    def pump(self):
        context = self.context
        if context is None:
            return
        try:
            # 本機往返讓 sync API 處理關閉、對話框和下載事件，不讀取網頁內容。
            for page in context.pages:
                if not page.is_closed():
                    page.wait_for_timeout(1)
                    break
            else:
                context.wait_for_event("close", timeout=1)
        except Exception:
            if context.browser is None or not context.browser.is_connected():
                self._closed(context)

    def close(self):
        if self.context is not None:
            with suppress(Exception):
                self.context.close()
        self.context = None
        self.pages.clear()
        if self._pw is not None:
            with suppress(Exception):
                self._pw.stop()
            self._pw = None
