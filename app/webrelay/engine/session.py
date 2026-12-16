"""對話式工作階段：執行（RunSession）與建立範本（BuildSession）。

每個工作階段在背景執行緒跑，需要人時呼叫 ask() 停下來等回覆。前端輪詢 state(since) 取得新訊息。

訊息種類（kind）：
- text      一般說明
- step      正在做的步驟（含畫面標記 highlight）
- choices   要使用者選一個
- input     要使用者輸入文字
- point     要使用者在畫面上點出元素（「指給我看」）
- check     檢查點結果（data 為讀到的值，ok 為是否符合規則）
- error     出錯（含截圖位置與畫面掃描）
- done      完成

出錯處理照設計稿：整個流程視為原子，不做「回上一步」；重開到乾淨狀態，用同一份輸入重跑到出錯前一步，
再切成逐步模式讓使用者修正。
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from datetime import datetime

from .. import model
from ..drivers import ElementNotFound, get_driver
from ..logs import log

SESSIONS: dict[str, "Session"] = {}
MAX_SESSIONS = 20
STEP_DELAY = 0.5  # 示範用：讓人看得到每一步


class Stopped(Exception):
    pass


def get_session(session_id: str) -> "Session":
    if not re.fullmatch(r"[a-f0-9]{12}", session_id or "") or session_id not in SESSIONS:
        raise LookupError("找不到這個工作階段，請重新開始")
    return SESSIONS[session_id]


class Session:
    kind = ""

    def __init__(self, system: str = "SAP", mode: str = "auto"):
        self.id = uuid.uuid4().hex[:12]
        self.system = system
        self.mode = mode  # auto 全自動、step 逐步確認、repair 修復
        self.status = "running"
        self.messages: list[dict] = []
        self.highlight: dict | None = None
        self.driver = get_driver(system)
        self._lock = threading.Lock()
        self._reply: dict | None = None
        self._replied = threading.Event()
        self._stopped = False
        self.finished = False
        while len(SESSIONS) >= MAX_SESSIONS:  # 留最近的，舊的丟掉
            SESSIONS.pop(next(iter(SESSIONS)))
        SESSIONS[self.id] = self

    # ---------- 對話 ----------

    def say(self, kind: str = "text", text: str = "", **extra) -> dict:
        with self._lock:
            message = {"seq": len(self.messages) + 1, "role": "relay", "kind": kind, "text": text, **extra}
            self.messages.append(message)
            return message

    def ask(self, kind: str, text: str, **extra) -> dict:
        """停下來等使用者回覆。回覆內容會以使用者訊息顯示在對話裡。"""
        self.status = "waiting"
        message = self.say(kind, text, waiting=True, **extra)
        self._replied.clear()
        while not self._replied.wait(0.2):
            if self._stopped:
                raise Stopped()
        with self._lock:
            reply = self._reply or {}
            self._reply = None
        self.status = "running"
        return reply

    def reply(self, body: dict) -> None:
        with self._lock:
            pending = next((m for m in reversed(self.messages) if m.get("waiting")), None)
            if pending is None:
                raise ValueError("目前沒有等待回覆的問題")
            pending["waiting"] = False
            label = str(body.get("label") or body.get("value") or "")[:200]
            self.messages.append({"seq": len(self.messages) + 1, "role": "user", "kind": "text", "text": label})
            self._reply = body
        self._replied.set()

    def stop(self) -> None:
        self._stopped = True
        self.status = "stopped"

    def mark(self, element: dict | None, note: str = "", tone: str = "info") -> None:
        """畫面標記：覆蓋層畫框、側邊欄顯示在哪裡。"""
        self.highlight = None if element is None else {"name": element.get("name"), "box": element.get("box"),
                                                       "note": note, "tone": tone}

    def state(self, since: int = 0) -> dict:
        with self._lock:
            messages = [m for m in self.messages if m["seq"] > since]
            waiting = next((m["seq"] for m in reversed(self.messages) if m.get("waiting")), None)
            return {"id": self.id, "kind": self.kind, "status": self.status, "mode": self.mode,
                    "system": self.system, "highlight": self.highlight, "messages": messages,
                    "waiting_seq": waiting,  # 只有這一則問題可以回答，其他的按鈕停用
                    "screen": self.driver.screen() if hasattr(self.driver, "screen") else None,
                    **self.extra_state()}

    def extra_state(self) -> dict:
        return {}

    def start(self) -> "Session":
        threading.Thread(target=self._main, daemon=True).start()
        return self

    def _main(self) -> None:
        try:
            self.run()
        except Stopped:
            self.say("text", "已停止。下次可以從頭或從安全點重新開始。")
        except Exception:  # noqa: BLE001 細節只寫進日誌
            log.error("工作階段發生錯誤 session=%s", self.id, exc_info=True)
            self.status = "failed"
            self.say("error", "發生未預期的錯誤，詳細內容已記錄在 workspace/logs。")
        finally:
            self.finished = True

    def run(self) -> None:
        raise NotImplementedError


class RunSession(Session):
    kind = "run"

    def __init__(self, flow: dict, inputs: dict, mode: str = "auto"):
        super().__init__(flow.get("system", "SAP"), mode if mode in ("auto", "step") else "auto")
        self.flow = flow
        self.inputs = {str(k): str(v)[:500] for k, v in (inputs or {}).items()}
        self.steps = [{"id": s.get("id"), "label": s.get("label", ""), "mode": s.get("mode", "auto"),
                       "status": "pending"} for s in flow["steps"]]
        self.current = -1

    def extra_state(self) -> dict:
        return {"flow": {"id": self.flow["id"], "name": self.flow["name"]}, "steps": self.steps,
                "current": self.current}

    def run(self) -> None:
        self.say("text", f"開始執行「{self.flow['name']}」。"
                 + ("每一步都會先問你。" if self.mode == "step" else "自動執行，需要你的時候會停下來。"))
        index = 0
        while index < len(self.flow["steps"]):
            index = self._run_step(index)
        self.status = "done"
        self.mark(None)
        self.say("done", "流程跑完了，所有檢查點都通過。")
        log.info("執行完成 flow=%s steps=%d", self.flow["id"], len(self.steps))

    def _run_step(self, index: int, replay: bool = False) -> int:
        """執行一步，回傳下一步的位置。"""
        step = self.flow["steps"][index]
        self.current = index
        self.steps[index]["status"] = "running"
        number = index + 1
        element = None
        if step.get("element"):
            try:
                element = self.driver.locate(step["element"])
            except ElementNotFound:
                return self._repair(index, step)
            self.mark(element, step.get("label", ""))

        if not replay and (self.mode == "step" or step.get("mode") == "confirm") and step["action"] not in ("manual", "final"):
            answer = self.ask("choices", f"第 {number} 步：{step.get('label')}。要執行嗎？", step=number,
                              choices=[{"value": "go", "label": "執行這一步"}, {"value": "stop", "label": "停止"}])
            if answer.get("value") == "stop":
                raise Stopped()

        action = step["action"]
        value = model.fill(step.get("value", ""), self.inputs)
        if action == "open":
            self.driver.open(value)
            self.say("step", f"第 {number} 步：{step.get('label')}", step=number)
        elif action == "input":
            self.driver.input(step["element"], value)
            self.say("step", f"第 {number} 步：在「{step['element']}」輸入 {value}", step=number)
        elif action == "click":
            self.driver.click(step["element"])
            self.say("step", f"第 {number} 步：按「{step['element']}」", step=number)
        elif action == "check":
            data = self.driver.read(step["element"])
            ok = _check(data, step.get("rule", {}))
            self.say("check", f"第 {number} 步：{step.get('label')}", step=number, data=data,
                     rule=step.get("rule", {}), ok=ok)
            if not ok and not replay:
                self.mark(element, "結果和規則不符", "warn")
                answer = self.ask("choices", "讀到的結果和規則不符，要怎麼做？", step=number,
                                  choices=[{"value": "go", "label": "我確認過，繼續"}, {"value": "stop", "label": "停止"}])
                if answer.get("value") == "stop":
                    raise Stopped()
        elif action in ("manual", "final"):
            if replay:
                return index  # 重跑停在需要人的步驟前
            text = (f"第 {number} 步要由你自己操作：{step.get('label')}。"
                    + ("這一步會改資料，工具不會替你按。" if action == "final" else "")
                    + "完成後按「完成」。")
            self.ask("choices", text, step=number, tone="human",
                     choices=[{"value": "done", "label": "完成"}])
        self.steps[index]["status"] = "done"
        if not replay:
            time.sleep(STEP_DELAY)
        return index + 1

    def _repair(self, index: int, step: dict) -> int:
        number = index + 1
        self.steps[index]["status"] = "failed"
        self.mark(None)
        self.mode = "repair"
        log.info("找不到元素 flow=%s step=%d", self.flow["id"], number)
        scan = self.driver.scan()
        answer = self.ask(
            "error", f"第 {number} 步找不到「{step['element']}」。可能是畫面改版了。", step=number,
            detail={"元素": step["element"], "畫面上找到的元素數": len(scan)},
            choices=[{"value": "point", "label": "指給我看"},
                     {"value": "rerun", "label": f"重開並重跑到第 {number} 步"},
                     {"value": "stop", "label": "停止"}])
        if answer.get("value") == "stop":
            raise Stopped()
        if answer.get("value") == "rerun":
            self._rerun_to(index)
            return self._repair(index, step)
        point = self.ask("point", f"請在畫面上點正確的「{step['element']}」。", step=number, element=step["element"])
        box = point.get("box")
        if not (isinstance(box, list) and len(box) == 4):
            self.say("text", "沒有收到位置，再試一次。")
            return self._repair(index, step)
        self.driver.remember(step["element"], box)
        self.mark({"name": step["element"], "box": box}, "你指的位置", "ok")
        update = self.ask("choices", "記下新的線索了。要更新元素字典嗎？更新會先送給開發者審核，再讓大家共用。",
                          step=number, choices=[{"value": "propose", "label": "更新（送審）"},
                                                {"value": "once", "label": "只有這次用"}])
        if update.get("value") == "propose":
            model.propose_update(step["element"], {"box": box, "by": "指給我看",
                                                   "at": datetime.now().isoformat(timespec="seconds")})
        self.say("text", "從這一步繼續，接下來每一步都會先問你。整個流程跑完沒問題才寫回流程模型。")
        self.mode = "step"
        self.steps[index]["status"] = "pending"
        return index

    def _rerun_to(self, index: int) -> None:
        start = max((i for i in range(index) if self.flow["steps"][i].get("safe_point")), default=0)
        self.say("text", f"重開到乾淨狀態，用同一份輸入從第 {start + 1} 步重跑到第 {index} 步。")
        self.driver.reset()
        for i in range(len(self.steps)):
            if i >= start:
                self.steps[i]["status"] = "pending"
        i = start
        while i < index:
            nxt = self._run_step(i, replay=True)
            if nxt == i:
                break
            i = nxt


def _check(data: dict, rule: dict) -> bool:
    for key, expression in rule.items():
        match = re.fullmatch(r"\s*(>=|<=|>|<|==)\s*(-?\d+(?:\.\d+)?)\s*", str(expression))
        if not match or key not in data:
            return False
        actual = float(str(data[key]).replace(",", ""))
        target = float(match.group(2))
        if not {">": actual > target, "<": actual < target, ">=": actual >= target,
                "<=": actual <= target, "==": actual == target}[match.group(1)]:
            return False
    return True


class BuildSession(Session):
    """建立範本：一步一步問，答案寫進流程草稿。前端即時畫出流程圖。"""

    kind = "build"

    def __init__(self, system: str = "SAP"):
        super().__init__(system)
        self.flow: dict = {"id": "", "name": "", "system": system, "start": {}, "variables": [], "steps": []}

    def extra_state(self) -> dict:
        return {"flow": self.flow}

    def _add(self, **step) -> None:
        step.setdefault("mode", "auto")
        step["id"] = f"s{len(self.flow['steps']) + 1}"
        self.flow["steps"].append(step)

    def run(self) -> None:
        system = self.ask("choices", "要在哪個系統建立流程？",
                          choices=[{"value": "SAP", "label": "SAP"}, {"value": "網頁", "label": "網頁"}])["value"]
        self.system = self.flow["system"] = system if system in ("SAP", "網頁") else "SAP"
        self.driver = get_driver(self.system)
        if self.system == "SAP":
            tcode = self.ask("input", "要進哪個交易代碼？", placeholder="例如 VA05").get("value", "").strip().upper()
            self.flow["start"] = {"tcode": tcode}
            self._add(action="open", label=f"進入 {tcode}", value=tcode, safe_point=True)
        else:
            url = self.ask("input", "網址是什麼？我會開啟並等畫面載入完成。", placeholder="https://").get("value", "").strip()
            self.flow["start"] = {"url": url}
            self._add(action="open", label="開啟網頁", value=url, safe_point=True)
        self.driver.open("")
        self.say("text", "已經開好了。剛進入的畫面我先標成安全點，之後出錯可以從這裡重開。")
        loop_label = None
        while True:
            choice = self.ask("choices", "下一步要做什麼？", choices=[
                {"value": "click", "label": "自動：點一個按鈕"},
                {"value": "input", "label": "自動：在欄位輸入"},
                {"value": "check", "label": "加檢查點"},
                {"value": "manual", "label": "這步我自己操作"},
                {"value": "loop", "label": "接下來的步驟要重複" if not loop_label else "結束重複區段"},
                {"value": "final", "label": "最後一步由我按"},
                {"value": "finish", "label": "完成建立"},
            ]).get("value")
            if choice == "finish":
                break
            if choice == "loop":
                if loop_label:
                    loop_label = None
                    self.say("text", "重複區段結束。")
                else:
                    loop_label = self.ask("input", "要依什麼重複？", placeholder="例如 Excel 每一列").get("value") or "每一列"
                continue
            extra = {"loop": loop_label} if loop_label else {}
            if choice in ("click", "input", "check", "final"):
                element = self._point({"click": "請在畫面上點要按的地方。", "input": "請在畫面上點要輸入的欄位。",
                                       "check": "要讀哪裡的值？請在畫面上點。",
                                       "final": "最後要你自己按的是哪個按鈕？請在畫面上點。"}[choice])
                if element is None:
                    continue
            if choice == "click":
                self._add(action="click", label=f"按{element['label']}", element=element["name"], **extra)
            elif choice == "input":
                self._input_step(element, extra)
            elif choice == "check":
                rule = self.ask("input", "規則是什麼？", placeholder="例如 > 0（筆數大於 0）").get("value", "> 0")
                self._add(action="check", label=f"檢查{element['label']}", element=element["name"],
                          rule={"筆數": rule.strip() or "> 0"}, **extra)
            elif choice == "manual":
                text = self.ask("input", "這一步要做什麼？我會在執行時提醒你。", placeholder="例如 登入").get("value", "手動操作")
                self._add(action="manual", label=text, mode="manual", **extra)
            elif choice == "final":
                self._add(action="final", label=f"由你按「{element['label']}」", element=element["name"], mode="manual", **extra)
            self.mark(None)
        name = self.ask("input", "幫這個流程取個名字。", placeholder="例如 客戶訂單清單下載").get("value", "").strip() or "未命名流程"
        self.flow["name"] = name
        self.flow["id"] = f"flow-{self.id[:8]}"
        self.flow["updated_by"] = ""
        model.save_flow(self.flow)
        self.status = "done"
        self.say("done", f"「{name}」建好了，共 {len(self.flow['steps'])} 步。流程圖在右邊，也可以馬上試跑。",
                 flow_id=self.flow["id"])
        log.info("建立流程 steps=%d", len(self.flow["steps"]))

    def _point(self, prompt: str) -> dict | None:
        while True:
            answer = self.ask("point", prompt)
            box = answer.get("box")
            element = None
            if isinstance(box, list) and len(box) == 4:
                element = self.driver.element_at(box[0] + box[2] / 2, box[1] + box[3] / 2)
            if element is None:
                self.say("text", "那裡沒有可以操作的元素，再點一次。")
                continue
            self.mark(element, "是這個嗎？")
            sure = self.ask("choices", f"是「{element['label']}」嗎？", choices=[
                {"value": "yes", "label": "是"}, {"value": "again", "label": "重新指"}, {"value": "cancel", "label": "取消"}])
            if sure.get("value") == "yes":
                return element
            self.mark(None)
            if sure.get("value") == "cancel":
                return None

    def _input_step(self, element: dict, extra: dict) -> None:
        source = self.ask("choices", f"「{element['label']}」的值從哪裡來？", choices=[
            {"value": "fixed", "label": "固定值"}, {"value": "variable", "label": "執行前填（變數）"},
            {"value": "excel", "label": "Excel 欄位"}, {"value": "previous", "label": "前一步讀到的值"}]).get("value")
        if source == "fixed":
            value = self.ask("input", "固定值是什麼？").get("value", "")
        else:
            name = self.ask("input", {"variable": "變數叫什麼？執行前的表單會用這個名字。",
                                      "excel": "對應 Excel 的哪一欄？",
                                      "previous": "要用前面讀到的哪個值？"}.get(source, "變數名稱"),
                            placeholder=element["label"]).get("value", "").strip() or element["label"]
            value = f"{{{name}}}"
            if not any(v["name"] == name for v in self.flow["variables"]):
                variable = {"name": name, "label": name}
                if source == "excel":
                    variable.update(source="excel", column=name)
                elif source == "previous":
                    variable.update(source="previous")
                self.flow["variables"].append(variable)
        self._add(action="input", label=f"填{element['label']}", element=element["name"], value=value, **extra)
