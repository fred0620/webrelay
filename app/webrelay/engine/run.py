"""執行與修復（spec 第 5、6、12 節）。

- 沒有 loop、多列輸入：每列跑一次；第 2 列起從最近的安全點開始（先 reset）。
- 有 loop（rows 資料迴圈／elements 元素迴圈）：迴圈外步驟做一次，迴圈內對每一列或每個項目各做一次；
  元素迴圈每輪結束依 back 設定（auto：上一頁 → 比對 Anchor → 不符就重跑回起點頁）回起點。
- 重跑（Gemini P0-4、spec 12.2）：reset → 依序自動重跑迴圈前步驟 → 只重跑「目前這一列／項目」
  在目標之前的步驟 → 切逐步模式停在目標；已完成的列或項目不再重做；保留迴圈前 saved 值。
"""
from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import datetime

from ..contracts.batch import GROUP_FIELD
from ..contracts.driver import Ambiguous, DriverError, DriverTimeout, NotFound
from ..contracts.messages import Option
from ..contracts.model import Anchor, Flow, ITEM, RunRecord, Start, Step
from ..logs import log
from ..rules import describe, offer
from . import text as T
from .util import Stopped, anchor_matches, now_iso, placeholders, step_number, step_states, walk

# 驅動與 Excel 輸出可能丟的錯誤：都當成「這一步做不下去」交給人處理，不讓工作執行緒當掉
RECOVERABLE = (DriverError, LookupError, OSError, NotImplementedError, ValueError, RuntimeError)
HUMAN_MESSAGE = (DriverError, LookupError, NotImplementedError, ValueError, RuntimeError)


class RunFailed(Exception):
    """流程照規則停下來（檢查點 on_fail=stop）。"""


def _depends(step: Step, names: set[str]) -> bool:
    if step.value and step.value.kind in ("var", "column"):
        return True
    texts = [step.args.get("filename"), step.output.filename if step.output else None]
    if step.check:
        texts += [r.value for r in step.check.rules]
    return any(set(placeholders(t)) & names for t in texts if isinstance(t, str))


def human_detail(exc: Exception) -> str:
    """給人看的錯誤說明：驅動與輸出的訊息本來就是給人看的；其他（含 KeyError、OSError）一般化。"""
    if isinstance(exc, KeyError) or not isinstance(exc, HUMAN_MESSAGE) or not str(exc):
        return "發生錯誤"
    return str(exc)


def error_reason(exc: Exception) -> str:
    if isinstance(exc, NotFound):
        return "not_found"
    if isinstance(exc, Ambiguous):
        return "ambiguous"
    if isinstance(exc, DriverTimeout):
        return "timeout"
    return "error"


class RunMixin:
    def setup_run(self, flow: Flow, rows: list[dict], mode: str) -> None:
        self.flow = flow
        self.rows = rows or [{}]
        self.mode = mode
        self.saved: dict = {}
        self.outputs: list[str] = []
        self.overrides: dict = {}
        self.drifts: list = []
        self.clear_confirmed: dict = {}
        self.flow_changed = False
        self.status: dict[str, str] = {}
        self.table_offset = 0
        self.table_btn_done: set[tuple[int, str]] = set()
        self._table_row_index = 0
        self.current_item = None
        self._row: int | None = -1
        self._progress = None
        self.row_flags: dict[int, str] = {}   # 第幾列／項目（0 起）→ skipped／check_failed；沒有就是 done
        self._done_rows_count: int = len(self.rows)
        self._completed_rows: dict[int, set[int]] = {}
        self._completed_items: dict[int, set[str]] = {}
        self._saved_before_loop: dict[int, dict] = {}
        when = datetime.now()
        self.record = RunRecord(id=f"{when:%Y%m%d-%H%M%S}-{flow.id}", flow=flow.id, kind="run", mode=mode,
                                status="running", started_at=now_iso(), rows=len(self.rows))

    def emit_steps(self) -> None:
        with self._lock:
            self.steps = step_states(self.flow, self.status)
            self._send("steps", [s.to_dict() for s in self.steps])

    def set_status(self, step_id: str, status: str) -> None:
        self.status[step_id] = status
        if status == "skipped" and self._row not in (-1, None):
            self.row_flags.setdefault(self._row, "skipped")
        self.emit_steps()

    def _mark_flag(self, row_idx: int | None, flag: str) -> None:
        if row_idx is not None and row_idx >= 0:
            self.row_flags.setdefault(row_idx, flag)

    # ---------- 入口 ----------
    def main_run(self, flow: Flow, rows: list[dict], mode: str) -> None:
        self.setup_run(flow, rows, mode)
        self.download_files = []
        if getattr(self.engine, "downloads", None):
            self.engine.downloads.set_run(self.engine.output_dir)
        started = time.monotonic()
        self.set_state(kind="run", flow=flow.id, flow_name=flow.name, mode=mode, status="running",
                       rows=len(self.rows), row=1, current=None, view="overlay")
        self._send("view", {"view": "overlay"})   # 開始執行（含試跑）切到覆蓋（Gemini #3）
        self.emit_steps()
        self.engine.store.save_run(self.record)
        log.info("開始執行 session=%s flow=%s rows=%d mode=%s", self.id, flow.id, len(self.rows), mode)
        if self.driver is None:
            self.driver = self.make_driver(flow.system)
        try:
            self.run_plan()
        except RunFailed:
            self.set_marks([])
            self.record.status = "failed"
            self.record.ended_at = now_iso()
            self.engine.store.save_run(self.record)
            self.set_state(status="failed")
            log.info("執行停在檢查點 session=%s flow=%s secs=%.1f", self.id, flow.id, time.monotonic() - started)
            return
        if getattr(self.engine, "downloads", None):
            self.engine.downloads.wait_pending()
            self.engine.downloads.set_run(None)
        self.finish_run()
        log.info("執行完成 session=%s flow=%s rows=%d outputs=%d secs=%.1f", self.id, flow.id,
                 self._done_rows_count, len(self.outputs), time.monotonic() - started)

    def crashed_run(self) -> None:
        """意外錯誤結束時，執行紀錄寫成失敗，首頁才不會一直顯示「執行中」。"""
        if getattr(self, "record", None) is not None and self.record.status == "running":
            self.record.status = "failed"
            self.record.error = "預期之外的錯誤"
            self.record.ended_at = now_iso()
            self.engine.store.save_run(self.record)

    def stopped_run(self) -> None:
        if getattr(self, "record", None) is not None and self.record.status == "running":
            self.record.status = "stopped"
            self.record.ended_at = now_iso()
            self.engine.store.save_run(self.record)

    # ---------- 單步執行與進度 ----------
    def _show_progress(self, step: Step, row_pos: tuple[int, int] | None, *, is_item: bool = False) -> None:
        if row_pos and row_pos[1] > 1:
            row, rows = row_pos[0] + 1, row_pos[1]
            fmt = T.PROGRESS_ITEM if is_item else T.PROGRESS
            text = fmt.format(row=row, rows=rows, title=step.title)
        else:
            row = (row_pos[0] + 1) if row_pos else 1
            rows = row_pos[1] if row_pos else 1
            text = T.PROGRESS_ONE.format(title=step.title)
        payload = {"step": step.id, "row": row, "rows": rows}
        if self._progress is None:
            self._progress = self.post("progress", text, step=step.id, payload=payload)
        else:
            self._progress.text, self._progress.step, self._progress.payload = text, step.id, payload
            self.update(self._progress)

    def ask_self(self, step: Step) -> None:
        """請使用者自己做這一步。先收掉畫面上的框，不留過時的標記。"""
        self.set_marks([])
        self.choose(T.ASK_SELF.format(title=step.title), T.MANUAL_OPTIONS, step=step.id)

    def _run_step_once(self, step: Step, values: dict, mode: str, row_pos: tuple[int, int] | None,
                       *, is_item: bool = False) -> str:
        self.set_state(current=step.id)
        self.set_status(step.id, "running")
        self._show_progress(step, row_pos, is_item=is_item)
        # 上一步的框已經過時（可能換頁了）。游標留著，下一個元素才有移動的起點。
        manual = step.action == "manual" or step.mode == "manual"
        self.set_marks([] if manual else [m for m in self.marks if m.kind == "cursor"])
        if manual:
            self.set_status(step.id, "waiting")
            reply = self.choose(T.ASK_MANUAL_STEP.format(text=step.text or step.title),
                                [T.opt(T.DONE, "我做完了", "primary"), T.opt(T.STOP, "停止", "danger")], step=step.id)
            if reply == T.STOP:
                raise Stopped()
            self.set_status(step.id, "done")
            return "done"
        match = None
        if step.element and step.action != "check":
            match = self.find(step, mode, values)
            if match is None:
                self.set_status(step.id, "skipped")
                return "skipped"
        if step.saves_data:
            self.set_status(step.id, "waiting")
            if match:
                self._highlight(match.element, True)
            reply = self.choose(T.ASK_SAVES.format(title=step.title), T.SAVES_OPTIONS, step=step.id)
            if match:
                self._highlight(match.element, False)
            if reply == T.STOP:
                raise Stopped()
            self.set_status(step.id, "done")
            return "done"
        if mode == "step" or step.mode == "confirm":
            self.set_status(step.id, "waiting")
            reply = self.choose(T.ASK_DO.format(title=step.title), T.DO_OPTIONS, step=step.id)
            if reply == T.SKIP:
                self.set_status(step.id, "skipped")
                return "skipped"
            if reply == T.SELF:
                self.ask_self(step)
                self.set_status(step.id, "done")
                return "done"
            self.set_status(step.id, "running")
        outcome = self.do_action(step, match, values, mode)
        self.unlight()
        if outcome == "skipped":
            self.set_status(step.id, "skipped")
            return "skipped"
        if outcome == "done" and (step.check or step.action == "check"):
            if not self.run_check(step, values):
                if step.check.on_fail == "stop":
                    self.set_status(step.id, "failed")
                    self.say(T.CHECK_STOPPED, step=step.id)
                    raise RunFailed()
                reply = self.choose(T.CHECK_FAILED, T.CHECK_FAIL_OPTIONS, step=step.id)
                if reply == T.STOP:
                    raise Stopped()
                if reply == T.RERUN:
                    self.set_status(step.id, "failed")
                    return "rerun_row"
                self._mark_flag(self._row if self._row not in (-1, None) else 0, "check_failed")
        self.set_status(step.id, outcome)
        return outcome

    def _run_step_with_retries(self, step: Step, values: dict, mode: str, row_pos: tuple[int, int] | None,
                               *, is_item: bool = False) -> str:
        retries = max(0, int((step.args or {}).get("retries", 0) or 0))
        for attempt in range(retries + 1):
            try:
                return self._run_step_once(step, values, mode, row_pos, is_item=is_item)
            except RECOVERABLE:
                if attempt >= retries:
                    raise
                self.check_stop()
                time.sleep(0.3)

    # ---------- 執行主控 ----------
    def run_plan(self) -> None:
        has_loop = any(s.action == "loop" for s in self.flow.steps)
        if not has_loop:
            self._run_flat()
        else:
            self._run_with_loops()

    def _all_step_ids(self) -> set[str]:
        return {s.id for s, _ in walk(self.flow.steps) if s.id}

    def _resolve_target_step_id(self, step_id: str) -> str:
        for s, _ in walk(self.flow.steps):
            if s.id == step_id and s.action == "loop" and s.steps:
                return s.steps[0].id
        return step_id

    def _reset_and_mark_open(self) -> int:
        self.reset_start(self.flow.start)
        self.saved.clear()
        self.last_file = None
        self.table_offset = 0
        self.table_btn_done.clear()
        self._table_row_index = 0
        if self.flow.steps and self.flow.steps[0].action == "open":
            self.status[self.flow.steps[0].id] = "done"
            return 1
        return 0

    def _clear_status_from(self, target_id: str) -> None:
        clearing = False
        for s, _ in walk(self.flow.steps):
            if s.id == target_id:
                clearing = True
            if clearing:
                self.status[s.id] = "pending"

    # ---------- 無迴圈流程（整支對每列跑） ----------
    def _run_flat(self) -> None:
        rows = self.rows
        names = set().union(*(r.keys() for r in rows)) | {v.name for v in self.flow.variables}
        first_dep = next((idx for idx, s in enumerate(self.flow.steps) if _depends(s, names)), len(self.flow.steps))
        safe = [idx for idx, s in enumerate(self.flow.steps) if s.safe_point and idx <= first_dep]
        again_from = safe[-1] if safe else 0

        for r, row_vals in enumerate(rows):
            self.check_stop()
            self._row = r
            self.last_file = None
            self.saved.clear()
            self._progress = None
            self.set_state(row=r + 1, rows=len(rows))
            if r == 0:
                start_j = 0
            else:
                self.reset_start(self.flow.start)
                self.table_offset = 0
                self.table_btn_done.clear()
                self._table_row_index = 0
                for s in self.flow.steps[again_from:]:
                    self.status[s.id] = "pending"
                self.emit_steps()
                start_j = again_from
                if self.flow.steps[start_j].action == "open":
                    self.status[self.flow.steps[start_j].id] = "done"
                    self.emit_steps()
                    start_j += 1
            j = start_j
            replay_until: int | None = None
            while j < len(self.flow.steps):
                self.check_stop()
                step = self.flow.steps[j]
                eff_mode = self.mode
                if replay_until is not None:
                    if j < replay_until:
                        eff_mode = "auto"
                    else:
                        replay_until = None
                try:
                    outcome = self._run_step_with_retries(step, row_vals, eff_mode, (r, len(rows)))
                except RECOVERABLE as exc:
                    j, replay_until = self._repair_flat(j, exc, r, len(rows))
                    continue
                if outcome == "rerun_row":
                    target_id = self.flow.steps[0].id if self.flow.steps else step.id
                    self._clear_status_from(target_id)
                    start_j = self._safe_reset(step)
                    if start_j is None:
                        j += 1
                        continue
                    j = start_j
                    replay_until = 0
                    self.emit_steps()
                    continue
                j += 1
            if len(rows) > 1:
                self.toast(T.ROW_DONE.format(row=r + 1))

    def _repair_flat(self, j: int, exc: Exception, r: int, total: int) -> tuple[int, int | None]:
        step = self.flow.steps[j]
        step_ids = self._all_step_ids()
        while True:
            ans = self._ask_repair_question(step, exc, step_ids)
            if ans.option == T.STOP:
                raise Stopped()
            if ans.option == T.RETRY:
                self._resume(self.mode)
                return j, None
            if ans.option == T.SKIP:
                self.set_status(step.id, "skipped")
                self._resume(self.mode)
                return j + 1, None
            if ans.option == T.SELF:
                self.ask_self(step)
                self.set_status(step.id, "done")
                self._resume("step")
                return j + 1, None
            if ans.option == T.POINT and self._repoint(step):
                self._resume("step")
                return j, None
            if ans.option in (T.RERUN, T.RERUN_TO):
                target_id = step.id if ans.option == T.RERUN else self._resolve_target_step_id(ans.values["step"])
                target_j = next((idx for idx, s in enumerate(self.flow.steps) if s.id == target_id), j)
                try:
                    start_j = self._reset_and_mark_open()
                except RECOVERABLE as again:
                    log.info("重開失敗 session=%s err=%s", self.id, type(again).__name__)
                    self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=step.id)
                    continue
                self._clear_status_from(target_id)
                self._row = r
                self.mode = "step"
                self.set_state(status="running", mode="step")
                self.emit_steps()
                log.info("重跑 session=%s row=%d to=%s", self.id, r + 1, target_id)
                return max(start_j, 0) if target_j > 0 else target_j, target_j

    # ---------- 含迴圈流程（rows / elements） ----------
    def _at_anchor(self, anchor: Anchor | None) -> bool:
        if anchor is None:
            return True
        try:
            sig = self.driver.page_signature()
        except Exception:
            return False
        if not anchor_matches(anchor, sig):
            return False
        if anchor.marker:
            try:
                self.locate_item_anchor(anchor.marker, timeout=2)
            except DriverError:
                return False
        return True

    def _scan_loop_items(self, loop: Step) -> list[tuple[str, str, object]]:
        timeout = float((loop.args or {}).get("timeout", 10))
        saved = (loop.args or {}).get("set")
        if saved:
            return self._numbered(self.driver.items_in_set(saved, timeout))
        anchor_el = self.locate_item_anchor(loop.item, timeout=timeout)
        items = []
        if (loop.args or {}).get("scope") == "page" and hasattr(self.driver, "similar_page"):
            items = self.driver.similar_page(anchor_el.ref)
        if not items and any(s.value and s.value.kind == "item" and s.value.column for s in loop.steps):
            items = self.driver.items_with_fields(anchor_el.ref)
        return self._numbered(items or self.driver.similar(anchor_el.ref))

    def left_out(self) -> list[str]:
        """清單裡沒有列進來的，照原因各說一句。"""
        return [T.SET_LEFT[k].format(n=n) for k, n in self.driver.items_left.items() if n]

    @staticmethod
    def _numbered(items) -> list[tuple[str, str, object]]:
        counts: dict[str, int] = {}
        out = []
        for idx, el in enumerate(items, start=1):
            base_label = (el.label or el.cues.text or f"項目 {idx}").strip()
            n = counts.get(base_label, 0) + 1
            counts[base_label] = n
            key = base_label if n == 1 else f"{base_label} ({n})"
            out.append((key, key, el))
        return out

    def _reopen_start(self, loop: Step) -> Start:
        if loop.anchor and loop.anchor.url:
            return Start.from_dict({**self.flow.start.to_dict(), "url": loop.anchor.url})
        if loop.anchor and loop.anchor.tcode:
            return Start.from_dict({**self.flow.start.to_dict(), "tcode": loop.anchor.tcode})
        return self.flow.start

    def _safe_reset(self, step: Step) -> int | None:
        step_ids = self._all_step_ids()
        while True:
            try:
                return self._reset_and_mark_open()
            except RECOVERABLE as exc:
                log.info("重開失敗 session=%s err=%s", self.id, type(exc).__name__)
                self.say(T.RESET_FAILED.format(detail=human_detail(exc)), step=step.id)
                ans = self._ask_repair_question(step, exc, step_ids)
                if ans.option == T.STOP:
                    raise Stopped()
                if ans.option == T.SKIP:
                    self._resume(self.mode)
                    return None
                if ans.option == T.SELF:
                    self.ask_self(step)
                    self._resume("step")
                    return 0
                self._resume("step" if ans.option in (T.RERUN, T.RERUN_TO, T.POINT) else self.mode)

    def _replay_range(self, start_top: int, end_top: int, base: dict) -> int | None:
        """依序自動重跑 [start_top, end_top) 之間非迴圈的頂層步驟；出錯時進入修復。"""
        k = start_top
        while k < end_top:
            self.check_stop()
            s = self.flow.steps[k]
            if s.action == "loop":
                k += 1
                continue
            try:
                outcome = self._run_step_with_retries(s, base, "auto", None)
                if outcome == "rerun_row":
                    self._clear_status_from(self.flow.steps[0].id if self.flow.steps else s.id)
                    next_start = self._safe_reset(s)
                    if next_start is None:
                        k += 1
                        continue
                    self.emit_steps()
                    k = next_start
                    continue
                k += 1
            except RECOVERABLE as exc:
                kind, next_top = self._repair_top_step(k, exc, base)
                if kind == "jump":
                    if next_top < end_top:
                        k = next_top
                        continue
                    return next_top
                if kind == "advance":
                    k += 1
        return None

    def _replay_pre_loop(self, top_i: int, base: dict) -> int | None:
        """reset 回起點後依序自動重跑迴圈前的步驟（top_i 之前）。若使用者要求重跑到其他位置則回傳 top index。"""
        start_top = self._safe_reset(self.flow.steps[top_i])
        if start_top is None:
            return None
        jumped = self._replay_range(start_top, top_i, base)
        self._saved_before_loop[top_i] = dict(self.saved)
        return jumped

    def _return_to_anchor(self, loop: Step, top_i: int, base: dict) -> None:
        if self._at_anchor(loop.anchor):
            return
        try:
            if self.driver.close_popup() and self._at_anchor(loop.anchor):
                return
        except DriverError:
            pass
        how = loop.back
        if how == "back":
            self.driver.back()
        elif how == "reopen":
            self.reset_start(self._reopen_start(loop))
        elif how == "replay":
            self._replay_pre_loop(top_i, base)
        else:   # auto
            try:
                self.driver.back()
            except DriverError:
                pass
            if not self._at_anchor(loop.anchor):
                self._replay_pre_loop(top_i, base)

    def _run_with_loops(self) -> None:
        base = dict(self.rows[0])
        top_i = 0
        while top_i < len(self.flow.steps):
            self.check_stop()
            step = self.flow.steps[top_i]
            if step.action != "loop":
                row_pos = (0, 1) if len(self.rows) == 1 else None
                try:
                    outcome = self._run_step_with_retries(step, base, self.mode, row_pos)
                except RECOVERABLE as exc:
                    kind, next_top = self._repair_top_step(top_i, exc, base)
                    if kind == "jump":
                        top_i = next_top
                    elif kind == "advance":
                        top_i += 1
                    continue
                if outcome == "rerun_row":
                    self._clear_status_from(step.id)
                    start_top = self._safe_reset(step)
                    if start_top is None:
                        top_i += 1
                        continue
                    self.emit_steps()
                    jumped = self._replay_range(start_top, top_i, base)
                    if jumped is not None:
                        top_i = jumped
                    continue
                top_i += 1
                continue

            if step.loop == "elements":
                jump = self._run_elements_loop(top_i, step, base)
            else:
                jump = self._run_rows_loop(top_i, step, base)
            if jump is not None:
                top_i = jump
            else:
                top_i += 1

    def _repair_top_step(self, top_i: int, exc: Exception, base: dict) -> tuple[str, int]:
        step = self.flow.steps[top_i]
        step_ids = self._all_step_ids()
        while True:
            ans = self._ask_repair_question(step, exc, step_ids)
            if ans.option == T.STOP:
                raise Stopped()
            if ans.option == T.RETRY:
                self._resume(self.mode)
                return ("retry", top_i)
            if ans.option == T.SKIP:
                self.set_status(step.id, "skipped")
                self._resume(self.mode)
                return ("advance", top_i + 1)
            if ans.option == T.SELF:
                self.ask_self(step)
                self.set_status(step.id, "done")
                self._resume("step")
                return ("advance", top_i + 1)
            if ans.option == T.POINT and self._repoint(step):
                self._resume("step")
                return ("retry", top_i)
            if ans.option in (T.RERUN, T.RERUN_TO):
                target_id = step.id if ans.option == T.RERUN else self._resolve_target_step_id(ans.values["step"])
                target_top = next((idx for idx, s in enumerate(self.flow.steps) if s.id == target_id), top_i)
                try:
                    start_top = self._reset_and_mark_open()
                except RECOVERABLE as again:
                    log.info("重開失敗 session=%s err=%s", self.id, type(again).__name__)
                    self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=step.id)
                    continue
                self._clear_status_from(target_id)
                self.mode = "step"
                self.set_state(status="running", mode="step")
                self.emit_steps()
                jumped = self._replay_range(start_top, target_top, base)
                return ("jump", jumped if jumped is not None else target_top)

    def _run_rows_loop(self, top_i: int, loop: Step, base: dict) -> int | None:
        self._saved_before_loop[top_i] = dict(self.saved)
        done_rows = self._completed_rows.setdefault(top_i, set())
        self.status[loop.id] = "running"
        self.emit_steps()
        step_ids = self._all_step_ids()

        for r, row_vals in enumerate(self.rows):
            if r in done_rows:
                continue
            self.check_stop()
            self._row = r
            self.last_file = None
            self.saved = dict(self._saved_before_loop[top_i])
            self._progress = None
            for child in loop.steps:
                self.status[child.id] = "pending"
            self.set_state(row=r + 1, rows=len(self.rows))
            self.emit_steps()
            values = {**base, **row_vals}
            j = 0
            replay_until: int | None = None
            while j < len(loop.steps):
                self.check_stop()
                child = loop.steps[j]
                eff_mode = self.mode
                if replay_until is not None:
                    if j < replay_until:
                        eff_mode = "auto"
                    else:
                        replay_until = None
                try:
                    outcome = self._run_step_with_retries(child, values, eff_mode, (r, len(self.rows)))
                except RECOVERABLE as exc:
                    while True:
                        ans = self._ask_repair_question(child, exc, step_ids)
                        if ans.option == T.STOP:
                            raise Stopped()
                        if ans.option == T.RETRY:
                            self._resume(self.mode)
                            outcome = "_retry"
                            break
                        if ans.option == T.SKIP:
                            self.set_status(child.id, "skipped")
                            self._resume(self.mode)
                            outcome = "_next"
                            break
                        if ans.option == T.SELF:
                            self.ask_self(child)
                            self.set_status(child.id, "done")
                            self._resume("step")
                            outcome = "_next"
                            break
                        if ans.option == T.POINT and self._repoint(child):
                            self._resume("step")
                            outcome = "_retry"
                            break
                        if ans.option in (T.RERUN, T.RERUN_TO):
                            target_id = child.id if ans.option == T.RERUN else self._resolve_target_step_id(
                                ans.values["step"])
                            in_loop = next((idx for idx, s in enumerate(loop.steps) if s.id == target_id), None)
                            if in_loop is None:
                                # 跳回迴圈外前面的步驟
                                target_top = next((idx for idx, s in enumerate(self.flow.steps) if s.id == target_id),
                                                  0)
                                try:
                                    start_top = self._reset_and_mark_open()
                                except RECOVERABLE as again:
                                    self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=child.id)
                                    continue
                                self._clear_status_from(target_id)
                                self.mode = "step"
                                self.set_state(status="running", mode="step")
                                self.emit_steps()
                                jumped = self._replay_range(start_top, target_top, base)
                                return jumped if jumped is not None else target_top
                            try:
                                start_top = self._reset_and_mark_open()
                            except RECOVERABLE as again:
                                self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=child.id)
                                continue
                            self._clear_status_from(target_id)
                            self.status[loop.id] = "running"
                            self.mode = "step"
                            self.set_state(status="running", mode="step", row=r + 1, rows=len(self.rows))
                            self.emit_steps()
                            jumped = self._replay_range(start_top, top_i, base)
                            if jumped is not None and jumped != top_i:
                                return jumped
                            self._saved_before_loop[top_i] = dict(self.saved)
                            self.saved = dict(self._saved_before_loop[top_i])
                            replay_until = in_loop
                            j = 0
                            outcome = "_replayed"
                            break
                    if outcome == "_retry":
                        continue
                    if outcome == "_next":
                        j += 1
                        continue
                    if outcome == "_replayed":
                        continue
                if outcome == "rerun_row":
                    target_id = loop.steps[0].id
                    self._clear_status_from(target_id)
                    start_top = self._safe_reset(child)
                    if start_top is None:
                        j += 1
                        continue
                    self.emit_steps()
                    jumped = self._replay_range(start_top, top_i, base)
                    if jumped is not None and jumped != top_i:
                        return jumped
                    self._saved_before_loop[top_i] = dict(self.saved)
                    self.saved = dict(self._saved_before_loop[top_i])
                    self.emit_steps()
                    j = 0
                    replay_until = 0
                    continue
                j += 1

            done_rows.add(r)
            self._table_row_index += 1
            if len(self.rows) > 1:
                self.toast(T.ROW_DONE.format(row=r + 1))

        self.status[loop.id] = "done"
        self.emit_steps()
        return None

    def _repoint_loop(self, loop: Step, el) -> None:
        """清單找不到，使用者重新指了一個項目。"""
        old = (loop.args or {}).get("set")
        if not old:
            if self.choose(T.ASK_PROPOSE, T.PROPOSE_OPTIONS, step=loop.id) == T.YES:
                self.engine.store.propose(loop.item, el.cues, self.flow.id, loop.id)
            self.overrides[loop.item] = el.cues
            return
        # 改版後重新排序，優先選和原來同一種的：這一組／整頁、同一種類
        sets = self.driver.item_choices([el.ref])
        if not sets:
            raise DriverError("這裡找不到同一種的項目，請改點清單裡別的地方")
        before = old["items"]["examples"]["chosen"]
        values = [c["value"] for c in old["where"] if c["field"] != GROUP_FIELD]

        def same_button(option):        # 原來只要「會簽」一個，不能換成整排；認得的方式和按鈕字都要一樣
            was, now = old.get("act"), option.act
            return not was or not now or (was["by"], was.get("texts")) == (now["by"], now.get("texts"))

        new = next((s for s in sets if (s.reach, s.kind) == (before["reach"], before["kind"]) and same_button(s)
                    and [c.value for c in s.where if c.field != GROUP_FIELD] == values), None)
        kept = new is not None
        if new is None:                 # 使用者自己選的，就照選的做
            choices = offer(sets).choices
            reply = self.choose(T.SET_UNSURE.format(items=""), [*(T.opt(f"s{i}", text) for i, (text, _) in enumerate(choices)),
                                                                T.opt(T.AGAIN, "不對，重新指")], step=loop.id)
            if reply == T.AGAIN:
                raise DriverError("好，請再指一次")
            new = choices[int(reply[1:])][1]
        saved = new.saved(old["items"]["examples"].get("wanted"), old["items"]["examples"].get("unwanted"))
        group = next((c for c in old["where"] if c["field"] == GROUP_FIELD), None)
        if kept and group and new.group is not None:        # 可能點到別組的項目，要的還是原來那一組
            saved["where"] = [group, *(c for c in saved["where"] if c["field"] != GROUP_FIELD)]
            new = replace(new, group_name=group["value"])
        new = replace(new, count=len(self.driver.items_in_set(saved)))
        loop.args["set"] = saved
        self.overrides[loop.item] = self.driver.list_anchor(el).cues        # 回清單時認這一頁用的
        self.say(T.SET_CHANGED.format(what=describe(new)), step=loop.id)
        if self.choose(T.ASK_SET_SAVE, T.YES_NO_OPTIONS, step=loop.id) == T.YES:
            self._save_loop_set(loop)

    def _save_loop_set(self, loop: Step) -> None:
        flow = self.engine.store.get_flow(self.flow.id)
        step = next((s for s in flow.steps if s.id == loop.id), None)
        if step is None:
            self.say("流程已經改過，這次沒有存。")
            return
        step.args = {**(step.args or {}), "set": loop.args["set"]}
        self.engine.store.save_flow(flow)

    def _run_elements_loop(self, top_i: int, loop: Step, base: dict) -> int | None:
        self._saved_before_loop[top_i] = dict(self.saved)
        for note in loop.args.get("trial_notes", []):
            self.say("示範時已確認：" + note)
        done_items = self._completed_items.setdefault(top_i, set())
        self.status[loop.id] = "running"
        self.emit_steps()
        step_ids = self._all_step_ids()
        in_loop_ids = {s.id for s in loop.steps}

        while True:
            try:
                scanned = self._scan_loop_items(loop)
                break
            except RECOVERABLE as exc:
                ans = self._ask_repair_question(loop, exc, step_ids)
                if ans.option == T.STOP:
                    raise Stopped()
                if ans.option == T.RETRY:
                    self.set_status(loop.id, "running")
                    self._resume(self.mode)
                    continue
                if ans.option == T.SKIP:
                    self.set_status(loop.id, "skipped")
                    self._resume(self.mode)
                    return None
                if ans.option == T.SELF:
                    self.ask_self(loop)
                    self.set_status(loop.id, "done")
                    self._resume("step")
                    return None
                if ans.option == T.POINT:
                    el = self.pick_element("any", step=loop.id)
                    self.set_status(loop.id, "running")
                    if el is not None and not isinstance(el, str):
                        try:
                            self._repoint_loop(loop, el)
                        except DriverError as again:
                            self.say(human_detail(again), step=loop.id)
                        self._resume("step")
                    else:
                        self._resume(self.mode)
                    continue
                if ans.option in (T.RERUN, T.RERUN_TO):
                    target_id = loop.id if ans.option == T.RERUN else self._resolve_target_step_id(ans.values["step"])
                    try:
                        start_top = self._reset_and_mark_open()
                    except RECOVERABLE as again:
                        self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=loop.id)
                        continue
                    self._clear_status_from(target_id)
                    self._resume("step")
                    self.emit_steps()
                    if target_id == loop.id or target_id in in_loop_ids:
                        self.status[loop.id] = "running"
                        self.emit_steps()
                        jumped = self._replay_range(start_top, top_i, base)
                        if jumped is not None and jumped != top_i:
                            return jumped
                        self._saved_before_loop[top_i] = dict(self.saved)
                        continue
                    target_top = next((idx for idx, s in enumerate(self.flow.steps) if s.id == target_id), top_i)
                    jumped = self._replay_range(start_top, target_top, base)
                    return jumped if jumped is not None else target_top

        if (loop.args or {}).get("set"):
            for line in self.left_out():
                self.say(line, step=loop.id)
        if not scanned:
            self.say(T.NO_LOOP_ITEMS, step=loop.id)
            self.status[loop.id] = "done"
            self.emit_steps()
            return None

        if loop.pick == "ask":
            options = [Option(id=f"i{idx}", label=disp) for idx, (_, disp, _) in enumerate(scanned, start=1)]
            payload = {"items": [{"id": o.id, "label": o.label} for o in options],
                       "defaults": [o.id for o, (k, _, _) in zip(options, scanned) if k not in done_items]}
            chosen = self.ask_multi(T.ASK_PICK_ITEMS.format(n=len(scanned)), options, step=loop.id, payload=payload)
            selected_keys = [scanned[int(cid[1:]) - 1][0] for cid in chosen]
        else:
            selected_keys = [key for key, _, _ in scanned]

        if not selected_keys:
            self.status[loop.id] = "skipped"
            self.emit_steps()
            return None

        total_items = len(selected_keys)
        self._done_rows_count = total_items
        self.record.rows = total_items
        self.engine.store.save_run(self.record)
        self.set_state(rows=total_items, row=1)
        scanned_map = {key: el for key, _, el in scanned}

        for idx, target_key in enumerate(selected_keys):
            if target_key in done_items:
                continue
            self.check_stop()
            if idx > 0:
                skip_this_item = False
                while True:
                    try:
                        self._return_to_anchor(loop, top_i, base)
                        scanned_map = {key: el for key, _, el in self._scan_loop_items(loop)}
                        break
                    except RECOVERABLE as exc:
                        # 回起點頁或掃描失敗：用迴圈進入修復（含「指給我看」）
                        ans = self._ask_repair_question(loop, exc, step_ids)
                        if ans.option == T.STOP:
                            raise Stopped()
                        if ans.option == T.RETRY:
                            self.set_status(loop.id, "running")
                            self._resume(self.mode)
                            continue
                        if ans.option == T.SKIP:
                            self.row_flags[idx] = "skipped"
                            done_items.add(target_key)
                            self.set_status(loop.id, "running")
                            self._resume(self.mode)
                            skip_this_item = True
                            break
                        if ans.option == T.SELF:
                            self.ask_self(loop)
                            done_items.add(target_key)
                            self.set_status(loop.id, "running")
                            self._resume("step")
                            skip_this_item = True
                            break
                        if ans.option == T.POINT:
                            el = self.pick_element("any", step=loop.id)
                            self.set_status(loop.id, "running")
                            if el is not None and not isinstance(el, str):
                                try:
                                    self._repoint_loop(loop, el)
                                except DriverError as again:
                                    self.say(human_detail(again), step=loop.id)
                                self._resume("step")
                            else:
                                self._resume(self.mode)
                            continue
                        if ans.option in (T.RERUN, T.RERUN_TO):
                            first_child_id = loop.steps[0].id if loop.steps else loop.id
                            target_id = (first_child_id if ans.option == T.RERUN
                                         else self._resolve_target_step_id(ans.values["step"]))
                            in_loop = next((k for k, s in enumerate(loop.steps) if s.id == target_id), None)
                            if in_loop is None:
                                target_top = next((k for k, s in enumerate(self.flow.steps) if s.id == target_id), 0)
                                try:
                                    start_top = self._reset_and_mark_open()
                                except RECOVERABLE as again:
                                    self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=loop.id)
                                    continue
                                self._clear_status_from(target_id)
                                self.current_item = None
                                self._resume("step")
                                self.emit_steps()
                                jumped = self._replay_range(start_top, target_top, base)
                                return jumped if jumped is not None else target_top
                            try:
                                start_top = self._reset_and_mark_open()
                            except RECOVERABLE as again:
                                self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=loop.id)
                                continue
                            self._clear_status_from(target_id)
                            self.status[loop.id] = "running"
                            self._resume("step")
                            self.emit_steps()
                            jumped = self._replay_range(start_top, top_i, base)
                            if jumped is not None and jumped != top_i:
                                return jumped
                            self._saved_before_loop[top_i] = dict(self.saved)
                            self.saved = dict(self._saved_before_loop[top_i])
                            try:
                                scanned_map = {key: it for key, _, it in self._scan_loop_items(loop)}
                                break
                            except RECOVERABLE:
                                continue
                if skip_this_item:
                    continue

            el = scanned_map.get(target_key)
            if el is None:
                self.say(T.ITEM_MISSING.format(label=target_key), step=loop.id)
                self.row_flags[idx] = "skipped"
                done_items.add(target_key)
                continue

            self.current_item = el
            self._row = idx
            self.last_file = None
            self.saved = dict(self._saved_before_loop[top_i])
            self._progress = None
            for child in loop.steps:
                self.status[child.id] = "pending"
            self.set_state(row=idx + 1, rows=total_items)
            self.emit_steps()

            j = 0
            replay_until: int | None = None
            aborted_item = False
            while j < len(loop.steps):
                self.check_stop()
                child = loop.steps[j]
                eff_mode = self.mode
                if replay_until is not None:
                    if j < replay_until:
                        eff_mode = "auto"
                    else:
                        replay_until = None
                try:
                    outcome = self._run_step_with_retries(child, base, eff_mode, (idx, total_items), is_item=True)
                except RECOVERABLE as exc:
                    while True:
                        ans = self._ask_repair_question(child, exc, step_ids)
                        if ans.option == T.STOP:
                            raise Stopped()
                        if ans.option == T.RETRY:
                            self._resume(self.mode)
                            outcome = "_retry"
                            break
                        if ans.option == T.SKIP:
                            self.set_status(child.id, "skipped")
                            self._resume(self.mode)
                            outcome = "_next"
                            break
                        if ans.option == T.SELF:
                            self.ask_self(child)
                            self.set_status(child.id, "done")
                            self._resume("step")
                            outcome = "_next"
                            break
                        if ans.option == T.POINT and self._repoint(child):
                            self._resume("step")
                            outcome = "_retry"
                            break
                        if ans.option in (T.RERUN, T.RERUN_TO):
                            target_id = child.id if ans.option == T.RERUN else self._resolve_target_step_id(
                                ans.values["step"])
                            in_loop = next((k for k, s in enumerate(loop.steps) if s.id == target_id), None)
                            if in_loop is None:
                                target_top = next((k for k, s in enumerate(self.flow.steps) if s.id == target_id), 0)
                                try:
                                    start_top = self._reset_and_mark_open()
                                except RECOVERABLE as again:
                                    self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=child.id)
                                    continue
                                self._clear_status_from(target_id)
                                self.current_item = None
                                self.mode = "step"
                                self.set_state(status="running", mode="step")
                                self.emit_steps()
                                jumped = self._replay_range(start_top, target_top, base)
                                return jumped if jumped is not None else target_top
                            try:
                                start_top = self._reset_and_mark_open()
                            except RECOVERABLE as again:
                                self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=child.id)
                                continue
                            self._clear_status_from(target_id)
                            self.status[loop.id] = "running"
                            self.mode = "step"
                            self.set_state(status="running", mode="step", row=idx + 1, rows=total_items)
                            self.emit_steps()
                            jumped = self._replay_range(start_top, top_i, base)
                            if jumped is not None and jumped != top_i:
                                return jumped
                            self._saved_before_loop[top_i] = dict(self.saved)
                            self.saved = dict(self._saved_before_loop[top_i])
                            try:
                                fresh_map = {key: it for key, _, it in self._scan_loop_items(loop)}
                            except RECOVERABLE as scan_exc:
                                self.say(T.RESET_FAILED.format(detail=human_detail(scan_exc)), step=child.id)
                                continue
                            fresh_el = fresh_map.get(target_key)
                            if fresh_el is None:
                                self.say(T.ITEM_MISSING.format(label=target_key), step=loop.id)
                                self.row_flags[idx] = "skipped"
                                done_items.add(target_key)
                                self.current_item = None
                                aborted_item = True
                                outcome = "_abort"
                                break
                            self.current_item = fresh_el
                            replay_until = in_loop
                            j = 0
                            outcome = "_replayed"
                            break
                    if outcome == "_retry":
                        continue
                    if outcome == "_next":
                        j += 1
                        continue
                    if outcome == "_replayed":
                        continue
                    if outcome == "_abort":
                        break
                if outcome == "rerun_row":
                    target_id = loop.steps[0].id
                    self._clear_status_from(target_id)
                    start_top = self._safe_reset(child)
                    if start_top is None:
                        j += 1
                        continue
                    self.emit_steps()
                    jumped = self._replay_range(start_top, top_i, base)
                    if jumped is not None and jumped != top_i:
                        return jumped
                    self._saved_before_loop[top_i] = dict(self.saved)
                    self.saved = dict(self._saved_before_loop[top_i])
                    try:
                        fresh_map = {key: it for key, _, it in self._scan_loop_items(loop)}
                    except RECOVERABLE:
                        fresh_map = {}
                    self.current_item = fresh_map.get(target_key) or el
                    self.emit_steps()
                    j = 0
                    replay_until = 0
                    continue
                j += 1

            self.current_item = None
            if not aborted_item:
                done_items.add(target_key)
                if total_items > 1:
                    self.toast(T.ITEM_DONE.format(row=idx + 1))

        try:
            self.driver.close_popup()
        except DriverError:
            pass
        self.status[loop.id] = "done"
        self.emit_steps()
        return None

    # ---------- 修復介面與證據 ----------
    def _save_evidence(self, step: Step) -> str | None:
        folder = self.engine.runs_dir / self.record.id
        shot = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = self.driver.screenshot(folder / f"{step.id}.png")
            shot = path.name
            if shot not in self.record.screenshots:
                self.record.screenshots.append(shot)
        except Exception as exc:
            log.warning("截圖失敗 session=%s step=%s err=%s", self.id, step.id, type(exc).__name__)
        try:
            scanned = [{"kind": e.kind, "label": e.label, "cues": e.cues.to_dict()} for e in self.driver.scan()]
            (folder / f"scan-{step.id}.json").write_text(json.dumps(scanned, ensure_ascii=False, indent=2),
                                                        encoding="utf-8")
        except Exception as exc:
            log.warning("存掃描結果失敗 session=%s step=%s err=%s", self.id, step.id, type(exc).__name__)
        return shot

    def _ask_repair_question(self, step: Step, exc: Exception, step_ids: set[str]):
        reason = error_reason(exc)
        log.info("步驟出錯 session=%s flow=%s step=%s err=%s", self.id, self.flow.id, step.id, type(exc).__name__)
        self.set_status(step.id, "failed")
        self.set_marks([])
        shot = self._save_evidence(step)
        detail = human_detail(exc)
        self.record.failed_step = step.id
        self.record.error = {"not_found": "找不到元素", "ambiguous": "對到不只一個元素",
                             "timeout": "等待逾時"}.get(reason, "動作失敗")
        self.record.mode = "repair"
        self.engine.store.save_run(self.record)
        self._send("view", {"view": "sidebar"})
        self.set_state(status="failed", mode="repair", view="sidebar")
        display_name = "目前這一個項目" if step.element == ITEM else (step.element or step.title)
        text = T.ERROR_TEXT[reason].format(name=display_name, title=step.title, detail=detail)
        n = step_number(self.flow, step.id)
        options = [T.opt(T.RERUN, T.RERUN_LABEL.format(n=n), "primary")]
        can_point = bool(step.element and step.element != ITEM) or (step.action == "loop" and step.loop == "elements")
        options += [o for o in T.ERROR_OPTIONS_TAIL if o.id != T.POINT or can_point]
        payload = {"step": step.id, "reason": reason}
        if shot:
            payload["screenshot"] = f"/api/runs/{self.record.id}/{shot}"

        def check(ans):
            if ans.option == T.RERUN_TO and (ans.values or {}).get("step") not in step_ids:
                return T.BAD_STEP
            return None
        return self.ask("error", text, validate=check, options=options, step=step.id, payload=payload)

    def _resume(self, mode: str) -> None:
        self.mode = mode
        self.set_state(status="running", mode=mode)

    def _repoint(self, step: Step) -> bool:
        el = self.pick_element("any", step=step.id)
        if el is None or isinstance(el, str):
            return False
        other = self.known_name(el)
        if other and other != step.element:
            step.element = other           # 流程本身的修改：跑完沒問題才存
            self.flow_changed = True
            return True
        if self.choose(T.ASK_PROPOSE, T.PROPOSE_OPTIONS, step=step.id) == T.YES:
            self.engine.store.propose(step.element, el.cues, self.flow.id, step.id)
            self.say(T.PROPOSED.format(name=step.element), step=step.id)
        self.overrides[step.element] = el.cues
        return True

    # ---------- 結束 ----------
    def finish_run(self) -> None:
        self.set_marks([])
        self.current_item = None
        if self.drifts:
            names = "、".join(f"「{d[0]}」" for d in self.drifts)
            if self.choose(T.ASK_DRIFT_END.format(names=names), T.DRIFT_END_OPTIONS) == T.YES:
                for name, cues, step_id in self.drifts:
                    self.engine.store.propose(name, cues, self.flow.id, step_id)
                self.toast("已送審", "success")
        if self.flow_changed:
            try:
                self.flow.updated_by = self.engine.user or None
                self.engine.store.save_flow(self.flow)
                self.say(T.FLOW_UPDATED)
            except ValueError as exc:
                self.say(T.SAVE_FAILED.format(reason=exc))
        text = T.DONE_TEXT.format(n=len(self.outputs)) if self.outputs else T.DONE_NO_FILES
        total = getattr(self, "_done_rows_count", len(self.rows))
        rows = [{"row": r + 1, "status": self.row_flags.get(r, "done")} for r in range(total)]
        self.post("done", text, payload={"outputs": list(self.outputs), "rows": rows, "files": getattr(self, "download_files", [])})
        self.record.status = "done"
        self.record.ended_at = now_iso()
        self.record.outputs = list(self.outputs)
        self.engine.store.save_run(self.record)
        self.set_state(status="done", current=None)
