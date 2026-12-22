"""專用視窗的生命週期。所有 Playwright 呼叫只在引擎工作執行緒執行。"""
from __future__ import annotations

import json
import secrets
from urllib.parse import urlsplit
import os
import shutil
import sys
from contextlib import suppress
from ..downloads import Downloads
from pathlib import Path

from .. import paths
from .login_import import LoginImport
from ..contracts.driver import DriverError


def installed_browsers() -> list[str]:
    """已安裝的瀏覽器，第一個是預設。Chrome 在前：有些公司的政策禁止程式控制 Edge。"""
    names = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}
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
        self.mode = "dedicated"
        self.connection = None
        self.selected = None
        self.tabs = {}
        self.recent = []
        self.settings_file = None
        self.recorders = {}
        self.downloads = Downloads()
        self.login_import = LoginImport()

    def load(self, path):
        self.settings_file = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            browser = data["browser"]
            if browser["channel"] in ("msedge", "chrome") and browser["mode"] in ("attached", "dedicated"):
                self.channel = browser["channel"]
                self.mode = browser["mode"]
            self.recent = [x for x in data.get("recent_hosts", []) if isinstance(x, str)][:20]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return self

    def settings(self):
        installed = installed_browsers()
        channel = self.channel or next(iter(installed), "chrome")
        return {"browser": {"mode": self.mode, "channel": channel}, "recent_hosts": self.recent,
                "installed": installed, "connected": self.context is not None,
                "first": not (self.root / ("edge" if channel == "msedge" else "chrome")).exists()}

    def save(self):
        if self.settings_file:
            data = self.settings()
            existing = {}
            try:
                loaded = json.loads(self.settings_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except (OSError, ValueError):
                pass
            existing["browser"] = data["browser"]
            existing["recent_hosts"] = data["recent_hosts"]
            tmp = self.settings_file.with_suffix(".tmp")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.settings_file)

    def configure(self, body):
        browser = body.get("browser", self.settings()["browser"])
        if not isinstance(browser, dict) or browser.get("mode") not in ("attached", "dedicated"):
            raise DriverError("請選擇瀏覽器模式")
        channel = browser.get("channel")
        if channel not in installed_browsers():
            raise DriverError("請選擇已安裝的瀏覽器")
        if (self.mode, self.channel) != (browser["mode"], channel):
            self.close()
            self.mode, self.channel = browser["mode"], channel
        if body.get("recent_hosts") == []:
            self.recent.clear()
        self.save()
        return self.settings()

    def remember(self, url):
        host = urlsplit(url).hostname
        if host and self.settings_file:
            self.recent = [host] + [x for x in self.recent if x != host][:19]
            self.save()

    def clear(self):
        self.close()
        folder = self.root / ("edge" if self.settings()["browser"]["channel"] == "msedge" else "chrome")
        if folder.exists():
            shutil.rmtree(folder)
        self.recent.clear()
        self.save()
        return self.settings()

    def connect(self, consent=False):
        if self.context is not None:
            self.pump()
        if self.context is None:
            if self.mode == "attached":
                if not consent:
                    raise DriverError("請先回首頁按「變更」，確認授權後重新連線。")
                from playwright.sync_api import sync_playwright
                try:
                    if self._pw is None:
                        self._pw = sync_playwright().start()
                    self.connection = self._pw.chromium.connect_over_cdp(
                        self.channel, no_defaults=True, timeout=30000)
                    self.context = self.connection.contexts[0]
                except Exception:
                    self.close()
                    raise DriverError("無法連線，請確認瀏覽器授權和公司政策，或改用專用視窗。") from None
            else:
                self.context = self._launch()
                self.downloads.bind(self.context)
                for restored in list(self.context.pages):
                    self.track(restored)
            self.context.on("close", self._closed)

    def list_tabs(self):
        self.pump()
        self.tabs.clear()
        items = []
        if self.context is not None:
            for page in self.context.pages:
                try:
                    url = urlsplit(page.url)
                    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
                        continue
                    key = secrets.token_hex(12)
                    original = page.url
                    title = page.title()[:120]
                    if page.url != original:
                        continue
                    self.tabs[key] = (page, original)
                    items.append({"id": key, "title": title, "host": url.hostname})
                except Exception:
                    continue
        return items

    def select(self, key):
        page, url = self.tabs.get(key, (None, None))
        self.tabs.clear()
        if not page or page.is_closed() or page.url != url:
            raise DriverError("分頁已關閉或換頁，請重新選擇")
        self.selected = page
        return page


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
            self.tabs.clear()
            self.selected = None
            self.recorders.clear()

    def fresh_page(self):
        self.selected = None
        self.connect()
        context = self.context
        old = self.pages.copy()
        try:
            page = context.new_page()  # 先開再關，避免關掉最後一個分頁
        except Exception:
            if self.context is context and context.browser and context.browser.is_connected():
                raise
            self._closed(context)
            self.connect()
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
        if self.mode == "dedicated":
            page.on("popup", self.track)

    def pump(self):
        self.downloads.flush()
        self.login_import.expire()
        context = self.context
        if context is None:
            return
        try:
            # 本機往返讓 sync API 處理關閉、對話框和下載事件，不讀取網頁內容。
            for page in ([self.selected] if self.selected else list(self.pages)):
                if not page.is_closed():
                    page.wait_for_timeout(1)
                    break
            else:
                context.wait_for_event("close", timeout=1)
        except Exception:
            if context.browser is None or not context.browser.is_connected():
                self._closed(context)

    def close(self):
        self.downloads.flush()
        self.login_import.discard()
        if self.mode == "attached":
            for tab in list(self.pages):
                with suppress(Exception):
                    tab.close()
            if self.connection:
                with suppress(Exception):
                    self.connection.close()
            self.connection = None
        elif self.context is not None:
            with suppress(Exception):
                self.context.close()
        self.context = self.selected = None
        self.tabs.clear()
        self.recorders.clear()
        self.pages.clear()
        if self._pw is not None:
            with suppress(Exception):
                self._pw.stop()
            self._pw = None
