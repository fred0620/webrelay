"""0.5.0 建立「網頁抓資料」的引導（docs/specs/0.5.0.md §3，合約在 docs/contracts.md 第 5.1 節）。

- CollectSession 是一次建立：收回答、等使用者在網頁上點、問要馬上回答的問題（登入）。
- Builder 是每張卡片的內容與下一步。「改前面的卡片」的規則在 cards.py，和假引擎共用。

走得完的是「一個網頁上的清單」（可以有好幾頁，也可以先操作幾步才看得到）與「貼上的代碼或網址清單」
（每筆有自己的網址，或在網頁上輸入）：選清單、挑幾筆、下載／抓值／點進去、試做、存起來。
還沒有的選項不會出現在卡片上（data 的 sources、modes、add、more）。
"""
from __future__ import annotations

import json
import queue
import re
import time
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from typing import Any

from ..contracts.batch import (GROUP_FIELD, BatchFlow, Condition, DownloadAction, FieldSpec, Item, ItemSet, ItemsSpec, Level, ListSource, MoreSpec, OnlyNewSpec, OpenAction,
                               OutputSpec, PageStep, PickSpec, Problem, ReadAction, StartSpec, TableOutputSpec)
from ..contracts.driver import DriverError, QueryTimeout
from ..contracts.errors import UserError
from ..contracts.messages import Answer, Mark, SessionState
from ..contracts.model import Start
from ..logs import log
from ..rules.clean import apply_clean, format_value_for_display
from ..rules.conditions import build_key_text, evaluate_item, evaluate_pick
from ..rules.dates import parse_date, parse_within
from ..rules.headings import WORD, plain, settle
from ..rules import pasted
from ..rules.item_sets import offer
from ..rules.steps import checked_host, needs_query_confirmation
from ..rules.validate import validate
from ..rules.variables import expand_filename, expand_template, expand_url, extract_vars
from ..rules.yaml_loader import dump_yaml
from .batch_run import OPTIONAL_WAIT, BatchRunner, _query_targets, commit_trial_history
from .cards import PRIMARY, CardFlow, opt
from .session import SessionBase
from .util import Stopped

TRIAL_ID = "trial0000000"      # 試做還沒有存，用固定的代號；存檔時才給真的
LATER = "等這一步做完，再改前面的。"
READ_FIRST = (20, 1000)        # 建立時讀到幾頁、幾筆，先問要不要全部讀完
SHOWN = 200                    # 卡片最多列出幾筆；數量照全部算
FRAMED = 60                    # 網頁上最多框幾個
IN_CARD = {"actions": {"add", "open", "remove", "point"}, "pick": {"clear_history"}, "steps": {"point"}}

TEXT_OPS = [("contains", "包含"), ("not_contains", "不包含"), ("is", "是"), ("not_is", "不是"), ("starts_with", "開頭是"), ("ends_with", "結尾是")]
DATE_OPS = [("within", "最近"), ("after", "晚於"), ("before", "早於")]
NUMBER_OPS = [("gte", "至少"), ("lte", "最多"), ("gt", "大於"), ("lt", "小於")]
CLEAN = [("digits", "只留數字", None), ("trim", "去掉前後空白", None), ("after", "只留這個字後面的", ""), ("before", "只留這個字前面的", ""),
         ("number", "當成數字", None), ("date", "當成日期", None)]
UNITS = {"天": "days", "日": "days", "週": "weeks", "周": "weeks", "星期": "weeks", "個月": "months", "月": "months"}
FILE_VARS = {"原檔名", "日期", "時間", "日期時間", "序號", "流程名", "檔序", "date", "time"}
STATUS = {"ok": "ok", "partial": "partial", "failed": "failed", "running": "running"}


def options(pairs) -> list[dict]:
    return [{"value": v, "label": label} for v, label in pairs]


def to_within(text: str) -> str:
    """「3 個月」→「3 months」。看不懂就原樣交回去，由條件判斷說它不對。"""
    found = re.fullmatch(r"\s*(\d+)\s*(\S+?)\s*", text)
    return f"{found[1]} {UNITS[found[2]]}" if found and found[2] in UNITS else text


def from_within(text: str) -> str:
    amount = parse_within(text)
    return f"{amount[0]} {dict(day='天', week='週', month='個月')[amount[1]]}" if amount else str(text)


STEPS = {"page": ({"where": 1, "before": 2, "steps": 2, "list": 3, "pick": 4, "actions": 5, "value": 5, "output": 6, "trial": 7}, 7),
         "url": ({"where": 1, "actions": 2, "value": 2, "output": 3, "trial": 4}, 4),
         "type": ({"where": 1, "steps": 2, "actions": 3, "value": 3, "output": 4, "trial": 5}, 5)}
CANNOT = {"readonly": "「{0}」只能用點的選，還記不住", "editor": "「{0}」是可以排版的編輯區，還記不住", "shadow": "「{0}」這種元件還記不住", "file": "「{0}」要上傳檔案，這個版本只收集資料",
          "multiple": "「{0}」一次選好幾個，還記不住", "range": "「{0}」是拉桿，還記不住", "color": "「{0}」是選顏色的，還記不住", "keys": "「{0}」是用鍵盤從建議清單選的，重做時選不到同一個", "login": "剛才是登入，登入不會記進流程",
          "lost": "有一步按完網頁就換掉了，沒有記到"}


class Builder(CardFlow):
    numbers, total = STEPS["page"]

    def __init__(self, session: "CollectSession") -> None:
        super().__init__(session.id)
        self.session = session
        self.tab_ids: dict[tuple, str] = {}                # 分頁 → 固定的代號，重新列一次也不變
        self.tab_keys: dict[str, str] = {}                 # 代號 → 驅動給的鑰匙，用一次就失效
        self.rows: list[dict[str, str]] = []               # 貼上的清單
        self.next: dict | None = None                      # 清單的「下一頁」怎麼認
        self.pages_read = 1
        self.list_notes: list[str] = []                    # 讀到的筆數和網頁寫的對不上
        self.partial = False                               # 建立時只讀了前幾頁
        self.places: set[str] = set()                      # 清單各頁的網址
        self.position: dict | None = None                  # 驅動記得的「每一筆在哪一頁」
        self.scroll_told = False
        self.opened: tuple | None = None                   # 目前打開的是哪一個來源
        self.url = ""
        self.at: str | None = None                         # 打開之後實際停在哪個網址
        self.title_text = ""
        self.stale_page = False                            # 試做過，清單頁要重新打開
        self.detail: str | None = None                     # 正停在某一筆打開的頁面（怎麼打開的）
        self.wanted: list[tuple[str, str]] = []            # 點過的例子：(ref, 文字)
        self.sets: dict[str, ItemSet] = {}
        self.set_count = 0
        self.spec: ItemsSpec | None = None
        self.items: list[Item] = []
        self.base: list[dict] = []                         # 選清單時就有的條件（只要這一組）
        self.specs: dict[str, Any] = {}                    # 動作 id → OpenAction／DownloadAction／抓值的來源
        self.inside: set[str] = set()                      # 哪些動作要打開之後才做得到
        self.picked = None                                 # 使用者剛點的元素
        self.source_of_value: dict | None = None
        self.summary = None                                # 最近一次執行的結果
        self.steps: dict[str, PageStep] = {}               # 步驟 id → 怎麼做（值另外在卡片上）
        self.step_info: dict[str, dict] = {}               # 步驟 id → 卡片上的字、示範的值、欄位名稱、判斷會不會改資料的字
        self.asked: dict[str, str] = {}                    # 「每次執行時問我」的步驟 → 變數名稱
        self.result_frame: str | None = None               # 查詢結果在哪個 iframe
        self.rec_tabs: list = []                           # 示範時按出來的分頁，重做之前關掉
        self.rec_at: tuple = (None, "")                    # 錄製時上一步停在哪個分頁、哪個網址
        self.asks: list[tuple] = []                 # 分不出要按哪一個時：(問題, [(選項, 找法改哪裡)])
        self.snapshots: list[dict] = []
        self.finished = False

    @property
    def web(self):
        return self.session.collector

    def emit(self, name: str, data: Any) -> None:
        self.session.show(name, data)

    def view(self) -> str:
        return self.session.state.view

    def level_name(self, depth: int) -> str:
        return "項目"

    # ---------- 開始與下一步 ----------

    def start(self) -> None:
        self.state("running")
        self.say("把要做的事做一次給我看，我會照著做完全部。")
        tabs = self.list_tabs()
        self.ask("where", 0, "要抓的東西在哪裡？", [opt("next", "下一步", PRIMARY)],
                 {"from": "page", "sources": ["page", "list"], "tabs": tabs, "tab": tabs[0]["id"] if tabs else "url", "url": "",
                  "text": "", "count": 0, "first": [], "whole": False, "how": "url", "hows": ["url", "type"], "examples": ["", ""], "template": "", "previews": [], "hosts": [], "note": ""})

    def list_tabs(self) -> list[dict]:
        out, seen = [], {}
        self.tab_keys = {}
        for tab in self.session.driver.list_tabs():
            place = (tab["title"], tab["host"])
            seen[place] = seen.get(place, 0) + 1
            tid = self.tab_ids.setdefault((*place, seen[place]), f"t{len(self.tab_ids) + 1}")
            self.tab_keys[tid] = tab["id"]
            out.append({"id": tid, "title": tab["title"] or tab["host"], "host": tab["host"]})
        return out

    def open_again(self, card: dict) -> None:
        if card["name"] == "where":
            card["data"]["tabs"] = self.list_tabs()
        super().open_again(card)

    def leave(self, card: dict, option: str) -> str | None:
        name, data = card["name"], card["data"]
        if name == "where" and option == "next":
            before = {k: getattr(self, k) for k in self.PLACE}
            try:
                with self.session.busy(self):
                    self.open_list(data) if data["from"] == "list" else self.open_page(data)
            except (DriverError, UserError):               # 打不開：原來設定好的都還在，下次要用時再重新打開
                vars(self).update(before, opened=None, stale_page=True)
                raise
        if name == "before" and option == "no" and self.steps:
            self.steps, self.asked = {}, {}
            with self.session.busy(self):
                self.leave_detail()
                self.reopen_list()
                self.read_again()
        if name == "steps":
            data["note"] = ""
            with self.session.busy(self):
                self.prove(card)
        if name == "list" and option == "yes":
            with self.session.busy(self):
                return self.use_set(self.sets[data["chosen"]], data["pages"])
        return None

    def advance(self, card: dict, option: str) -> None:
        name = card["name"]
        if name == "where":
            self.source, self.shape = card["data"]["from"], self.shape_of(card)
            if self.shape == "type":
                self.start_recording(columns=list(self.spec.fields))
            elif self.shape == "url":
                self.ask_actions()
            else:
                self.ask("before", 0, "要先操作才看得到資料嗎？", [opt("no", "不用，已經看到了", PRIMARY), opt("record", "要，我操作一次給你看", hint="例如選年度、按查詢")], {"choice": None})
        elif name == "before" and option == "record":
            self.start_recording(columns=[])
        elif name == "steps" and self.source == "list":
            self.ask_actions()
        elif name in ("before", "steps"):
            self.point("list", "請在網頁上點其中一筆，例如清單裡的一個名稱。")
        elif name == "list" and option == "paged":
            self.point("next", "請點清單的「下一頁」或「載入更多」。", card)
        elif name == "list" and option == "more":
            if self.position:                              # 讀過後面幾頁了，要從第一頁重新點
                self.wanted = []
            self.point("list", "請再點一個也要的。" if self.wanted else "網頁重新打開過了，請重新點一筆。", "more")
        elif name == "list":
            self.ask_pick()
        elif name == "pick":
            self.ask_actions()
        elif name == "value":
            self.save_value(card)
            self.ask_actions()
        elif name == "actions":
            self.ask_output()
        elif name == "output":
            if self.held:
                self.changed = True
                self.resume()
            else:
                self.trial()
        elif name == "trial" and option == "save":
            self.ask_save()
        elif name == "trial":
            self.run_all()

    def replied(self, tag: str, extra: Any, asker: dict | None, option: str | None, body: dict) -> None:
        if option == "cancel":
            self.return_to(asker)
        elif tag == "list":
            self.found_list(more=extra == "more")
        elif tag == "next":
            self.found_next(extra)
        elif tag == "again":
            self.point_value(self.latest(extra) or extra)
        elif tag == "action":
            self.add_pointed(extra)
        elif tag == "repoint":
            self.point_action(extra, asker)
        elif tag == "step":
            self.repoint_step(extra)
            self.return_to(asker)
        elif tag == "which":
            aid, changes = extra
            change = changes[int(option[1:])]
            self.specs[aid].find.update(change)
            if option != "w0" and self.specs[aid].find["want"]["text"] or change.get("near") and option == "w0":
                next(a for a in self.actions[0] if a["id"] == aid)["detail"] = "只按和示範一樣的"
            if not self.ask_which(aid):
                self.ask_actions()
        elif tag == "heading":
            source, keys, then, ref = extra
            if option == "all":
                source["beside"].update(dict.fromkeys(keys))
                with self.session.busy(self):
                    source["raw"] = self.samples(source)
            self.after_value(source, then, ref)
        elif tag == "save":
            self.save(body.get("values") or {})
        elif tag == "keep":
            if option == "save":
                self.ask_save()
            else:
                self.end("這次的流程沒有存。")

    def return_to(self, asker: dict | None, error: str | None = None) -> None:
        """回到問這件事的那張卡片。"""
        card = asker and (self.latest(asker) or asker)
        if not card:
            self.say(error or "")
            return
        card["payload"]["error"] = error
        self.ask_again(card) if "before" in card else self.reask(card)

    def failed(self, text: str) -> None:
        """做到一半不行：收掉問到一半的訊息，回到上一張卡片說明原因。"""
        now = self.waiting
        if now in self.pointing:
            asker = self.pointing.pop(now)[2]
            self.put(dict(self.messages[now], answered=True))
            self.return_to(asker, text)
        elif now is None:
            self.return_to(self.asker, text)
        else:
            card = self.cards.get(now)
            if card:
                card["payload"]["error"] = text
                self.put(card["message"])
                self.state("waiting")
            else:
                self.say(text)

    # ---------- 1 資料在哪裡 ----------

    def compute_where(self, payload, data, card) -> None:
        shape = self.shape_of({"data": data})
        payload["total"] = STEPS["type" if data["from"] == "list" and data["how"] == "type" and not data["text"].strip() else shape][1]
        if data["from"] == "list":
            self.compute_pasted(payload, data)
            if shape != "type" or payload["blocked"]:
                return
        tab = next((t for t in data["tabs"] if t["id"] == data["tab"]), None)
        if data["from"] == "page":
            payload["summary"] = tab["title"] if tab else data["url"] or "貼上網址"
        if data["tab"] == "url":
            if not re.match(r"https?://[^/\s]+", str(data["url"]).strip()):
                payload["blocked"] = "請貼上 http:// 或 https:// 開頭的網址。"
        elif not tab:
            payload["blocked"] = "這個分頁已經關掉了，請選別的。"

    def taken(self) -> set[str]:
        """清單的欄位不能用的名稱：檔名的 {日期}（執行當天）、{序號}，以及已經抓的值。"""
        return {*FILE_VARS, GROUP_FIELD, *self.asked.values(), *(s["data"]["name"].strip() for s in self.specs.values() if isinstance(s, dict) and s.get("data"))}

    def pasted_rows(self, data: dict) -> tuple[list[str], list[dict[str, str]], list[str]]:
        """欄名、每一筆、改過名稱的說明。每一欄都要留著，不能因為同名而少一欄。"""
        old, rows = pasted.parse(str(data["text"]))
        names = pasted.unique(old, self.taken())
        told = [f"「{a}」這一欄改叫「{b}」，才不會和別的欄位混在一起。" for a, b in zip(old, names, strict=True) if a != b]
        return names, [dict(zip(names, r.values(), strict=True)) for r in rows], told

    def compute_pasted(self, payload, data) -> None:
        names, rows, notes = self.pasted_rows(data)
        if title := pasted.header(str(data["text"])):
            notes.insert(0, f"第一列「{title[:40]}」是欄名，沒有算進去。")
        column = pasted.web_column(names, rows)
        data.update(count=len(rows), first=[r[names[0]] for r in rows[:3]], whole=bool(column), template="", previews=[], hosts=[], note="")
        payload["summary"] = f"貼上的清單，{len(rows)} 筆" if rows else "貼上清單"
        if not rows:
            payload["blocked"] = "請先貼上清單。"
        elif column:
            try:
                data["hosts"] = sorted({checked_host(r[column]).lower() for r in rows})
                data["template"] = f"{{{column}}}"
            except UserError:
                payload["blocked"] = "有些網址不完整，請檢查貼上的內容。"
        elif data["how"] != "type":
            one, two = (str(x).strip() for x in data["examples"])
            found = pasted.find_template(names, rows, one, two) if one and two else None
            if found:
                data["template"] = found
                try:
                    checked_host(found)
                    data["previews"] = [expand_url(found, r) for r in rows[:3]]
                except UserError as exc:
                    payload["blocked"] = str(exc)
            else:
                payload["blocked"] = "兩個網址不一樣的地方，要是清單裡的代碼，而且其他地方都一樣。請檢查貼的網址。" if one and two else "請貼清單裡其中兩筆的網址，我會找出哪一段是代碼。"
        key = [n for n in names if f"{{{n}}}" in data["template"]]
        same = len(rows) - len({build_key_text([r[k] for k in key]) for r in rows}) if key else 0
        if same:
            notes.append(f"有 {same} 筆重複，只會做第一筆。")
        data["note"] = "\n".join(notes)

    def open_list(self, data: dict) -> None:
        """貼上的清單：每一筆用自己的網址打開。先開第一筆，確定打得開。"""
        names, rows, _ = self.pasted_rows(data)
        url = data["template"]
        key = [n for n in names if f"{{{n}}}" in url]
        shape = self.shape_of({"data": data})
        if self.shape != shape:                            # 示範過的操作是另一種來源的
            self.steps, self.asked = {}, {}
        if gone := {s["column"] for s in self.plan() if s.get("source") == "column"} - set(names):
            raise UserError(f"示範的操作用到「{'、'.join(gone)}」這一欄，新的清單沒有。請讓欄名一樣。")
        if shape == "type":
            key = self.used_columns() or names[:1]
        self.leave_detail()
        moved = self.spec is None or self.spec.from_kind != "list"
        self.spec = ItemsSpec(from_kind="list", source=ListSource("paste"), url=url or None, key=key, fields={n: FieldSpec() for n in names},
                              hosts=list(data["hosts"]) if data["whole"] else [])
        self.rows, self.base, self.partial, self.pages_read = rows, [], False, 1
        self.key_items(key)
        self.numbers, self.total = STEPS[shape]
        self.position = None
        if shape == "type":
            self.open_source(data)
            if self.steps:
                self.open_item(self.items[0])
                self.leave_detail()
        else:
            self.opened, self.url = None, ""
            self.open_item(self.items[0])
            self.title_text = self.web.title()
            self.leave_detail()
        if moved:
            self.keep_actions()
        self.columns_changed()

    def key_items(self, key: list[str]) -> None:
        self.spec.key = key
        self.items = [Item(n, dict(r), build_key_text(keys := [r[k] for k in key]), keys, row_ref=n) for n, r in enumerate(self.rows)]

    def keep_actions(self) -> None:
        """在網頁清單與貼上的清單之間換：打開的那一頁上的事留著；在清單那一列裡做的留不住。"""
        gone = [a for a in self.actions[0] if a["kind"] != "open" and a["id"] not in self.inside]
        for action in [a for a in self.actions[0] if a["kind"] == "open"] + gone:
            self.actions[0] = [a for a in self.actions[0] if a["id"] != action["id"]]
            self.drop_cards(0, action["id"])
        if gone:
            self.say(f"換成貼上的清單後，{'、'.join(f'「{a['title']}」' for a in gone)}是在原來的清單上做的，已經拿掉。")

    def columns_changed(self) -> None:
        output = self.current("output", 0)
        if output:                                         # 欄位變了，要交出的欄位跟著換
            old = [c["id"] for c in output["data"]["sheets"][0]["columns"]]
            self.renew_output(output["data"])
            if [c["id"] for c in output["data"]["sheets"][0]["columns"]] != old and output["message"]["answered"]:
                self.enqueue(output, "清單的欄位不一樣了，請看看要交出哪些。")

    def open_page(self, data: dict) -> None:
        if self.spec and self.spec.from_kind == "list":    # 從貼上的清單換回網頁
            self.leave_detail()
            self.spec, self.items, self.opened = None, [], None
        if self.shape != "page":
            self.steps, self.asked = {}, {}
        self.numbers, self.total = STEPS["page"]
        if not self.open_source(data):
            return
        if self.steps:
            try:
                self.enter()
            except UserError as exc:
                raise UserError(f"在這個網頁上做不了示範過的操作：{exc}不用先操作的話，請先把「先做的操作」改成「不用」，再換網頁。") from exc
        self.read_again()

    def open_source(self, data: dict) -> bool:
        """打開使用者選的分頁或網址。已經開著、也沒有跑掉就回 False。"""
        source = (data["tab"], data["url"].strip() if data["tab"] == "url" else "")
        if source == self.opened and not self.lost_list():
            return False
        self.leave_detail()
        driver = self.session.driver
        if data["tab"] == "url":
            driver.open(Start(system="web", url=source[1]))
            url = source[1]
        else:
            if data["tab"] not in self.tab_keys:
                data["tabs"] = self.list_tabs()
            key = self.tab_keys.pop(data["tab"], None)
            if key is None:
                raise UserError("這個分頁已經關掉了，請選別的。")
            url = driver.select_tab(key)
        self.web.adopt()
        self.session.login()
        self.opened, self.url, self.stale_page = source, url, False
        self.at = self.web.list_url()
        self.title_text = next((t["title"] for t in data["tabs"] if t["id"] == data["tab"]), "") or self.web.title()
        self.wanted, self.next, self.position, self.scroll_told = [], None, None, False
        self.places = {self.at}
        return True

    def read_again(self) -> None:
        """換了網頁或先做的操作：照原來的清單再找一次。"""
        if self.spec:
            self.collect()
            for card in self.cards.values():
                if card["name"] == "list" and not card["payload"].get("replaced"):
                    data = card["data"]
                    data["choices"] = [dict(c, count=len(self.items), sample=self.names(3)) for c in data["choices"] if c["id"] == data["chosen"]]

    def compute(self, card: dict) -> None:
        if self.spec is None and card["name"] in ("pick", "actions", "value", "output"):      # 剛換地方，清單還沒選好：後面的先照原樣放著
            card["payload"]["data"] = card["data"]
            return
        super().compute(card)

    PLACE = ("spec", "items", "rows", "base", "numbers", "total", "url", "at", "title_text", "partial", "pages_read", "position", "places", "next", "scroll_told", "steps", "asked")

    def answer(self, body: dict) -> str | None:
        card = self.cards.get(body.get("message", ""))
        if body.get("reopen") and card and card["name"] not in ("where", "before", "steps") and not self.spec:
            return "換了地方，請先選好清單，再改後面的。"
        return super().answer(body)

    def lost_list(self) -> bool:
        """清單頁要重新打開：試做過、分頁關了，或使用者自己逛到別頁。"""
        return self.stale_page or self.web.list_url() not in {self.at, *self.places}

    def ensure_list(self) -> None:
        """清單頁在眼前，而且是剛讀過的。"""
        self.leave_detail()
        if self.source == "list" and self.spec and self.spec.from_kind == "list":
            return
        if self.lost_list():
            self.reopen_list()
            if self.position:                              # 好幾頁的不用重讀，驅動還記得每一筆在哪一頁
                self.web.reposition(self.position)
            elif self.spec:
                self.collect()
        self.web.on_list()

    def reopen_list(self) -> None:
        self.web.open_url(self.url)
        self.session.login()
        self.at = self.web.list_url()
        self.enter()
        self.places.add(self.at)
        self.stale_page, self.wanted = False, []

    def leave_detail(self) -> None:
        if self.detail:
            then, self.detail = self.detail, None
            if then in ("url", "steps"):                   # 用網址打開、或在網頁上輸入的：沒有要回去的清單
                self.web.close_step_tabs()
                return
            self.web.close_item(then)
            self.web.on_list()

    # ---------- 先操作幾步、在網頁上輸入代碼 ----------

    def start_recording(self, columns: list[str], changed: bool = False) -> None:
        self.ask("steps", 0, "請操作一次給我看", [opt("arrived", "到了", PRIMARY)], {
            "recording": True, "dropped": 0, "columns": columns, "steps": [], "note": "",
            "hint": f"請用「{self.name_of(self.items[0])}」查一次，看到這一筆的資料後按「到了」。" if columns else "網頁照常使用，看到清單後按「到了」。"}, edit=False, changed=changed)

    def record(self, mid: str) -> None:
        """從起點開始錄：和之後重做時一樣，使用者先前在這一頁做過的不算。"""
        self.steps, self.asked, self.result_frame = {}, {}, None
        self.cards[mid]["cannot"] = None
        with self.session.busy(self):
            self.leave_detail()
            self.close_recorded()
            self.web.open_url(self.url)
            self.session.login()
            self.web.on_list()
            self.stale_page = True                         # 使用者接下來會把這一頁帶到別的地方
        self.rec_at = self.web.whereabouts()
        self.session.watch(mid, steps=True)

    def close_recorded(self) -> None:
        tabs, self.rec_tabs = self.rec_tabs, []
        self.web.close_tabs(tabs)

    def follow(self) -> None:
        """上一個點擊有沒有開新分頁、換網址。"""
        old, self.rec_at = self.rec_at, self.web.whereabouts()
        if old[0] is not self.rec_at[0]:
            self.rec_tabs.append(self.rec_at[0])
        last = self.steps.get(next(reversed(self.steps), ""))
        if last and last.kind == "click" and old != self.rec_at:
            last.then = "tab" if old[0] is not self.rec_at[0] else last.then or "same"

    def recorded(self, mid: str, action, extra: dict) -> None:
        """錄到一步。"""
        card = self.cards[mid]
        data, el = card["data"], action.element
        if extra.get("chose"):                             # 上一下點的是建議清單，欄位換成了它的字
            last = next((s for s in reversed(self.steps.values()) if s.kind == "click"), None)
            if last:
                last.chooses = True
            return
        self.follow()
        name = " ".join(((el and (el.label or el.cues.label)) or "").split())[:40]
        why = extra.get("cannot") or (None if el and el.cues.css else "lost")
        if why:
            card["cannot"] = CANNOT[why].format(name or "這一格")
            if why == "login":                             # 前一頁可能才剛填帳號，都不要留
                self.steps, self.asked, data["steps"] = {}, {}, []
            data["note"] = f"{card['cannot']}。"
            self.refresh(mid)
            return
        if action.kind == "click" and (extra.get("idle") or (not extra and el.editable)):
            data["dropped"] += 1
            self.refresh(mid)
            return
        for _ in range(int(extra.get("drop") or 0)):       # 在跳出來的日曆裡點的：最後的日期就是那一格的內容
            last = data["steps"][-1]["id"] if data["steps"] else None
            if last and self.steps[last].kind == "click":
                del self.steps[last]
                data["steps"].pop()
        kind = {"click": "click", "key": "key"}.get(action.kind) or ("select" if extra.get("select") or el.cues.type == "select" else "fill")
        if kind == "fill" and not extra and (el.cues.type not in ("input", "textarea") or el.cues.role in ("checkbox", "radio")):
            return
        step = PageStep(kind, css=el.cues.css, frame=el.context.frame, label=el.cues.label or None)
        value = None
        if kind == "click":
            step.text, step.title, step.like, step.state = el.cues.text or None, extra.get("title") or None, extra.get("like") or None, extra.get("state")
            step.chooses = bool(extra.get("chooses"))
            name = " ".join((el.cues.text or name or step.title or next(iter(extra.get("clues") or []), "")).split())[:40] or "圖示"
            text = {"on": f"勾選「{name}」", "off": f"取消勾選「{name}」"}.get(step.state, f"按「{name}」")
        elif kind == "key":
            step.value, text = "Enter", f"在「{name or '這一格'}」按 Enter"
            step.submits = " ".join(extra.get("submits") or [])[:200] or None
        else:
            value = step.value = action.value or ""
            text = self.value_text(kind, name, value)
            if data["steps"] and (last := self.steps[data["steps"][-1]["id"]]).kind == kind and (last.css, last.frame) == (step.css, step.frame):
                del self.steps[data["steps"].pop()["id"]]  # 同一格改了又改，只留最後的
        self.seq += 1
        sid = f"p{self.seq}"
        self.steps[sid] = step
        self.step_info[sid] = {"text": text, "value": value, "name": name, "clues": extra.get("clues") or []}
        entry = {"id": sid, "text": text, "where": "once"}
        if value is not None:
            entry.update(value=value, source="fixed")
            column = next((c for c in data["columns"] if value.strip() and any(r[c].strip() == value.strip() for r in self.rows)), None)
            if column:
                entry.update(source="column", column=column)
        data["steps"] = [*data["steps"], entry]
        data["note"] = f"{card['cannot']}。" if card.get("cannot") else ""
        self.refresh(mid)

    @staticmethod
    def value_text(kind: str, name: str, value: str) -> str:
        return f"「{name or '這一格'}」{'選' if kind == 'select' else '輸入'} {value[:40]}" if value.strip() else f"「{name or '這一格'}」清空"

    def arrived(self, card: dict) -> None:
        mid, driver = card["message"]["id"], self.session.driver
        if self.session.watching == mid:
            driver.flush_steps()
            while found := driver.next_step(0):
                self.recorded(mid, *found)
            self.follow()
            self.session.unwatch()
        data = card["data"]
        for entry in list(data["steps"]):
            step, info = self.steps[entry["id"]], self.step_info[entry["id"]]
            if step.kind == "key":
                ask = needs_query_confirmation(step.submits) and f"在「{info['name'] or '這一格'}」按 Enter，等於按「{step.submits[:30]}」。會改到網站上的資料嗎？"
            else:                                          # 沒有任何字的圖示按鈕，看不出做什麼，也要問
                ask = step.kind == "click" and not step.state and (needs_query_confirmation(*info["clues"], step.text, step.label, step.title, selector=step.css) or not any(
                    t.strip() for t in [*info["clues"], step.text or ""])) and f"按「{info['name']}」會改到網站上的資料嗎？"
            if not ask:
                continue
            if self.session.ask_now(ask, [opt("no", "不會，只是查詢"), opt("yes", "會")]) == "no":
                step.query = True
            else:
                del self.steps[entry["id"]]
                data["steps"] = [s for s in data["steps"] if s["id"] != entry["id"]]
                data["note"] = f"{info['text']}會改到資料，沒有記。這個版本只收集資料。"
        columns = [i for i, s in enumerate(data["steps"]) if s.get("source") == "column"]
        for i, s in enumerate(data["steps"]):
            s["where"] = "each" if columns and i >= columns[0] else "once"

    def compute_steps(self, payload, data, card) -> None:
        known = {s["id"]: s for s in data["steps"] if s.get("id") in self.steps and s["id"] in self.step_info}
        steps, late = [], False
        for sid in self.steps:                             # 內容與順序以錄到的為準；畫面只能改來源、每一筆都做、有時候沒有
            if sid not in known:
                continue
            given, info = known[sid], self.step_info[sid]
            entry = {"id": sid, "text": info["text"], "where": "once", **({"optional": True} if given.get("optional") else {})}
            if info["value"] is not None:
                source = given.get("source")
                entry.update(value=info["value"], source=source if source in ("fixed", "ask") else "fixed")
                if source == "column" and given.get("column") in data["columns"]:
                    entry.update(source="column", column=given["column"])
            late = late or bool(data["columns"]) and (entry.get("source") == "column" or given.get("where") == "each")
            entry["where"] = "each" if late else "once"
            steps.append(entry)
        data["steps"] = steps
        if data["recording"]:
            return
        fields = set(self.spec.fields) if self.spec else set()
        self.asked = {sid: name for sid, name in self.asked.items() if any(s["id"] == sid and s.get("source") == "ask" for s in steps)}
        for s in steps:
            if s.get("source") == "ask" and s["id"] not in self.asked:
                label = re.sub(r"[{}:：]", "", self.step_info[s["id"]]["name"]).strip() or "條件"
                self.asked[s["id"]] = pasted.unique([label], self.taken() | fields)[0]
        payload["summary"] = "、".join(s["text"] for s in steps[:3]) + (f"…共 {len(steps)} 步" if len(steps) > 3 else "") or "還沒有"
        if card.get("cannot"):
            payload["blocked"] = f"{card['cannot']}。請按「重新操作」，{'從登入後的畫面再做一次' if card['cannot'] == CANNOT['login'] else '換一種做法'}。"
        elif not steps:
            payload["blocked"] = "沒有記到任何操作，請按「重新操作」。" if data["columns"] else "沒有記到任何操作。請按「重新操作」；不用先操作的話，把「先做的操作」改成「不用」。"
        elif data["columns"] and not any(s.get("source") == "column" for s in steps):
            payload["blocked"] = "清單的代碼要填在哪一格？請在那一步選「清單的…」。"

    def plan(self, where: str | None = None) -> list[dict]:
        """要做的步驟（卡片上的樣子）。"""
        card = self.current("steps", 0) if self.steps else None
        return [] if not card or card["data"]["recording"] else [s for s in card["data"]["steps"] if s["id"] in self.steps and where in (None, s["where"])]

    def used_columns(self) -> list[str]:
        return list(dict.fromkeys(s["column"] for s in self.plan() if s.get("source") == "column"))

    def answers(self) -> dict[str, str]:
        return {name: self.step_info[sid]["value"] for sid, name in self.asked.items()}

    def page_steps(self, where: str | None = None) -> list[PageStep]:
        out, typed = [], None
        for s in self.plan():
            step = replace(self.steps[s["id"]], optional=bool(s.get("optional")))
            if s.get("source") in ("ask", "column"):
                step.value = f"{{{self.asked[s['id']] if s['source'] == 'ask' else s['column']}}}"
            if step.kind == "fill":
                typed = (s.get("value"), step.value)
            if step.chooses and typed and typed[0] and typed[0] != typed[1] and typed[0] in (step.text or ""):
                step.text = typed[1]                       # 每一筆的建議不一樣：認裡面的代碼，不認整句
            if where in (None, s["where"]):
                out.append(step)
        return out

    def do_steps(self, where: str | None, values: dict, after: list, upto: str | None = None) -> None:
        """照錄到的做一次。after 是接下來要讀的，有的話會等它換成這次查詢的結果。"""
        plan, steps = self.plan(where), self.page_steps(where)
        for n, (s, step) in enumerate(zip(plan, steps, strict=True)):
            if s["id"] == upto:
                break
            self.session.check_stop()
            targets = _query_targets(step, [*steps[n + 1:], *after]) if after and upto is None else None
            if step.value is not None:
                step = replace(step, value=expand_template(step.value, values))
            if step.chooses and step.text:
                step = replace(step, text=expand_template(step.text, values))
            try:
                if step.optional and not self.web.exists(step.css, frame=step.frame, timeout=OPTIONAL_WAIT):
                    continue
                result = self.web.page_step(step, targets=targets)
            except QueryTimeout:                           # 查了沒有東西：和執行時一樣繼續，交給接下來讀的人說明
                continue
            except DriverError as exc:
                self.session.check_stop()
                raise UserError(f"第 {self.plan().index(s) + 1} 步「{s['text']}」做不到：{str(exc).rstrip('。')}。") from exc
            if step.kind == "click" and result in ("same", "tab"):
                self.steps[s["id"]].then = self.steps[s["id"]].then or result
                self.session.login()
        if plan and not after:
            self.web.wait_quiet()

    def enter(self) -> None:
        """清單頁打開之後，先做示範過的操作。"""
        self.web.rewind = None
        if self.plan():
            self.do_steps("once" if self.source == "list" else None, self.answers(), [Level(name="清單", items=self.spec)] if self.spec and self.spec.from_kind == "page" else [])
            self.web.entered()
            self.web.rewind = self.reopen_list if self.source == "page" else None
            self.at = self.web.list_url()

    def open_typed(self, item: Item, after: list | None = None, upto: str | None = None) -> None:
        """把這一筆的代碼輸入網頁，停在查出來的結果。"""
        self.leave_detail()
        self.web.open_url(self.url)
        self.session.login()
        self.detail = "steps"
        self.do_steps(None, {**item.raw, **self.answers()}, [*self.framed(), *(after or [])] if after else [], upto)
        if upto is None:
            for step in self.framed():
                self.web.page_step(step)
        self.web.on_detail()

    def framed(self) -> list[PageStep]:
        """查詢結果在另一個 iframe 裡：先等它出現，後面的動作就在那裡做。"""
        return [PageStep("wait", css="body", frame=self.result_frame)] if self.result_frame else []

    def prove(self, card: dict) -> None:
        """從起點把每一步重做一次。"""
        self.close_recorded()
        if self.source == "list":
            self.key_items(self.used_columns())
            self.open_item(self.items[0])
            self.leave_detail()
            self.columns_changed()
            return
        self.leave_detail()
        self.reopen_list()
        self.read_again()

    def replay(self, card: dict) -> None:
        if card["payload"].get("blocked"):
            raise UserError(card["payload"]["blocked"])
        with self.session.busy(self):
            self.prove(card)
        card["data"]["note"] = "從頭重做了一次，每一步都做得到。"

    def point_step(self, card: dict, sid: str) -> None:
        if sid not in self.steps:
            raise UserError("這一步已經不在了。")
        self.point("step", f"請點「{self.step_info[sid]['name'] or '這一格'}」現在的位置。", sid)

    def repoint_step(self, sid: str) -> None:
        el, step, info = self.picked, self.steps[sid], self.step_info[sid]
        if not el.cues.css:
            raise UserError("這個地方沒有辦法記住，請再點一次。")
        kind = el.cues.type or ""
        if step.kind == "select" and kind != "select" or step.kind in ("fill", "key") and kind not in ("input", "textarea"):
            raise UserError("這裡不能輸入。請點要輸入的那一格。")
        step.css, step.frame, step.label = el.cues.css, el.context.frame, el.cues.label or None
        info["name"] = " ".join((el.cues.text if step.kind == "click" and el.cues.text else el.label or el.cues.label or "").split())[:40]
        if step.kind == "click":
            step.text, step.title, step.then, step.query, step.like, step.chooses = el.cues.text or None, None, None, False, None, False
            if el.cues.role not in ("checkbox", "radio") and kind != "label":
                step.state = None
            info.update(text=f"按「{info['name'] or '圖示'}」", clues=[])
            if needs_query_confirmation(step.text, step.label, selector=step.css):
                if self.session.ask_now(f"按「{info['name']}」會改到網站上的資料嗎？", [opt("no", "不會，只是查詢"), opt("yes", "會")]) != "no":
                    raise UserError("這個版本只收集資料，不能按會改資料的按鈕。請點別的。")
                step.query = True
        elif step.kind != "key":
            info["text"] = self.value_text(step.kind, info["name"], info["value"])

    # ---------- 等使用者在網頁上點 ----------

    def pick_soon(self, mid: str) -> None:
        tag, extra = self.pointing[mid][:2]
        with self.session.busy(self):
            if tag == "step":                              # 做到這一步之前停下來
                if self.source == "list":
                    self.open_typed(self.items[0], upto=extra)
                else:
                    self.leave_detail()
                    self.web.open_url(self.url)
                    self.session.login()
                    self.do_steps(None, self.answers(), [], upto=extra)
                    self.stale_page = True
            elif tag in ("list", "next"):
                if self.position:        # 翻到後面去了，從第一頁開始看
                    self.stale_page = True
                self.ensure_list()
            else:
                self.show_item(before=extra if tag == "repoint" else (extra or {}).get("action") if tag == "again" else None)
        self.session.watch(mid, exact=tag != "step")

    def pointed(self, mid: str, element) -> None:
        self.picked = element
        tag, extra, asker, _ = self.pointing[mid]
        self.pointing[mid] = (tag, extra, asker, f"點了「{(element.label or element.cues.text or '這裡')[:30]}」")
        try:
            self.answer({"message": mid, "option": "picked"})
        except (DriverError, UserError) as exc:
            if self.waiting is not None:
                raise
            self.asker = asker                             # 點錯地方：說明原因，留在同一題再點一次
            self.point(tag, str(exc) or "看不出你點的是什麼，請再點一次。", extra)

    # ---------- 2 清單 ----------

    def found_list(self, more: bool) -> None:
        if not self.picked.ref:
            raise UserError("看不出你點的是什麼，請再點一次。")
        one = (self.picked.ref, (self.picked.label or self.picked.cues.text or "")[:80])
        wanted = [*self.wanted, one] if more else [one]
        sets = self.web.choices([ref for ref, _ in wanted])
        found = offer(sets)
        if not found.choices:
            raise UserError(f"{found.question}。")
        self.wanted = wanted
        choices, chosen = [], ""
        for text, option in found.choices:
            self.set_count += 1
            sid = f"s{self.set_count}"
            self.sets[sid] = option
            label, _, hint = text.partition("（")
            choices.append({"id": sid, "label": re.sub(r"(，?共 | ?的 )\d+ 個$", "", label), "count": option.count,
                            "sample": [t[:40] for t in option.sample[:3]], **({"hint": hint.rstrip("）")} if hint else {})})
            if option is found.preselected:
                chosen = sid
        first = self.sets[chosen or choices[0]["id"]].items([])
        self.next = self.next or self.web.next_control(first)
        old = self.current("list", 0)
        pages = old["data"]["pages"]["value"] if old and more else "next" if self.next else "one"
        self.scroll_told = self.scroll_told and more
        self.ask("list", 0, "", self.list_options(),
                 {"label": "項目", "choices": choices, "chosen": chosen, "pages": {"value": pages, "options": []}}, title="清單", edit=False)

    def list_options(self) -> list[dict]:
        return [opt("yes", "對", PRIMARY), opt("more", "再點一個也要的"), *([] if self.next else [opt("paged", "還有下一頁")])]

    def found_next(self, card: dict) -> None:
        card = self.latest(card) or card
        if not self.picked.ref:
            raise UserError("看不出你點的是什麼，請再點一次。")
        self.next = self.web.next_control(self.sets[card["data"]["chosen"] or card["data"]["choices"][0]["id"]].items([]), self.picked.ref)
        card["data"]["pages"]["value"] = "next"
        self.return_to(card)

    def compute_list(self, payload, data, card) -> None:
        now = next((c for c in data["choices"] if c["id"] == data["chosen"]), None)
        payload["summary"] = f"{now['label']}，{now['count']} 筆" if now else "還沒選"
        payload["blocked"] = "請選一種。" if not now else None if now["count"] else "這個網頁上找不到這份清單，請按「再點一個也要的」重新點。"
        pages = data["pages"]
        pages["options"] = options([("one", "只有這一頁"), *([("next", f"後面每一頁都要（按「{self.next['text'] or '下一頁'}」）")] if self.next else []), ("scroll", "往下捲還有，全部都要")])
        if pages["value"] not in {o["value"] for o in pages["options"]}:
            pages["value"] = "one"
        if now and pages["value"] != "one":
            payload["summary"] = f"{now['label']}，每一頁都要"
        if card.get("message"):
            card["message"]["options"] = self.list_options()
        text = ("有幾種可能，你要哪一種？" if not now else f"找到 {now['count']} 筆，對嗎？" if pages["value"] == "one" else
                f"這一頁有 {now['count']} 筆，對嗎？後面的也會一起讀。")
        if card.get("message"):
            card["message"]["text"] = text
        else:
            payload["text"] = text

    def use_set(self, chosen: ItemSet, pages: dict) -> str | None:
        """照選好的清單讀一次。回傳要使用者先看的事，沒有就是 None。"""
        kind = pages["value"]
        spec = chosen.items([text for _, text in self.wanted])
        # 清單的「日期」和檔名的 {日期}（執行當天）會混在一起，所以改叫「項目日期」
        names = dict(zip(spec.fields, pasted.unique(list(spec.fields), self.taken()), strict=True))
        spec.fields = {names[k]: v for k, v in spec.fields.items()}
        spec.key = [names.get(k, k) for k in spec.key]
        if kind == "next":
            spec.more = MoreSpec(next=self.next["next"], text=self.next["text"] or None)
        elif kind == "scroll":
            spec.more = MoreSpec(scroll=True)
        if spec.more and self.spec and self.spec.more:
            spec.more.size = self.spec.more.size
        same = self.spec and self.position and spec.to_dict() == self.spec.to_dict()
        if same and not self.stale_page and not self.partial:                   # 沒有改：好幾頁的不用重讀
            return None
        old, self.spec = self.spec, None                   # 要從第一頁開始，不要先讀舊的
        try:
            if self.position:
                self.leave_detail()
                self.position = None
                self.reopen_list()
            self.ensure_list()
            if kind == "one" and not self.scroll_told and self.web.grows(spec):
                self.scroll_told = True
                pages["value"] = "scroll"
                return "往下捲還會出現更多筆，已經改成「往下捲還有，全部都要」。只要現在看到的，就改回「只有這一頁」。"
        except (DriverError, UserError):
            self.spec = old
            raise
        self.base = [{**c.to_dict(), "field": names.get(c.field, c.field)} for c in chosen.where]
        self.spec = spec
        self.collect()
        if not self.items:
            raise UserError("現在讀不到這份清單，請重新點一筆。")
        self.columns_changed()
        return None

    def collect(self) -> None:
        self.items, self.partial, self.pages_read = [], False, 1
        progress, all_of_it = None, False

        def slow(reason: str) -> str:
            return self.session.ask_now(f"{reason}。要再等一下嗎？", [opt("retry", "再等一下", PRIMARY), opt("partial", f"只用已經讀到的 {len(self.items)} 筆")])

        for batch in self.web.collect(self.spec, on_timeout=slow):
            if self.spec.more and self.items:
                progress = progress or self.message("progress", "正在讀後面的…")
                self.put(dict(progress, text=f"正在讀清單：{f'第 {batch.page} 頁，' if self.spec.more.next else ''}已經有 {len(self.items)} 筆"))
                if not all_of_it and (batch.page > READ_FIRST[0] or len(self.items) >= READ_FIRST[1]):
                    if self.session.ask_now(f"已經讀了 {len(self.items)} 筆，後面還有。要全部讀完，還是先用這些來設定？（執行時一定會做全部）",
                                            [opt("some", "先用這些設定就好", PRIMARY), opt("all", "全部讀完")]) == "some":
                        self.partial = True
                        break
                    all_of_it = True
            for raw in batch.rows:
                keys = [str(raw.get(k, "")) for k in (self.spec.key or raw)]
                self.items.append(Item(len(self.items), dict(raw), build_key_text(keys), keys, page_url=batch.page_url, page=batch.page,
                                       row_ref=len(self.items)))
            self.pages_read = batch.page or 1
        if progress:
            self.put(dict(progress, text=f"讀好了，共 {len(self.items)} 筆。", answered=True))
        self.list_notes = [] if self.partial else list(self.web.list_notes)
        first = sum(i.page == 1 for i in self.items)
        if self.spec.more and self.spec.more.next and first < len(self.items) and "更多" not in (self.spec.more.text or ""):
            self.spec.more.size = first
        self.position = self.web.position() if self.spec.more else None
        self.places = {self.at, *(i.page_url for i in self.items if i.page_url)}
        if self.position:
            self.places.add(self.web.list_url())

    def name_fields(self) -> list[str]:
        """卡片上怎麼稱呼一筆：第一個每筆大多不同的文字欄。"""
        fields = [k for k, v in self.spec.fields.items() if v.attr not in ("href", "src")] or list(self.spec.fields)
        good = [k for k in fields if len({i.raw.get(k, "") for i in self.items}) > len(self.items) / 2 and self.spec.fields[k].type == "text"]
        # 每一筆都有字的先，編號（doc-01）放後面；其他照網頁上的順序。不能先挑有連結的：「會簽、催辦」也是連結
        good.sort(key=lambda k: (any(not i.raw.get(k, "").strip() for i in self.items),
                                 all(self.is_code(i.raw.get(k, "")) for i in self.items)))
        return good[:1] + [k for k in fields if k not in good[:1]]

    @staticmethod
    def is_code(text: str) -> bool:
        return bool(re.fullmatch(r"[\w./-]*\d[\w./-]*", text.strip(), re.ASCII))

    def own_fields(self, clicked: str | None = None) -> list[str]:
        """哪些欄位的字是每一筆專屬的：名稱、編號（doc-01），以及點的連結自己那一欄（公告的主旨）。
        認按鈕時先去掉，不同筆才比得出是同一種。其他欄位不去，裡面可能是動作或「正本、草稿」。"""
        names = self.name_fields()
        texts = {k: [i.raw.get(k, "") for i in self.items] for k in self.spec.fields}
        codes = [k for k in names if len(set(texts[k])) == len(self.items) and all(self.is_code(t) for t in texts[k])]
        return [k for k in dict.fromkeys([names[0], *codes, clicked]) if k and len(set(texts[k])) > len(self.items) / 2]

    def name_of(self, item: Item) -> str:
        return next((text for k in self.name_fields() if (text := " ".join(item.raw.get(k, "").split()))), item.key_values[0] if item.key_values else "")[:80]

    def names(self, n: int) -> list[str]:
        return [self.name_of(i) for i in self.items[:n]]

    def frame_items(self) -> None:
        """把目前選的那一種在網頁上框起來。"""
        card = self.cards.get(self.waiting)
        chosen = card and card["name"] == "list" and not self.stale_page and self.sets.get(card["data"]["chosen"])
        marks = []
        if chosen:
            try:
                found = self.session.driver.items_in_set(chosen.saved())
                marks = [Mark(id=f"i{n}", kind="box", box=tuple(e.box), text=str(n)) for n, e in enumerate(found[:FRAMED], 1) if e.box]
            except DriverError:
                pass                                       # 框不出來不影響選擇，數量與名稱卡片上都有
        self.session.set_marks(marks)

    # ---------- 3 要哪幾筆 ----------

    def pick_fields(self) -> list[dict]:
        ops = {"date": DATE_OPS, "number": NUMBER_OPS, "integer": NUMBER_OPS}
        fields = [{"name": k, "ops": options(ops.get(v.type, TEXT_OPS))} for k, v in self.spec.fields.items()]
        if self.spec.group:
            fields.insert(0, {"name": GROUP_FIELD, "ops": options(TEXT_OPS)})
        return fields

    def picks(self) -> dict:
        """要哪幾筆的設定。貼上的清單沒有這張卡片：全部都做。"""
        card = self.current("pick", 0) if self.spec.from_kind == "page" else None
        return card["data"] if card else {"mode": "all", "where": [], "only_new": False, "retry_failed": True,
                                          "identify": {"value": json.dumps(self.spec.key, ensure_ascii=False), "options": [], "note": ""}}

    def ask_pick(self) -> None:
        self.ask("pick", 0, "要哪幾筆？", [opt("next", "下一步", PRIMARY)], self.pick_data(None), title="要哪幾筆")

    def pick_data(self, old: dict | None) -> dict:
        fields = self.pick_fields()
        names = {f["name"] for f in fields}
        where = [w for w in old["where"] if w["field"] in names] if old else []
        for n, c in enumerate(self.base):                  # 選清單時的「只要這一組、只要 PDF」就是條件，之後可以改
            if not any((w["field"], w["op"]) == (c["field"], c["op"]) for w in where):
                where.append({"id": f"b{n}", "field": c["field"], "op": c["op"], "value": str(c["value"])})
        keys = self.key_options()
        data = {"modes": ["all", "where"], "mode": "where" if where else "all", "fields": fields, "where": where, "counts": {}, "items": [],
                "only_new": False, "retry_failed": True, "history": 0, "note": "還沒有紀錄，第一次會全部做",
                "identify": {"value": keys[0]["value"], "options": keys, "note": ""}}
        if old:
            data.update(only_new=old["only_new"], retry_failed=old["retry_failed"])
            if old["identify"]["value"] in {k["value"] for k in keys}:
                data["identify"]["value"] = old["identify"]["value"]
        return data

    def key_options(self) -> list[dict]:
        own = json.dumps(self.spec.key, ensure_ascii=False)
        out = [{"value": own, "label": "、".join(self.spec.key) or "整列的內容"}]
        for name in self.spec.fields:
            value = json.dumps([name], ensure_ascii=False)
            if value != own:
                out.append({"value": value, "label": name})
        return out

    def pick_items(self, depth: int = 0) -> list[dict]:
        return []                                          # compute_pick 會整份重算

    def renew(self, card: dict) -> None:
        if card["name"] == "pick":
            card["data"].update(self.pick_data(card["data"]))
        if card["name"] == "output":
            self.renew_output(card["data"])

    def pick_spec(self, data: dict) -> PickSpec:
        where = []
        if data["mode"] == "where":
            for c in data["where"]:
                value = str(c["value"]).strip()
                where.append(Condition(c["field"], c["op"], to_within(value) if c["op"] == "within" else value))
        return PickSpec(mode="rules" if where else "all", where=where,
                        only_new=OnlyNewSpec(retry_failed=bool(data["retry_failed"])) if data["only_new"] else None)

    def flow_for(self, data: dict) -> BatchFlow:
        spec = deepcopy(self.spec)
        spec.key = json.loads(data["identify"]["value"]) if data["identify"]["value"] in {o["value"] for o in data["identify"]["options"]} else spec.key
        return BatchFlow(id=TRIAL_ID, items=spec, pick=self.pick_spec(data))

    def compute_pick(self, payload, data, card) -> None:
        flow = self.flow_for(data)
        flow.pick.only_new = None
        result = evaluate_pick(self.items, flow)
        groups = [("in", result.selected), ("out", result.excluded), ("unknown", result.undecided)]
        data["counts"] = {state: len(rows) for state, rows in groups}
        fields = self.name_fields()
        data["items"] = [{"id": str(e.item.index), "text": self.name_of(e.item), "state": state,
                          "meta": e.reason if state == "unknown" else next((v for k in fields[1:] if (v := " ".join(e.item.raw.get(k, "").split())[:60])
                                                                            and v != self.name_of(e.item)), "")}
                         for state, rows in groups for e in rows[:SHOWN]]
        chosen = len(result.selected)
        payload["summary"] = f"全部 {chosen} 筆" if data["mode"] == "all" else f"{len(self.items)} 筆中要 {chosen} 筆"
        if data["only_new"]:
            payload["summary"] += "，只做新增的"
        same = result.duplicate_count
        data["identify"]["note"] = f"有 {same} 筆的內容一樣，只會做第一筆" if same else f"有 {result.empty_key_count} 筆是空白的" if result.empty_key_count else "沒有重複，也沒有空白"
        if self.partial:
            data["partial"] = f"清單很長，下面是用前 {len(self.items)} 筆看的。執行時會做全部。"
        elif self.list_notes:
            data["partial"] = self.list_notes[0]
        else:
            data.pop("partial", None)
        payload["blocked"] = self.pick_problem(data) or (None if chosen else "沒有符合的項目。")

    def pick_problem(self, data: dict) -> str | None:
        if data["mode"] != "where":
            return None
        types = {k: v.type for k, v in self.spec.fields.items()}
        for c in data["where"]:
            value = str(c["value"]).strip()
            if not value:
                return "條件的內容還沒填。"
            if c["op"] == "within" and not parse_within(to_within(value)):
                return "「最近」要寫成「7 天」「2 週」或「3 個月」。"
            if c["op"] in ("after", "before") and not parse_date(value):
                return "日期請寫成 2026-12-23 這樣。"
            if types.get(c["field"]) in ("number", "integer") and apply_clean(value, [], "number")[1]:
                return f"「{c['field']}」的條件請填數字。"
        return None

    def chosen_items(self) -> list[Item]:
        flow = self.flow_for(self.picks())
        flow.pick.only_new = None
        return [self.items[e.item.index] for e in evaluate_pick(self.items, flow).selected]

    # ---------- 4 每一筆要做什麼 ----------

    def open_action(self, before: str | None = None) -> tuple[str, OpenAction] | None:
        """要先點進去嗎。before：只看排在這個動作前面的。"""
        for action in self.actions[0]:
            if action["id"] == before:
                return None
            if action["kind"] == "open":
                return action["id"], self.specs[action["id"]]
        return None

    def show_item(self, before: str | None = None) -> None:
        """準備好讓使用者點的那一頁：清單頁，或第一筆打開的頁面。"""
        self.ensure_list()
        first = self.chosen_items()[0]
        found = self.open_action(before)
        if found or self.spec.from_kind == "list":
            self.open_item(first, found and found[1])
        elif self.position:                                # 好幾頁：翻到第一筆要做的那一頁
            self.web.show_row(first)

    def open_code(self, item: Item, after: list | None = None) -> None:
        """貼上的清單：打開這一筆的網址，或在網頁上輸入。"""
        if not self.spec.url:
            self.open_typed(item, after)
            return
        url = item.raw[self.spec.key[0]] if self.spec.hosts else expand_url(self.spec.url, item.raw)
        self.leave_detail()
        try:
            self.web.open_url(url)
        except (Stopped, UserError, DriverError):
            raise
        except Exception as exc:                           # 連不上時 Playwright 丟的不是 DriverError
            self.session.check_stop()
            log.info("打不開一筆 session=%s err=%s", self.session.id, type(exc).__name__)
            raise DriverError("這一筆的網址打不開，請檢查網址對不對，或網站有沒有回應。") from exc
        self.web.on_list()
        self.detail = "url"
        self.session.login()

    def open_item(self, item: Item, action: OpenAction | None = None, after: list | None = None) -> None:
        """after：打開之後要讀什麼。同一頁查出來的，要等它換成這一筆的。"""
        if action is None:
            self.open_code(item, after)
            return
        self.leave_detail()
        self.web.on_list()
        try:
            then = self.web.open_item(item, action)
        except (Stopped, UserError, DriverError):
            raise
        except Exception as exc:                           # 連不上時 Playwright 丟的不是 DriverError；先回到清單再說明
            self.session.check_stop()
            log.info("打不開一筆 session=%s err=%s", self.session.id, type(exc).__name__)
            self.web.close_item(action.then if action.then == "tab" else "none")      # 用同一個分頁開的，驅動已經回到清單
            self.web.on_list()
            raise DriverError("這一筆打不開，可能是網站沒有回應。請再試一次，或換一筆示範。") from exc
        if then == "none":
            raise UserError("點了以後沒有打開新的一頁，請點別的連結。")
        self.detail = action.then = then
        self.web.on_detail()
        self.session.login()

    def open_other(self, item: Item, action: OpenAction | None, after: list | None = None) -> bool:
        """多看幾筆時，有一筆打不開不影響建立：當成那一筆沒有。"""
        try:
            self.open_item(item, action, after)
            return True
        except (DriverError, *([UserError] if self.detail == "steps" else [])):
            return False

    def ask_actions(self) -> None:
        if self.rebuild:                                   # 換過來源，前半段重新建好了：做得到的話回到原來那一則
            self.rebuild = False
            if self.held and self.actions[0] and (self.source == "list" or self.open_action() or not self.inside):
                self.resume()
                return
            if self.held:
                self.close_held()
        first = self.chosen_items()
        self.ask("actions", 0, "每一筆要做什麼？", [opt("next", "下一步", PRIMARY)], {
            "item": self.name_of(first[0]) if first else "", "actions": self.actions[0],
            "add": [{"id": "download", "label": "下載檔案"}, {"id": "read", "label": "抓一個值"}],
            "more": []}, title="每一筆要做的事")

    def compute_actions(self, payload, data, card) -> None:
        stored = {a["id"]: a for a in self.actions[0]}
        wanted = {a["id"]: a for a in data["actions"] if a.get("id") in stored}
        for aid, action in stored.items():                 # 畫面只能改「有些筆沒有」；順序與內容以引擎為準
            if aid in wanted and not action.get("always"):
                action["optional"] = bool(wanted[aid].get("optional"))
                self.specs[aid].optional = action["optional"]
        self.specs = {aid: spec for aid, spec in self.specs.items() if aid in stored}
        data["actions"] = self.actions[0]
        opened = self.open_action()
        direct = self.spec.from_kind == "list"              # 每一筆本來就會打開自己的網址
        data["more"] = [] if opened or direct else [{"id": "open", "label": "先點進去", "hint": "打開這一筆，再決定要做什麼"}]
        lost = None if opened or direct else next((a for a in self.actions[0] if a["id"] in self.inside), None)
        payload["summary"] = "、".join(a["title"] for a in data["actions"]) or "還沒有"
        work = any(a["kind"] != "open" for a in data["actions"])
        payload["blocked"] = None if work else "打開之後還要做什麼？請再加一件事。" if data["actions"] else "請先選一件要做的事。"
        if lost:
            payload["blocked"] = f"「{lost['title']}」要打開之後才做得到。請刪掉它，或在「其他…」加回「先點進去」。"

    ASKS = {"download": "請在網頁上按你要下載的檔案。", "read": "請點你要抓的值。", "open": "請點要打開的連結。"}

    def action_step(self, card: dict, option: str, values: dict) -> str | None:
        action = next((a for a in self.actions[0] if a["id"] == values.get("id")), None)
        if option == "add":
            kind = values.get("kind")
            if kind not in {o["id"] for o in [*card["data"]["add"], *card["data"]["more"]]}:
                return "這個選項現在不能用。"
            self.finish(card)
            self.point("action", self.ASKS[kind], kind)
        elif not action or option == "suggest":
            return "這個動作已經不在了。"
        elif option == "point":
            self.finish(card)
            self.point("repoint", self.ASKS[action["kind"]], action["id"])
        elif action["kind"] == "read":
            self.finish(card)
            self.ask_value(deepcopy(self.specs[action["id"]]["data"]), self.specs[action["id"]], action["id"])
        else:
            return "這個動作沒有可以打開的內容，要改請按「重新指一次」。"
        return None

    def target(self, kind: str) -> dict:
        """使用者點的元素怎麼記。點錯地方就說明。"""
        if not self.picked.ref:
            raise UserError("點了之後網頁換掉了，請再試一次。")
        if self.detail == "steps" and self.picked.context.frame != self.result_frame:
            if self.inside:
                raise UserError("前面要做的事在網頁的另一個框裡，這裡沒有辦法一起做。")
            self.result_frame = self.picked.context.frame
            for step in self.framed():
                self.web.page_step(step)
        info = self.web.describe(self.picked.ref, None if self.detail else self.spec, work=kind != "read",
                                 own=[v for v in self.chosen_items()[0].raw.values() if v] if self.detail else None)
        if not info or info["css"] is None:
            raise UserError("這個地方沒有辦法記住，請點旁邊的文字或連結。")
        if not self.detail and info["row"] is None:
            raise UserError("你點的不在清單裡面。請點某一筆那一列裡的東西；要點別頁的內容，請先選「先點進去」。")
        return info

    def build_action(self, kind: str) -> tuple[Any, str, str | None]:
        info = self.target(kind)
        chosen = self.chosen_items()[0]
        own = self.own_fields()

        def like(names: list[str]) -> dict | None:
            return self.web.find_like(self.picked.ref, None if self.detail else self.spec.row,
                                      [[i.get(k, "") for k in names] for i in ([chosen.raw] if self.detail else self.web.rows_now(self.spec) if self.position else [i.raw for i in self.items])])

        def finder(found: dict, names: list[str], choose: list[dict]) -> dict:
            return {"want": found["want"], "choose": choose, **({"strip": names} if names else {}), **({"self": True} if found.get("self") else {}),
                    **({"near": found["near"]} if found.get("near") else {})}

        found = like(own)
        wider = self.own_fields(info["in_field"])
        if found and found.get("alone") and wider != own:
            # 別筆一個都沒有這樣的按鈕：它的字每一筆都不同，例如公告的主旨。去掉那一欄再認一次
            second = like(wider)
            if second and second["count"] and not second.get("alone"):
                found, own = second, wider
        if not found or not found["count"]:
            raise UserError("請點連結或按鈕，不要點旁邊的字。")
        find = finder(found, own, found["choose"])
        self.asks = []
        if found["count"] > 1:
            ways = [w for w in found["choices"] if w["by"] != "all"]
            self.asks.append(("有好幾個差不多的按鈕，每一筆要按哪一個？", [
                (self.WAYS[w["by"]].format(**w) if w["by"] in self.WAYS else f"第 {w['index'] + 1} 個", {"choose": [w]}) for w in ways]))
        elif found.get("named") and not found["sameLink"]:
            # 分不出是名稱還是動作（會簽、催辦、撥款）：不猜，讓使用者決定
            said = "、".join(f"「{text[:20]}」" for text in list(dict.fromkeys(found["named"]))[:4])
            only = like([])
            self.asks.append((f"每一筆寫的字不一樣：{said}。要按哪些？", [
                ("這是各筆的名稱，每一筆都按", {k: find.get(k, []) for k in ("want", "strip", "choose")}), (f"只按寫著「{found['named'][0][:20]}」的", {})]))
            find.update(want=only["want"], strip=[], choose=only["choose"])      # 還沒回答之前照最嚴的，問到一半跑掉也不會多按
        if not found.get("self"):
            self.check_places(kind, find, found, chosen)
        words = found["want"]["text"]                      # 每一筆都一樣的字；檔名、項目名稱這種不算
        detail = f"按「{info['text']}」" if words else "按每一筆自己的連結" if kind == "open" else "按每一筆自己的檔案"
        if kind == "open":
            action = OpenAction(css=info["css"], find=find)
            self.open_item(chosen, action)                 # 先照使用者的方式按一次：知道是新分頁還是同一頁
            if info["link"] and self.web.opened_address() == info["link"]:
                find["direct"] = True                      # 按了真的就是到連結寫的網址，之後可以直接打開；網站自己處理的就每次都按
            return action, "點進去", detail
        return DownloadAction(css=info["css"], find=find), "下載檔案", detail

    def check_places(self, kind: str, find: dict, found: dict, chosen: Item) -> None:
        """同樣寫「下載」，但在不同的欄，或旁邊寫的不一樣（正本、草稿）：不當成同一個，列出來問。"""
        mine, places = found["mine"], found["places"]
        near = found["near"]
        if self.detail and kind != "open":                 # 打開的頁面看不到別筆，所以多看兩筆
            action, places = self.open_action(), [mine]
            others = [i for i in self.chosen_items() if i.key_values != chosen.key_values][:2]
            seen = []
            for item in others:
                if not self.open_other(item, action and action[1]):
                    continue
                seen.append(self.web.places_like({**find, "want": found["want"]}, item))
            self.leave_detail()
            seen = [rows for rows in seen if rows]
            fixed = {}
            for key in ("section", "title") if all(len(rows) == 1 for rows in seen) else ():
                text, unsure = settle([plain(mine.get(key, "")), *(plain(rows[0].get(key, "")) for rows in seen)])
                if seen and not unsure:                    # 每一筆都不同的是課名、訂單編號，不是「正本、草稿」
                    mine = {k: v for k, v in mine.items() if k != key}
                    if text is not None:
                        fixed[key] = text
            near = {k: v for k, v in mine.items() if all(any(r.get(k, "") == v for r in rows) for rows in seen)}
            mine, near = {**mine, **fixed}, {**near, **fixed}
            places += [r for rows in seen for r in rows]
        find["near"] = mine                                # 還沒回答之前照最嚴的
        differs = [k for k in mine if k not in near]
        if not differs:
            return

        def words(place: dict) -> str:
            texts = [(f"第 {v.replace('/', ' 格，共 ')} 格" if "/" in v else v) if k == "slot" else v for k in differs if (v := place.get(k))]
            return "、".join(dict.fromkeys(texts)) or "（沒有字）"

        said = list(dict.fromkeys(words(p) for p in places))
        self.asks.append((f"同樣的按鈕，每一筆在的欄位或旁邊寫的不一樣：{'；'.join(f'「{t[:30]}」' for t in said[:4])}。要按哪些？", [
            (f"只按「{said[0][:30]}」的", {"near": mine}), ("這幾種都算，每一筆都按", {"near": near})]))

    WAYS = {"name": "名稱有「{text}」的", "heading": "「{text}」底下的", "exact": "只要寫著「{text}」的", "any": "數字不同也算，每一筆都按"}

    def ask_which(self, aid: str) -> bool:
        """程式分不出來要按哪一個：問使用者。可能不只一題，一題一題問。"""
        if not self.asks:
            return False
        question, ways = self.asks.pop(0)
        self.choose("which", question, [opt(f"w{i}", label) for i, (label, _) in enumerate(ways)], (aid, [change for _, change in ways]))
        return True

    def add_pointed(self, kind: str) -> None:
        if kind == "read":
            self.after_value(self.read_source(), "new")
            return
        inside = bool(self.detail)
        with self.session.busy(self):
            spec, title, detail = self.build_action(kind)
        aid = self.new_id()
        self.specs[aid] = spec
        action = {"id": aid, "kind": kind, "title": title, "detail": detail, "optional": False}
        if kind == "open":
            action["always"] = True
        at = len(self.actions[0])
        if kind == "open":                                 # 打開之後才做的事要排在後面
            at = next((n for n, a in enumerate(self.actions[0]) if a["id"] in self.inside), at)
        elif inside:
            self.inside.add(aid)
        self.actions[0] = [*self.actions[0][:at], action, *self.actions[0][at:]]
        if not self.ask_which(aid):
            self.ask_actions()

    def after_value(self, source: dict, then: str, ref: Any = None) -> None:
        """指好一個值之後：標題每一筆不一定一樣就先問，再回到要做的事。then 是新的、改卡片、從動作清單重指。"""
        if doubt := source.pop("doubt", None):
            mine = next(iter(doubt.values()))[0]
            said = "；".join(f"「{t[:30] or '沒有字'}」" for t in list(dict.fromkeys(t for texts in doubt.values() for t in texts))[:4])
            self.choose("heading", f"這個值的標題或旁邊的字，每一筆不一定一樣：{said}。要抓哪些？",
                        [opt("same", f"只抓寫著「{mine[:30]}」的" if mine else "只抓沒有寫的"), opt("all", "不一樣也抓，每一筆都要")], (source, list(doubt), then, ref))
        elif then == "new":
            self.source_of_value = source
            self.ask_value(self.value_data(), source, None)
        elif then == "card":
            source["data"] = ref["source"]["data"]
            ref["source"] = source
            self.return_to(ref)
        else:
            aid, asker = ref
            source["data"] = self.specs[aid]["data"]
            self.specs[aid] = source
            card = next((c for c in self.cards.values() if c.get("action") == aid and not c["payload"].get("replaced")), None)
            if card:
                card["source"] = source
                self.refresh(card["message"]["id"])
            next(a for a in self.actions[0] if a["id"] == aid)["detail"] = self.example(source)
            self.return_to(asker)

    def new_id(self) -> str:
        self.seq += 1
        return f"a{self.seq}"

    def point_action(self, aid: str, asker: dict | None) -> None:
        action = next(a for a in self.actions[0] if a["id"] == aid)
        if action["kind"] == "read":
            self.after_value(self.read_source(), "action", (aid, asker))
            return
        with self.session.busy(self):
            spec, _, action["detail"] = self.build_action(action["kind"])
            if hasattr(spec, "optional"):
                spec.optional = action["optional"]
            self.specs[aid] = spec
        if not self.ask_which(aid):
            self.return_to(asker)

    # ---------- 抓一個值 ----------

    def read_source(self) -> dict:
        info = self.target("read")
        if not self.detail and info["text_field"]:
            raise UserError(f"「{info['text_field']}」清單裡已經有了，交出 Excel 時直接勾選就好。")
        if not info["css"]:
            raise UserError("請點要抓的那個字，不要點整列。")
        source = {"css": info["css"], "name": info["name"], "detail": bool(self.detail), "data": None,
                  "beside": {"label": info["name"] or None, "tag": info["tag"] if info["name"] else None, "section": info["section"], "title": None, "line": info["line"],
                             "shape": info["shape"] or None}}
        with self.session.busy(self):
            source["raw"] = self.samples(source)
            if source["detail"]:
                learned, source["doubt"] = self.learn_beside(info, source["beside"])
                if learned != source["beside"]:
                    source["beside"] = learned
                    source["raw"] = self.samples(source)
        return source

    def own_pattern(self, text: str, item: Item) -> str:
        """這一筆自己的名稱換成 {欄位}，執行時再換回那一筆的：「甲公司 核准」→「{名稱} 核准」。"""
        text = plain(text)
        for key in self.own_fields():
            own = plain(" ".join(item.raw.get(key, "").split()))
            if len(own) >= 2:
                text = text.replace(own, f"{{{key}}}")
        return text

    def learn_beside(self, info: dict, beside: dict) -> tuple[dict, dict]:
        """多看幾筆之後，決定值在哪一列、哪個標題底下要不要核對。回傳要存的，以及要問使用者的 {欄位: 看到的字}。"""
        out, doubt, others = dict(beside), {}, self.surveys[1:]
        items = self.chosen_items()
        if not beside.get("label"):                        # 沒有名稱：記住每一筆都有的字，順序變了就不能照位置拿
            out["frame"] = [w for w in self.surveys[0]["frame"] if all(w in s["frame"] for s in others if s["places"])] or None
        for key in ("line", "section", "title"):
            mine, needed = info[f"at_{key}"], beside.get(key) is not None
            seen = [(item, [p[key] for p in s["places"]]) for item, s in zip(items[1:], others, strict=False) if s["places"]]
            pattern = self.own_pattern(mine, items[0])
            if needed:                                     # 同一頁有好幾個同名的，靠它分：每一頁都有才換成比較寬的寫法
                pages = [{text for t in found for text, unsure in [settle([pattern, self.own_pattern(t, item)])] if text and not unsure} for item, found in seen]
                if pages and (common := set.intersection(*pages)):
                    out[key] = pattern if pattern in common else common.pop()
                continue
            # 別筆有好幾個同名的時，有一個寫的一樣就算一樣
            picked = [(t := next((x for x in found if self.own_pattern(x, item) == pattern), found[0]), self.own_pattern(t, item)) for item, found in seen]
            if key == "line" and not mine and not any(t for t, _ in picked):
                continue
            if not WORD.search(re.sub(r"\{[^{}]*\}", "", pattern)) and len({p for _, p in picked} | {pattern}) == 1 and mine:
                continue                                   # 只有名稱或編號
            if not mine and not picked:
                continue
            out[key], unsure = settle([pattern, *(p for _, p in picked)])
            varies = self.listed(mine, items) if mine else []
            if unsure or (out[key] == pattern and varies):
                doubt[key] = list(dict.fromkeys([mine, *(t for t, _ in picked), *varies]))
        return out, doubt

    def listed(self, text: str, items: list[Item]) -> list[str]:
        """標題就是清單某一欄的字（公司、狀態），而且別筆的那一欄不一樣：後面幾筆的標題一定會變，先問。"""
        for key in self.spec.fields:
            texts = [" ".join(i.raw.get(key, "").split()) for i in items]
            if texts[0] == text and len(set(texts)) > 1:
                return list(dict.fromkeys(t for t in texts if t))
        return []

    def samples(self, source: dict) -> list[tuple[str, str | None]]:
        """前三筆各讀一次，使用者才看得出整理得對不對。None 是那一筆找不到。"""
        spec = FieldSpec(css=source["css"], **source["beside"])
        found, out, self.surveys = self.open_action(), [], []
        for item in self.chosen_items()[:3]:
            if source["detail"]:
                if not out:
                    self.open_item(item, found and found[1], [ReadAction({"值": spec})])
                elif not self.open_other(item, found and found[1], [ReadAction({"值": spec})]):
                    out.append((self.name_of(item), None))
                    self.surveys.append({"places": [], "frame": []})
                    continue
            read = self.web.read_fields({"值": spec}, on_detail=source["detail"], item=item)
            out.append((self.name_of(item), read.get("值")))
            if source["detail"]:
                self.surveys.append(self.web.survey(spec))
        self.leave_detail()
        return out

    def value_data(self) -> dict:
        used = {*self.spec.fields, *(s["data"]["name"] for s in self.specs.values() if isinstance(s, dict) and s["data"]), GROUP_FIELD, *FILE_VARS}
        base = name = re.sub(r"[{}]", "", self.source_of_value["name"]).strip() or "值"
        n = 1
        while name in used:
            n += 1
            name = f"{base}{n}"
        return {"name": name, "clean": [], "ops": [{"value": v, "label": label, **({"arg": arg} if arg is not None else {})} for v, label, arg in CLEAN], "preview": []}

    def ask_value(self, data: dict, source: dict, action: str | None) -> None:
        self.source_of_value = source
        self.ask("value", 0, "抓到這個值，這樣對嗎？", [opt("next", "對", PRIMARY), opt("point", "重新指一次")], data, title="抓一個值", action=action)

    def point_value(self, card: dict) -> None:
        self.after_value(self.read_source(), "card", card)

    @staticmethod
    def field_spec(source: dict, data: dict) -> FieldSpec:
        clean, kind = [], "text"
        for step in data["clean"]:
            if step["op"] in ("number", "date"):
                kind = step["op"]
            else:
                clean.append(step["op"] if step.get("arg") is None else {step["op"]: step["arg"]})
        return FieldSpec(css=source["css"], type=kind, clean=clean, **source["beside"])

    def compute_value(self, payload, data, card) -> None:
        source = card.setdefault("source", self.source_of_value)
        spec = self.field_spec(source, data)
        data["preview"], bad = [], 0
        for name, raw in source["raw"]:
            if raw is None:
                bad += 1
                data["preview"].append([name, "（找不到）", ""])
                continue
            value, flagged, _ = apply_clean(raw, spec.clean, spec.type, field_name=data["name"])
            bad += flagged
            data["preview"].append([name, " ".join(raw.split())[:80] or "（空白）", "整理不出來" if flagged else format_value_for_display(value)[:80]])
        name = str(data["name"]).strip()
        payload["summary"] = f"{name}：{data['preview'][0][2]}" if data["preview"] else name
        others = {*self.spec.fields, GROUP_FIELD, *FILE_VARS, *(s["data"]["name"] for aid, s in self.specs.items() if isinstance(s, dict) and s["data"] and aid != card.get("action"))}
        if not name:
            payload["blocked"] = "請給這個欄位一個名稱。"
        elif name in others:
            payload["blocked"] = f"「{name}」已經有了，請換一個名稱。"
        elif re.search(r"[{}:]", name):
            payload["blocked"] = "名稱裡不能有 {、} 或 : 。"
        elif any(s["op"] in ("after", "before") and not s.get("arg") for s in data["clean"]):
            payload["blocked"] = "整理方式要填是哪個字。"
        elif bad and bad == len(source["raw"]):
            payload["blocked"] = "這樣整理之後，每一筆都沒有值。"

    def example(self, source: dict) -> str:
        value = next((raw for _, raw in source["raw"] if raw and raw.strip()), "")
        return f"例如 {' '.join(value.split())[:30]}" if value else "前幾筆都是空白"

    def value_action(self, card: dict) -> dict:
        card["source"]["data"] = deepcopy(card["data"])
        return {"kind": "read", "title": f"抓「{card['data']['name'].strip()}」", "detail": self.example(card["source"]), "always": True}

    def save_value(self, card: dict) -> None:
        if card.get("action"):
            self.specs[card["action"]] = card["source"]
            self.update_action(card)
            return
        action = {"id": self.new_id(), **self.value_action(card), "optional": False}
        self.specs[action["id"]] = card["source"]
        card["action"] = action["id"]
        if card["source"]["detail"]:
            self.inside.add(action["id"])
        self.actions[0] = [*self.actions[0], action]

    # ---------- 5 交出什麼 ----------

    def columns(self) -> list[dict]:
        own = [GROUP_FIELD] if self.spec.group else []
        links = {k for k, v in self.spec.fields.items() if v.attr in ("href", "src")}
        reads = [self.specs[a["id"]]["data"]["name"].strip() for a in self.actions[0] if a["kind"] == "read"]
        same = {k for k in self.spec.fields if len(self.items) > 1 and len({i.raw.get(k, "") for i in self.items}) == 1}      # 每筆都寫「檢視」的欄
        return [*({"id": k, "name": k, "on": k not in links | same, "from": "網址" if k in links else "清單"} for k in [*own, *self.spec.fields]),
                *({"id": k, "name": k, "on": True, "from": "每一筆抓的"} for k in reads)]

    def ask_output(self) -> None:
        if self.current("output", 0):                      # 走過一次了：留著選過的
            data = deepcopy(self.current("output", 0)["data"])
        else:
            data = {"filename": None, "filename_preview": "", "vars": [], "sheets": [], "template": None}
        self.renew_output(data)
        count = min(3, len(self.chosen_items()))
        self.ask("output", 0, "要交出什麼？", [opt("next", f"先試做 {count} 筆", PRIMARY)], data)

    def renew_output(self, data: dict) -> None:
        columns = self.columns()
        files = any(a["kind"] == "download" for a in self.actions[0])
        reads = any(a["kind"] == "read" for a in self.actions[0])
        data["vars"] = [f"{{{v}}}" for v in ("原檔名", "日期", "序號")] + [f"{{{c['name']}}}" for c in columns if c["from"] != "網址"] + [f"{{{v}}}" for v in self.asked.values()]
        data["filename"] = (data["filename"] or "{原檔名}") if files else None
        old = data["sheets"][0] if data["sheets"] else None
        if old:
            fresh = {c["id"]: c for c in columns}
            kept = [{**fresh[c["id"]], "on": c["on"]} for c in old["columns"] if c["id"] in fresh]
            columns = kept + [c for c in columns if c["id"] not in {k["id"] for k in kept}]
        data["sheets"] = [{"id": "main", "name": "資料", "on": (old["on"] if old else reads) or not files, "columns": columns}]

    def compute_output(self, payload, data, card) -> None:
        sheet = data["sheets"][0]
        if card.get("message"):
            card["message"]["options"][0]["label"] = f"先試做 {min(3, len(self.chosen_items()))} 筆"
        columns = [c for c in sheet["columns"] if c["on"]]
        parts = []
        payload["blocked"] = None
        if data["filename"] is not None:
            parts.append("檔案")
            known = {c["name"] for c in sheet["columns"]} | FILE_VARS | set(self.asked.values())
            unknown = next((v for v, _ in extract_vars(data["filename"]) if v not in known), None)
            if not data["filename"].strip():
                payload["blocked"] = "請填檔名。"
            elif unknown is not None:
                payload["blocked"] = f"檔名裡的「{{{unknown}}}」不是可以用的欄位。"
            else:
                first = self.chosen_items()[:1]
                values = dict(evaluate_item(first[0], self.flow_for(self.picks())).cleaned) if first else {}
                values.update(self.answers())
                for spec in self.specs.values():
                    if isinstance(spec, dict) and spec["data"] and spec["data"]["preview"]:
                        values[spec["data"]["name"].strip()] = spec["data"]["preview"][0][2]
                try:
                    data["filename_preview"] = expand_filename(data["filename"], values, now=datetime.now(), seq=1, orig_filename="檔案.pdf")
                except (UserError, ValueError) as exc:
                    payload["blocked"] = str(exc) or "檔名的寫法不對。"
        if sheet["on"]:
            parts.append(f"Excel 的 {len(columns)} 個欄位")
            if not columns:
                payload["blocked"] = payload["blocked"] or "Excel 至少要勾一個欄位。"
        payload["summary"] = "、".join(parts)
        if not parts:
            payload["blocked"] = "請至少勾一樣要交出的東西。"

    def flow(self) -> BatchFlow:
        output = self.current("output", 0)["data"]
        flow = self.flow_for(self.picks())
        flow.start = StartSpec(self.url) if self.shape != "url" else None
        flow.enter = self.page_steps("once")
        flow.each = [*self.page_steps("each"), *self.framed()]
        flow.inputs = {name: {"label": name, "default": value} for name, value in self.answers().items()}
        reads: dict[str, FieldSpec] = {}
        for action in self.actions[0]:
            spec = self.specs[action["id"]]
            if action["kind"] == "read":
                if not reads:                              # 連著抓的值放在同一步
                    flow.each.append(ReadAction(reads))
                reads[spec["data"]["name"].strip()] = self.field_spec(spec, spec["data"])
                continue
            reads = {}
            spec = deepcopy(spec)
            if action["kind"] == "download":
                spec.filename = output["filename"]
            flow.each.append(spec)
        sheet = output["sheets"][0]
        if sheet["on"]:
            flow.output = OutputSpec(TableOutputSpec("{流程名}_{日期}.xlsx", [c["name"] for c in sheet["columns"] if c["on"]]))
        checked = validate(dump_yaml(flow))
        if not isinstance(checked, BatchFlow):
            log.warning("建立的流程沒有通過檢查 problems=%s", [p.path for p in checked if isinstance(p, Problem)])
            raise UserError(checked[0].message)
        return checked

    # ---------- 6 試做、全部執行、存檔 ----------

    def runner(self, progress) -> BatchRunner:
        engine, session = self.session.engine, self.session

        def same(message: str) -> bool:
            return session.ask_now(message, [opt("go", "這是對的，繼續", PRIMARY), opt("stop", "停下來")]) == "go"

        def timeout(message: str, count: int) -> str:
            return session.ask_now(message, [opt("retry", "再試一次", PRIMARY), opt("partial", f"只做已經找到的 {count} 筆")])

        def many(count: int) -> str:
            return session.ask_now(f"已經找到 {count} 筆，還會更多。要繼續嗎？", [opt("all", "全部做完", PRIMARY), opt("stop", "停止")])

        return BatchRunner(self.web, emit=progress, table_writer=engine.table_writer, result_writer=engine.result_writer,
                           on_login_needed=lambda _item: session.ask_login(), on_same_content=same, on_page_timeout=timeout, on_confirm_count=many,
                           on_snapshot=lambda snapshot, _trial: self.snapshots.append(snapshot), stop_event=session._stop)

    def run_flow(self, trial: bool):
        flow = self.flow()
        if trial and flow.items.more:                      # 試做只讀到用得到的那一頁
            last = self.chosen_items()[:3][-1]
            if flow.items.more.next:
                flow.items.more.max_pages = last.page or 1
            else:
                flow.items.more.max_items = last.index + 1
        self.leave_detail()
        self.web.on_list()
        progress = self.message("progress", "正在試做…" if trial else "開始全部執行…")
        started = time.monotonic()

        def tell(name: str, data: Any) -> None:
            self.session.refuse()
            if name == "progress" and "done" in data:
                bad = f"，失敗 {data['failed']}" if data["failed"] else ""
                self.put(dict(progress, text=f"{'試做' if trial else '執行'}中：{data['done']}／{data['total']}{bad}"))

        folder = self.session.engine.output_dir / ("試做" if trial else "網頁抓資料") / datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.stale_page = True
        self.snapshots = []
        with self.session.busy(self):
            summary = self.runner(tell).run(flow, run_id=f"{self.sid}-{self.seq}", runs_dir=self.session.engine.runs_dir, output_dir=folder,
                                            flow_name=self.title_text or "網頁抓資料", trial=trial, input_rows=self.rows if self.spec.from_kind == "list" else None)
        self.session.check_stop()
        self.put(dict(progress, text=f"{'試做' if trial else '執行'}好了。", answered=True))
        self.summary = summary
        return summary, time.monotonic() - started

    def trial(self) -> None:
        self.state("running")
        summary, seconds = self.run_flow(trial=True)
        rows = []
        for result in summary.results:
            if result.status in ("undecided", "skipped"):
                continue
            detail = [*(f"{k}：{format_value_for_display(v) or '（空白）'}" for k, v in result.values.items()
                        if k not in self.spec.fields and k != GROUP_FIELD and k not in result.flagged),
                      *result.files, *(f"「{k}」{v}" for k, v in result.flagged.items()),
                      *(note for note in result.notes if not result.reason or result.reason not in note)]
            if result.reason:
                detail.insert(0, result.reason)
            rows.append({"text": self.name_of(Item(result.index, raw=result.raw_values, key_values=result.key_values)), "depth": 0, "status": STATUS.get(result.status, "failed"),
                         "detail": "；".join(detail)[:300]})
        notes = [w for w in dict.fromkeys(summary.warnings) if not re.fullmatch(r"已達 \d+ (頁|筆)上限", w)]      # 試做自己設的上限
        if summary.stop_reason:
            notes.insert(0, summary.stop_reason)
        total = len(self.chosen_items())
        each = seconds / max(1, len(rows))
        good = any(r["status"] in ("ok", "partial") for r in rows)
        if not good:
            notes.append("沒有一筆成功。按上面的「修改」改好，再試一次。")
            if not rows and self.source == "page" and not self.steps:
                notes.append("清單要先查詢才看得到的話，請把「先做的操作」改成「要」。")
        choices = [opt("run", "全部執行", PRIMARY), opt("change", "修改"), opt("save", "存起來")] if good else [opt("change", "怎麼修改", PRIMARY)]
        spent = f"大約 {max(1, round(total * each / 60))} 分鐘" if total * each >= 60 else "不到 1 分鐘"
        self.ask("trial", 0, "試做完成" if good else "試做沒有成功", choices, {"rows": rows, "notes": notes, "estimate": "" if not good else f"全部超過 {total} 筆，會分好幾頁讀。" if self.partial else f"全部是 {total} 筆，{spent}。"}, edit=False)

    def compute_trial(self, payload, data, card) -> None:
        good = sum(r["status"] == "ok" for r in data["rows"])
        payload["summary"] = f"{len(data['rows'])} 筆中 {good} 筆完成"

    def run_all(self) -> None:
        self.state("running")
        summary, _ = self.run_flow(trial=False)
        text = f"做完了：成功 {summary.ok} 筆"
        for word, n in (("失敗", summary.failed), ("部分完成", summary.partial), ("無法判斷", summary.undecided)):
            text += f"，{word} {n} 筆" if n else ""
        if summary.stop_reason:
            text = f"停下來了：{summary.stop_reason.rstrip('。')}。成功 {summary.ok} 筆，失敗 {summary.failed} 筆"
        files = []
        for path in summary.output_files:
            try:
                files.append({**self.session.engine.files.register(path), "manual": False})
            except ValueError:
                log.warning("登記結果檔失敗")
        # 讀不齊、重複、提早停：做完也要說，不能只有「成功幾筆」
        text += "".join(f"。\n注意：{w.rstrip('。')}" for w in dict.fromkeys(summary.warnings))
        self.message("done", f"{text}。", payload={"outputs": [], "files": files})
        self.choose("keep", "要把這個流程存起來，下次直接執行嗎？", [opt("save", "存起來", PRIMARY), opt("no", "不用")])

    def ask_save(self, name: str = "", group: str = "") -> None:
        self.expect(self.message("form", "存起來，下次就能直接執行。", fields=[
            {"name": "name", "label": "流程名稱", "type": "text", "value": name or self.title_text[:40], "required": True},
            {"name": "group", "label": "分組", "type": "text", "value": group, "hint": "可以不填"}]), "save", None)

    def save(self, values: dict) -> None:
        name, group = str(values.get("name") or "").strip(), str(values.get("group") or "").strip()
        engine = self.session.engine
        data = self.flow().to_dict()
        data.pop("id")
        try:
            entry = engine.folders.save(dump_yaml(data), name=name, group=group)
        except UserError as exc:
            self.say(str(exc))
            self.ask_save(name, group)
            return
        try:
            for snapshot in self.snapshots[-1:]:
                engine.folders.save_snapshot(entry.id, snapshot, True)
            if self.summary and engine.history:
                commit_trial_history(entry.id, self.summary, engine.history.record)
        except (OSError, UserError):
            log.warning("存網頁紀錄或做過的紀錄失敗 id=%s", entry.id)
            self.say("流程存好了，但「做過哪些」的紀錄沒有存到，下次會從頭做。")
        self.end(f"存好了：「{entry.name}」。")

    def end(self, text: str) -> None:
        self.message("done", text, payload={"outputs": []})
        self.waiting = None
        self.finished = True
        self.state("done")


class CollectSession(SessionBase):
    def __init__(self, engine, emit):
        super().__init__(engine, emit, "build")
        self.state = SessionState(id=self.id, kind="build", status="running", view="sidebar", guide="collect", flow_name="網頁抓資料")
        self.collector = None
        self.download_files: list = []
        self.outputs: list = []
        self.watching: str | None = None
        self.recording = False
        self.shown: dict[str, dict] = {}                   # 最後一次送出去的樣子，新開的頁面照這個重播
        self.cards = Builder(self)

    # ---------- 送出去 ----------

    def show(self, name: str, data: Any) -> None:
        """送出去的是當下的一份：工作執行緒之後再改，不會影響正在送的。"""
        data = json.loads(json.dumps(data, ensure_ascii=False, default=str))
        with self._lock:
            if name == "message":
                self.shown[data["id"]] = data
            elif name == "state":
                self.state.status, self.state.waiting = data["status"], data["waiting"]
                data = self.state.to_dict()
            self._send(name, data)

    def snapshot(self) -> dict:
        with self._lock:
            return {"state": self.state.to_dict(), "messages": list(self.shown.values()), "steps": [], "marks": [m.to_dict() for m in self.marks]}

    def say(self, text: str, step: str | None = None, **kw):
        self.cards.say(text)

    # ---------- 主迴圈 ----------

    def _main(self) -> None:
        self.driver = self.make_driver("web")
        self.collector = self.engine.collector(self.driver)
        self.collector.set_stop_event(self._stop)
        self.cards.start()
        while not self.cards.finished:
            self.check_stop()
            try:
                answer = self._q.get(timeout=self.POLL)
            except queue.Empty:
                answer = None
            if answer is not None:
                self.handle(answer)
            elif self.watching:
                self.guard(self.look)
            else:
                self.engine.pump()

    def look(self) -> None:
        if self.recording:
            found = self.driver.next_step(timeout=self.WATCH)
            if found:
                self.cards.recorded(self.watching, *found)
            return
        action = self.driver.watch_user(timeout=self.WATCH)
        if action is None:
            return
        mid = self.watching
        if action.element is None:
            self.cards.say("看不出你點的是什麼，請再點一次。")
            return
        self.unwatch()
        self.cards.pointed(mid, action.element)
        self.cards.frame_items()

    def watch(self, mid: str, *, steps: bool = False, exact: bool = True) -> None:
        """等使用者點一下（攔下來），或錄他操作的每一步（不攔）。"""
        self.unwatch()
        if steps:
            self.driver.start_watch(steps=True)
        else:
            self.driver.start_watch(intercept=True, exact=exact)
        self.watching, self.recording = mid, steps

    def unwatch(self) -> None:
        if self.watching:
            self.watching = None
            self.driver.stop_watch()

    def guard(self, run, *args) -> None:
        """做一件事；做不到就回到上一張卡片說明，不讓整個引導停掉。"""
        try:
            run(*args)
        except Stopped:
            raise
        except (DriverError, UserError) as exc:
            self.check_stop()
            log.info("建立引導做不到 session=%s err=%s", self.id, type(exc).__name__)
            self.cards.failed(str(exc) or "這一步沒有做成，請再試一次。")
        if self.watching and self.watching != self.cards.waiting:
            self.unwatch()

    def handle(self, answer: Answer) -> None:
        try:
            self.guard(self.take, answer.to_dict())
            if not self.cards.finished:
                self.cards.frame_items()
        finally:
            self._mark_handled()

    def take(self, body: dict) -> None:
        cards, mid = self.cards, body.get("message", "")
        card = cards.cards.get(mid)
        message = cards.messages.get(mid)
        rev = body.get("rev")
        if message is None or not isinstance(body.get("values") or {}, dict) or not (rev is None or (
                isinstance(rev, dict) and isinstance(rev.get("id"), str) and type(rev.get("n")) is int)):
            log.warning("回答的格式不對 session=%s", self.id)
            return
        problem = self.unknown_option(message, card, body)
        before = deepcopy(card["data"]) if card else None
        if not problem:
            if card:
                card["payload"]["error"] = None
            try:
                problem = cards.answer(body)
            except UserError:                              # 也是 ValueError，但它說得出原因
                raise
            except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
                if not card or cards.waiting != mid or card["message"]["answered"]:
                    raise                                  # 已經往下走才出錯，是工具的問題，不是輸入的問題
                log.warning("卡片內容不對 card=%s err=%s", card["name"], type(exc).__name__)
                card["data"].clear()
                card["data"].update(before)
                problem = "剛才改的內容不對，已經還原。"
        if problem:
            self.refused(body, problem)

    @staticmethod
    def unknown_option(message: dict, card: dict | None, body: dict) -> str | None:
        if body.get("draft") or body.get("reopen"):
            return None if card else "這則訊息不能改。"
        option = body.get("option")
        if message["kind"] == "form":
            missing = next((f["label"] for f in message["fields"] if f.get("required") and not str((body.get("values") or {}).get(f["name"]) or "").strip()), None)
            return f"「{missing}」一定要填。" if missing else None
        allowed = {o["id"] for o in message.get("options") or []} | (IN_CARD.get(card["name"], set()) if card else set())
        return None if option in allowed else "這個選項現在不能用。"

    def refused(self, body: dict, problem: str) -> None:
        """拒絕：卡片上寫原因，並回報處理到哪一次編輯，前端才不會一直等。"""
        card = self.cards.cards.get(body.get("message", ""))
        rev = body.get("rev") or {}
        if card and body.get("draft") and rev and rev["n"] <= card["payload"]["seen"].get(rev["id"], 0):
            return                                         # 比已經處理的回答還早的編輯，晚到而已
        if not card:
            self.cards.say("還在準備，請等一下再按。" if problem == LATER else problem)
            return
        if rev:
            seen = card["payload"]["seen"]
            seen[rev["id"]] = max(rev["n"], seen.get(rev["id"], 0))
        card["payload"]["error"] = problem
        self.cards.refresh(card["message"]["id"])

    # ---------- 正在做事 ----------

    @contextmanager
    def busy(self, cards: Builder):
        """正在開網頁、讀清單：沒有人在等回答。做完把這段時間按的都退回去。"""
        waiting, cards.waiting = cards.waiting, None
        cards.state("running")
        try:
            yield
        finally:
            if cards.waiting is None:
                cards.waiting = waiting
            if cards.waiting:
                cards.state("waiting")
            self.refuse()

    def refuse(self) -> None:
        while True:
            try:
                answer = self._q.get_nowait()
            except queue.Empty:
                return
            try:
                self.refused(answer.to_dict(), LATER)
            finally:
                self._mark_handled()

    def ask_now(self, text: str, choices: list[dict]) -> str:
        """做到一半要馬上回答的問題（登入、內容一樣）。停在這裡等，其他的回答先退回去。"""
        cards = self.cards
        waiting = cards.waiting
        message = cards.message("choices", text, options=choices)
        cards.wait(message)
        while True:
            self.check_stop()
            try:
                answer = self._q.get(timeout=self.POLL)
            except queue.Empty:
                self.engine.pump()
                continue
            try:
                picked = next((o for o in choices if o["id"] == answer.option), None)
                if answer.message != message["id"] or not picked:
                    self.refused(answer.to_dict(), "請先回答最下面的問題。")
                    continue
                cards.put(dict(message, answered=True))
                cards.user(picked["label"])
                cards.waiting = waiting
                self.state.waiting = None
                cards.emit("state", {"status": "running", "waiting": None})
                return picked["id"]
            finally:
                self._mark_handled()

    def ask_login(self) -> bool:
        return self.ask_now("看起來要先登入。請在瀏覽器登入，好了按「繼續」。", [opt("go", "繼續", PRIMARY), opt("stop", "停止")]) == "go"

    def login(self) -> None:
        if self.collector.login_needed():
            target = self.collector.login_target()
            if not self.ask_login():
                raise UserError("還沒有登入，沒有辦法繼續。")
            self.collector.wait_for_login(target)

    # ---------- 結束 ----------

    def _on_stopped(self) -> None:
        self.set_marks([])
        self.cards.waiting = None
        self.cards.say("已經停止。這次的流程沒有存。")
        self.cards.state("stopped")

    def _close_driver(self) -> None:
        for tidy in (self.unwatch, self.cards.leave_detail):       # 停在某一筆時，把工具打開的分頁關掉
            try:
                tidy()
            except DriverError:
                pass
        super()._close_driver()
