"""退回瀏覽器的外殼：開不了桌面視窗時，用預設瀏覽器開側邊欄頁面。

沒有置頂、透明、穿透，也沒有全域 Esc（前端在自己的頁面聽 Esc）。set_view 只記住狀態，
前端照 /api/shell 的 available=False 決定覆蓋模式怎麼顯示。
"""
from __future__ import annotations

import threading
import webbrowser
from typing import Callable, Literal

from ..logs import log
from ..contracts.errors import UserError

View = Literal["sidebar", "overlay"]


class BrowserShell:
    available = False

    def __init__(self, reason: str = "fallback", open_browser: bool = True):
        self.reason = reason              # 為什麼退回瀏覽器（代號，給 doctor 與日誌）
        self.open_browser = open_browser
        self._view: View = "sidebar"
        self._done = threading.Event()
        self._escape_callback: Callable[[], None] | None = None

    def start(self, url: str) -> None:
        """用預設瀏覽器開網址，然後等到 quit() 被呼叫。"""
        self._done.clear()
        log.info("外殼：啟動 code=browser reason=%s", self.reason)
        if self.open_browser:
            try:
                webbrowser.open(url)
            except Exception:
                log.warning("外殼：無法開啟瀏覽器 code=browser_open_failed")
        self._done.wait()

    def set_view(self, view: View) -> None:
        if view not in ("sidebar", "overlay"):
            raise UserError("外觀只能是側邊欄或覆蓋")
        self._view = view

    def view(self) -> View:
        return self._view

    def set_sidebar_width(self, width: float) -> None:
        """瀏覽器模式沒有側邊欄視窗，頁面自己變寬，這裡不用做事。"""

    def set_marks(self, marks: list[dict]) -> None:
        """瀏覽器模式沒有標記層。"""

    def show_toast(self) -> None:
        """瀏覽器模式的 Toast 畫在頁面裡。"""

    def set_compact(self, compact: bool) -> None:
        """瀏覽器模式的浮動卡片在頁面裡，不用調整視窗。"""

    def info(self) -> dict:
        return {
            "available": False,
            "platform": "browser",
            "view": self._view,
            "clickthrough": False,
            "scale": 1.0,
            "screen": [0, 0, 0, 0],
            "work_area": [0, 0, 0, 0],
            "sidebar": [0, 0, 0, 0],
            "escape": "window",
            "reason": self.reason,
        }

    def on_escape_twice(self, callback: Callable[[], None]) -> None:
        """沒有全域掛鉤：記住就好，前端在頁面裡聽 Esc 後呼叫停止 API。"""
        self._escape_callback = callback

    def quit(self) -> None:
        self._done.set()
