"""執行與修復（spec 第 5、6 節）。

流程先攤平成一串「格子」（Slot）：每格是「哪一步、用哪一列的值」。
- 沒有 loop、多列輸入：每列跑一次；第 2 列起從最近的安全點開始（先 reset）。
- 有 loop：loop 外的步驟做一次，loop 內的步驟對每一列各做一次。
重跑到第 N 格：reset → 從 N 之前最近的安全點用同一份輸入自動重跑到 N 之前 → 切成逐步模式停在 N。
出錯時停下、截圖、存掃描結果、切到側邊欄，讓使用者選怎麼修；修復中再出錯就回到這裡。
對流程本身的修改（指給我看時改成字典裡的另一個元素）只在整個流程跑完沒問題後才存檔。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime

from ..contracts.driver import Ambiguous, DriverError, DriverTimeout, NotFound
from ..contracts.model import Flow, RunRecord, Step
from ..logs import log
from . import text as T
from .util import Stopped, now_iso, placeholders, step_number, step_states

# 驅動與 Excel 輸出可能丟的錯誤：都當成「這一步做不下去」交給人處理，不讓工作執行緒當掉
RECOVERABLE = (DriverError, LookupError, OSError, NotImplementedError, ValueError, RuntimeError)
HUMAN_MESSAGE = (DriverError, LookupError, NotImplementedError, ValueError, RuntimeError)


class RunFailed(Exception):
    """流程照規則停下來（檢查點 on_fail=stop）。"""


@dataclass
class Slot:
    step: Step
    row: int | None                 # 第幾列（0 起）；loop 外的步驟在多列 loop 流程裡是 None
    values: dict = field(default_factory=dict)
    restart: bool = False           # 做這格之前先 reset（第 2 列起的開頭）


def _depends(step: Step, names: set[str]) -> bool:
    if step.value and step.value.kind in ("var", "column"):
        return True
    texts = [step.args.get("filename"), step.output.filename if step.output else None]
    if step.check:
        texts += [r.value for r in step.check.rules]
    return any(set(placeholders(t)) & names for t in texts if isinstance(t, str))


def build_plan(flow: Flow, rows: list[dict]) -> list[Slot]:
    rows = rows or [{}]
    has_loop = any(s.action == "loop" for s in flow.steps)
    if has_loop:
        plan: list[Slot] = []
        base = rows[0]
        for step in flow.steps:
            if step.action != "loop":
                plan.append(Slot(step, 0 if len(rows) == 1 else None, dict(base)))
                continue
            for r, row in enumerate(rows):
                plan.extend(Slot(inner, r, {**base, **row}) for inner in step.steps)
        return plan
    names = set().union(*(r.keys() for r in rows)) | {v.name for v in flow.variables}
    first_dep = next((i for i, s in enumerate(flow.steps) if _depends(s, names)), len(flow.steps))
    safe = [i for i, s in enumerate(flow.steps) if s.safe_point and i <= first_dep]
    again_from = safe[-1] if safe else 0
    plan = [Slot(s, 0, dict(rows[0])) for s in flow.steps]
    for r in range(1, len(rows)):
        for k, s in enumerate(flow.steps[again_from:]):
            plan.append(Slot(s, r, dict(rows[r]), restart=(k == 0)))
    return plan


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
        self.replay_until: int | None = None
        self._fresh = False
        self._row: int | None = -1
        self._progress = None
        self.row_flags: dict[int, str] = {}   # 第幾列（0 起）→ skipped／check_failed；沒有就是 done
        when = datetime.now()
        self.record = RunRecord(id=f"{when:%Y%m%d-%H%M%S}-{flow.id}", flow=flow.id, kind="run", mode=mode,
                                status="running", started_at=now_iso(), rows=len(self.rows))
        self.plan = build_plan(flow, self.rows)

    def emit_steps(self) -> None:
        with self._lock:
            self.steps = step_states(self.flow, self.status)
            self._send("steps", [s.to_dict() for s in self.steps])

    def set_status(self, step_id: str, status: str) -> None:
        self.status[step_id] = status
        if status == "skipped" and self._row not in (-1, None):
            self.row_flags.setdefault(self._row, "skipped")
        self.emit_steps()

    # ---------- 入口 ----------
    def main_run(self, flow: Flow, rows: list[dict], mode: str) -> None:
        self.setup_run(flow, rows, mode)
        started = time.monotonic()
        self.set_state(kind="run", flow=flow.id, flow_name=flow.name, mode=mode, status="running",
                       rows=len(self.rows), row=1, current=None, view="overlay")
        self._send("view", {"view": "overlay"})   # 開始執行（含試跑）切到覆蓋（Gemini #3）
        self.emit_steps()
        self.engine.store.save_run(self.record)
        log.info("開始執行 session=%s flow=%s rows=%d mode=%s", self.id, flow.id, len(self.rows), mode)
        if self.driver is None:
            self.driver = self.engine.drivers(flow.system)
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
        self.finish_run()
        log.info("執行完成 session=%s flow=%s rows=%d outputs=%d secs=%.1f", self.id, flow.id,
                 len(self.rows), len(self.outputs), time.monotonic() - started)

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

    # ---------- 主迴圈 ----------
    def run_plan(self) -> None:
        i = 0
        while i < len(self.plan):
            self.check_stop()
            slot = self.plan[i]
            mode = self.mode
            if self.replay_until is not None:
                if i < self.replay_until:
                    mode = "auto"
                else:
                    self.replay_until = None
            try:
                reset_now = slot.restart and not self._fresh
                if reset_now:
                    self.driver.reset(self.flow.start)
                self._fresh = False
                self._enter_row(slot)
                if reset_now and slot.step.action == "open":    # reset 就等於重新開啟
                    self.set_status(slot.step.id, "done")
                    i += 1
                    continue
                outcome = self.run_slot(slot, mode)
            except RECOVERABLE as exc:
                i = self.repair(i, exc)
                continue
            if outcome == "rerun_row":
                first = next(k for k, s in enumerate(self.plan) if s.row == slot.row)
                i = self.restart_to(first, keep_mode=True)
                continue
            i += 1
        self._enter_row(None)

    def _enter_row(self, slot: Slot | None) -> None:
        row = slot.row if slot else None
        if slot is not None and (row is None or row == self._row):
            return
        if self._row not in (-1, None) and len(self.rows) > 1:
            self.toast(T.ROW_DONE.format(row=self._row + 1))
        if slot is None:
            return
        self._row = row
        self.last_file = None          # 換列時清掉，檢查點不會誤檢上一列的檔案（Gemini #12）
        for s in self.plan:
            if s.row == row:
                self.status[s.step.id] = "pending"
        self._progress = None
        self.set_state(row=row + 1)

    def _show_progress(self, slot: Slot) -> None:
        rows = len(self.rows)
        row = (slot.row if slot.row is not None else 0) + 1
        text = (T.PROGRESS.format(row=row, rows=rows, title=slot.step.title) if rows > 1
                else T.PROGRESS_ONE.format(title=slot.step.title))
        payload = {"step": slot.step.id, "row": row, "rows": rows}
        if self._progress is None:
            self._progress = self.post("progress", text, step=slot.step.id, payload=payload)
        else:
            self._progress.text, self._progress.step, self._progress.payload = text, slot.step.id, payload
            self.update(self._progress)

    def run_slot(self, slot: Slot, mode: str) -> str:
        step, values = slot.step, slot.values
        self.set_state(current=step.id)
        self.set_status(step.id, "running")
        self._show_progress(slot)
        if step.action == "manual" or step.mode == "manual":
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
                self.choose(T.ASK_SELF.format(title=step.title), T.MANUAL_OPTIONS, step=step.id)
                self.set_status(step.id, "done")
                return "done"
            self.set_status(step.id, "running")
        outcome = self.do_action(step, match, values, mode)
        self.unlight()
        if outcome == "done" and (step.check or step.action == "check"):
            if not self.run_check(step, values):
                if step.check.on_fail == "stop":
                    self.set_status(step.id, "failed")
                    self.say(T.CHECK_STOPPED, step=step.id)
                    raise RunFailed()
                reply = self.choose(T.CHECK_FAILED, T.CHECK_FAIL_OPTIONS, step=step.id)
                if reply == T.STOP:
                    raise Stopped()
                if reply != T.RERUN:
                    self.row_flags[self._row if self._row not in (-1, None) else 0] = "check_failed"
                if reply == T.RERUN:
                    self.set_status(step.id, "failed")
                    return "rerun_row"
        self.set_status(step.id, outcome)
        return outcome

    # ---------- 重跑 ----------
    def restart_to(self, target: int, keep_mode: bool = False) -> int:
        """reset 後從 target 之前最近的安全點開始；自動重跑到 target 之前，之後用逐步模式。回傳下一格。"""
        candidates = [k for k in range(target + 1) if self.plan[k].step.safe_point or self.plan[k].restart]
        p = candidates[-1] if candidates else 0
        self.driver.reset(self.flow.start)
        self._fresh = True
        for slot in self.plan[p:target + 1]:
            self.status[slot.step.id] = "pending"
        self._row = -1
        start = p
        if self.plan[p].step.action == "open":
            self.status[self.plan[p].step.id] = "done"
            start = p + 1
        self.replay_until = target
        if not keep_mode:
            self.mode = "step"
        self.set_state(status="running", mode=self.mode)
        self.emit_steps()
        log.info("重跑 session=%s from=%d to=%d", self.id, p, target)
        return start

    def slot_index(self, step_id: str, near: int) -> int | None:
        hits = [k for k, s in enumerate(self.plan) if s.step.id == step_id]
        if not hits:
            return None
        row = self.plan[near].row
        same_row = [k for k in hits if self.plan[k].row == row]
        return (same_row or [k for k in hits if k <= near] or hits)[0]

    # ---------- 修復 ----------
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

    def repair(self, i: int, exc: Exception) -> int:
        slot = self.plan[i]
        step = slot.step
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
        text = T.ERROR_TEXT[reason].format(name=step.element or step.title, title=step.title, detail=detail)
        n = step_number(self.flow, step.id)
        options = [T.opt(T.RERUN, T.RERUN_LABEL.format(n=n), "primary")]
        options += [o for o in T.ERROR_OPTIONS_TAIL if o.id != T.POINT or step.element]
        payload = {"step": step.id, "reason": reason}
        if shot:
            payload["screenshot"] = f"/api/runs/{self.record.id}/{shot}"
        step_ids = {s.step.id for s in self.plan}

        def check(ans):
            if ans.option == T.RERUN_TO and (ans.values or {}).get("step") not in step_ids:
                return T.BAD_STEP
            return None
        while True:
            ans = self.ask("error", text, validate=check, options=options, step=step.id, payload=payload)
            if ans.option == T.STOP:
                raise Stopped()
            if ans.option in (T.RERUN, T.RERUN_TO):
                target = i if ans.option == T.RERUN else self.slot_index(ans.values["step"], i)
                try:
                    return self.restart_to(target)
                except RECOVERABLE as again:      # 重開也失敗（SAP 沒反應、網路斷線）：說明後再問一次
                    log.info("重開失敗 session=%s err=%s", self.id, type(again).__name__)
                    self.say(T.RESET_FAILED.format(detail=human_detail(again)), step=step.id)
                    continue
            if ans.option == T.RETRY:
                self._resume(self.mode)
                return i
            if ans.option == T.SKIP:
                self.set_status(step.id, "skipped")
                self._resume(self.mode)
                return i + 1
            if ans.option == T.SELF:
                self.choose(T.ASK_SELF.format(title=step.title), T.MANUAL_OPTIONS, step=step.id)
                self.set_status(step.id, "done")
                self._resume_step_mode()
                return i + 1
            if ans.option == T.POINT and self._repoint(step):
                self._resume_step_mode()
                return i

    def _resume_step_mode(self) -> None:
        self._resume("step")

    def _resume(self, mode: str) -> None:
        self.mode = mode
        self.replay_until = None
        self.set_state(status="running", mode=mode)

    def _repoint(self, step: Step) -> bool:
        el = self.pick_element("any", step=step.id)
        if el is None:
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
        rows = [{"row": r + 1, "status": self.row_flags.get(r, "done")} for r in range(len(self.rows))]
        self.post("done", text, payload={"outputs": list(self.outputs), "rows": rows})
        self.record.status = "done"
        self.record.ended_at = now_iso()
        self.record.outputs = list(self.outputs)
        self.engine.store.save_run(self.record)
        self.set_state(status="done", current=None)
