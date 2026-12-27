"""0.5.0 建立引導的對話核心：現在問哪張卡片、改前面的卡片時要再確認哪些（docs/contracts.md 第 5.1 節）。

這裡不碰網頁，也不知道資料從哪裡來。真的引擎（collect.py）與給前端用的假引擎（scripts/dev_collect.py）
都用這一份，所以規則只有一套；子類提供每張卡片的內容，以及答完之後問什麼（advance、replied）。

用的時候只在同一條執行緒上呼叫。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

NUMBER = {"where": 1, "before": 2, "steps": 2, "list": 3, "pick": 4, "actions": 5, "output": 6, "trial": 7}
TOTAL = 7
PRIMARY, DEFAULT = "primary", "default"

# 改了這種卡片，要再確認哪些（docs/contracts.md 第 5.1 節）
AFFECTS = {"where": {"list", "pick"}, "before": {"list", "pick"}, "steps": {"list", "pick"}, "list": {"pick"}, "actions": {"output"}, "value": {"output"}}


def opt(oid: str, label: str, tone: str = DEFAULT, hint: str | None = None) -> dict:
    return {"id": oid, "label": label, "tone": tone, **({"hint": hint} if hint else {})}


class CardFlow:
    numbers, total = NUMBER, TOTAL

    def __init__(self, sid: str) -> None:
        self.sid = sid                                     # 每次都不同：訊息 id 會重複，前端靠這個分辨
        self.seq = 0
        self.messages: dict[str, dict] = {}
        self.waiting: str | None = None
        self.asker: dict | None = None                     # 最近答完的卡片
        self.cards: dict[str, dict] = {}                   # 訊息 id → {name, depth, data, payload, message}
        self.queue: list[str] = []                         # 要再確認的卡片，照對話裡的順序問
        self.held: str | None = None                       # 改前面的卡片時，原來在等的那一則
        self.changed = False                               # 這次回頭有沒有真的改到東西
        self.rebuild = False                               # 換成另一種來源：前半段重新建立，再回到 held
        self.actions: dict[int, list[dict]] = {0: []}      # 第幾層 → 每一筆要做的事
        self.source = self.shape = "page"
        self.pointing: dict[str, tuple] = {}               # 對話訊息 id → (用途, 對象, 問的那張卡片, 點了什麼)

    # ---------- 子類要提供的 ----------

    def emit(self, name: str, data: Any) -> None:
        raise NotImplementedError

    def view(self) -> str:
        return "sidebar"

    def level_name(self, depth: int) -> str:
        raise NotImplementedError

    def advance(self, card: dict, option: str) -> None:
        """答完一張新的卡片：問下一張。"""
        raise NotImplementedError

    def replied(self, tag: str, extra: Any, asker: dict | None, option: str | None, body: dict) -> None:
        """答完 choose／point／expect 問的事。"""
        raise NotImplementedError

    def action_step(self, card: dict, option: str, values: dict) -> str | None:
        """actions 卡片裡的加、打開、重新指。"""
        raise NotImplementedError

    def pick_soon(self, mid: str) -> None:
        """開始等使用者在網頁上點。點好了就 answer({"message": mid, "option": "picked"})。"""

    def record(self, mid: str) -> None:
        """steps 卡片開始錄。"""

    def pick_items(self, depth: int) -> list[dict]:
        raise NotImplementedError

    def pick_text(self, depth: int) -> str:
        return ""

    def trial(self) -> None:
        raise NotImplementedError

    def leave(self, card: dict, option: str) -> str | None:
        """收起這張卡片之前要先做的事（開網頁、讀清單）。做不到就回傳原因，卡片留著。"""
        return None

    def renew(self, card: dict) -> None:
        """前面改了，這張受影響：換成新的內容，使用者選過的盡量留著。"""
        if card["name"] == "pick":
            card["data"]["items"] = self.pick_items(card["depth"])

    def value_action(self, card: dict) -> dict:
        raise NotImplementedError

    def clear_history(self, card: dict) -> None: ...

    def demo_done(self, card: dict) -> None: ...

    def arrived(self, card: dict) -> None:
        """使用者說操作完了：還沒收到的先收完，要問的問完。"""

    def point_step(self, card: dict, sid: str) -> None:
        """重新指某一步的位置。"""
        self.point("again", "請在網頁上再點一次那個地方。", card)

    def replay(self, card: dict) -> None: ...

    def retake(self, card: dict) -> None: ...

    # ---------- 送訊息 ----------

    def put(self, message: dict) -> None:
        self.messages[message["id"]] = message
        self.emit("message", message)

    def state(self, status: str) -> None:
        self.emit("state", {"id": self.sid, "kind": "build", "flow": None, "flow_name": "網頁抓資料", "mode": "step", "status": status,
                                 "view": self.view(), "current": None, "waiting": self.waiting, "guide": "collect"})

    def message(self, kind: str, text: str, **extra) -> dict:
        self.seq += 1
        message = {"id": f"c{self.seq}", "role": "relay", "kind": kind, "text": text, "answered": False,
                   "at": datetime.now().isoformat(timespec="seconds"), **extra}
        self.put(message)
        return message

    def say(self, text: str) -> None:
        self.message("say", text)

    def user(self, text: str) -> None:
        self.message("say", text, role="user")

    def wait(self, message: dict) -> None:
        self.waiting = message["id"]
        self.state("waiting")
        card = self.cards.get(message["id"])
        if card and card["name"] == "steps" and card["data"]["recording"]:
            if card["data"]["steps"]:                      # 回到還在錄的這張：重新開始錄
                card["data"]["steps"] = []
                self.refresh(message["id"])
            self.record(message["id"])

    def ask(self, name: str, depth: int, text: str, options: list[dict], data: dict, *, title: str = "", edit: bool = True, demo: bool = False,
            changed: bool = False, action: str | None = None) -> None:
        old = self.current(name, depth, demo)
        card = {"name": name, "depth": depth, "data": data, "demo": demo, "asker": self.asker, "action": action}
        if changed:                                        # 因為改了前面的卡片才問的：答完一律當作有改
            card["before"] = ""
        if old:
            self.replace(old)
        payload = {"card": name, "data": data, "level": [self.level_name(i) for i in range(depth + 1)] if depth else [], "edit": edit, "title": title, "seen": {},
                   "n": None if depth else self.numbers["actions"] if demo else self.numbers.get(name), "total": self.total}
        card["payload"] = payload
        self.compute(card)
        card["message"] = self.message("card", payload.pop("text", None) or text, options=options, payload=payload)
        self.cards[card["message"]["id"]] = card
        if old:
            self.take_over(old, card)
        if self.held == card["message"]["id"]:             # 走到原來那一則了：還有要確認的先問，沒有就從這裡繼續
            self.resume()
            return
        self.wait(card["message"])

    def current(self, name: str, depth: int, demo: bool = False) -> dict | None:
        return next((c for c in self.cards.values() if (c["name"], c["depth"], c["demo"]) == (name, depth, demo) and not c["payload"].get("replaced")), None)

    def replace(self, card: dict) -> None:
        card["payload"]["replaced"] = True
        self.put(card["message"])

    def take_over(self, old: dict, card: dict) -> None:
        """同一張重問：新的接手舊的角色（正在改的、排隊中的、原來那一張）。"""
        was, now = old["message"]["id"], card["message"]["id"]
        if "before" in old:
            card.setdefault("before", old["before"])
        self.queue = [mid for mid in self.queue if mid != was]
        if self.held == was:
            self.held = now
            card.pop("before", None)

    def choose(self, tag: str, text: str, options: list[dict], extra: Any = None) -> None:
        self.expect(self.message("choices", text, options=options), tag, extra)

    def expect(self, message: dict, tag: str, extra: Any, hit: str = "") -> None:
        """記下這則訊息問的是什麼，以及是哪張卡片問的（「先不要」要回到那裡）。"""
        self.pointing[message["id"]] = (tag, extra, self.asker, hit)
        self.wait(message)

    def point(self, tag: str, text: str, extra: Any = None, hit: str = "") -> None:
        message = self.message("point", text, payload={"waiting": True}, options=[opt("cancel", "先不要")])
        self.expect(message, tag, extra, f"點了「{hit}」" if hit else "點好了")
        self.pick_soon(message["id"])

    def refresh(self, mid: str) -> None:
        card = self.cards[mid]
        self.compute(card)
        self.put(card["message"])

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
            if self.waiting is None:
                return "等這一步做完，再改前面的。"
            self.open_again(card)
            return None
        if mid != self.waiting:
            return "這則訊息已經回答過了"
        if card:
            self.edit(card, body.get("values") or {}, body.get("option"))
            if body.get("values") and not body.get("draft"):
                self.compute(card)                         # 一起送來的內容也要先算過，才知道能不能往下
            if body.get("draft"):
                self.refresh(mid)
                return None
            return self.card_done(mid, card, body.get("option") or "next", body.get("values") or {})
        message = self.messages[mid]
        self.put(dict(message, answered=True))
        option = body.get("option")
        label = next((o["label"] for o in message.get("options", []) if o["id"] == option), None)
        tag, extra, asker, hit = self.pointing.pop(mid)
        self.user(hit if option == "picked" else body.get("text") or label or "、".join(str(v) for v in (body.get("values") or {}).values() if v))
        self.waiting = None
        self.state("running")
        self.replied(tag, extra, asker, option, body)
        return None

    def edit(self, card: dict, values: dict, option: str | None) -> None:
        if option in ("add", "remove", "open", "point", "suggest", "clear_history"):      # 這些的 values 是對象，不是欄位
            return
        if "yaml" in values:
            card["yaml_text"] = values["yaml"]
        else:
            card.pop("yaml_text", None)
        card["data"].update({k: v for k, v in values.items() if k in card["data"]})

    def finish(self, card: dict) -> None:
        card["payload"].update(stale=False, why=None)
        card["message"]["answered"] = True
        self.compute(card)
        self.put(card["message"])
        self.waiting = None
        self.asker = card

    def card_done(self, mid: str, card: dict, option: str, values: dict) -> str | None:
        name, depth, data = card["name"], card["depth"], card["data"]
        if card["payload"].get("blocked") and option in ("next", "yes"):
            return card["payload"]["blocked"]
        if name == "before":
            data["choice"] = option
        # 卡片裡的動作：還留在這張
        if option == "clear_history":
            self.clear_history(card)
            data["history"] = 0
            self.refresh(mid)
            return None
        if name == "steps":
            if option == "point":
                self.finish(card)
                self.point_step(card, values.get("id"))
                return None
            if option == "arrived":
                self.arrived(card)
                data["recording"] = False
                if card.get("demo"):
                    self.finish(card)
                    self.replace(card)                   # 示範的結果會變成要做的事
                    self.demo_done(card)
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
                self.replay(card)
                self.refresh(mid)
                return None
        if name == "adjust" and option == "refresh":
            self.retake(card)
            self.refresh(mid)
            return None
        if name == "trial" and option == "change":
            data["notes"] = ["按上面任何一行的「修改」，改完會再試一次。"]
            self.refresh(mid)
            return None
        if name == "actions" and option in ("remove", "add", "open", "point", "suggest"):
            if option == "remove":
                self.actions[depth] = data["actions"] = [a for a in data["actions"] if a["id"] != values.get("id")]
                self.drop_cards(depth, values.get("id"))
                self.refresh(mid)
                return None
            return self.action_step(card, option, values)
        problem = self.leave(card, option)
        if problem:
            return problem
        if option == "point":
            self.finish(card)
            self.point("again", "請在網頁上再點一次那個地方。", card)
            return None
        self.finish(card)
        if name == "adjust":                             # 結果都在清單裡，要改從清單再按一次「進階調整」
            self.replace(card)
        if "before" in card and (name, option) not in (("list", "more"), ("list", "adjust"), ("list", "paged")):
            self.confirmed(card, option)                 # 改的是前面的卡片，或正在重新確認
            return None
        self.state("running")
        self.advance(card, option)
        return None

    # ---------- 改前面的卡片（docs/contracts.md「改前面的卡片」） ----------

    def open_again(self, card: dict) -> None:
        now = self.waiting
        if self.held is None:
            self.held, self.changed = now, False
        elif now != self.held:
            self.put_back(now, card)
        mid = card["message"]["id"]
        self.queue = [m for m in self.queue if m != mid]
        self.ask_again(card)

    def put_back(self, now: str, card: dict) -> None:
        """改到一半又去開別張：這張排隊，之後再問。對話問到一半的，算在問它的那張卡片上。"""
        half = self.cards.get(now)
        if half and (half["name"] == "adjust" or half["demo"]):
            half["message"]["answered"] = True
            self.replace(half)
            half = half["asker"]
        elif not half:
            asker = self.pointing.pop(now)[2]
            self.put(dict(self.messages[now], answered=True))
            half = asker["asker"] if asker["demo"] else asker
        half = self.latest(half)
        if half and half is not card:
            self.enqueue(half, "剛才改到一半，請看看這裡對不對。")

    def latest(self, card: dict) -> dict | None:
        return self.current(card["name"], card["depth"], card["demo"])

    def ask_again(self, card: dict) -> None:
        if card["message"]["answered"] and not card.pop("new", False):      # 還沒答過的照平常往下走，不算「改」
            card.setdefault("before", json.dumps(card["data"], ensure_ascii=False))
        card["message"]["answered"] = False
        self.refresh(card["message"]["id"])
        self.wait(card["message"])

    def enqueue(self, card: dict, why: str) -> None:
        mid = card["message"]["id"]
        if not card["message"]["answered"] and "before" not in card:
            card["new"] = True
        card["message"]["answered"] = True
        card["payload"].update(stale=True, why=why)
        if mid not in self.queue:
            self.queue.append(mid)
        self.refresh(mid)

    def confirmed(self, card: dict, option: str) -> None:
        """答完一張：真的改了，就把受影響的排進來；再問下一張，都問完才回原來那一則。"""
        name, depth = card["name"], card["depth"]
        if card.pop("before") != json.dumps(card["data"], ensure_ascii=False):
            self.changed = True
            if name == "where" and self.shape != self.shape_of(card):
                self.start_over(card)
                return
            for other in list(self.cards.values()):
                held = other["message"]["id"] == self.held
                if other["payload"].get("replaced") or other is card or not (other["message"]["answered"] or held):
                    continue
                if other["name"] in AFFECTS.get(name, set()) and other["depth"] == (0 if other["name"] == "output" else depth):
                    self.renew(other)
                    if held:                             # 原來那一則本來就會再問，只要換成新的內容
                        self.refresh(self.held)
                        continue
                    self.enqueue(other, f"因為「{self.title(card)}」改了，請看看這裡還對不對。")
            if name == "value":
                self.update_action(card)
            if name == "before":
                steps = self.current("steps", 0)
                if option == "record":                   # 先操作一次，做完再確認清單
                    self.start_recording(columns=[], changed=True)
                    return
                if steps:
                    self.replace(steps)
                    self.queue = [m for m in self.queue if m != steps["message"]["id"]]
                    if self.lost_held(steps):            # 原來就停在這裡：佇列問完，從最後那張繼續往下
                        self.held = None
            if name == "actions" and depth:
                self.put_inner(depth)
        if self.held or self.queue:
            self.resume()
        else:                                            # 原來那一則已經用不到：從這張繼續往下
            self.state("running")
            self.advance(card, option)

    def lost_held(self, gone: dict) -> bool:
        """原來那一則是這張卡片，或是這張卡片問的，現在用不到了。"""
        if self.held == gone["message"]["id"]:
            return True
        asker = self.pointing[self.held][2] if self.held in self.pointing else None
        if asker and all(asker[k] == gone[k] for k in ("name", "depth", "demo")):      # 問的那張可能重問過，不是同一則
            self.close_held()
            return True
        return False

    def close_held(self) -> None:
        if self.pointing.pop(self.held, None):
            self.put(dict(self.messages[self.held], answered=True))
        elif self.held in self.cards:
            self.replace(self.cards[self.held])
        self.held = None

    def resume(self) -> None:
        if self.queue:
            order = list(self.cards)
            self.queue.sort(key=order.index)
            self.ask_again(self.cards[self.queue.pop(0)])
            return
        mid = self.held
        card = self.cards.get(mid)
        tried = card["name"] == "trial" if card else self.pointing[mid][0] in ("missing", "twin", "save")
        if tried and self.changed:                       # 改過了，舊的結果不能用
            self.close_held()
            self.trial()
            return
        self.held = None
        if card:
            self.refresh(mid)
            self.wait(card["message"])
        else:
            message = self.messages[mid]
            self.wait(message)
            if message["kind"] == "point":
                self.pick_soon(mid)

    def start_over(self, card: dict) -> None:
        """網頁 ↔ 代碼清單：原本的清單和條件不適用，重新建立這幾張；要做的事留著。"""
        for name in ("before", "steps", "list", "adjust", "pick"):
            other = self.current(name, 0)
            if other:
                self.replace(other)
                if self.held and self.lost_held(other):
                    self.held = None
        if self.held and self.lost_held(card):
            self.held = None
        self.queue = [m for m in self.queue if not self.cards[m]["payload"].get("replaced")]
        self.rebuild = self.held is not None
        self.state("running")
        self.advance(card, "next")

    def update_action(self, card: dict) -> None:
        """改的是已經加好的值：更新原來那個動作，不是再加一個。"""
        for action in self.actions[card["depth"]]:
            if action["id"] == card.get("action"):
                action.update(self.value_action(card))
        actions = self.current("actions", card["depth"])
        if actions:
            self.refresh(actions["message"]["id"])

    def drop_cards(self, depth: int, aid: str | None) -> None:
        """動作刪掉了：它的卡片也收掉，不然從那裡一改又會跑回來。"""
        for card in self.cards.values():
            mine = card.get("action") == aid and card["depth"] == depth or aid == f"in{depth + 1}" and card["depth"] > depth
            if aid and mine and not card["payload"].get("replaced"):
                self.replace(card)
                if self.held and self.lost_held(card):
                    self.held = None
        self.queue = [m for m in self.queue if not self.cards[m]["payload"].get("replaced")]

    def put_inner(self, depth: int) -> None:
        """外面那一層的「每一份…」：已經有就更新，沒有才加。"""
        inner, parent = self.actions[depth], self.actions[depth - 1]
        new = {"id": f"in{depth}", "kind": "inner", "inner": True, "detail": self.pick_text(depth),
               "title": f"每一份{self.level_name(depth)}：{'、'.join(a['title'] for a in inner)}" if inner else f"處理裡面的{self.level_name(depth)}"}
        old = next((a for a in parent if a["id"] == new["id"]), None)
        if old:
            old.update(new)
            outer = self.current("actions", depth - 1)
            if outer:
                self.refresh(outer["message"]["id"])
        else:
            self.actions[depth - 1] = parent + [new]

    @staticmethod
    def title(card: dict) -> str:
        return card["payload"].get("title") or {"where": "資料在哪裡", "before": "先做的操作", "steps": "先做的操作"}.get(card["name"], card["name"])

    @staticmethod
    def shape_of(card: dict) -> str:
        """後面要問哪幾張：網頁／清單直接有網址／清單要在網頁上輸入。"""
        data = card["data"]
        return "page" if data["from"] == "page" else "type" if data["how"] == "type" and not data.get("whole") else "url"

    # ---------- 其他 ----------

    def reask(self, card: dict) -> None:
        """回到同一張繼續（不是「改前面的」）。"""
        card["message"]["answered"] = False
        self.refresh(card["message"]["id"])
        self.wait(card["message"])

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
