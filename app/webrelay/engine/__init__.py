"""第 2 部分：執行引擎。

Engine 實作 contracts.ports.Engine：開始建立精靈（start_build）或執行（start_run），
同時只允許一個進行中的 session。Session 用有腳本的對話引導使用者，所有 driver 呼叫都在
引擎共用的工作執行緒上（見 session.py 的說明）。

檔案：
- session.py   共用基礎：執行緒、回答佇列、訊息、標記、快照、測試輔助
- pointing.py  「指給我看」與元素命名
- actions.py   做一個步驟的動作與檢查點
- checks.py    檢查規則的比對（純函式）
- build.py     建立精靈
- run.py       執行與修復
- collect.py   0.5.0 建立「網頁抓資料」；cards.py 是它的對話規則
- text.py      對話文字與選項 id
- util.py      小工具（{變數} 展開、步驟走訪、id 產生）

引擎只用 contracts，不 import 驅動、輸出、模型、外殼的實作。
"""
from __future__ import annotations

import time
from concurrent.futures import Future
import queue
import threading
from pathlib import Path
from typing import Literal

from ..contracts.driver import DriverFactory
from ..contracts.model import Flow
from ..contracts.ports import Emit, ExcelOutput, FlowStore
from .actions import ActionsMixin
from .build import BuildMixin
from .collect import CollectSession
from .pointing import PointingMixin
from .run import RunMixin
from .session import SessionBase
from ..downloads import Downloads, DownloadRegistry, downloads_folder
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
                 runs_dir: Path, output_dir: Path, user: str = "", read_rows=None, host=None,
                 collector=None, folders=None, history=None, table_writer=None, result_writer=None):
        self.store = store
        self.drivers = drivers
        self.outputs = outputs
        self.runs_dir = Path(runs_dir)
        self.output_dir = Path(output_dir)
        self.user = user
        self.read_rows = read_rows   # Source → [{欄名: 值}]（Excel 來源；整合層提供）
        # 0.5.0 網頁抓資料，都由整合層提供：驅動 → 收集驅動、流程資料夾、做過的紀錄、兩個 Excel
        self.collector, self.folders, self.history = collector, folders, history
        self.table_writer, self.result_writer = table_writer, result_writer
        self._lock = threading.Lock()
        self._session: Session | None = None
        self.idle_emit = lambda *_: None
        self._host = host
        self.downloads = getattr(host, "downloads", None)
        if not isinstance(self.downloads, Downloads):
            self.downloads = None
        self.files = DownloadRegistry(self.output_dir, self.downloads.directory if self.downloads else downloads_folder())
        if self.downloads:
            self.downloads.progress = self._download_progress
            self.downloads.check_stop = self._check_download_stop
            self.downloads.notify = self._downloaded
            self.downloads.error = self._download_error
        self._jobs = queue.Queue()
        self._worker = None
        self._closing = False
        self._next_pump = 0.0

    def _check_download_stop(self):
        if self._session and not self._session.ended:
            self._session.check_stop()

    def _download_progress(self, text):
        if self._session and not self._session.ended:
            self._session.say(text)
        else:
            self.idle_emit("toast", {"text": text})

    def _download_error(self, reason):
        if self._session and not self._session.ended:
            self._session.say(reason)
        else:
            self.idle_emit("toast", {"text": reason, "tone": "danger"})

    def _downloaded(self, path, manual):
        session = self._session
        try:
            file = {**self.files.register(path), "manual": manual}
        except ValueError as exc:
            self._download_error(str(exc))
            return
        if not session or session.ended:
            self.idle_emit("download", file)
            return
        if self.downloads.run:
            session.download_files.append(file)
            if manual:
                session.outputs.append(path.name)
        session._send("download", file)

    def pump(self):
        if self._host and time.monotonic() >= self._next_pump:
            self._host.pump()
            self._next_pump = time.monotonic() + 0.24

    def _ensure_worker(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, name="webrelay-worker", daemon=True)
            self._worker.start()

    def browser_call(self, operation):
        with self._lock:
            if self._closing or (self._session and not self._session.ended):
                raise RuntimeError(BUSY)
            self._ensure_worker()
            result = Future()
            self._jobs.put((operation, result))
        return result.result()

    def _work(self):
        try:
            while True:
                try:
                    job = self._jobs.get(timeout=0.25 if self._host else None)
                except queue.Empty:
                    self.pump()
                    continue
                if job is None:
                    break
                if isinstance(job, tuple):
                    operation, result = job
                    try:
                        result.set_result(operation(self._host))
                    except Exception as exc:
                        result.set_exception(exc)
                    finally:
                        del operation, result, job
                    continue
                threading.current_thread().name = f"webrelay-{job.id}"
                try:
                    if self._host and hasattr(self._host, "login_import"):
                        self._host.login_import.discard()
                    job._run_thread()
                finally:
                    job._done.set()
                    threading.current_thread().name = "webrelay-worker"
                    del job
        finally:
            if self._host:
                self._host.close()

    def shutdown(self, timeout: float = 15) -> None:
        """工具要結束（側邊欄被關掉）：停止進行中的 session，建立中的自動存草稿，等它關掉驅動（有上限）。"""
        with self._lock:
            if not self._closing:
                self._closing = True
                if self._session and not self._session.ended:
                    self._session.closing = True
                    self._session.stop()
                self._jobs.put(None)
        if self._worker and threading.current_thread() is not self._worker:
            self._worker.join(timeout)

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

    def start_collect(self, emit: Emit) -> CollectSession:
        """0.5.0 建立「網頁抓資料」。"""
        if self.collector is None or self.folders is None:
            raise UserError("這個版本還不能建立網頁抓資料")
        return self._start(lambda: CollectSession(self, emit))

    def start_run(self, emit: Emit, flow_id: str, rows: list[dict[str, str]],
                  mode: Literal["auto", "step"] = "auto") -> Session:
        if mode not in ("auto", "step"):
            raise UserError("跑法只能是全自動或逐步確認")
        flow = self.store.get_flow(flow_id)
        checked = validate_rows(flow, rows)
        return self._start(lambda: Session(self, emit, "run", flow=flow, rows=checked, mode=mode))

    def _start(self, make) -> Session:
        with self._lock:
            if self._closing:
                raise RuntimeError("工具正在關閉")
            if self._session is not None and not self._session.ended:
                raise RuntimeError(BUSY)
            session = make()
            self._session = session
            self._ensure_worker()
            session.start()
        return session

    def _finished(self, session: Session) -> None:
        """session 的工作執行緒結束時呼叫。current() 依 ended 判斷，這裡不用做事。"""


__all__ = ["Engine", "Session", "validate_rows", "BUSY"]
