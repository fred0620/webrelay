"""示範驅動：一個假的 SAP／網頁畫面，不連任何系統。

畫面座標以 960 × 600 為準，前端依實際大小縮放。字典裡標 demo_fail 的元素第一次會找不到，
用來示範出錯與「指給我看」的修復流程。
"""
from __future__ import annotations

import copy

from .. import model
from .base import Driver, ElementNotFound

SCREEN_SIZE = (960, 600)

SCREENS = {
    "SAP": {
        "title": "顯示銷售訂單清單（VA05）",
        "elements": [
            {"name": "交易代碼", "label": "交易代碼", "type": "field", "box": [16, 12, 180, 26]},
            {"name": "執行", "label": "執行 (F8)", "type": "button", "box": [16, 56, 96, 28]},
            {"name": "匯出", "label": "匯出", "type": "button", "box": [120, 56, 96, 28]},
            {"name": "列印", "label": "列印", "type": "button", "box": [328, 56, 96, 28]},
            {"name": "客戶編號", "label": "客戶", "type": "field", "box": [180, 116, 180, 26]},
            {"name": "訂單日期起", "label": "訂單日期", "type": "field", "box": [180, 156, 130, 26]},
            {"name": "訂單日期迄", "label": "至", "type": "field", "box": [350, 156, 130, 26]},
            {"name": "業務人員", "label": "業務人員", "type": "field", "box": [180, 196, 180, 26]},
            {"name": "結果表格", "label": "訂單清單", "type": "table", "box": [16, 244, 928, 300]},
            {"name": "儲存", "label": "儲存", "type": "button", "box": [760, 556, 88, 28]},
        ],
        "rows": [["1001", "4500012345", "2026-12-03", "42,000"],
                 ["1001", "4500012388", "2026-12-08", "61,400"],
                 ["1001", "4500012401", "2026-12-12", "25,000"]],
        "columns": ["客戶", "訂單號碼", "訂單日期", "淨值"],
    },
    "網頁": {
        "title": "供應商入口：報價單",
        "elements": [
            {"name": "報價月份", "label": "報價月份", "type": "field", "box": [40, 120, 200, 32]},
            {"name": "查詢", "label": "查詢", "type": "button", "box": [256, 120, 88, 32]},
            {"name": "報價清單", "label": "報價清單", "type": "table", "box": [40, 180, 880, 320]},
            {"name": "下載", "label": "下載 CSV", "type": "button", "box": [808, 120, 112, 32]},
        ],
        "rows": [["Q-2612-01", "華新電子", "12,800"], ["Q-2612-02", "台亞精密", "9,450"]],
        "columns": ["報價單號", "供應商", "金額"],
    },
}


class MockDriver(Driver):
    def __init__(self, system: str = "SAP"):
        self.system = system if system in SCREENS else "SAP"
        self.values: dict[str, str] = {}
        self.executed = False
        self.overrides: dict[str, list[float]] = {}

    def screen(self) -> dict:
        data = copy.deepcopy(SCREENS[self.system])
        data["size"] = list(SCREEN_SIZE)
        data["system"] = self.system
        data["values"] = dict(self.values)
        data["executed"] = self.executed
        return data

    def open(self, target: str) -> None:
        self.values.clear()
        self.executed = False

    def scan(self) -> list[dict]:
        return copy.deepcopy(SCREENS[self.system]["elements"])

    def locate(self, name: str) -> dict:
        entry = model.load_dictionary().get(name, {})
        if entry.get("demo_fail") and name not in self.overrides:
            raise ElementNotFound(name)
        for element in self.scan():
            if element["name"] == name:
                if name in self.overrides:
                    element = {**element, "box": self.overrides[name]}
                return element
        raise ElementNotFound(name)

    def remember(self, name: str, box: list[float]) -> None:
        """使用者指出正確元素後，這次執行先用新線索。"""
        self.overrides[name] = box

    def input(self, name: str, value: str) -> None:
        self.locate(name)
        self.values[name] = value

    def click(self, name: str) -> None:
        self.locate(name)
        if name in ("執行", "查詢"):
            self.executed = True

    def read(self, name: str) -> dict:
        self.locate(name)
        rows = SCREENS[self.system]["rows"] if self.executed else []
        total = sum(int(r[-1].replace(",", "")) for r in rows)
        return {"筆數": len(rows), "合計": f"{total:,}"}

    def reset(self) -> None:
        self.values.clear()
        self.executed = False
