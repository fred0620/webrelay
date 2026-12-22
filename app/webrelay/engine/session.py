"""Session 的共用基礎：工作執行緒、回答佇列、訊息與事件、標記、快照、測試輔助。

執行緒模型：
- 所有 session 共用一條工作執行緒；所有 driver 呼叫（含建立 driver）都在這條執行緒上，
  因為 Playwright sync API 與 SAP COM 都綁定建立它的執行緒。
- answer()／stop()／set_view() 從 HTTP 執行緒呼叫：answer 只把回答放進佇列；stop 只設旗標；
  set_view 只改狀態並發 state 事件。三者都不碰 driver。
- 等使用者回答時工作執行緒阻塞在佇列上（短逾時，順便檢查 stop）。
  point 訊息期間在工作執行緒上輪詢 driver.watch_user，同時檢查佇列裡有沒有「從清單選」「取消」。
"""
from __future__ import annotations

import itertools
import queue
import threading
import time
from typing import Any, Callable

from ..contracts.driver import Driver, ScannedElement, UserAction
from ..contracts.messages import Answer, FormField, Mark, Message, Option, SessionState
from ..logs import log
from . import text as T
from .timing import TimedDriver, Timings
from .util import Stopped, find_step, now_iso, safe_fullmatch, step_number

NEEDS_ANSWER = {"choices", "multi", "text", "form", "point", "confirm", "error"}
_session_ids = itertools.count(1)

Validator = Callable[[Answer], str | None]


class SessionBase:
    """共用基礎。子類（建立、執行）在 _main() 裡寫對話腳本。"""

    POLL = 0.05            # 等回答時多久檢查一次 stop
    WATCH = 0.2            # point 時每次 watch_user 的逾時

    def __init__(self, engine, emit, kind: str):
        self.engine = engine
        self._emit = emit
        self.id = f"x{next(_session_ids)}-{int(time.time())}"
        self.state = SessionState(id=self.id, kind=kind, status="running",
                                  view="sidebar" if kind == "build" else "overlay")
        self.messages: list[Message] = []
        self.steps: list = []
        self.marks: list[Mark] = []
        self.driver: Driver | None = None
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self.closing = False        # 工具正在結束：不再問問題（例如草稿直接存）
        self._ended = False
        self._waiting: Message | None = None
        self._sent = 0
        self._handled = 0
        self._msg_ids = itertools.count(1)
        self._cursor: tuple[int, int] | None = None
        self.timings = Timings()
        self._asked_at: float | None = None
        self._done = threading.Event()

    # ---------- 給 HTTP 執行緒呼叫 ----------
    def start(self) -> None:
        self.engine._jobs.put(self)

    def answer(self, answer: Answer) -> None:
        with self._lock:
            self._sent += 1
        self._q.put(answer)

    def stop(self) -> None:
        self._stop.set()

    def set_view(self, view: str) -> None:
        if view not in ("sidebar", "overlay"):
            return
        with self._lock:
            self.state.view = view
            self._send("state", self.state.to_dict())

    def snapshot(self) -> dict:
        with self._lock:
            return {"state": self.state.to_dict(),
                    "messages": [m.to_dict() for m in self.messages],
                    "steps": [s.to_dict() for s in self.steps],
                    "marks": [m.to_dict() for m in self.marks]}

    @property
    def ended(self) -> bool:
        return self._ended

    # ---------- 測試輔助 ----------
    def wait_until_waiting(self, timeout: float = 5, changed_from: str | None = None) -> Message | None:
        """等到工作執行緒處理完所有已送的回答，並停在一則需要回答的訊息（回傳它），或 session 結束（回傳 None）。
        changed_from：等到等待中的訊息不是這一則（point 收到驅動錄到的操作之後用）。"""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                if self._ended:
                    return None
                w = self._waiting
                if w is not None and self._handled >= self._sent and w.id != changed_from:
                    return w
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("session 沒有停在等待回答的狀態")
                self._cond.wait(min(left, 0.05))

    def wait_until_ended(self, timeout: float = 5) -> None:
        if not self._done.wait(timeout):
            raise TimeoutError("session 沒有結束")

    # ---------- 事件 ----------
    def _send(self, event: str, data: Any) -> None:
        with self._lock:
            try:
                self._emit(event, data)
            except Exception as exc:   # 出口壞掉不能讓引擎停下來
                log.warning("事件送不出去 session=%s event=%s err=%s", self.id, event, type(exc).__name__)
            self._cond.notify_all()

    def set_state(self, **changes) -> None:
        with self._lock:
            for k, v in changes.items():
                setattr(self.state, k, v)
            self._send("state", self.state.to_dict())

    def post(self, kind: str, text: str, *, role: str = "relay", options: list[Option] | None = None,
             fields: list[FormField] | None = None, step: str | None = None,
             payload: dict | None = None) -> Message:
        msg = Message(id=f"m{next(self._msg_ids)}", role=role, kind=kind, text=text,
                      options=list(options or []), fields=list(fields or []), step=step,
                      payload=dict(payload or {}), at=now_iso())
        with self._lock:
            self.messages.append(msg)
            self._send("message", msg.to_dict())
        return msg

    def update(self, msg: Message) -> None:
        with self._lock:
            self._send("message", msg.to_dict())

    def say(self, text: str, step: str | None = None, **kw) -> Message:
        return self.post("say", text, step=step, **kw)

    def toast(self, text: str, tone: str = "success") -> None:
        self._send("toast", {"text": text, "tone": tone})

    def set_marks(self, marks: list[Mark]) -> None:
        with self._lock:
            self.marks = marks
            self._send("marks", [m.to_dict() for m in marks])

    def mark_element(self, el: ScannedElement | None, ref: str | None = None, text: str | None = None,
                     tone: str = "accent") -> None:
        """在元素上畫框、把游標從上一個位置移到元素中心。驅動不能回報座標時不畫。"""
        if self.driver is None or not self._caps().screen_boxes:
            return
        box = None
        try:
            box = self.driver.screen_box(ref or (el.ref if el else ""))
        except Exception:
            box = None
        if box is None and el is not None:
            box = el.box
        if box is None:
            self.set_marks([])
            return
        x, y, w, h = box
        center = (x + w // 2, y + h // 2)
        marks = [Mark(id="c", kind="cursor", box=(center[0], center[1], 0, 0), tone=tone),
                 Mark(id="b", kind="box", box=tuple(box), text=text, tone=tone)]
        self._cursor = center
        self.set_marks(marks)

    def _caps(self):
        if not hasattr(self, "_capabilities"):
            self._capabilities = self.driver.capabilities()
        return self._capabilities

    def make_driver(self, system: str) -> TimedDriver:
        """向工廠拿驅動，包一層計時（耗時摘要用，見 timing.py）。"""
        return TimedDriver(self.engine.drivers(system), self.timings)

    # ---------- 等回答 ----------
    def check_stop(self) -> None:
        if self._stop.is_set():
            raise Stopped()

    def _set_waiting(self, msg: Message | None) -> None:
        now = time.monotonic()
        with self._cond:
            if self._asked_at is not None:
                self.timings.add("user", now - self._asked_at)
            self._asked_at = now if msg is not None else None
            self._waiting = msg
            self._cond.notify_all()

    def _mark_handled(self) -> None:
        with self._cond:
            self._handled += 1
            self._cond.notify_all()

    def ask(self, kind: str, text: str, validate: Validator | None = None, **kw) -> Answer:
        """發一則需要回答的訊息並等回答。不合法的回答發 say 說明，繼續等。"""
        msg = self.post(kind, text, **kw)
        self._set_waiting(msg)
        restore = self._mark_waiting()
        try:
            while True:
                self.check_stop()
                try:
                    ans = self._q.get(timeout=self.POLL)
                except queue.Empty:
                    self.engine.pump()
                    continue
                if self._accept(msg, ans, validate):
                    return ans
        except Stopped:
            self._abandon(msg)
            raise
        finally:
            self._set_waiting(None)
            self._unmark_waiting(restore)

    def _abandon(self, msg: Message) -> None:
        """停止時，把還在等回答的訊息標成已回答，前端就不會把它當成還要回答。"""
        if not msg.answered:
            if msg.payload.get("tab_picker"):
                msg.options.clear()
                msg.text = "已取消選擇"
            msg.answered = True
            self.update(msg)

    def ask_point(self, text: str, step: str | None = None, options: list[Option] | None = None,
                  record: bool = False, payload: dict | None = None):
        """point：等驅動錄到使用者在目標系統上的操作，或等使用者按選項。
        回傳 UserAction（point），或 Answer（按了選項）。record=True 時錄下所有操作直到按「我做完了」，
        回傳 (Answer, [UserAction])。"""
        start_watch = getattr(self.driver, "start_watch", None)
        if callable(start_watch):
            start_watch(intercept=not record)
        kind = "choices" if record else "point"
        msg = self.post(kind, text, step=step, options=options if options is not None else T.POINT_OPTIONS,
                        payload={"waiting": True, **(payload or {})})
        recorded: list[UserAction] = []
        waiting_marked = False
        restore = False
        try:
            # 先看一次驅動已經錄到的操作，沒有才算「等你」（測試也靠這個避免看到一閃而過的等待）
            if not record:
                got = self._took(msg, self.driver.watch_user(timeout=0))
                if got is not None:
                    return got
            self._set_waiting(msg)
            restore = self._mark_waiting()
            waiting_marked = True
            while True:
                self.check_stop()
                try:
                    ans = self._q.get(timeout=self.POLL)
                except queue.Empty:
                    ans = None
                if ans is not None:
                    if self._accept(msg, ans, None):
                        return (ans, recorded) if record else ans
                    continue
                action = self.driver.watch_user(timeout=self.WATCH)
                if action is None:
                    continue
                if record:
                    recorded.append(action)
                    continue
                if action.element is None:      # 驅動只看得出畫面變了，認不出元素
                    self.say(T.POINT_UNKNOWN, step=step)
                    continue
                got = self._took(msg, action)
                if got is not None:
                    return got
        except Stopped:
            self._abandon(msg)
            raise
        finally:
            if waiting_marked:
                self._set_waiting(None)
                self._unmark_waiting(restore)
            stop_watch = getattr(self.driver, "stop_watch", None)
            if callable(stop_watch):
                try:
                    stop_watch()
                except Exception:
                    pass

    def _took(self, msg: Message, action: UserAction | None) -> UserAction | None:
        if action is None or action.element is None:
            return None
        msg.answered = True
        self.update(msg)
        self.post("say", f"（在畫面上點了「{action.element.label or action.element.kind}」）", role="user")
        return action

    def _mark_waiting(self) -> bool:
        """執行中等回答時狀態改成 waiting（標題列顯示「等你」）；出錯修復中維持 failed。"""
        if self.state.status == "running":
            self.set_state(status="waiting")
            return True
        return False

    def _unmark_waiting(self, restore: bool) -> None:
        if restore and self.state.status == "waiting" and not self._stop.is_set():
            self.set_state(status="running")

    def _accept(self, msg: Message, ans: Answer, validate: Validator | None) -> bool:
        try:
            problem = self._problem(msg, ans)
            if not problem:
                self._normalize(msg, ans)
                problem = validate(ans) if validate else None
            if problem:
                self.say(problem)
                return False
            if msg.payload.get("tab_picker"):
                msg.options.clear()
                msg.text = "已選擇起點"
            msg.answered = True
            self.update(msg)
            self.post("say", self._echo(msg, ans), role="user")
            return True
        finally:
            self._mark_handled()

    def _problem(self, msg: Message, ans: Answer) -> str | None:
        if not isinstance(ans, Answer) or ans.message != msg.id:
            return T.BAD_MESSAGE
        ids = {o.id for o in msg.options}
        if msg.kind in ("choices", "confirm", "error", "point"):
            if ans.option not in ids:
                return T.BAD_OPTION
        elif msg.kind == "multi":
            if ans.option and ans.option not in ids:
                return T.BAD_OPTION
            if any(k not in ids for k, v in (ans.values or {}).items() if v):
                return T.BAD_OPTION
        elif msg.kind == "text":
            if not (ans.text or "").strip() and not msg.payload.get("default"):
                return T.BAD_TEXT
        elif msg.kind == "form":
            values = ans.values or {}
            for f in msg.fields:
                raw = values.get(f.name)
                v = "" if raw is None else str(raw).strip()
                if f.required and not v and not (f.value or "").strip():
                    return T.BAD_REQUIRED.format(label=f.label)
                if v and f.pattern and not safe_fullmatch(f.pattern, v):
                    return T.BAD_PATTERN.format(label=f.label)
                if v and f.type == "choice" and f.options and v not in f.options:
                    return T.BAD_CHOICE.format(label=f.label)
        return None

    def _normalize(self, msg: Message, ans: Answer) -> None:
        """補上預設值：text 空白用 payload.default；form 沒填的欄位用欄位的預設值。"""
        if msg.kind == "text":
            ans.text = (ans.text or "").strip() or msg.payload.get("default", "")
        elif msg.kind == "form":
            values = dict(ans.values or {})
            for f in msg.fields:
                v = values.get(f.name)
                if v is None or str(v).strip() == "":
                    values[f.name] = f.value or ""
                else:
                    values[f.name] = v if f.type == "checkbox" else str(v).strip()
            ans.values = values

    def _echo(self, msg: Message, ans: Answer) -> str:
        if msg.payload.get("tab_picker"):
            return "貼上網址" if ans.option == "paste" else "使用已開啟的分頁"
        labels = {o.id: o.label for o in msg.options}
        if msg.kind == "text":
            return ans.text or ""
        if msg.kind == "multi":
            chosen = [labels[k] for k, v in (ans.values or {}).items() if v and k in labels]
            return "、".join(chosen) or "（都不選）"
        if msg.kind == "form":
            parts = [f"{f.label}：{ans.values.get(f.name)}" for f in msg.fields
                     if ans.values.get(f.name) not in (None, "", False)]
            return "；".join(parts) or "（用預設值）"
        if ans.option == T.RERUN_TO:
            sid = (ans.values or {}).get("step", "")
            step_label = sid
            flow = getattr(self, "flow", None)
            if flow is not None and sid:
                hit = find_step(flow.steps, sid)
                if hit is not None:
                    n = step_number(flow, sid)
                    title = hit[0][hit[1]].title
                    step_label = f"第 {n} 步（{title}）" if n and title else (title or f"第 {n} 步")
            return f"{labels.get(ans.option, '')}：{step_label}"
        return labels.get(ans.option or "", ans.option or "")

    # 常用的問法
    def choose(self, text: str, options: list[Option], **kw) -> str:
        return self.ask("choices", text, options=options, **kw).option

    def ask_text(self, text: str, default: str | None = None, validate: Validator | None = None,
                 **kw) -> str:
        payload = {"default": default} if default else {}
        return self.ask("text", text, payload=payload, validate=validate, **kw).text

    def ask_multi(self, text: str, options: list[Option], validate: Validator | None = None, **kw) -> list[str]:
        ans = self.ask("multi", text, options=options, validate=validate, **kw)
        return [o.id for o in options if (ans.values or {}).get(o.id)]

    def ask_form(self, text: str, fields: list[FormField], validate: Validator | None = None, **kw) -> dict:
        return self.ask("form", text, fields=fields, validate=validate, **kw).values

    # ---------- 執行緒 ----------
    def _run_thread(self) -> None:
        started = time.monotonic()
        try:
            self._main()
        except Stopped:
            self._on_stopped()
        except Exception as exc:     # 不預期的錯誤：結束 session，不讓執行緒默默死掉
            log.error("session 意外結束 session=%s err=%s", self.id, type(exc).__name__, exc_info=exc)
            try:
                crashed = getattr(self, "crashed_run", None)
                if crashed is not None:
                    crashed()
            except Exception:
                log.warning("寫入失敗的執行紀錄時出錯 session=%s", self.id)
            try:
                self.say("發生了預期之外的錯誤，流程停下來了。詳細內容已記錄在 workspace/logs。")
                self.set_state(status="failed")
            except Exception:
                pass
        finally:
            if getattr(self.engine, "downloads", None):
                self.engine.downloads.set_run(None)
            self._close_driver()
            log.info("timing session=%s kind=%s %s", self.id, self.state.kind,
                     self.timings.summary(time.monotonic() - started))
            log.info("session 結束 session=%s kind=%s status=%s secs=%.1f", self.id, self.state.kind,
                     self.state.status, time.monotonic() - started)
            with self._cond:
                self._ended = True
                self._waiting = None
                self._send("end", {})
                self._cond.notify_all()
            self.engine._finished(self)

    def _on_stopped(self) -> None:
        self.set_marks([])
        self.say(T.STOPPED)
        self.set_state(status="stopped")

    def _close_driver(self) -> None:
        if self.driver is not None:
            try:
                self.driver.close()
            except Exception as exc:
                log.warning("關閉驅動失敗 session=%s err=%s", self.id, type(exc).__name__)

    def _main(self) -> None:   # pragma: no cover - 子類實作
        raise NotImplementedError
