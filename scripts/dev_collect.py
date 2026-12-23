"""0.5.0 建立引導的假引擎：給 dev_mock.py 用，讓卡片能真的走完一次（docs/contracts.md 第 5.1 節）。

例子是「公司 › 報告 › 附件」三層。資料全是假的；數量、預覽、需要再確認都在這裡算，前端只負責畫。
真正的引擎在 PR 6 接上（engine/collect.py），前端不用改。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import Any

LEVELS = ["公司", "報告", "附件"]
TOTAL = 7
NUMBER = {"where": 1, "before": 2, "steps": 2, "list": 3, "pick": 4, "actions": 5, "output": 6, "trial": 7}
TABS = [{"id": "t1", "title": "公司公開資料", "host": "reports.example.com"}, {"id": "t2", "title": "基金查詢", "host": "fund.example.com"}]
ITEMS = {
    0: [("示範電子", "2026-12-18"), ("範例材料", "2026-12-15"), ("樣本科技", "2026-12-11"), ("測試精密", "2026-11-28"),
        ("假設光電", "2026-11-20"), ("示範化工", "日期沒有寫"), ("範例航運", "2026-10-07"), ("樣本食品", "2026-10-02"),
        ("虛構生技", "2026-08-02"), ("測試紡織", "2026-07-15"), ("假設鋼鐵", "2026-06-30"), ("虛構百貨", "2026-05-08")],
    1: [("2026 第 3 季報告", "2026-11-12"), ("2026 第 2 季報告", "2026-08-13"), ("2026 第 1 季報告", "2026-05-14"), ("2025 年度報告", "2026-03-20"),
        ("2025 第 3 季報告", "2025-11-13"), ("2025 第 2 季報告", "2025-08-14"), ("2025 第 1 季報告", "2025-05-15"), ("2024 年度報告", "2025-03-21")],
    2: [("合併財務報告.pdf", "2.1 MB"), ("財務附表.xlsx", "340 KB"), ("查核意見.pdf", "180 KB")],
}
# 每一種清單：代號、名稱、說明、包含第幾個項目
SETS = {
    0: [("all", "這一頁的公司", "整張表格", range(12)), ("group", "只有「電子業」的公司", "和點的同一組", (0, 2, 3, 4, 8)), ("new", "只有標「新」的公司", "和點的同一種", (0, 1, 2))],
    1: [("all", "這家公司的報告", "整排", range(8)), ("year", "「2026 年」的報告", "和點的同一組", (0, 1, 2))],
    2: [("all", "這份報告的附件", "整排", range(3)), ("pdf", "只要 PDF", "同一種檔案", (0, 2))],
}
TEXT_OPS = [{"value": "contains", "label": "包含"}, {"value": "starts_with", "label": "開頭是"}, {"value": "is", "label": "是"}]
DATE_OPS = [{"value": "within", "label": "最近"}, {"value": "after", "label": "晚於"}]
CLEAN = {"digits": "只留數字", "trim": "去掉前後空白", "after": "只留這個字前面的", "date": "改成 2026-12-23 這種日期"}
PRIMARY, DEFAULT = "primary", "default"

# 改了這種卡片，要再確認哪些（docs/contracts.md 第 5.1 節）
AFFECTS = {"where": {"list", "pick"}, "before": {"list", "pick"}, "steps": {"list", "pick"}, "list": {"pick"}, "actions": {"output"}, "value": {"output"}}


def opt(oid: str, label: str, tone: str = DEFAULT, hint: str | None = None) -> dict:
    return {"id": oid, "label": label, "tone": tone, **({"hint": hint} if hint else {})}


class Collect:
    """一次建立。mock 只用到 emit()、point_delay、lock。"""

    def __init__(self, mock, session) -> None:
        self.mock, self.session = mock, session
        self.seq = 0
        self.waiting: str | None = None
        self.cards: dict[str, dict] = {}                   # 訊息 id → {name, depth, message}
        self.redo: list[str] = []                          # 改了前面的卡片後，還要再問的
        self.rebuild = False                               # 換成另一種來源：前半段重新建立，再回到 redo
        self.later: str | None = None                      # 改前面的卡片時，先放著的那一張
        self.timers: list[threading.Timer] = []
        self.actions: dict[int, list[dict]] = {0: [], 1: [], 2: []}
        self.source = "page"
        self.pointing: tuple[str, Any] | None = None
        self.sid = f"x{id(self)}"                          # 每次都不同：訊息 id 會重複，前端靠這個分辨

    # ---------- 送訊息 ----------

    def start(self) -> None:
        self.state("running")
        self.say("把要做的事做一次給我看，我會照著做完全部。")
        self.ask("where", 0, "要抓的東西在哪裡？", [opt("next", "下一步", PRIMARY)], {
            "from": "page", "tabs": TABS, "tab": "t1", "url": "", "text": "", "count": 0, "first": [], "how": "url",
            "examples": ["", ""], "template": "", "previews": []})

    def state(self, status: str) -> None:
        self.mock.emit("state", {"id": self.sid, "kind": "build", "flow": None, "flow_name": "網頁抓資料", "mode": "step", "status": status,
                                 "view": self.session.state.get("view", "sidebar"), "current": None, "waiting": self.waiting, "guide": "collect"})

    def message(self, kind: str, text: str, **extra) -> dict:
        self.seq += 1
        message = {"id": f"c{self.seq}", "role": "relay", "kind": kind, "text": text, "answered": False,
                   "at": datetime.now().isoformat(timespec="seconds"), **extra}
        self.mock.emit("message", message)
        return message

    def say(self, text: str) -> None:
        self.message("say", text)

    def user(self, text: str) -> None:
        self.message("say", text, role="user")

    def wait(self, message: dict) -> None:
        self.waiting = message["id"]
        self.state("waiting")

    def ask(self, name: str, depth: int, text: str, options: list[dict], data: dict, *, title: str = "", edit: bool = True) -> None:
        for old in self.cards.values():
            if (old["name"], old["depth"]) == (name, depth) and not old["payload"].get("replaced"):
                old["payload"]["replaced"] = True
                self.mock.emit("message", old["message"])
                if old["message"]["id"] == self.later:
                    self.later = None                      # 正好重問到原來那一張：由新的接手
        card = {"name": name, "depth": depth, "data": data}
        payload = {"card": name, "data": data, "level": LEVELS[:depth + 1] if depth else [], "edit": edit, "title": title, "seen": {},
                   "n": None if depth else NUMBER["actions"] if data.get("demo") else NUMBER.get(name), "total": TOTAL}
        card["payload"] = payload
        self.compute(card)
        card["message"] = self.message("card", payload.pop("text", None) or text, options=options, payload=payload)
        self.cards[card["message"]["id"]] = card
        self.wait(card["message"])

    def choose(self, tag: str, text: str, options: list[dict], extra: Any = None) -> None:
        self.pointing = (tag, extra)
        self.wait(self.message("choices", text, options=options))

    def point(self, tag: str, text: str, extra: Any = None, hit: str = "") -> None:
        """請使用者在網頁上點；假裝過一下就點好了。"""
        self.pointing = (tag, extra)
        self.hit = f"點了「{hit}」" if hit else "點好了"
        message = self.message("point", text, payload={"waiting": True}, options=[opt("cancel", "先不要")])
        self.wait(message)
        self.after(self.mock.point_delay, lambda: self.answer({"message": message["id"], "option": "picked"}) if self.waiting == message["id"] else None)

    def after(self, seconds: float, run) -> None:
        def go():
            with self.mock.lock:
                if self.mock.session is self.session and not self.session.ended:
                    run()
        timer = threading.Timer(seconds, go)
        timer.daemon = True
        self.timers.append(timer)
        timer.start()

    def refresh(self, mid: str) -> None:
        card = self.cards[mid]
        self.compute(card)
        self.mock.emit("message", card["message"])

    # ---------- 收回答 ----------

    def answer(self, body: dict) -> str | None:
        """回傳錯誤文字；沒事回 None。"""
        mid = body.get("message", "")
        card = self.cards.get(mid)
        rev = body.get("rev") or {}
        if card and rev:
            seen = card["payload"]["seen"]
            if body.get("draft") and rev["n"] <= seen.get(rev["id"], 0):
                return None
            seen[rev["id"]] = max(rev["n"], seen.get(rev["id"], 0))
        if body.get("reopen"):
            if not card or not card["message"]["answered"]:
                return "這張卡片還沒有答完"
            if self.later is None and self.waiting:
                self.later = self.waiting
            card["message"]["answered"] = False
            card["before"] = repr(card["data"])
            self.mock.emit("message", card["message"])
            self.wait(card["message"])
            return None
        if mid != self.waiting:
            return "這則訊息已經回答過了"
        if card:
            self.edit(card, body.get("values") or {}, body.get("option"))
            if body.get("draft"):
                self.refresh(mid)
                return None
            return self.card_done(mid, card, body.get("option") or "next", body.get("values") or {})
        message = self.session.messages[mid]
        self.mock.emit("message", dict(message, answered=True))
        option = body.get("option")
        label = next((o["label"] for o in message.get("options", []) if o["id"] == option), None)
        self.user(self.hit if option == "picked" else body.get("text") or label or "、".join(str(v) for v in (body.get("values") or {}).values() if v))
        self.waiting = None
        self.state("running")
        self.replied(option, body)
        return None

    def edit(self, card: dict, values: dict, option: str | None) -> None:
        if option in ("add", "remove", "open", "point", "suggest", "clear_history"):      # 這些的 values 是對象，不是欄位
            return
        if "yaml" in values:
            card["yaml_text"] = values["yaml"]
        else:
            card.pop("yaml_text", None)
        card["data"].update({k: v for k, v in values.items() if k != "yaml"})

    def finish(self, card: dict) -> None:
        card["payload"].update(stale=False, why=None)
        card["message"]["answered"] = True
        self.compute(card)
        self.mock.emit("message", card["message"])
        self.waiting = None

    def card_done(self, mid: str, card: dict, option: str, values: dict) -> str | None:
        name, depth, data = card["name"], card["depth"], card["data"]
        if card["payload"].get("blocked") and option in ("next", "yes"):
            return card["payload"]["blocked"]
        # 卡片裡的動作：還留在這張
        if option == "clear_history":
            data["history"] = 0
            self.refresh(mid)
            return None
        if name == "steps":
            if option == "arrived":
                data["recording"] = False
                if data.get("demo"):
                    self.finish(card)
                    self.choose("which", "這一頁有 3 個「下載」，要哪一個？",
                                [opt("name", "名稱有「合併」的", PRIMARY), opt("first", "第 1 個"), opt("all", "全部下載")], depth)
                    return None
                card["message"]["options"] = [opt("next", "可以了", PRIMARY), opt("replay", "重播一次"), opt("again", "重新操作")]
                self.refresh(mid)
                return None
            if option == "again":
                data.update(steps=[], recording=True, dropped=0)
                card["message"]["options"] = [opt("arrived", "到了", PRIMARY)]
                self.refresh(mid)
                self.record(mid)
                return None
            if option == "replay":
                self.say("重播好了，每一步都做得到。")
                self.refresh(mid)
                return None
        if name == "adjust" and option == "refresh":
            data["taken"] = datetime.now().strftime("%m/%d %H:%M")
            self.refresh(mid)
            return None
        if name == "trial" and option == "change":
            data["notes"] = ["按上面任何一行的「修改」，改完會再試一次。"]
            self.refresh(mid)
            return None
        if name == "actions" and option in ("remove", "add", "open", "point", "suggest"):
            if option == "remove":
                self.actions[depth] = data["actions"] = [a for a in data["actions"] if a["id"] != values.get("id")]
                self.refresh(mid)
                return None
            return self.action_step(card, option, values)
        if option == "point":
            self.finish(card)
            self.point("again", "請在網頁上再點一次那個地方。", card)
            return None
        self.finish(card)
        side = (name in ("adjust", "value") or (name, option) in (("list", "more"), ("list", "adjust"), ("before", "record")))
        if self.later is not None and not side:          # 改的是前面的卡片，而且改完了（不是還要再點、再調整）
            self.back(card)
            return None
        self.state("running")
        self.advance(card, option, side)
        return None

    def back(self, card: dict) -> None:
        """前面的卡片改好了：受影響的標成需要再確認，一張一張重新問，再回到原來那一張。"""
        later, self.later = self.later, None
        if repr(card["data"]) != card.get("before"):
            if card["name"] == "where" and self.source != card["data"]["from"]:
                self.start_over(card, later)
                return
            affects = AFFECTS.get(card["name"], set())
            for mid, other in self.cards.items():
                if other["message"]["id"] in self.redo or other["payload"].get("replaced") or other["message"]["id"] == later:
                    continue
                if other["name"] in affects and other["depth"] in (card["depth"], 0 if other["name"] == "output" else card["depth"]) and other["message"]["answered"]:
                    if other["name"] == "pick":
                        other["data"]["items"] = [{"id": str(i), "text": n, "meta": m, "state": "in", "checked": True}
                                                  for i, (n, m) in enumerate(self.members(card["depth"], self.chosen(card["depth"])))]
                    other["payload"].update(stale=True, why=f"因為「{self.title(card)}」改了，請看看這裡還對不對。")
                    self.redo.append(mid)
                    self.mock.emit("message", other["message"])
        self.redo.append(later)
        self.next_redo()

    def start_over(self, card: dict, later: str) -> None:
        """網頁 ↔ 代碼清單：原本的清單和條件不適用，重新建立這幾張；要做的事留著，最後再確認。"""
        for other in self.cards.values():
            if other["depth"] == 0 and other["name"] in ("before", "steps", "list", "adjust", "pick") and not other["payload"].get("replaced"):
                other["payload"]["replaced"] = True
                self.mock.emit("message", other["message"])
                if other["message"]["id"] == later:
                    later = ""
        self.redo = [later] if later else []
        self.rebuild = bool(later)
        self.state("running")
        self.advance(card, "next")

    def rejoin(self) -> bool:
        """前半段重新建好了：回到原來在等的那一張。"""
        if not self.rebuild:
            return False
        self.rebuild = False
        self.next_redo()
        return True

    def previous(self) -> None:
        """「先不要」：回到問之前的那一張。"""
        card = [c for c in self.cards.values() if c["message"]["answered"] and not c["payload"].get("replaced")][-1]
        card["message"]["answered"] = False
        self.refresh(card["message"]["id"])
        self.wait(card["message"])

    def next_redo(self) -> None:
        mid = self.redo.pop(0)
        if self.redo:
            self.later = self.redo[-1]
        card = self.cards.get(mid)
        if card and self.redo:
            self.later = None
            card["message"]["answered"] = False
            self.refresh(mid)
        elif card:
            self.refresh(mid)
        message = card["message"] if card else self.session.messages[mid]
        self.wait(message)

    @staticmethod
    def title(card: dict) -> str:
        return card["payload"].get("title") or {"where": "資料在哪裡", "steps": "先做的操作", "list": "清單", "pick": "要哪幾筆"}.get(card["name"], card["name"])

    # ---------- 下一步 ----------

    def advance(self, card: dict, option: str, side: bool = False) -> None:
        if self.redo and not self.rebuild and not side:
            self.next_redo()
            return
        name, depth = card["name"], card["depth"]
        if name == "where":
            self.source = card["data"]["from"]
            if self.source == "list" and card["data"]["how"] == "type" and not card["data"].get("whole"):
                self.start_recording(columns=["代碼"])
            elif self.source == "list":
                self.ask_actions(0)
            else:
                self.ask("before", 0, "要先操作才看得到資料嗎？",
                         [opt("no", "不用，已經看到了", PRIMARY), opt("record", "要，我操作一次給你看")], {}, edit=False)
        elif name == "before":
            card["payload"]["summary"] = "操作一次" if option == "record" else "不用"
            self.mock.emit("message", card["message"])
            if option == "record":
                self.start_recording(columns=[])
            else:
                self.point("list", "請點其中一家公司。", 0, "示範電子")
        elif name == "steps":
            if self.source == "list":
                self.ask_actions(0)
            else:
                self.point("list", "請點其中一家公司。", 0, "示範電子")
        elif name == "list":
            if option == "more":
                self.point("list", "請再點一個也要的。", depth, ITEMS[depth][1][0])
            elif option == "adjust":
                self.ask_adjust(depth)
            else:
                self.ask_pick(depth)
        elif name == "adjust":
            self.ask_list(depth, card["data"]["chosen"] if option == "next" else None)
        elif name == "pick":
            self.ask_actions(depth)
        elif name == "value":
            self.add(depth, {"kind": "read", "title": f"抓「{card['data']['name']}」", "detail": f"例如 {card['data']['preview'][0][2]}"})
            self.ask_actions(depth)
        elif name == "actions":
            if depth:
                inner = self.actions[depth]
                parent = self.actions[depth - 1]
                parent.append({"id": f"in{depth}", "kind": "inner", "inner": True, "title": f"每一份{LEVELS[depth]}：{'、'.join(a['title'] for a in inner)}" if inner
                               else f"處理裡面的{LEVELS[depth]}", "detail": self.pick_text(depth)})
                self.say(f"「{LEVELS[depth]}」這一層好了，回到「{LEVELS[depth - 1]}」。")
                self.ask_actions(depth - 1)
            else:
                self.ask_output()
        elif name == "output":
            self.trial()
        elif name == "trial":
            if option == "save":
                self.pointing = ("save", None)
                self.wait(self.message("form", "存起來，下次在首頁就能直接執行。", fields=[
                    {"name": "name", "label": "流程名稱", "type": "text", "value": "公司報告附件", "required": True},
                    {"name": "group", "label": "分組", "type": "text", "value": "", "hint": "可以不填"}]))
            else:
                self.message("done", "這是畫面草稿，按這裡之後會開始做全部 96 份。", payload={"outputs": []})
                self.state("done")
                self.mock.emit("end", {})

    def replied(self, option: str | None, body: dict) -> None:
        tag, extra = self.pointing or ("", None)
        self.pointing = None
        if option == "cancel" and tag != "again":
            self.previous()
        elif tag == "list":
            self.ask_list(extra)
        elif tag == "again":
            card = extra
            card["message"]["answered"] = False
            self.refresh(card["message"]["id"])
            self.wait(card["message"])
        elif tag == "action":
            depth, kind = extra
            if kind == "read":
                self.ask("value", depth, "抓到這個值，這樣對嗎？", [opt("next", "對", PRIMARY), opt("point", "重新指一次")], {
                    "name": "資本額", "clean": [{"id": "k1", "op": "digits", "label": CLEAN["digits"]}],
                    "ops": [{"value": k, "label": v, **({"arg": "元"} if k == "after" else {})} for k, v in CLEAN.items()], "preview": []}, title="抓一個值")
            elif kind == "download" and depth == 1:
                self.choose("same", "這份報告裡有 3 個一樣的下載連結，要哪些？", [opt("one", "只要這一個"), opt("all", "同一排 3 個都要", PRIMARY)], depth)
            else:
                titles = {"download": "下載檔案", "table": "抓整張表", "open": "點進去", "steps": "先操作幾步", "when": "有「新」的才做"}
                self.add(depth, {"kind": kind, "title": titles[kind], "detail": "按「下載」" if kind == "download" else None})
                self.ask_actions(depth)
        elif tag == "which":
            detail = {"name": "按名稱有「合併」的「下載」", "first": "按第 1 個「下載」", "all": "3 個「下載」都按"}.get(option, "")
            self.add(extra, {"kind": "open", "title": "點進去", "detail": "點每一筆自己的連結"})
            self.add(extra, {"kind": "download", "title": "下載檔案", "detail": detail})
            self.ask_actions(extra)
        elif tag == "same":
            if option == "all":
                self.go_inner(extra)
            else:
                self.add(extra, {"kind": "download", "title": "下載檔案", "detail": "按「合併財務報告.pdf」"})
                self.ask_actions(extra)
        elif tag == "missing":
            if option != "again":
                for a in self.actions[2]:
                    a["optional"] = option == "skip"
            self.choose("twin", "連續 3 份報告打開的內容都一樣：2026 第 3 季、第 2 季、第 1 季。步驟可能沒有跟著每一筆走。",
                        [opt("again", "重新示範", PRIMARY), opt("go", "這是對的，繼續")])
        elif tag == "twin":
            if option == "again":
                self.say("好，用「範例材料」再示範一次。")
            self.trial_card()
        elif tag == "save":
            self.message("done", f"存好了：「{(body.get('values') or {}).get('name') or '公司報告附件'}」（畫面草稿，沒有真的存）。", payload={"outputs": []})
            self.waiting = None
            self.state("done")
            self.mock.emit("end", {})

    # ---------- 每一種卡片 ----------

    def start_recording(self, columns: list[str]) -> None:
        self.ask("steps", 0, "請操作一次給我看", [opt("arrived", "到了", PRIMARY)],
                 {"recording": True, "dropped": 0, "columns": columns, "steps": []}, edit=False)
        self.record(self.waiting)

    def record(self, mid: str) -> None:
        columns = self.cards[mid]["data"]["columns"]
        if self.cards[mid]["data"].get("demo"):
            demo = [{"id": "d1", "text": "點這一筆，打開它的網頁"}, {"id": "d2", "text": "按「附件」"}, {"id": "d3", "text": "按「下載」"}]
        else:
            demo = [{"id": "p1", "text": "按「財務報告」"}, {"id": "p2", "text": "「年度」選 115", "value": "115", "source": "ask"}]
        if columns:
            demo += [{"id": "p3", "text": "「代碼」輸入 0050", "value": "0050", "source": "column", "column": columns[0]}]
        if not self.cards[mid]["data"].get("demo"):
            demo += [{"id": "p4", "text": "按「查詢」"}]
        split = 2 if columns else len(demo)

        def add(i: int) -> None:
            data = self.cards[mid]["data"]
            if self.waiting != mid or not data["recording"]:
                return
            data["steps"] = data["steps"] + [dict(demo[i], where="once" if i < split else "each")]
            data["dropped"] = i
            self.refresh(mid)
            if i + 1 < len(demo):
                self.after(self.mock.point_delay / 2, lambda: add(i + 1))
        self.after(self.mock.point_delay / 2, lambda: add(0))

    def ask_list(self, depth: int, chosen: str | None = None) -> None:
        choices = [{"id": i, "label": label, "hint": hint, "count": len(at), "sample": [n for n, _ in self.members(depth, i)[:3]]}
                   for i, label, hint, at in SETS[depth]]
        self.ask("list", depth, "", [opt("yes", "對", PRIMARY), opt("more", "再點一個也要的"), opt("adjust", "進階調整")],
                 {"label": LEVELS[depth], "choices": choices, "chosen": chosen or "all"}, title=f"{LEVELS[depth]}清單", edit=False)

    @staticmethod
    def members(depth: int, chosen: str) -> list[tuple[str, str]]:
        return [ITEMS[depth][i] for i in next(s[3] for s in SETS[depth] if s[0] == chosen)]

    def chosen(self, depth: int) -> str:
        found = [c["data"]["chosen"] for c in self.cards.values() if c["name"] == "list" and c["depth"] == depth]
        return found[-1] if found else "all"

    def ask_adjust(self, depth: int) -> None:
        self.ask("adjust", depth, "進階調整", [opt("next", "用這一種", PRIMARY), opt("refresh", "用現在的網頁更新"), opt("cancel", "取消")], {
            "taken": "12/23 15:30", "chosen": "all", "items": [], "count": 0,
            "choices": [{"id": i, "label": label, "count": len(at)} for i, label, _h, at in SETS[depth]],
            "rules": [{"id": "unit", "label": "一筆是", "value": "row", "options": [{"value": "row", "label": "表格的一列"}, {"value": "card", "label": "一個區塊"}]},
                      {"id": "reach", "label": "範圍", "value": "page", "options": [{"value": "page", "label": "整頁"}, {"value": "group", "label": "和點的同一組"}]},
                      {"id": "kind", "label": "種類", "value": "any", "options": [{"value": "any", "label": "全部種類"}, {"value": "same", "label": "和點的同一種"}]},
                      {"id": "gray", "label": "變灰的項目", "value": "yes", "options": [{"value": "yes", "label": "也要"}, {"value": "no", "label": "不要"}]}]},
                 title="進階調整")

    def ask_pick(self, depth: int) -> None:
        data = {"mode": "all", "fields": [{"name": LEVELS[depth], "ops": TEXT_OPS}, {"name": "日期", "ops": DATE_OPS}], "where": [], "counts": {}, "items": [
            {"id": str(i), "text": n, "meta": m, "state": "in", "checked": True} for i, (n, m) in enumerate(self.members(depth, self.chosen(depth)))]}
        if depth == 0:
            data.update(mode="where", where=[{"id": "w1", "field": "日期", "op": "within", "value": "3 個月"}])
        if depth == 1:
            data.update(only_new=False, retry_failed=True, history=24, identify={
                "value": "link", "options": [{"value": "link", "label": "報告的網址"}, {"value": "name", "label": "報告的名稱"}], "note": ""})
        self.ask("pick", depth, f"要哪幾{'家' if depth == 0 else '份'}{LEVELS[depth]}？", [opt("next", "下一步", PRIMARY)], data, title=f"要哪些{LEVELS[depth]}")

    def ask_actions(self, depth: int) -> None:
        if self.rejoin():
            return
        unit = "家公司" if depth == 0 else "份" + LEVELS[depth]
        who = "筆" if self.source == "list" else unit
        done = opt("next", "下一步" if depth == 0 else f"這一層好了，回到「{LEVELS[depth - 1]}」", PRIMARY)
        self.ask("actions", depth, f"每一{who}要做什麼？", [done], {
            "item": "0050" if self.source == "list" else ITEMS[depth][0][0], "actions": self.actions[depth],
            "add": [{"id": "demo", "label": "示範一次給我看"}, {"id": "download", "label": "下載檔案"}, {"id": "read", "label": "抓幾個值"}],
            "more": [{"id": "table", "label": "抓整張表", "hint": "整張表放進 Excel 的一個工作表"},
                     {"id": "open", "label": "先點進去", "hint": "打開這一筆，再決定要做什麼"},
                     {"id": "steps", "label": "先操作幾步", "hint": "例如切換分頁、按「展開」"},
                     *([{"id": "inner", "label": "裡面還有一排要處理", "hint": f"例如每一{who}裡面的{LEVELS[depth + 1]}"}] if depth < 2 else []),
                     {"id": "when", "label": "有些筆才要做", "hint": "看到某個字或某個按鈕才做"}]}, title=f"每一{who}要做的事")

    def action_step(self, card: dict, option: str, values: dict) -> None:
        depth = card["depth"]
        self.finish(card)
        self.state("running")
        kind = values.get("kind")
        if option == "point":
            self.point("again", "請在網頁上再點一次那個地方。", card)
        elif option == "open":
            action = next((a for a in self.actions[depth] if a["id"] == values.get("id")), {})
            if action.get("inner"):
                self.actions[depth] = [a for a in self.actions[depth] if a is not action]
                self.ask_actions(depth + 1)
            else:
                self.pointing = None
                self.actions[depth] = [a for a in self.actions[depth] if a is not action]
                self.pointing = ("action", (depth, "read"))
                self.replied("picked", {})
        elif kind == "demo":
            item = "0050" if self.source == "list" else ITEMS[depth][0][0]
            card["payload"]["summary"] = "正在示範"
            self.mock.emit("message", card["message"])
            self.ask("steps", depth, f"用「{item}」示範一次", [opt("arrived", "這一筆做完了", PRIMARY)], {
                "recording": True, "demo": True, "dropped": 0, "columns": [], "steps": [],
                "hint": "網頁照常使用：點進去、按下載。其他的會照做，不用回到清單。"}, title=f"示範「{item}」", edit=False)
            self.record(self.waiting)
        elif option == "suggest" or kind == "inner":
            self.go_inner(depth)
        else:
            asks = {"download": "請在網頁上按你要下載的檔案。", "read": "請點你要抓的值。", "table": "請點表格裡任何一格。", "open": "請點要打開的連結。",
                    "steps": "請操作一次，做完再點一下空白處。", "when": "請點能分辨的地方，例如「新」這個字。"}
            self.point("action", asks[kind], (depth, kind), {"download": "下載", "read": "新台幣 1,250,000 元"}.get(kind, ""))

    def go_inner(self, depth: int) -> None:
        for card in self.cards.values():
            if (card["name"], card["depth"]) == ("actions", depth) and not card["payload"].get("replaced") and not self.actions[depth]:
                card["payload"]["summary"] = f"正在設定裡面的{LEVELS[depth + 1]}"
                self.mock.emit("message", card["message"])
        self.actions[depth + 1] = []
        self.say(f"接下來處理每一{'家' if depth == 0 else '份'}{LEVELS[depth]}裡面的「{LEVELS[depth + 1]}」。")
        self.point("list", f"請點其中一份{LEVELS[depth + 1]}。", depth + 1, ITEMS[depth + 1][0][0])

    def add(self, depth: int, action: dict) -> None:
        self.actions[depth] = self.actions[depth] + [dict({k: v for k, v in action.items() if v}, id=f"a{depth}{len(self.actions[depth])}{self.seq}")]

    def ask_output(self) -> None:
        self.ask("output", 0, "要交出什麼？", [opt("next", "先試做 3 筆", PRIMARY)], {
            "filename": "{公司}_{報告}_{原檔名}", "filename_preview": "", "vars": ["{公司}", "{報告}", "{原檔名}", "{日期}", "{序號}"], "template": "",
            "sheets": [{"id": "s2", "name": "附件", "on": True, "columns": [
                {"id": "公司", "name": "公司", "on": True, "from": "上面那一層"}, {"id": "報告", "name": "報告", "on": True, "from": "上面那一層"},
                {"id": "附件", "name": "附件", "on": True}, {"id": "檔案", "name": "檔案", "on": True}]},
                {"id": "s0", "name": "公司", "on": False, "columns": [{"id": "公司", "name": "公司", "on": True}, {"id": "資本額", "name": "資本額", "on": True}]}]})

    def trial(self) -> None:
        self.message("progress", "試做：示範電子 › 2026 第 3 季報告 › 合併財務報告.pdf")
        self.choose("missing", "「查核意見」3 份報告中有 1 份沒有，要怎麼處理？",
                    [opt("skip", "沒有就跳過", PRIMARY), opt("fail", "算失敗"), opt("again", "重新指一次")])

    def trial_card(self) -> None:
        self.ask("trial", 0, "試做完成", [opt("run", "全部執行", PRIMARY), opt("change", "修改"), opt("save", "存起來")], {
            "rows": [{"text": "示範電子", "depth": 0, "status": "ok", "detail": "資本額 1250000"}, {"text": "2026 第 3 季報告", "depth": 1, "status": "ok"},
                     {"text": "合併財務報告.pdf", "depth": 2, "status": "ok", "detail": "示範電子_2026 第 3 季報告_合併財務報告.pdf"},
                     {"text": "範例材料", "depth": 0, "status": "partial"}, {"text": "2026 第 3 季報告", "depth": 1, "status": "partial"},
                     {"text": "查核意見.pdf", "depth": 2, "status": "skipped", "detail": "這份報告沒有這個附件"}],
            "notes": ["3 家公司中有 1 家找不到「資本額」。"], "estimate": "全部是 12 家公司，平均 8 份報告，大約 96 份、25 分鐘。"}, edit=False)

    # ---------- 重算 ----------

    def pick_text(self, depth: int) -> str:
        found = [c for c in self.cards.values() if c["name"] == "pick" and c["depth"] == depth]
        return found[-1]["payload"]["summary"] if found else ""

    def compute(self, card: dict) -> None:
        payload, data = card["payload"], card["data"]
        payload["data"] = data
        payload["blocked"] = None
        getattr(self, "compute_" + card["name"], lambda *_: None)(payload, data, card)
        if payload.get("yaml") is not None or "yaml_text" in card:
            text = card.get("yaml_text")
            payload["yaml_error"] = None
            if text is not None:
                payload["yaml"] = text
                bad = next((i for i, line in enumerate(text.split("\n"), 1) if line.strip() and not re.match(r"\s*(- |#|[^\s:]+:)", line)), None)
                if bad:
                    payload["yaml_error"] = {"line": bad, "message": "這一行要寫成「名稱: 內容」。"}
                    payload["blocked"] = "規則有錯，改好才能繼續。"
        if card.get("message"):
            card["message"]["payload"] = payload

    def compute_where(self, payload, data, card) -> None:
        if data["from"] == "page":
            tab = next((t for t in data["tabs"] if t["id"] == data["tab"]), None)
            payload["summary"] = tab["title"] if tab else data["url"] or "貼上網址"
            if not tab and not re.match(r"https?://[^/\s]+", data["url"]):
                payload["blocked"] = "請貼上 http:// 或 https:// 開頭的網址。"
            payload["yaml"] = 'start:\n  url: "https://reports.example.com/companies"'
            return
        codes = [line.split("\t")[0].strip() for line in data["text"].splitlines() if line.strip()]
        data["whole"] = bool(codes) and all(re.match(r"https?://", c) for c in codes)
        codes = codes[1:] if codes and not re.search(r"\d", codes[0]) else codes
        data.update(count=len(codes), first=codes[:3], template="", previews=[])
        payload["summary"] = f"清單 {len(codes)} 筆"
        payload["yaml"] = "items:\n  from: list\n  key: [代碼]"
        if not codes:
            payload["blocked"] = "請先貼上清單。"
        elif data["whole"]:
            payload["yaml"] = "items:\n  from: list\n  key: [網址]\n  url: \"{網址}\""
        elif data["how"] == "url":
            a, b = (x.strip() for x in data["examples"])
            hit = next((c for c in codes if c in a and any(d in b and a.replace(c, "\0") == b.replace(d, "\0") for d in codes if d != c)), None)
            if hit:
                data["template"] = a.replace(hit, "{代碼}")
                data["previews"] = [re.sub(r"https?://[^/]+", "…", a.replace(hit, c)) for c in codes[:3]]
                payload["yaml"] += f'\n  url: "{data["template"]}"'
            else:
                payload["blocked"] = "兩個網址不同的地方要是清單裡的代碼。對不上時，改選「在網頁上輸入」。" if a and b else "請貼兩筆的網址，我會找出哪一段是代碼。"

    def compute_steps(self, payload, data, card) -> None:
        n = len(data["steps"])
        payload["summary"] = f"記下 {n} 步"
        payload["yaml"] = None if data["recording"] or data.get("demo") else "before:\n" + "\n".join(
            f"  - {'choose' if s.get('value') else 'click'}: {s['text'].split('「')[1].split('」')[0]}" for s in data["steps"])
        if not n and not data["recording"]:
            payload["blocked"] = "還沒有步驟。"

    def compute_list(self, payload, data, card) -> None:
        now = next(c for c in data["choices"] if c["id"] == data["chosen"])
        unit = "家" if card["depth"] == 0 else "份"
        payload["summary"] = f"{now['label']}，{now['count']} {unit}"
        payload["yaml"] = "items:\n  from: page\n  row: table.list tbody tr\n  key: [連結]" + ("" if data["chosen"] == "all" else "\npick:\n  where:\n    - {field: 組別, op: is, value: 電子業}")
        text = f"找到 {now['count']} {unit}{data['label']}，對嗎？"
        if card.get("message"):
            card["message"]["text"] = text
        else:
            payload["text"] = text          # ask() 拿去當這則訊息的文字

    def compute_adjust(self, payload, data, card) -> None:
        rules = {r["id"]: r["value"] for r in data["rules"]}
        names = [n for n, _ in ITEMS[card["depth"]]]
        keep = {n for n, _ in self.members(card["depth"], data["chosen"])}
        if rules["reach"] == "group":
            keep &= {n for n, _ in self.members(card["depth"], SETS[card["depth"]][1][0])}
        if rules["kind"] == "same":
            keep &= set(names[::2])
        if rules["gray"] == "no":
            keep.discard(names[-1])
        before = {n for n, _ in self.members(card["depth"], card["data"].setdefault("was", data["chosen"]))}
        data["items"] = [{"id": n, "text": n, "state": "same" if n in before else "added"} if n in keep else {"id": n, "text": n, "state": "removed"}
                         for n in names if n in keep or n in before]
        data["count"] = len(keep)
        payload["summary"] = f"{len(keep)} 筆"
        if not keep:
            payload["blocked"] = "這樣一筆都沒有。"

    def compute_pick(self, payload, data, card) -> None:
        depth = card["depth"]
        unit = "家" if depth == 0 else "份"
        if data["mode"] == "ask":
            chosen = sum(1 for it in data["items"] if it.get("checked"))
            payload["summary"] = f"我自己勾，{chosen} {unit}"
            payload["blocked"] = None if chosen else "請至少勾一個。"
            payload["yaml"] = "pick:\n  mode: ask"
            return
        for it in data["items"]:
            states = [self.match(c, it) for c in data["where"]] if data["mode"] == "where" else []
            it["state"] = "unknown" if None in states and False not in states else "out" if False in states else "in"
        counts = {k: sum(1 for it in data["items"] if it["state"] == k) for k in ("in", "out", "unknown")}
        data["counts"] = counts
        payload["summary"] = f"全部 {len(data['items'])} {unit}" if data["mode"] == "all" else f"{len(data['items'])} {unit}中要 {counts['in']} {unit}"
        if data.get("identify"):
            data["identify"]["note"] = "沒有重複，也沒有空白" if data["identify"]["value"] == "link" else "有 2 筆名稱一樣，可能會少做"
            data["note"] = f"已經做過 {data['history']} 筆" if data["history"] else "還沒有紀錄，第一次會全部做"
        if data.get("only_new"):
            payload["summary"] += "，只做新增的"
        lines = "\n".join(f"    - {{field: {c['field']}, op: {c['op']}, value: \"{c['value']}\"}}" for c in data["where"]) if data["mode"] == "where" else ""
        payload["yaml"] = f"pick:\n  mode: {'where' if lines else 'all'}" + (f"\n  where:\n{lines}" if lines else "") + ("\n  only_new: true" if data.get("only_new") else "")
        if any(not c["value"].strip() for c in data["where"]) and data["mode"] == "where":
            payload["blocked"] = "條件的內容還沒填。"
        elif not counts["in"]:
            payload["blocked"] = "沒有符合的項目。"

    @staticmethod
    def match(cond: dict, item: dict) -> bool | None:
        value = cond["value"].strip()
        if cond["field"] == "日期":
            if not re.match(r"\d{4}-\d\d-\d\d$", item["meta"] or ""):
                return None
            return item["meta"] >= ("2026-09-23" if cond["op"] == "within" else value)
        return {"contains": value in item["text"], "starts_with": item["text"].startswith(value), "is": item["text"] == value}[cond["op"]]

    def compute_actions(self, payload, data, card) -> None:
        depth = card["depth"]
        self.actions[depth] = data["actions"]
        payload["summary"] = "、".join(a["title"] for a in data["actions"]) or "還沒有"
        payload["blocked"] = None if data["actions"] else "請先選一件要做的事。"
        has = any(a.get("inner") for a in data["actions"])
        data["suggest"] = None if has or depth > 1 or self.source == "list" else {
            "id": "inner", "text": ["這一頁有 8 份報告，要全部處理嗎？", "這一頁有 3 個附件，要全部處理嗎？"][depth], "yes": "要"}
        payload["yaml"] = "each:\n" + "\n".join(f"  - {a['kind'] if a['kind'] != 'inner' else 'for_each'}: {a['title']}" for a in data["actions"]) if data["actions"] else None

    def compute_value(self, payload, data, card) -> None:
        raw = [("示範電子", " 新台幣 1,250,000 元 "), ("範例材料", "890,500 元"), ("樣本科技", "3,400,000 元")]

        def clean(text: str) -> str:
            for step in data["clean"]:
                text = {"digits": lambda t: re.sub(r"\D", "", t), "trim": str.strip, "after": lambda t: t.split(step["arg"])[0] if step.get("arg") else t, "date": lambda t: t}[step["op"]](text)
            return text
        data["preview"] = [[name, text.strip(), clean(text)] for name, text in raw]
        payload["summary"] = f"{data['name']}：{data['preview'][0][2]}"
        payload["blocked"] = None if data["name"].strip() else "請給這個欄位一個名稱。"
        payload["yaml"] = f"read:\n  {data['name']}:\n    css: .capital\n    clean: [{', '.join(s['op'] for s in data['clean'])}]"

    def compute_output(self, payload, data, card) -> None:
        sample = {"公司": "示範電子", "報告": "2026 第 3 季報告", "原檔名": "合併財務報告", "日期": "20261223", "序號": "001"}
        names = re.findall(r"\{([^{}]*)\}", data["filename"])
        unknown = next((n for n in names if n not in sample), None)
        data["filename_preview"] = re.sub(r"\{([^{}]*)\}", lambda m: sample.get(m[1], m[0]), data["filename"]) + ".pdf"
        on = [s["name"] for s in data["sheets"] if s["on"]]
        payload["summary"] = "檔案" + (f"，Excel 的「{'」「'.join(on)}」" if on else "")
        payload["blocked"] = f"檔名裡的「{{{unknown}}}」不是可以用的欄位。" if unknown is not None else None if data["filename"].strip() else "請填檔名。"
        payload["yaml"] = f'output:\n  filename: "{data["filename"]}"\n  tables:\n' + "\n".join(
            f"    - {{sheet: {s['name']}, columns: [{', '.join(c['name'] for c in s['columns'] if c['on'])}]}}" for s in data["sheets"] if s["on"])

    def compute_trial(self, payload, data, card) -> None:
        payload["summary"] = "3 家公司，1 個附件沒有"
