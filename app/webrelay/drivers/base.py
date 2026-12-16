"""驅動介面：所有驅動共同的動作。只有單一系統才有的動作（例如 SAP 的 ALV 匯出）做成該驅動的專屬方法。"""
from __future__ import annotations

from abc import ABC, abstractmethod


class ElementNotFound(Exception):
    """找不到元素。引擎會停下來，讓使用者「指給我看」或重跑。"""

    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


class Driver(ABC):
    system: str = ""

    @abstractmethod
    def open(self, target: str) -> None:
        """網頁：開網址並等渲染完成。SAP：/n + 交易代碼。"""

    @abstractmethod
    def scan(self) -> list[dict]:
        """列出畫面上所有可操作的元素：name、label、type、box（x, y, w, h）。"""

    @abstractmethod
    def locate(self, name: str) -> dict:
        """依字典的線索找元素（ID → 標籤文字 → 類型 → 相對位置），回傳含 box 的元素。"""

    @abstractmethod
    def input(self, name: str, value: str) -> None: ...

    @abstractmethod
    def click(self, name: str) -> None: ...

    @abstractmethod
    def read(self, name: str) -> dict:
        """讀值。表格回傳筆數、合計等，給檢查點比對。"""

    @abstractmethod
    def reset(self) -> None:
        """重開到乾淨狀態：網頁開新的 browser context；SAP 用 /n 重進或開新 session。"""

    def element_at(self, x: float, y: float) -> dict | None:
        """「指給我看」：使用者在畫面上點的位置對應到哪個元素。"""
        for element in self.scan():
            bx, by, bw, bh = element["box"]
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return element
        return None
