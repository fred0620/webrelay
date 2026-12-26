"""整合層的中樞：把引擎的事件送到所有開著的頁面，把頁面的控制轉給引擎與外殼。

- 引擎呼叫 emit(name, data)；這裡把事件放進每個頁面（側邊欄、浮動對話框、標記層）的佇列，由 SSE 送出。
- 新頁面連上時先重播目前 session 的 snapshot，所以三個頁面永遠顯示同一條對話。
- 引擎發 view 事件（例如出錯時切到側邊欄）時，同時叫外殼切換視窗。
- 連按兩下 Esc（外殼的全域掛鉤或頁面送來的 stop）一律停止目前的 session。
"""
from __future__ import annotations

import queue
import threading
from typing import Any

from .logs import log
from .contracts.errors import UserError

NEEDS_ANSWER = {"choices", "multi", "text", "form", "point", "confirm", "error"}   # 和引擎、前端相同
IDLE_STATE = {"status": "idle", "view": "sidebar"}
QUEUE_LIMIT = 1000


class Hub:
    def __init__(self, engine, shell=None):
        self.engine = engine
        if hasattr(engine, "idle_emit"):
            engine.idle_emit = self.emit
        self.shell = shell
        self._subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._view = "sidebar"
        if shell is not None:
            shell.on_escape_twice(self.stop)

    # ---------- 事件 ----------

    def emit(self, name: str, data: Any) -> None:
        """給引擎用的事件出口（contracts.ports.Emit）。"""
        if name == "view":
            self._apply_view(data.get("view", "sidebar"))
        elif name == "state" and isinstance(data, dict) and data.get("view"):
            self._view = data["view"]
        self._broadcast(name, data)
        self._tell_shell(name, data)
        if name == "end":
            # session 結束後把視窗切回側邊欄，讓使用者看到結果；不發事件，頁面保留最後的對話直到使用者回首頁
            self._apply_view("sidebar")

    def _tell_shell(self, name: str, data: Any) -> None:
        """外殼要知道畫什麼（才能裁掉其他地方）與是不是在等使用者（才決定對話框大小）。"""
        if self.shell is None:
            return
        try:
            if name in ("marks", "end"):
                self._call_shell("set_marks", data if name == "marks" and isinstance(data, list) else [])
                if name == "end":
                    self._call_shell("set_compact", True)      # 下一次執行從一條開始
            elif name == "toast":
                self._call_shell("show_toast")
            elif name == "state" and isinstance(data, dict) and data.get("guide") == "collect":
                self._call_shell("set_compact", not data.get("waiting"))       # 卡片：誰在等回答只看 waiting
            elif name == "message" and isinstance(data, dict) and data.get("kind") in NEEDS_ANSWER:
                self._call_shell("set_compact", bool(data.get("answered")))
        except Exception:  # noqa: BLE001 外觀失敗不影響流程
            log.exception("更新外殼失敗")

    def _call_shell(self, name: str, *args) -> None:
        method = getattr(self.shell, name, None)
        if callable(method):
            method(*args)

    def _broadcast(self, name: str, data: Any) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait((name, data))
            except queue.Full:  # 頁面卡住太久，丟掉這個頁面，它重新連線時會重播 snapshot
                self.unsubscribe(q)

    def subscribe(self) -> queue.Queue:
        """相容用：重播事件放進佇列（重播太多時只放得下的部分，其餘由 open_stream 處理）。"""
        q, events = self.open_stream()
        pending = list(events)
        with self._lock:   # 重播要排在之後的事件前面
            buffered = []
            while True:
                try:
                    buffered.append(q.get_nowait())
                except queue.Empty:
                    break
            for event in (pending + buffered)[:QUEUE_LIMIT]:
                q.put_nowait(event)
        return q

    def open_stream(self) -> tuple[queue.Queue, list[tuple[str, Any]]]:
        """新頁面連上：先登記佇列再取快照（Gemini #9），之間發生的事件不會漏，最多重複（同 id 的訊息是更新）。
        快照由呼叫端直接送出，不經過有上限的佇列。"""
        q: queue.Queue = queue.Queue(maxsize=QUEUE_LIMIT)
        with self._lock:
            self._subscribers.append(q)
        try:
            return q, self.replay()
        except Exception:
            self.unsubscribe(q)
            raise

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def replay(self) -> list[tuple[str, Any]]:
        """目前狀態的完整重播：state、全部訊息、steps、marks。沒有 session 時只送閒置狀態。"""
        session = self.session()
        if session is None:
            return [("state", {**IDLE_STATE, "view": self._view}), ("steps", []), ("marks", [])]
        snap = session.snapshot()
        events: list[tuple[str, Any]] = [("state", snap.get("state", {}))]
        events += [("message", m) for m in snap.get("messages", [])]
        events += [("steps", snap.get("steps", [])), ("marks", snap.get("marks", []))]
        return events

    # ---------- 控制 ----------

    def session(self):
        current = getattr(self.engine, "current", None)
        return current() if callable(current) else None

    def stop(self) -> None:
        session = self.session()
        if session is not None:
            log.info("停止 session")
            session.stop()

    def shutdown(self, timeout: float = 15) -> None:
        """工具要結束：引擎支援就等它收好（存草稿、關瀏覽器），否則只發停止。"""
        closer = getattr(self.engine, "shutdown", None)
        if callable(closer):
            closer(timeout)
        else:
            self.stop()

    def set_view(self, view: str) -> None:
        if view not in ("sidebar", "overlay"):
            raise UserError("外觀只能是側邊欄或覆蓋")
        session = self.session()
        self._apply_view(view)
        if session is not None:
            session.set_view(view)        # 引擎會發 state（含 view）給所有頁面
        # 沒有 session 時不發 state：閒置的 state 會讓頁面回到首頁，蓋掉剛結束的對話
        # 不發 view 事件：側邊欄收到 view 事件會回送 control view，會來回打轉

    def set_width(self, width) -> None:
        """側邊欄「展開／收合」。外殼不支援或沒有外殼時略過。"""
        if not isinstance(width, int) or not 300 <= width <= 1200:
            raise UserError("寬度不正確")
        setter = getattr(self.shell, "set_sidebar_width", None)
        if callable(setter):
            setter(width)

    def _apply_view(self, view: str) -> None:
        self._view = view
        if self.shell is not None:
            try:
                self.shell.set_view(view)
            except Exception:  # noqa: BLE001 視窗切換失敗不影響流程，記下來
                log.exception("切換外觀失敗")

    @property
    def view(self) -> str:
        return self._view

    def shell_info(self) -> dict:
        if self.shell is None:
            return {"available": False, "view": self._view, "scale": 1, "screen": [0, 0, 0, 0],
                    "clickthrough": False}
        info = dict(self.shell.info())
        info.setdefault("view", self._view)
        return info
