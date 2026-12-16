"""流程與步驟的代號。

流程 id 當作檔名（workspace/flows/<id>.json），只用小寫英數與連字號，最長 64 字。
英文名稱轉成 slug（"Order Report" → order-report）；名稱含中文等非英文字時用建立時間
flow-YYYYMMDD-HHMM。重複時加 -2、-3…。

步驟 id 是 s1、s2…，取目前用過的最大號碼加一（含迴圈裡的步驟），刪掉的號碼不再重用，
避免執行紀錄或待審更新指到別的步驟。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable

from ..contracts.model import Flow, Step

FLOW_ID = re.compile(r"^[a-z0-9-]{1,64}$")
MAX_ID = 64
# Windows 不允許當檔名的保留名稱（不分大小寫，含副檔名也不行）
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_STEP_ID = re.compile(r"^s(\d+)$")


def is_reserved(name: str) -> bool:
    return name.lower() in RESERVED


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:MAX_ID].rstrip("-")


def new_flow_id(name: str, existing: Iterable[str] = (), now: datetime | None = None) -> str:
    """由流程名稱產生不重複的流程 id。"""
    taken = set(existing)
    ascii_only = all(ord(c) < 128 for c in name)
    base = _slug(name) if ascii_only else ""
    if not base:
        base = (now or datetime.now()).strftime("flow-%Y%m%d-%H%M")
    elif is_reserved(base):
        base = f"flow-{base}"
    if base not in taken:
        return base
    n = 2
    while True:
        suffix = f"-{n}"
        candidate = base[:MAX_ID - len(suffix)].rstrip("-") + suffix
        if candidate not in taken:
            return candidate
        n += 1


def walk_steps(steps: list[Step]) -> Iterable[Step]:
    """依序走過全部步驟，迴圈裡的步驟緊接在迴圈後面。"""
    for step in steps:
        yield step
        yield from walk_steps(step.steps)


def new_step_id(flow: Flow) -> str:
    """下一個沒用過的步驟 id（s 加上目前最大號碼加一）。"""
    used = {s.id for s in walk_steps(flow.steps)}
    numbers = [int(m.group(1)) for sid in used if (m := _STEP_ID.match(sid))]
    n = max(numbers, default=0) + 1
    while f"s{n}" in used:  # 理論上不會發生，保險
        n += 1
    return f"s{n}"
