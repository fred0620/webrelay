"""畫面測試的小工具。"""
from __future__ import annotations

import time


def wait_until(check, timeout: float = 5.0, message: str = "條件一直沒有成立"):
    """等 Python 這邊的狀態（例如假伺服器收到的回答）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError(message)
