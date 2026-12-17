"""引擎測試的共用工具（收集事件的假 Emit、組好的引擎）＋小工具函式的單元測試。"""
from __future__ import annotations

import copy
import threading
from datetime import datetime

import pytest

from webrelay.contracts import fake
from webrelay.contracts.messages import Answer
from webrelay.contracts.driver import Table
from webrelay.contracts.model import Cues, Flow, Rule
from webrelay.engine import Engine, validate_rows
from webrelay.engine import checks
from webrelay.engine.util import expand, make_flow_id, next_step_id, parse_number, same_cues


class Collector:
    """假的事件出口：記下所有事件。"""

    def __init__(self):
        self.events: list[tuple[str, object]] = []
        self.lock = threading.Lock()

    def __call__(self, event, data):
        with self.lock:
            self.events.append((event, copy.deepcopy(data)))

    def of(self, event):
        with self.lock:
            return [d for e, d in self.events if e == event]

    def messages(self):
        """每則訊息的最新版本，依第一次出現的順序。"""
        out: dict[str, dict] = {}
        for m in self.of("message"):
            out[m["id"]] = m
        return list(out.values())

    def texts(self, role=None, kind=None):
        return [m["text"] for m in self.messages()
                if (role is None or m["role"] == role) and (kind is None or m["kind"] == kind)]


class Harness:
    """一組引擎＋假驅動＋記憶體倉庫＋假輸出。"""

    def __init__(self, tmp_path, flows=None, driver=None, dictionary=None):
        self.store = fake.MemoryStore(flows=flows, dictionary=dictionary)
        self.driver = driver or fake.FakeDriver()
        self.out = fake.FakeOutput()
        self.emit = Collector()
        self.driver_threads: list[str] = []
        self.runs = tmp_path / "runs"
        self.output = tmp_path / "output"

        def factory(system):
            self.driver_threads.append(threading.current_thread().name)
            self.driver.system = system
            return self.driver
        self.engine = Engine(self.store, factory, self.out, self.runs, self.output, user="tester")
        self.session = None

    def build(self, flow_id=None):
        self.session = self.engine.start_build(self.emit, flow_id)
        return self.session

    def run(self, flow_id="demo-orders", rows=None, mode="auto"):
        self.session = self.engine.start_run(self.emit, flow_id, rows or [{"客戶": "C001"}], mode)
        return self.session

    def wait(self, contains=None, kind=None, changed_from=None, timeout=5):
        msg = self.session.wait_until_waiting(timeout, changed_from=changed_from)
        assert msg is not None, "session 已經結束，沒有等回答的訊息：" + repr(self.emit.texts()[-5:])
        if contains is not None:
            assert contains in msg.text, f"預期「{contains}」，實際「{msg.text}」"
        if kind is not None:
            assert msg.kind == kind, (msg.kind, msg.text)
        return msg

    def reply(self, contains=None, option=None, text=None, mkind=None, values=None, changed_from=None, **kw):
        msg = self.wait(contains, mkind, changed_from=changed_from)
        self.session.answer(Answer(message=msg.id, option=option, text=text, values={**(values or {}), **kw}))
        return msg

    def point(self, ref, contains=None):
        """等 point 訊息出現後，模擬使用者在畫面上點 ref。"""
        msg = self.wait(contains, kind="point")
        self.driver.push_user(ref)
        return self.wait(changed_from=msg.id)

    def stop(self):
        """按停止；回傳停止前等回答的訊息 id（之後用 changed_from 等下一則）。"""
        old = self.session.wait_until_waiting(5)
        self.session.stop()
        return old.id if old else None

    def close(self):
        """測試結束：停止 session（建立中停止會先問草稿，再按一次停止就結束）。"""
        for _ in range(3):
            if self.session is None or self.session.ended:
                return
            self.session.stop()
            try:
                self.session.wait_until_ended(1)
            except TimeoutError:
                continue

    def end(self, timeout=5):
        self.session.wait_until_ended(timeout)
        return self.session.state.status


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path, flows=[fake.demo_flow()])
    yield harness
    harness.close()


# ---------- 小工具 ----------

def test_expand_variables_and_builtins():
    when = datetime(2026, 12, 16, 9, 5, 7)
    assert expand("訂單_{客戶}_{date}_{time}.xlsx", {"客戶": "C001"}, when) == "訂單_C001_20261216_090507.xlsx"
    assert expand("{不認得}", {}) == "{不認得}"


def test_flow_ids_and_step_ids():
    when = datetime(2026, 12, 16, 9, 5)
    assert make_flow_id("查客戶訂單", [], when) == "flow-20261216-0905"
    assert make_flow_id("查客戶訂單", ["flow-20261216-0905"], when) == "flow-20261216-0905-2"
    assert make_flow_id("Monthly Report!", ["monthly-report"], when) == "monthly-report-2"
    assert next_step_id(fake.demo_flow()) == "s6"
    nested = Flow.from_dict({"steps": [{"id": "s1"}, {"id": "s2", "action": "loop", "steps": [{"id": "s7"}]}]})
    assert next_step_id(nested) == "s8"


def test_parse_number_and_same_cues():
    assert parse_number("1,200") == 1200 and parse_number("x") is None and parse_number("") is None
    assert same_cues(Cues(id="a", label="x"), Cues(id="a", label="y"))
    assert not same_cues(Cues(id="a"), Cues(id="b", label="a"))
    assert same_cues(Cues(label="客戶", role="textbox"), Cues(label="客戶", role="textbox"))


def test_check_rules_evaluate():
    table = Table(columns=["訂單", "金額"], rows=[["1", "1,200"], ["2", "800"]])
    reader = checks.Reader(table=lambda n: table, value=lambda n: "C001", exists=lambda n: n == "結果表",
                           is_table=lambda n: n == "結果表", file_columns=lambda: ["a", "b"])
    ev = lambda **kw: checks.evaluate(Rule(**kw), reader)
    assert ev(kind="count", element="結果表", op=">=", value="2").ok
    assert not ev(kind="count", element="結果表", op=">", value="2").ok
    r = ev(kind="sum", element="結果表", column="金額", op="==", value="2000")
    assert r.ok and r.actual == "2000"
    assert ev(kind="exists", element="結果表").ok and not ev(kind="exists", element="沒有").ok
    assert ev(kind="equals", element="客戶", value="C001").ok
    assert not ev(kind="columns", element="結果表", columns=["訂單", "客戶"]).ok
    assert ev(kind="columns", columns=["a"]).ok           # 下載檔案的欄位
    assert ev(kind="not_empty", element="客戶").ok
    assert ev(kind="count", element="客戶", value="1").actual == "不是數字"


def test_validate_rows_fills_defaults_and_reports_row():
    flow = fake.demo_flow()
    assert validate_rows(flow, [{}]) == [{"客戶": "C001"}]
    with pytest.raises(ValueError, match="第 2 列"):
        validate_rows(flow, [{"客戶": "C001"}, {"客戶": "XYZ"}])
    with pytest.raises(ValueError):
        validate_rows(flow, [])
