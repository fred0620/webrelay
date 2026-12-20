"""一次 session 的耗時統計：各類動作做了幾次、共花多久。結束時寫一行到日誌，用來找出慢在哪裡。

只有種類、次數與毫秒，不含網址、元素名稱、值或檔名。
只計算引擎直接呼叫驅動的時間；驅動自己內部的等待算在外層那個動作裡（例如 back 包含回上一頁後的等待）。
"""
from __future__ import annotations

import functools
import time
from typing import Any

# 驅動方法 → 種類。沒列的（capabilities、start_watch、watch_user…）不計：watch_user 的時間就是在等使用者，算在 user。
CATEGORY = {
    "open": "open", "reset": "open", "close": "open",
    "wait_ready": "wait",
    "locate": "locate", "scan": "locate", "similar": "locate", "similar_page": "locate", "table_slot": "locate",
    "act": "act", "input": "act", "click": "act", "key": "act", "back": "act", "close_popup": "act", "scroll_table": "act",
    "special": "act",
    "download": "download",
    "read": "read", "read_table": "read",
    "highlight": "show", "screen_box": "show", "window_box": "show", "page_signature": "show", "screenshot": "show",
}
ORDER = ("open", "wait", "locate", "act", "download", "read", "show", "user")


class Timings:
    def __init__(self) -> None:
        self.count = dict.fromkeys(ORDER, 0)
        self.seconds = dict.fromkeys(ORDER, 0.0)

    def add(self, category: str, seconds: float) -> None:
        self.count[category] += 1
        self.seconds[category] += max(0.0, seconds)

    def summary(self, total: float) -> str:
        """例如 total_ms=5300 open=2/900 wait=10/1200 … other=300。格式是「次數/毫秒」，other 是沒歸類的時間。"""
        parts = [f"{k}={self.count[k]}/{round(self.seconds[k] * 1000)}" for k in ORDER if self.count[k]]
        other = max(0.0, total - sum(self.seconds.values()))
        return " ".join([f"total_ms={round(total * 1000)}", *parts, f"other_ms={round(other * 1000)}"])


class TimedDriver:
    """包住驅動，記下每個動作的耗時；行為與例外完全不變。"""

    def __init__(self, driver: Any, timings: Timings):
        self._driver = driver
        self._timings = timings

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._driver, name)
        category = CATEGORY.get(name)
        if category is None or not callable(value):
            return value

        @functools.wraps(value)
        def timed(*args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            try:
                return value(*args, **kwargs)
            finally:
                self._timings.add(category, time.monotonic() - started)
        return timed
