"""驅動工廠：依系統種類建立驅動。引擎只透過這裡拿驅動，不直接 import 各驅動。

- "web"：網頁驅動（Playwright，drivers/web.py）。
- "sap"：SAP 驅動（drivers/sap.py，第 4 部分）；延遲 import，這台電腦不能用（例如沒有 pywin32）時丟 DriverError。
"""
from __future__ import annotations

from typing import Any

from ..contracts.driver import Driver, DriverError


def make_driver(system: str, **options: Any) -> Driver:
    if system == "web":
        from .web import WebDriver
        return WebDriver(**options)
    if system == "sap":
        try:
            from .sap import SapDriver
        except (ImportError, OSError):
            raise DriverError("這台電腦不能使用 SAP 驅動") from None
        return SapDriver(**options)
    raise DriverError("不支援這種系統")
