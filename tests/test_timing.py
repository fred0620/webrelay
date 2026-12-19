"""每次執行結束的耗時摘要（0.3.1 §2.5）：分類正確、不改變驅動行為、日誌不含資料。"""
from __future__ import annotations

import logging
import re

import pytest

from test_engine_support import Harness
from webrelay.contracts import fake
from webrelay.contracts.driver import NotFound
from webrelay.engine.timing import TimedDriver, Timings

LINE = re.compile(r"^timing session=\S+ kind=(build|run) total_ms=\d+( (open|wait|locate|act|download|read|show|user)"
                  r"=\d+/\d+)* other_ms=\d+$")


def _line(caplog) -> str:
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("timing ")]
    assert len(lines) == 1
    return lines[0]


def test_summary_lists_only_used_categories():
    t = Timings()
    t.add("wait", 0.5)
    t.add("wait", 0.7)
    t.add("locate", 0.13)
    assert t.summary(2.0) == "total_ms=2000 wait=2/1200 locate=1/130 other_ms=670"


def test_driver_wrapper_counts_failures_and_passes_everything_through():
    class Driver:
        system = "web"

        def locate(self, cues, *, timeout):
            raise NotFound("找不到")

        def click(self, ref):
            return f"clicked {ref}"

        def capabilities(self):
            return "caps"

    timings = Timings()
    driver = TimedDriver(Driver(), timings)
    with pytest.raises(NotFound):
        driver.locate("x", timeout=1)
    assert driver.click("a") == "clicked a"
    assert driver.system == "web" and driver.capabilities() == "caps"
    assert (timings.count["locate"], timings.count["act"]) == (1, 1)
    assert sum(timings.count.values()) == 2
    with pytest.raises(AttributeError):
        driver.no_such_method
    assert getattr(driver, "start_watch", None) is None     # 引擎用這個判斷驅動支不支援


def test_run_writes_one_timing_line_without_data(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="webrelay")
    h = Harness(tmp_path, flows=[fake.demo_flow()], dictionary=fake.demo_dictionary())
    try:
        session = h.run(rows=[{"客戶": "C777"}])
        session.wait_until_ended(10)
    finally:
        h.close()
    line = _line(caplog)
    assert LINE.match(line), line
    assert "kind=run" in line and " locate=" in line and " act=" in line
    for secret in ("C777", "客戶", "http", "demo-orders", "xlsx"):
        assert secret not in line


def test_waiting_for_the_user_is_counted_as_user(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="webrelay")
    h = Harness(tmp_path)
    try:
        session = h.build()
        h.wait()
        session.stop()
        session.wait_until_ended(10)
    finally:
        h.close()
    line = _line(caplog)
    assert LINE.match(line), line
    assert "kind=build" in line and " user=1/" in line
