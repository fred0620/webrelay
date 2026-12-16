"""流程模型與元素字典：存成 JSON，是唯一的真相。流程圖、執行前表單都由它產生。

拆分原則（依「多久變一次」）：
- 元素字典 dictionary.json：介面改版才會動。改一筆，所有流程一起修好。
- 流程 flows/<id>.json：步驟只引用字典裡的名稱，不直接寫元件 ID。
- 輸入：每次執行不同的值，不存進流程。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .. import paths

FLOW_ID = re.compile(r"^[a-z0-9][a-z0-9\-]{0,63}$")
ACTIONS = {"open", "input", "click", "read", "check", "manual", "final", "export"}
MODES = {"auto", "manual", "confirm"}
VARIABLE = re.compile(r"\{([^{}]{1,40})\}")


class FlowError(ValueError):
    """流程格式不正確，訊息會顯示給使用者。"""


def _flow_path(flow_id: str) -> Path:
    if not FLOW_ID.fullmatch(flow_id or ""):
        raise FlowError("流程代號不正確")
    return paths.FLOWS / f"{flow_id}.json"


def list_flows() -> list[dict]:
    items = []
    for file in sorted(paths.FLOWS.glob("*.json")):
        try:
            flow = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        items.append({
            "id": flow.get("id", file.stem),
            "name": flow.get("name", file.stem),
            "system": flow.get("system", ""),
            "steps": len(flow.get("steps", [])),
            "updated_by": flow.get("updated_by", ""),
            "last_run": flow.get("last_run"),
        })
    return items


def get_flow(flow_id: str) -> dict:
    path = _flow_path(flow_id)
    if not path.exists():
        raise FlowError("找不到這個流程")
    return json.loads(path.read_text(encoding="utf-8"))


def validate(flow: dict) -> dict:
    if not isinstance(flow, dict):
        raise FlowError("流程格式不正確")
    _flow_path(str(flow.get("id", "")))
    if not str(flow.get("name", "")).strip():
        raise FlowError("流程需要名稱")
    steps = flow.get("steps")
    if not isinstance(steps, list) or not steps:
        raise FlowError("流程至少要有一個步驟")
    for index, step in enumerate(steps, 1):
        if step.get("action") not in ACTIONS:
            raise FlowError(f"第 {index} 步的動作不正確")
        if step.get("mode", "auto") not in MODES:
            raise FlowError(f"第 {index} 步的模式不正確")
    return flow


def save_flow(flow: dict) -> dict:
    validate(flow)
    path = _flow_path(flow["id"])
    paths.FLOWS.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(flow, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    return flow


def variables(flow: dict) -> list[dict]:
    """流程用到的變數，變成執行前表單。沒有在 variables 定義的也補上。"""
    defined = {v["name"]: dict(v) for v in flow.get("variables", []) if v.get("name")}
    for step in flow.get("steps", []):
        for name in VARIABLE.findall(str(step.get("value", ""))):
            defined.setdefault(name, {"name": name, "label": name})
    return list(defined.values())


def fill(value: str, inputs: dict) -> str:
    return VARIABLE.sub(lambda m: str(inputs.get(m.group(1), m.group(0))), str(value or ""))


def load_dictionary() -> dict:
    if not paths.DICTIONARY.exists():
        return {}
    return json.loads(paths.DICTIONARY.read_text(encoding="utf-8"))


def propose_update(name: str, clue: dict) -> None:
    """「指給我看」後的新線索先標成待審核，開發者確認後才讓大家共用。"""
    data = load_dictionary()
    entry = data.setdefault(name, {"label": name})
    entry["pending"] = clue
    entry.pop("demo_fail", None)
    temp = paths.DICTIONARY.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(paths.DICTIONARY)


def usage() -> dict[str, list[str]]:
    """每個字典元素被哪些流程使用。"""
    used: dict[str, list[str]] = {}
    for item in list_flows():
        flow = get_flow(item["id"])
        for step in flow.get("steps", []):
            if step.get("element"):
                names = used.setdefault(step["element"], [])
                if flow["name"] not in names:
                    names.append(flow["name"])
    return used
