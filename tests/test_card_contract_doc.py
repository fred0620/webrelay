"""docs/contracts.md 第 5.1 節：範例、按鈕表、「改前面的卡片」的例子，都要和型別及假引擎一致。

真的引擎照這一節寫，所以文件本身就是要測的東西。
"""
from __future__ import annotations

import dataclasses
import json
import random
import re
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from dev_collect import AFFECTS, Collect  # noqa: E402
from webrelay.contracts.messages import Answer, Card, Message  # noqa: E402

SECTION = (ROOT / "docs/contracts.md").read_text(encoding="utf-8").split("### 5.1 ", 1)[1].split("\n## 6.", 1)[0]


def table(first_header):
    """第一欄標題是 first_header 的表格 → [[欄, …], …]。"""
    lines = SECTION[SECTION.index(first_header):].splitlines()[2:]
    rows = []
    for line in lines:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def codes(text):
    return re.findall(r"`([a-z_]+)`", text)


BUTTONS = {(card, option) for row in table("| `card` | `option` | 文字 |") for card in codes(row[0]) for option in codes(row[1])}


class Walk:
    """不開瀏覽器走假引擎：「請點」與示範的動作由 pump() 立刻做完。"""

    def __init__(self):
        self.seen_buttons, self.later = set(), []
        self.fields, self.moves, self.sent = {}, set(), {}
        session = SimpleNamespace(state={}, messages={}, ended=False)
        mock = SimpleNamespace(emit=self.emit, point_delay=0, lock=threading.RLock(), session=session)
        self.session, self.state = session, {}
        self.engine = Collect(mock, session)
        self.engine.after = lambda _seconds, run: self.later.append(run)
        self.engine.start()

    def emit(self, name, data):
        if name == "state":
            self.state = data
        if name == "message":
            self.session.messages[data["id"]] = data
            self.sent[data["id"]] = json.dumps(data, ensure_ascii=False)
            kind = data["payload"]["card"] if data["kind"] == "card" else data["kind"]
            if data["kind"] == "card":
                self.fields.setdefault(kind, set()).update(data["payload"]["data"])
            if data["kind"] in ("card", "point"):
                self.seen_buttons |= {(kind, o["id"]) for o in data.get("options", [])}

    def pump(self):
        while self.later:
            self.later.pop(0)()
        return self

    @property
    def now(self):
        return self.session.messages[self.state["waiting"]]

    def card(self):
        return self.now["payload"]["card"], self.now["payload"]["level"]

    def do(self, *options, **values):
        for option in options:
            was, name = self.now, self.name()
            assert not self.engine.answer({"message": was["id"], "option": option, "values": values})
            if self.state.get("waiting"):
                self.moves.add((name, option, "same" if self.now["id"] == was["id"] else self.name()))
            self.pump()
        return self

    def name(self):
        return self.now["payload"]["card"] if self.now["kind"] == "card" else self.now["kind"]

    def edit(self, **values):
        assert not self.engine.answer({"message": self.now["id"], "draft": True, "values": values})
        return self

    def reopen(self, mid):
        assert not self.engine.answer({"message": mid, "reopen": True})
        return self

    def find(self, name, depth=0):
        return [m["id"] for m in self.session.messages.values() if m["kind"] == "card" and m["payload"]["card"] == name
                and len(m["payload"]["level"]) == (depth + 1 if depth else 0) and not m["payload"].get("replaced")][-1]

    def third_level(self):
        self.do("next", "no", "yes", "next").do("suggest", id="inner").do("yes", "next").do("suggest", id="inner").do("yes", "next")
        assert self.card() == ("actions", ["公司", "報告", "附件"])
        return self


def test_examples_match_the_types():
    message, *answers = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", SECTION, re.S)]
    names = lambda cls: {f.name for f in dataclasses.fields(cls)}      # noqa: E731
    assert set(message) <= names(Message) and set(message["payload"]) <= names(Card)
    assert len(answers) == 3
    for answer in answers:
        assert set(answer) <= names(Answer) and set(answer["rev"]) == {"id", "n"} and answer["message"] == message["id"]


def every_button():
    """把每一張卡片的每一個按鈕都按過。"""
    a = Walk().third_level()
    a.do("add", kind="download").do("next", "next").do("add", kind="read").do("point").do("next", "next", "next", "skip", "go", "change", "save")
    b = Walk().do("next", "record", "arrived", "replay", "again", "arrived", "next", "more", "adjust", "refresh", "cancel", "adjust", "next", "yes", "next")
    b.do("add", kind="demo").do("arrived", "name")
    c = Walk().edit(**{"from": "list", "text": "0050\n0056", "how": "type"}).do("next", "arrived", "next")
    d = Walk().edit(**{"from": "list", "text": "https://a.example.com/1\nhttps://a.example.com/2"}).do("next")
    e = Walk().do("next", "no", "yes", "next")
    e.engine.answer({"message": e.now["id"], "option": "add", "values": {"kind": "download"}})
    e.do("cancel")
    return [a, b, c, d, e]


def test_button_table_is_what_the_cards_really_have():
    assert set().union(*(w.seen_buttons for w in every_button())) == BUTTONS


def test_where_each_button_leads():
    """「接下來」那一欄：假引擎去的地方都要寫在文件裡，文件寫的卡片也都真的會去。"""
    names = {f for row in table("| `card` | 欄位 |") for f in codes(row[0])} | {"point", "choices", "form"}
    doc = {}
    for row in table("| `card` | `option` | 文字 |"):
        for option in codes(row[1]):
            go = {c for c in codes(row[3]) if c in names}
            doc[codes(row[0])[0], option] = go | ({"same"} if "同一張" in row[3] or "重新打開" in row[3] else set())
    real = {}
    for name, option, to in set().union(*(w.moves for w in every_button())):
        if (name, option) in doc and option not in ("picked",):
            real.setdefault((name, option), set()).add(to)
    for key, to in real.items():
        # 經過「請點」的，文件同時寫了點完去哪裡；「先不要」回到問的那張
        assert to <= doc[key] or key == ("point", "cancel"), (key, to, doc[key])
        if "point" not in doc[key] and "choices" not in doc[key]:
            assert doc[key] - {"same"} <= to, (key, to, doc[key])
    assert {key for key in doc if key not in real} == {("trial", "run")}        # 按了就結束


def test_fields_of_each_card():
    doc = {codes(row[0])[0]: set(re.findall(r"`([a-z_]+)\??(?:: [^`]*)?`", re.sub(r"（(?:[^（）]|（[^（）]*）)*）", "", row[1])))
           for row in table("| `card` | 欄位 |")}
    real = {}
    for w in every_button():
        for name, fields in w.fields.items():
            real.setdefault(name, set()).update(fields)
    real["steps"].add("note")                       # 換成另一筆示範時的說明，假引擎沒有演這一段
    real["pick"].add("partial")                    # 清單很長、只先讀前幾頁時才有
    assert real == doc


def test_cancel_goes_back_to_the_card_before():
    w = Walk().do("next", "no", "yes", "next")
    w.engine.answer({"message": w.now["id"], "option": "add", "values": {"kind": "download"}})
    assert w.now["kind"] == "point"
    w.do("cancel")
    assert w.card()[0] == "actions" and not w.now["answered"]


def test_changing_the_first_card_from_the_third_level():
    """文件最後的例子，逐列對照。"""
    w = Walk().third_level()
    ids = {"c2": w.find("where"), "c6": w.find("list"), "c7": w.find("pick"), "c20": w.find("actions", 2)}
    inner = [w.find(name, depth) for depth in (1, 2) for name in ("list", "pick")]
    before = json.dumps([w.session.messages[i] for i in inner], ensure_ascii=False)
    rows = table("| 使用者 | `waiting` |")
    steps = [lambda: None, lambda: w.reopen(ids["c2"]), lambda: w.edit(tab="t2").do("next"), lambda: w.do("yes"), lambda: w.do("next")]
    assert len(rows) == len(steps)
    for row, step in zip(rows, steps):
        step()
        assert w.state["waiting"] == ids[codes(row[1])[0] if codes(row[1]) else row[1].strip("`")], row
        for name, cell in zip(("c2", "c6", "c7", "c20"), row[2:]):
            message = w.session.messages[ids[name]]
            assert message["answered"] == cell.startswith("答過"), (row, name)
            assert message["payload"].get("stale", False) == ("`stale`" in cell), (row, name)
    assert json.dumps([w.session.messages[i] for i in inner], ensure_ascii=False) == before


def test_what_is_affected_is_the_same_in_the_doc():
    rows = {name: set(codes(row[1])) for row in table("| 改了 | 要再確認 |") if "不一樣" not in row[0] for name in codes(row[0])}
    assert set(rows) == {codes(row[0])[0] for row in table("| `card` | 欄位 |")}           # 每一種卡片都有寫
    for name, affected in rows.items():
        assert AFFECTS.get(name, set()) == affected, name


@pytest.mark.parametrize("change", [False, True])
def test_only_a_real_change_asks_again(change):
    w = Walk().do("next", "no", "yes", "next")
    held = w.state["waiting"]
    w.reopen(w.find("list"))
    if change:
        w.edit(chosen="group")
    w.do("yes")
    assert w.card()[0] == ("pick" if change else "actions")
    if change:
        w.do("next")
    assert w.state["waiting"] == held


def test_adjusting_while_changing_an_earlier_card():
    w = Walk().do("next", "no", "yes", "next")
    held = w.state["waiting"]
    w.reopen(w.find("list")).do("adjust")
    assert w.card()[0] == "adjust"
    w.edit(chosen="group").do("next")
    assert w.card()[0] == "list"
    w.do("yes")
    assert w.card()[0] == "pick" and w.now["payload"]["stale"]
    w.do("next")
    assert w.state["waiting"] == held


def test_from_a_page_to_a_list_of_codes_and_back():
    w = Walk().third_level()
    held, first = w.state["waiting"], w.find("where")
    w.reopen(first).edit(**{"from": "list", "text": "0050\n0056", "how": "type"}).do("next")
    assert w.card()[0] == "steps"
    assert not [m for m in w.session.messages.values() if m["kind"] == "card" and m["payload"]["card"] in ("list", "pick")
                and not m["payload"]["level"] and not m["payload"].get("replaced")]
    w.do("arrived", "next")
    assert w.state["waiting"] == held
    w.reopen(first).edit(**{"from": "page"}).do("next")
    assert w.card()[0] == "before"
    w.do("no", "yes", "next")
    assert w.state["waiting"] == held
    assert w.find("where") == first


def test_leaving_a_change_half_way():
    """改到一半又去開別張：那一張排回去再問，不會卡住。"""
    w = Walk().third_level()
    held, first = w.state["waiting"], w.find("where")
    w.reopen(first).edit(tab="t2").reopen(w.find("pick"))
    half = w.session.messages[first]
    assert half["answered"] and half["payload"]["stale"]
    w.do("next")
    assert w.state["waiting"] == first
    w.do("next")
    assert w.card()[0] == "list"                    # 分頁真的換了：清單要再確認
    w.do("yes", "next")
    assert w.state["waiting"] == held


def test_opening_another_card_while_confirming():
    w = Walk().third_level()
    held, first = w.state["waiting"], w.find("where")
    w.reopen(first).edit(tab="t2").do("next")
    assert w.card()[0] == "list"
    w.reopen(first).do("next")                      # 沒改就按下一步
    assert w.card()[0] == "list"
    w.do("yes", "next")
    assert w.state["waiting"] == held


def test_cancel_and_adjust_during_a_change():
    w = Walk().third_level()
    held = w.state["waiting"]
    w.reopen(w.find("list")).engine.answer({"message": w.state["waiting"], "option": "more", "values": {}})
    w.do("cancel")
    assert w.card() == ("list", [])
    w.do("adjust", "cancel", "yes")                 # 沒有真的改
    assert w.state["waiting"] == held


def test_adding_a_level_during_a_change():
    w = Walk().do("next", "no", "yes", "next").do("add", kind="read").do("next", "next")
    assert w.card()[0] == "output"
    held = w.state["waiting"]
    w.reopen(w.find("actions")).do("suggest", id="inner").do("yes")
    assert w.card() == ("pick", ["公司", "報告"])        # 裡面那層照平常的順序設完
    w.do("next").do("add", kind="read").do("next", "next", "next")
    assert w.state["waiting"] == held


def test_changing_a_value_updates_the_same_action():
    w = Walk().do("next", "no", "yes", "next").do("add", kind="read").do("next", "next")
    w.reopen(w.find("value")).edit(name="實收資本").do("next")
    assert [x["title"] for x in w.session.messages[w.find("actions")]["payload"]["data"]["actions"]] == ["抓「實收資本」"]


def test_pointing_starts_again_after_a_change():
    w = Walk().do("next", "no", "yes", "next")
    w.engine.answer({"message": w.now["id"], "option": "add", "values": {"kind": "download"}})
    held = w.state["waiting"]
    w.later.clear()
    w.reopen(w.find("where"))
    w.engine.answer({"message": w.state["waiting"], "option": "next", "values": {}})
    assert w.state["waiting"] == held and w.later
    w.pump()
    assert w.card()[0] == "actions" and w.now["payload"]["data"]["actions"]


@pytest.mark.parametrize("change", [False, True])
def test_the_trial_is_done_again_only_after_a_change(change):
    w = Walk().do("next", "no", "yes", "next").do("add", kind="read").do("next", "next", "next", "skip", "go")
    held = w.state["waiting"]
    w.reopen(w.find("output"))
    if change:
        w.edit(filename="{公司}")
    w.do("next")
    assert (w.state["waiting"] == held) is not change
    if change:
        assert w.now["kind"] == "choices"
        assert w.do("skip", "go").card()[0] == "trial"


def test_from_showing_the_steps_to_not_needed():
    w = Walk().do("next", "record", "arrived", "next", "yes", "next")
    held = w.state["waiting"]
    w.reopen(w.find("before")).do("no")
    assert not [m for m in w.session.messages.values() if m["kind"] == "card" and m["payload"]["card"] == "steps" and not m["payload"].get("replaced")]
    w.do("yes", "next")
    assert w.state["waiting"] == held
    w.reopen(w.find("before")).do("record")
    assert w.card()[0] == "steps"
    w.do("arrived", "next", "yes", "next")
    assert w.state["waiting"] == held


@pytest.mark.parametrize("seed", [*range(60), 528, 2068])
def test_no_card_is_ever_stuck(seed):
    """亂按：每一步之後，除了原來那一則和正在問的，其他卡片都答過；最後一定走得完。"""
    rnd = random.Random(seed)
    w = Walk()
    trail = []

    def live():
        return [m for m in w.session.messages.values() if m["kind"] == "card" and not m["payload"].get("replaced")]

    def step(forward):
        now = w.now
        answered = [m["id"] for m in live() if m["answered"]]
        if not forward and answered and rnd.random() < 0.3:
            pick = rnd.choice(answered)
            trail.append(("修改", w.session.messages[pick]["payload"]["card"]))
            w.reopen(pick)
        else:
            name = w.name()
            data = now["payload"].get("data", {}) if now["kind"] == "card" else {}
            if name == "where" and not forward and rnd.random() < 0.6:
                w.edit(**rnd.choice([{"tab": "t2"}, {"tab": "t1"}, {"from": "page"}, {"from": "list", "text": "0050\n0056", "how": "type"}]))
            if name == "list" and not forward and rnd.random() < 0.5:
                w.edit(chosen=rnd.choice(data["choices"])["id"])
            blocked = now["payload"].get("blocked") if now["kind"] == "card" else None
            if name == "adjust" and blocked:
                option, values = "cancel", {}
            elif name == "steps" and blocked:
                option, values = "again", {}
            elif name == "actions" and (not data["actions"] or (not forward and rnd.random() < 0.4)):
                kinds = ["read", "download", "demo"] + (["inner"] if len(now["payload"]["level"]) < 3 and not forward else [])
                option, values = "add", {"kind": rnd.choice(kinds)}
            elif name == "actions" and not forward and rnd.random() < 0.3:
                option, values = rnd.choice(["open", "remove"]), {"id": rnd.choice(data["actions"])["id"]}
            elif name == "form":
                option, values = None, {"name": "測試"}
            else:
                options = [o["id"] for o in now["options"]]
                if name == "trial":
                    options = ["save"] if forward else ["change"]
                if now["kind"] == "point" and not forward and rnd.random() < 0.3:
                    options = ["cancel"]
                option, values = (options[0] if forward else rnd.choice(options)), {}
            trail.append((name, option, values))
            assert not w.engine.answer({"message": now["id"], "option": option, "values": values}), trail
            if rnd.random() < 0.8 or forward:
                w.pump()
        for m in live():                                # 改過的都要送出去，畫面才會跟著變
            assert w.sent[m["id"]] == json.dumps(m, ensure_ascii=False), (trail, m["payload"]["card"])
        if w.state["status"] == "done":
            assert not [m for m in live() if m["payload"].get("stale")], trail
            return False
        held = w.engine.held
        for m in live():
            assert m["answered"] or m["id"] in (w.state["waiting"], held), (trail, m["payload"]["card"])
        assert w.state["waiting"], trail
        assert not w.now["answered"] and not w.now.get("payload", {}).get("replaced"), trail
        assert len({(m["payload"]["card"], tuple(m["payload"]["level"]), "示範" in m["payload"]["title"]) for m in live()}) == len(live()), trail
        return True

    for _ in range(80):
        if not step(False):
            return
    w.pump()
    for _ in range(120):
        if not step(True):
            return
    raise AssertionError(f"走不完：{trail[-30:]}")


def test_the_waiting_card_gets_the_new_items():
    w = Walk().do("next", "no", "yes")
    assert w.card()[0] == "pick"
    w.reopen(w.find("list")).edit(chosen="group").do("yes")
    assert w.card()[0] == "pick" and len(w.now["payload"]["data"]["items"]) == 5


def test_removed_actions_do_not_come_back():
    w = Walk().third_level().do("add", kind="read").do("next", "next", "next")
    assert w.card() == ("actions", [])
    inner = w.now["payload"]["data"]["actions"][-1]["id"]
    w.engine.answer({"message": w.state["waiting"], "option": "remove", "values": {"id": inner}})
    assert not [a for a in w.now["payload"]["data"]["actions"] if a.get("inner")]
    assert not [m for m in w.session.messages.values() if m["kind"] == "card" and m["payload"]["level"] and not m["payload"].get("replaced")]


def test_opening_a_value_keeps_what_was_set():
    w = Walk().do("next", "no", "yes", "next").do("add", kind="read").edit(name="實收").do("next").do("add", kind="download")
    first = w.now["payload"]["data"]["actions"][0]["id"]
    w.do("open", id=first)
    assert w.now["payload"]["data"]["name"] == "實收"
    w.edit(name="實收資本").do("next")
    assert [a["title"] for a in w.now["payload"]["data"]["actions"]] == ["抓「實收資本」", "下載檔案"]


def test_nothing_can_be_opened_while_the_engine_works():
    w = Walk().do("next", "no", "yes")
    w.engine.waiting = None
    assert w.engine.answer({"message": w.find("where"), "reopen": True}) == "等這一步做完，再改前面的。"
    assert w.session.messages[w.find("where")]["answered"]
