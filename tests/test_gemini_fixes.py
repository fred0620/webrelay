"""Gemini 對 PR #11 的審查（spec 12.5）：每一項一個或幾個測試。P0-4、P1-6、P1-7 在引擎與驅動的測試裡。"""
from __future__ import annotations

import csv
import io
import queue
import time
import types

import pytest
from openpyxl import Workbook

import build_release
import webrelay.server as server
from webrelay.contracts import fake
from webrelay.contracts.errors import UserError
from webrelay.contracts.model import Flow, Source, Variable
from webrelay.engine import validate_rows
from webrelay.engine import checks
from webrelay.filenames import clean_filename, unique_path, with_suffix_from
from webrelay.hub import QUEUE_LIMIT, Hub
from webrelay.model import paste

from test_api import FakeEngine, FakeShell, _derive
from test_engine_support import Harness


# ---------- P0-1：--wheels 與 sdist-only 套件 ----------

def test_sdist_only_packages_found_in_lock():
    sources = build_release.sdist_only()
    assert "proxy-tools" in sources
    assert sources["proxy-tools"]["file"].endswith(".tar.gz") and len(sources["proxy-tools"]["hash"]) == 64


def test_split_requirements_routes_sdist_to_build():
    sources = {"proxy-tools": {"version": "0.1.0", "file": "x.tar.gz", "hash": "0" * 64}}
    binary, build = build_release.split_requirements(
        ["flask==3.1.0", "proxy-tools==0.1.0 ; sys_platform == 'win32'", "# comment", "", "Proxy_Tools==0.1.0"],
        sources)
    assert binary == ["flask==3.1.0"]
    assert len(build) == 2


def test_verify_wheels_accepts_wheels_built_from_verified_sdist(tmp_path):
    (tmp_path / "proxy_tools-0.1.0-py3-none-any.whl").write_bytes(b"built here")
    with pytest.raises(SystemExit):
        build_release.verify_wheels(tmp_path)
    build_release.verify_wheels(tmp_path, {"proxy_tools-0.1.0-py3-none-any.whl"})


def test_release_excludes_dev_only_files(tmp_path):
    archive = build_release.build(tmp_path / "dist", wheels=False)
    import zipfile
    names = zipfile.ZipFile(archive).namelist()
    assert not any(n.endswith("contracts/fake.py") or "/contracts/fixtures/" in n for n in names)
    assert not any("/stageshow/notes/" in n or n.endswith("stageshow/tokens.json") for n in names)
    assert any(n.endswith("contracts/model.py") for n in names)


# ---------- P0-2：修改既有流程的草稿 ----------

def test_edit_without_changes_saves_no_draft(tmp_path):
    h = Harness(tmp_path, flows=[fake.demo_flow()])
    h.build("demo-orders")
    h.wait("要怎麼改")
    h.engine.shutdown(timeout=5)
    assert [f.id for f in h.store.list_flows()] == ["demo-orders"]
    assert h.store.flows["demo-orders"].name == "示範：查客戶訂單"


def test_edit_with_changes_saves_draft_under_new_id(tmp_path):
    h = Harness(tmp_path, flows=[fake.demo_flow()])
    h.build("demo-orders")
    h.reply("要怎麼改", option="remove")
    h.reply("哪一步", option="s5")
    h.wait("要怎麼改")
    h.engine.shutdown(timeout=5)
    ids = sorted(f.id for f in h.store.list_flows())
    assert ids == ["demo-orders", "demo-orders-draft"]
    assert len(h.store.flows["demo-orders"].steps) == 5          # 原本的沒被覆蓋
    draft = h.store.flows["demo-orders-draft"]
    assert draft.name.endswith("（草稿）") and len(draft.steps) == 4


# ---------- P0-3：開始執行切到覆蓋，Hub 叫外殼切換 ----------

def test_run_start_switches_shell_to_overlay(tmp_path):
    h = Harness(tmp_path, flows=[fake.demo_flow()])
    shell = FakeShell()
    hub = Hub(h.engine, shell)
    h.emit = hub.emit
    h.session = h.engine.start_run(hub.emit, "demo-orders", [{"客戶": "C001"}], "auto")
    h.session.wait_until_ended(5)
    assert shell.views[0] == "overlay"
    assert hub.view == "sidebar"        # 結束後切回側邊欄


# ---------- P1-5：沒有迴圈也能貼多列 ----------
# 見 test_model_derive.py::test_form_spec_without_paste_source_still_offers_paste


# ---------- P1-8：瀏覽器模式自動結束 ----------

def test_busy_counts_running_session_and_shutdown_cleans_up(monkeypatch):
    engine = FakeEngine()
    hub = Hub(engine)
    calls = []
    monkeypatch.setattr(hub, "shutdown", lambda timeout=15: calls.append("shutdown"))
    server.configure(fake.MemoryStore(), engine, hub, _derive())
    try:
        session = engine.start_build(hub.emit)
        session.state = types.SimpleNamespace(status="running")
        assert server._busy()
        session.state = types.SimpleNamespace(status="waiting")
        assert not server._busy()               # 等人回答時頁面都關了，沒人能回答
        exits = []
        monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
        server._shutdown("測試")
        assert calls == ["shutdown"] and exits == [0]
    finally:
        server.configure(None, None, None, None)


# ---------- P1-9：Hub 訂閱 ----------

class ManyMessages(FakeEngine):
    pass


def test_open_stream_replays_more_than_queue_limit():
    engine = FakeEngine()
    hub = Hub(engine)
    session = engine.start_build(hub.emit)
    session.messages = [{"id": f"m{i}", "kind": "say", "text": "x"} for i in range(QUEUE_LIMIT + 50)]
    q, replay = hub.open_stream()
    assert len([e for e in replay if e[0] == "message"]) == QUEUE_LIMIT + 50
    hub.emit("toast", {"text": "後來的"})
    assert q.get_nowait() == ("toast", {"text": "後來的"})     # 登記後的事件不會漏


def test_events_endpoint_rolls_back_live_count_when_subscribe_fails(monkeypatch):
    engine = FakeEngine()
    hub = Hub(engine)
    server.configure(fake.MemoryStore(), engine, hub, _derive())
    monkeypatch.setattr(hub, "open_stream", lambda: (_ for _ in ()).throw(RuntimeError("壞了")))
    try:
        response = server.app.test_client().get("/api/session/events?client=abc")
        assert response.status_code == 500
        assert "abc" not in server._live
    finally:
        server.configure(None, None, None, None)


# ---------- P2-11：檔名 ----------

def test_clean_filename_rules(tmp_path):
    assert clean_filename("訂單_2026/12/17.csv") == "訂單_2026_12_17.csv"
    assert clean_filename("NUL.txt") == "_NUL.txt"
    assert clean_filename('a<b>:"|?*.csv') == "a_b______.csv"
    assert clean_filename("") == "download"
    assert len(clean_filename("x" * 300 + ".xlsx")) <= 120 and clean_filename("x" * 300 + ".xlsx").endswith(".xlsx")
    assert with_suffix_from("訂單_20261217", "orders_C001.csv") == "訂單_20261217.csv"
    assert with_suffix_from("a.xlsx", "b.csv") == "a.xlsx"
    (tmp_path / "a.csv").write_text("x")
    assert unique_path(tmp_path, "a.csv").name == "a (2).csv"


def test_excel_and_download_share_filename_rules():
    from webrelay.outputs.xlsx import safe_filename
    assert safe_filename("訂單_2026/12/17") == "訂單_2026_12_17.xlsx"
    assert safe_filename("CON") == "_CON.xlsx"


# ---------- P2-12：檔案欄位檢查 ----------

def test_file_columns_reads_xlsx_quoted_csv_and_cp950(tmp_path):
    book = Workbook()
    book.active.append(["訂單", "金額"])
    book.save(tmp_path / "a.xlsx")
    assert checks.csv_columns(tmp_path / "a.xlsx") == ["訂單", "金額"]
    buf = io.StringIO()
    csv.writer(buf).writerow(["訂單", "客戶,名稱", '說"明'])
    (tmp_path / "b.csv").write_text(buf.getvalue(), encoding="utf-8-sig")
    assert checks.csv_columns(tmp_path / "b.csv") == ["訂單", "客戶,名稱", '說"明']
    (tmp_path / "c.csv").write_bytes("訂單,金額\r\n".encode("cp950"))
    assert checks.csv_columns(tmp_path / "c.csv") == ["訂單", "金額"]
    (tmp_path / "d.xlsx").write_bytes(b"not a zip")
    assert checks.csv_columns(tmp_path / "d.xlsx") is None


# ---------- P2-13：輸入驗證一致 ----------

def test_paste_checks_pattern_on_number_fields():
    var = Variable(name="數量", type="number", pattern=r"\d{1,3}")
    assert paste.validate_rows([{"數量": "1,200"}], [var])          # 是數字，但格式只允許 3 位
    assert not paste.validate_rows([{"數量": "120"}], [var])


def test_engine_validate_rows_checks_types_and_bad_pattern():
    flow = Flow(variables=[Variable(name="數量", type="number"), Variable(name="日", type="date"),
                           Variable(name="碼", pattern="(")])
    assert validate_rows(flow, [{"數量": "1,200", "日": "2026/12/17", "碼": "x"}])
    with pytest.raises(UserError, match="數字"):
        validate_rows(flow, [{"數量": "abc", "日": "2026-12-17", "碼": "x"}])
    with pytest.raises(UserError, match="日期"):
        validate_rows(flow, [{"數量": "1", "日": "昨天", "碼": "x"}])
    with pytest.raises(UserError, match="一定要填"):
        validate_rows(flow, [{"數量": None, "日": "2026-12-17", "碼": "x"}])


def test_server_keeps_null_as_empty(monkeypatch):
    engine = FakeEngine()
    hub = Hub(engine)
    server.configure(fake.MemoryStore(flows=[fake.demo_flow()]), engine, hub, _derive())
    try:
        response = server.app.test_client().post("/api/session", json={
            "kind": "run", "flow": "demo-orders", "rows": [{"客戶": None}]})
        assert response.status_code == 200
        assert engine.current().rows == [{"客戶": ""}]
    finally:
        server.configure(None, None, None, None)


# ---------- P2-16：試跑的 Excel 來源 ----------

def test_try_run_reads_excel_source(tmp_path):
    h = Harness(tmp_path, flows=[])
    h.engine.read_rows = lambda source: [{"客戶": "C001"}, {"客戶": "C002"}]
    flow = Flow.from_dict({**fake.demo_flow().to_dict(), "variables": [],
                           "sources": [{"name": "清單", "kind": "excel", "path": "a.xlsx"}]})
    steps = flow.to_dict()["steps"]
    steps[1]["value"] = {"kind": "column", "source": "清單", "column": "客戶"}
    flow = Flow.from_dict({**flow.to_dict(), "steps": [steps[0], {"id": "s9", "title": "迴圈", "action": "loop",
                                                                   "over": "清單", "steps": steps[1:3]}]})
    h.session = h.engine.start_build(h.emit)
    h.session.flow = flow
    rows = h.session._try_rows()
    assert rows == [{"客戶": "C001"}, {"客戶": "C002"}]
    h.close()


# ---------- P3 ----------

def test_user_error_message_reaches_client_but_plain_value_error_does_not(monkeypatch):
    with server.app.test_request_context("/api/x"):
        body, code = server._bad_value(ValueError("C:\\Users\\某人\\秘密.xlsx"))
        assert code == 400 and "秘密" not in body.get_json()["error"]
        body, code = server._user_error(UserError("「客戶」一定要填"))
        assert body.get_json()["error"] == "「客戶」一定要填"
    assert issubclass(UserError, ValueError)


def test_parse_tsv_handles_quotes():
    from webrelay.engine.util import parse_tsv
    header, rows = parse_tsv('客戶\t備註\r\nC001\t"有\t分隔"\r\n')
    assert header == ["客戶", "備註"] and rows == [["C001", "有\t分隔"]]
