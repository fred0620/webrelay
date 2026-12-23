"""docs/contracts.md 第 5.1 節：範例、按鈕表、「改前面的卡片」的例子，都要和型別及假引擎一致。

真的引擎照這一節寫，所以文件本身就是要測的東西。
"""
from __future__ import annotations

import dataclasses
import json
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
            kind = data["payload"]["card"] if data["kind"] == "card" else data["kind"]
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
            assert not self.engine.answer({"message": self.now["id"], "option": option, "values": values})
            self.pump()
        return self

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


def test_button_table_is_what_the_cards_really_have():
    seen = set()
    w = Walk().third_level()
    w.do("add", kind="download").do("next", "next").do("add", kind="read").do("point").do("next", "next", "next", "skip", "go", "change", "save")
    seen |= w.seen_buttons
    w = Walk().do("next", "record", "arrived", "replay", "again", "arrived", "next", "more", "adjust", "refresh", "cancel", "adjust", "next", "yes")
    seen |= w.seen_buttons
    assert seen == BUTTONS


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
    rows = {name: set(codes(row[1])) for row in table("| 改了 | 要再確認 |") if "互換" not in row[0] for name in codes(row[0])}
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
