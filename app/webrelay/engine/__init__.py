"""第 2 部分：執行引擎。

Engine 實作 contracts.ports.Engine：開始建立精靈（start_build）或執行（start_run），
同時只允許一個進行中的 session。Session 用有腳本的對話引導使用者，所有 driver 呼叫都在
session 自己的工作執行緒上（見 session.py 的說明）。

檔案：
- session.py   共用基礎：執行緒、回答佇列、訊息、標記、快照、測試輔助
- pointing.py  「指給我看」與元素命名
- actions.py   做一個步驟的動作與檢查點
- checks.py    檢查規則的比對（純函式）
- build.py     建立精靈
- run.py       執行與修復
- text.py      對話文字與選項 id
- util.py      小工具（{變數} 展開、步驟走訪、id 產生）

引擎只用 contracts，不 import 驅動、輸出、模型、外殼的實作。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Literal

from ..contracts.driver import DriverFactory
from ..contracts.model import Flow
from ..contracts.ports import Emit, ExcelOutput, FlowStore
from .actions import ActionsMixin
from .build import BuildMixin
from .pointing import PointingMixin
from .run import RunMixin
from .session import SessionBase
from .util import find_step, is_date, parse_number, safe_fullmatch
from ..contracts.errors import UserError

BUSY = "已經有一個流程在進行"


class Session(BuildMixin, RunMixin, ActionsMixin, PointingMixin, SessionBase):
    """一次建立或執行。實作 contracts.ports.Session。"""

    def __init__(self, engine: "Engine", emit: Emit, kind: str, flow_id: str | None = None,
                 flow: Flow | None = None, rows: list[dict] | None = None, mode: str = "auto",
                 step_id: str | None = None):
        super().__init__(engine, emit, kind)
        self._flow_id = flow_id
        self._step_id = step_id
        self._run_flow = flow
        self._rows = rows or [{}]
        self._mode = mode
        self.record = None
        self.flow = flow or Flow()
        if kind == "run":
            self.state.mode = mode
            self.state.flow = flow.id
            self.state.flow_name = flow.name

    def _main(self) -> None:
        if self.state.kind == "build":
            self.main_build(self._flow_id, self._step_id)
        else:
            self.main_run(self._run_flow, self._rows, self._mode)

    def _on_stopped(self) -> None:
        self.stopped_run()
        super()._on_stopped()


def validate_rows(flow: Flow, rows: list[dict]) -> list[dict[str, str]]:
    """檢查執行前表單的每一列：必填、格式、下拉選項；補上預設值。不合法丟 ValueError（訊息給人看）。"""
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise UserError("至少要有一列輸入")
    out = []
    for n, row in enumerate(rows, start=1):
        filled = {str(k): "" if v is None else str(v).strip() for k, v in row.items()}
        for var in flow.variables:
            label = var.label or var.name
            value = filled.get(var.name) or (var.default or "")
            if not value:
                if var.required:
                    raise UserError(f"第 {n} 列的「{label}」一定要填")
                filled[var.name] = ""
                continue
            if var.type == "number" and parse_number(value) is None:
                raise UserError(f"第 {n} 列的「{label}」要是數字")
            if var.type == "date" and not is_date(value):
                raise UserError(f"第 {n} 列的「{label}」要是日期，例如 2026-12-16")
            if var.pattern and not safe_fullmatch(var.pattern, value):
                raise UserError(f"第 {n} 列的「{label}」格式不對")
            if var.options and value not in var.options:
                raise UserError(f"第 {n} 列的「{label}」要從清單選")
            filled[var.name] = value
        out.append(filled)
    return out


class Engine:
    """實作 contracts.ports.Engine。"""

    def __init__(self, store: FlowStore, drivers: DriverFactory, outputs: ExcelOutput,
                 runs_dir: Path, output_dir: Path, user: str = "", read_rows=None):
        self.store = store
        self.drivers = drivers
        self.outputs = outputs
        self.runs_dir = Path(runs_dir)
        self.output_dir = Path(output_dir)
        self.user = user
        self.read_rows = read_rows   # Source → [{欄名: 值}]（Excel 來源；整合層提供）
        self._lock = threading.Lock()
        self._session: Session | None = None

    def shutdown(self, timeout: float = 15) -> None:
        """工具要結束（側邊欄被關掉）：停止進行中的 session，建立中的自動存草稿，等它關掉驅動（有上限）。"""
        session = self.current()
        if session is None:
            return
        session.closing = True
        session.stop()
        session._thread.join(timeout)  # noqa: SLF001 同一個套件

    def current(self) -> Session | None:
        with self._lock:
            s = self._session
            return s if s is not None and not s.ended else None

    def start_build(self, emit: Emit, flow_id: str | None = None, step_id: str | None = None) -> Session:
        if step_id is not None:
            if not flow_id:
                raise UserError("重新指定元素要提供流程代號")
            flow = self.store.get_flow(flow_id)
            if find_step(flow.steps, step_id) is None:
                raise UserError("找不到這一步")
        elif flow_id:
            self.store.get_flow(flow_id)          # 找不到丟 KeyError
        return self._start(lambda: Session(self, emit, "build", flow_id=flow_id, step_id=step_id))

    def start_run(self, emit: Emit, flow_id: str, rows: list[dict[str, str]],
                  mode: Literal["auto", "step"] = "auto") -> Session:
        if mode not in ("auto", "step"):
            raise UserError("跑法只能是全自動或逐步確認")
        flow = self.store.get_flow(flow_id)
        checked = validate_rows(flow, rows)
        return self._start(lambda: Session(self, emit, "run", flow=flow, rows=checked, mode=mode))

    def _start(self, make) -> Session:
        with self._lock:
            if self._session is not None and not self._session.ended:
                raise RuntimeError(BUSY)
            session = make()
            self._session = session
        session.start()
        return session

    def _finished(self, session: Session) -> None:
        """session 的工作執行緒結束時呼叫。current() 依 ended 判斷，這裡不用做事。"""


__all__ = ["Engine", "Session", "validate_rows", "BUSY"]
