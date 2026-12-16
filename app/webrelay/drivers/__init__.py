"""驅動層：真正操作介面的工具。每個驅動實作 base.Driver，上層的流程與引擎不用改。

- mock.py：示範畫面，不碰任何真的系統，給介面開發與測試用。
- 之後加 sap.py（pywin32 + SAP GUI Scripting）與 web.py（Playwright）。
"""
from __future__ import annotations

from .base import Driver, ElementNotFound
from .mock import MockDriver


def get_driver(system: str) -> Driver:
    # 第一版只有示範驅動；真的驅動做好後依 system 選擇
    return MockDriver(system)


__all__ = ["Driver", "ElementNotFound", "MockDriver", "get_driver"]
