"""v0.5.0 PR 4：批次執行器單元與真實瀏覽器驗收測試（A1、A2、A4–A9、A13、A16b、429、Stop、SSE 節流）。"""
from __future__ import annotations

import ast
import json
import threading
import time
from datetime import date, datetime
from pathlib import Path

import pytest

from webrelay import paths
from webrelay.contracts.batch import BatchFlow, InferredList
from webrelay.contracts.fake import FakeBatchDriver
from webrelay.engine.batch_run import BatchRunner, commit_trial_history, run_search_and_wait
from webrelay.model.folders import HistoryStore
from webrelay.outputs.batch import write_batch_table, write_result_workbook
from webrelay.rules import validate


def test_batch_run_module_boundary_no_web_or_excel_imports():
    target = Path(paths.APP) / "webrelay" / "engine" / "batch_run.py"
    tree = ast.parse(target.read_text(encoding="utf-8"))
    forbidden = {"playwright", "openpyxl", "flask", "webview", "win32com"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] not in forbidden, a.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden, node.module
            assert "drivers" not in node.module, node.module


def _simple_dl_flow(stop_after: int = 3, only_new: bool = False, retry_failed: bool = False) -> BatchFlow:
    extra = f"  only_new: {{retry_failed: {'true' if retry_failed else 'false'}}}\n" if only_new else ""
    y = f"""\
webrelay: 1
id: aabbccddeeff
system: web
start: {{url: "https://example.com/list"}}
items:
  from: page
  row: "tr"
  fields:
    id: {{css: ".id"}}
    url: {{css: "a", attr: href}}
  key: [id]
pick:
  mode: all
{extra}each:
  - download: {{field: url, filename: "{{id}}_{{日期}}"}}
run: {{trial: 3, stop_after_failures: {stop_after}, delay_ms: 0}}
"""
    flow = validate(y)
    assert isinstance(flow, BatchFlow)
    return flow


def test_a4_rerun_only_failed_and_a5_consecutive_stop(tmp_path):
    rows = [{"id": f"D{i}", "url": f"https://example.com/f{i}.pdf"} for i in range(1, 5)]
    driver = FakeBatchDriver(rows=rows, fail_keys={"f2.pdf"})
    runner = BatchRunner(driver, now=datetime(2026, 12, 19), result_writer=write_result_workbook)
    s1 = runner.run(_simple_dl_flow(), run_id="r1", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out1")
    assert s1.ok == 3 and s1.failed == 1 and s1.status == "done"

    # 只重跑失敗的（A4）：只會再抓 f2.pdf
    driver2 = FakeBatchDriver(rows=rows)
    runner2 = BatchRunner(driver2, now=datetime(2026, 12, 19))
    s2 = runner2.run(
        _simple_dl_flow(),
        run_id="r2",
        runs_dir=tmp_path / "runs",
        output_dir=tmp_path / "out2",
        rerun_failed_from=tmp_path / "runs" / "r1" / "items.jsonl",
    )
    assert s2.ok == 4 and s2.failed == 0
    assert [c for c in driver2.calls if c[0] == "fetch_url"] == [("fetch_url", "https://example.com/f2.pdf")]

    # 連續 3 筆失敗即停止（A5）
    driver3 = FakeBatchDriver(rows=rows, fail_keys={"f1.pdf", "f2.pdf", "f3.pdf"})
    s3 = BatchRunner(driver3, now=datetime(2026, 12, 19)).run(
        _simple_dl_flow(stop_after=3), run_id="r3", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out3"
    )
    assert s3.status == "failed" and s3.failed == 3
    assert "連續 3 筆失敗" in (s3.stop_reason or "")
    assert len([c for c in driver3.calls if c[0] == "fetch_url"]) == 3


def test_a6_only_new_history_and_retry_failed(tmp_path):
    hist = HistoryStore(tmp_path / "state")
    rows = [{"id": "A1", "url": "https://example.com/1.pdf"}, {"id": "A2", "url": "https://example.com/2.pdf"}]
    flow = _simple_dl_flow(only_new=True, retry_failed=False)
    BatchRunner(FakeBatchDriver(rows=rows, fail_keys={"2.pdf"}), history_load=hist.load, history_record=hist.record).run(
        flow, run_id="r1", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out1"
    )
    # retry_failed=False：A1 ok 跳過、A2 failed 也跳過，只有新項目 A3 會跑
    rows2 = rows + [{"id": "A3", "url": "https://example.com/3.pdf"}]
    d2 = FakeBatchDriver(rows=rows2)
    s2 = BatchRunner(d2, history_load=hist.load, history_record=hist.record).run(
        flow, run_id="r2", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out2"
    )
    assert s2.ok == 1 and s2.skipped == 2
    assert [c[1] for c in d2.calls if c[0] == "fetch_url"] == ["https://example.com/3.pdf"]

    # retry_failed=True：會重跑 A2，不再跑 A1 / A3
    flow_retry = _simple_dl_flow(only_new=True, retry_failed=True)
    d3 = FakeBatchDriver(rows=rows2)
    s3 = BatchRunner(d3, history_load=hist.load, history_record=hist.record).run(
        flow_retry, run_id="r3", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out3"
    )
    assert s3.ok == 1 and s3.skipped == 2
    assert [c[1] for c in d3.calls if c[0] == "fetch_url"] == ["https://example.com/2.pdf"]


def test_trial_history_only_committed_after_save(tmp_path):
    hist = HistoryStore(tmp_path / "state")
    rows = [{"id": f"T{i}", "url": f"https://example.com/t{i}.pdf"} for i in range(1, 5)]
    flow = _simple_dl_flow(only_new=True)
    summary = BatchRunner(FakeBatchDriver(rows=rows), history_load=hist.load, history_record=hist.record).run(
        flow, run_id="trial1", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_trial", trial=True
    )
    assert summary.ok == 3
    assert hist.load(flow.id) == {}
    assert commit_trial_history(flow.id, summary, hist.record) == 3
    assert len(hist.load(flow.id)) == 3


def test_a13_resume_from_30_of_60_and_cleans_tmp(tmp_path):
    rows = [{"id": f"K{i:02d}", "url": f"https://example.com/{i}.pdf"} for i in range(1, 61)]
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    stray = out_dir / ".tmp-partial-99"
    stray.write_bytes(b"half")
    stop_ev = threading.Event()
    d1 = FakeBatchDriver(rows=rows)

    def stop_at_29(item_res):
        if item_res.index == 28:
            stop_ev.set()

    s1 = BatchRunner(d1, stop_event=stop_ev).run(
        _simple_dl_flow(), run_id="resume1", runs_dir=tmp_path / "runs", output_dir=out_dir, on_item_done=stop_at_29
    )
    assert s1.status == "stopped" and s1.ok == 29

    # 重啟繼續：1–29 不重做，殘留暫存檔已清掉
    d2 = FakeBatchDriver(rows=rows)
    s2 = BatchRunner(d2).run(
        _simple_dl_flow(), run_id="resume1", runs_dir=tmp_path / "runs", output_dir=out_dir, resume=True
    )
    assert s2.status == "done" and s2.ok == 60
    assert not stray.exists()
    fetched = [c[1] for c in d2.calls if c[0] == "fetch_url"]
    assert len(fetched) == 31 and fetched[0] == "https://example.com/30.pdf"


@pytest.mark.serial
def test_429_retry_stop_under_1s_and_sse_throttle(tmp_path):
    sleeps: list[float] = []
    rows = [{"id": f"R{i}", "url": f"https://example.com/r{i}.pdf"} for i in range(1, 20)]
    events: list[tuple[str, float]] = []

    def emit(name, _data):
        if name == "progress":
            events.append((name, time.monotonic()))

    driver = FakeBatchDriver(rows=rows, flaky_429={"https://example.com/r1.pdf": 2})
    s = BatchRunner(driver, emit=emit, sleep_fn=sleeps.append).run(
        _simple_dl_flow(), run_id="r429", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out"
    )
    assert s.ok == 19 and sleeps == [1.0, 1.0]
    # SSE 節流：每秒最多 5 次（最後一次 force 除外）
    assert len(events) <= 5

    # Stop 在 1 秒內生效（即便 delay_ms 很長）
    flow = _simple_dl_flow()
    flow.run.delay_ms = 5000
    ev = threading.Event()
    t0 = time.monotonic()
    threading.Timer(0.1, ev.set).start()
    s_stop = BatchRunner(FakeBatchDriver(rows=rows[:3]), stop_event=ev).run(
        flow, run_id="rstop", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out2"
    )
    assert s_stop.status == "stopped" and (time.monotonic() - t0) < 1.0


def test_real_chrome_a1_a2_a7_a8_a9_a16b_and_429(tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api", reason="需要 playwright")
    del sync_api
    import webrelay.server as server
    from werkzeug.serving import make_server
    from webrelay.drivers.browser import BrowserHost
    from webrelay.drivers.web import WebDriver
    from webrelay.drivers.web_collect import WebCollectDriver

    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    host = BrowserHost(headless=True, root=tmp_path / "browser")
    web = WebDriver(output_dir=tmp_path / "dl", headless=True, host=host)
    col = WebCollectDriver(web)
    try:
        # A1：需登入清單（16-login-list.html），篩選 A 開頭＋3 個月內
        a1_flow = validate(f"""\
webrelay: 1
id: a11111111111
system: web
start: {{url: "{base}/demo/16-login-list.html"}}
items:
  from: page
  row: "#course-body > tr"
  fields:
    名稱: {{css: "td:nth-of-type(1) a"}}
    日期: {{css: "td:nth-of-type(2)", type: date}}
    連結: {{css: "td:nth-of-type(3) a", attr: href}}
  key: [連結]
pick:
  mode: rules
  match: all
  where:
    - {{field: 名稱, op: starts_with, value: A}}
    - {{field: 日期, op: within, value: 3 months}}
each:
  - download: {{field: 連結, filename: "{{原檔名}}_{{日期時間}}"}}
""")
        def do_login_16(_item):
            col.page.click("#login-btn")
            return True

        a1_res = BatchRunner(col, on_login_needed=do_login_16, today=date(2026, 12, 19),
                             now=datetime(2026, 12, 19, 16, 4, 5)).run(
            a1_flow, run_id="a1", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_a1"
        )
        assert a1_res.ok == 3, a1_res
        names = sorted(p.name for p in (tmp_path / "out_a1").glob("*.pdf"))
        assert names == ["doc-01_20261219160405.pdf", "doc-02_20261219160405.pdf", "doc-05_20261219160405.pdf"]

        # A2：10 個代碼查詢頁（17-code-page.html），保留 00123 文字與標記缺值
        a2_flow = validate(f"""\
webrelay: 1
id: a22222222222
system: web
items:
  from: list
  source: {{kind: paste}}
  url: "{base}/demo/17-code-page.html?code={{代碼}}"
  key: [代碼]
pick: {{mode: all}}
each:
  - read:
      料號: {{css: "#part-code"}}
      金額: {{css: "#part-amount", clean: [{{after: "NT$"}}, trim], type: number}}
      更新日期: {{css: "#part-date", type: date}}
output:
  table: {{file: "代碼彙整.xlsx", columns: [代碼, 料號, 金額, 更新日期]}}
""")
        codes = [{"代碼": f"00{n}"} for n in range(123, 133)]
        a2_res = BatchRunner(col, table_writer=write_batch_table, result_writer=write_result_workbook).run(
            a2_flow, run_id="a2", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_a2", input_rows=codes
        )
        assert a2_res.ok == 10
        from openpyxl import load_workbook
        wb = load_workbook(tmp_path / "out_a2" / "代碼彙整.xlsx")
        ws = wb.active
        assert ws["A2"].value == "00123" and ws["B2"].value == "00123" and ws["B2"].data_type == "s"
        assert ws["C2"].value == 1250
        assert ws["C5"].value is None   # 00126 金額缺值
        wb.close()

        # A7：登入途中過期（18-expiring-list.html），暫停登入後繼續同一筆（不算失敗）
        a7_flow = validate(f"""\
webrelay: 1
id: a77777777777
system: web
items:
  from: list
  source: {{kind: paste}}
  url: "{base}/demo/18-expiring-list.html?code={{code}}&expire=2"
  key: [code]
pick: {{mode: all}}
each:
  - read:
      值: {{css: "#ex-value"}}
""")
        logins = []

        def relogin(item):
            logins.append(item.key)
            col.page.click("#ex-login")
            return True

        a7_res = BatchRunner(col, on_login_needed=relogin).run(
            a7_flow, run_id="a7", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_a7",
            input_rows=[{"code": "1"}, {"code": "2"}, {"code": "3"}],
        )
        assert a7_res.ok == 3 and a7_res.failed == 0 and logins == ["2"]

        # A8：?v=2 找不到清單 → 詢問並更新 flow.items.row 後成功
        a8_flow = validate(f"""\
webrelay: 1
id: a88888888888
system: web
start: {{url: "{base}/demo/02-list.html?v=2"}}
items:
  from: page
  row: "#nonexistent-v1 tbody tr"
  fields:
    名稱: {{css: "td:nth-of-type(1)"}}
  key: [名稱]
pick: {{mode: all}}
each:
  - read:
      標題: {{css: "td:nth-of-type(1)"}}
""")
        updated_flows = []

        def repoint(_flow):
            inferred = col.infer_row(["table tbody tr td"])
            return ("repoint", inferred)

        a8_res = BatchRunner(col, on_empty_list=repoint, on_flow_updated=updated_flows.append).run(
            a8_flow, run_id="a8", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_a8"
        )
        assert a8_res.ok >= 5 and len(updated_flows) == 1

        # A9：20 筆開新分頁明細（13-newtab-list.html），完成後不留殘餘分頁
        a9_flow = validate(f"""\
webrelay: 1
id: a99999999999
system: web
start: {{url: "{base}/demo/13-newtab-list.html?count=20"}}
items:
  from: page
  row: "table tbody tr"
  fields:
    名稱: {{css: "td:nth-of-type(1)"}}
    連結: {{css: "a[href]", attr: href}}
  key: [連結]
pick: {{mode: all}}
each:
  - open: {{field: 連結, then: tab}}
  - read:
      標題: {{css: "h1"}}
""")
        tabs_before = len(col.page.context.pages)
        a9_res = BatchRunner(col).run(
            a9_flow, run_id="a9", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_a9"
        )
        assert a9_res.ok == 20
        assert len(col.page.context.pages) == tabs_before

        # A16b：不換頁搜尋（20-ajax-search.html）
        a16b_spec = validate(f"""\
webrelay: 1
id: a16b00000000
system: web
start: {{url: "{base}/demo/20-ajax-search.html"}}
items:
  from: page
  row: "#ajax-body > tr"
  fields:
    id: {{css: "td:nth-of-type(1)"}}
  key: [id]
each:
  - read: {{x: {{css: "td"}}}}
""").items
        col.open_url(f"{base}/demo/20-ajax-search.html")
        notes1 = run_search_and_wait(col, a16b_spec, lambda: col.page.click("#q-btn"))
        assert notes1 == []
        col.page.fill("#q-input", "same")
        notes2 = run_search_and_wait(col, a16b_spec, lambda: col.page.click("#q-btn"), timeout_s=1.8)
        assert notes2 == ["內容沒有變"]

        # 真實本機 429 重試
        col.page.request.post(f"{base}/demo/api/flaky-429-reset")
        f429 = validate(f"""\
webrelay: 1
id: f42900000000
system: web
items:
  from: list
  source: {{kind: paste}}
  url: "{base}/demo/17-code-page.html?code={{c}}"
  key: [c]
each:
  - download: {{field: dl, filename: "retry-ok"}}
""")
        r429 = BatchRunner(col).run(
            f429, run_id="real429", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_429",
            input_rows=[{"c": "00123", "dl": f"{base}/demo/api/flaky-429/x1?fails=1&retry_after=1"}],
        )
        assert r429.ok == 1 and len(r429.results[0].files) == 1
    finally:
        col.close()
        host.close()
        httpd.shutdown()


def test_audit_regressions_click_orig_name_and_rerun_failed(tmp_path):
    # Major #7：點擊下載保留 suggested_filename 作為 {原檔名}
    flow = validate("""\
webrelay: 1
id: dl0000000000
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    code: {css: "td"}
  key: [code]
pick: {mode: all}
each:
  - download: {css: "a.dl", filename: "{原檔名}_{序號:3}"}
""")
    drv = FakeBatchDriver(rows=[{"code": "A1"}])
    res = BatchRunner(drv).run(flow, run_id="dl1", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_dl")
    assert res.ok == 1
    assert res.results[0].files == ["fake-doc_001.pdf"]

    # Major #8：rerun_failed_from 保留舊結果寫入新 items.jsonl，且略過新出現的項目
    rf_flow = validate("""\
webrelay: 1
id: rf0000000000
system: web
start: {url: "https://example.com"}
items:
  from: page
  row: "tr"
  fields:
    id: {css: "td"}
  key: [id]
pick: {mode: all}
each:
  - read: {val: {css: ".v"}}
""")
    runs_dir = tmp_path / "runs"
    drv1 = FakeBatchDriver(rows=[{"id": "1"}, {"id": "2"}], fail_keys={"2"})
    r1 = BatchRunner(drv1).run(rf_flow, run_id="run1", runs_dir=runs_dir, output_dir=tmp_path / "out_rf")
    assert r1.ok == 1 and r1.failed == 1

    # 第二次執行多了第 3 筆（id=3），rerun_failed_from 必須只重跑 index=1，並把 index=0 寫進新 items.jsonl、index=2 標 skipped
    drv2 = FakeBatchDriver(rows=[{"id": "1"}, {"id": "2"}, {"id": "3"}])
    r2 = BatchRunner(drv2).run(
        rf_flow, run_id="run2", runs_dir=runs_dir, output_dir=tmp_path / "out_rf",
        rerun_failed_from=runs_dir / "run1" / "items.jsonl",
    )
    assert r2.ok == 2 and r2.failed == 0 and r2.skipped == 1
    read_calls = [c for c in drv2.calls if c[0] == "read_fields"]
    assert read_calls == [("read_fields", "2")]
    lines = [json.loads(line) for line in (runs_dir / "run2" / "items.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    statuses = {entry["index"]: entry["status"] for entry in lines}
    assert statuses == {0: "ok", 1: "ok", 2: "skipped"}


def test_real_chrome_read_without_open_per_row(tmp_path):
    from werkzeug.serving import make_server

    import webrelay.server as server
    from webrelay.drivers.browser import BrowserHost
    from webrelay.drivers.web import WebDriver
    from webrelay.drivers.web_collect import WebCollectDriver

    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    host = BrowserHost(headless=True, root=tmp_path / "browser")
    web = WebDriver(output_dir=tmp_path / "out", headless=True, host=host)
    col = WebCollectDriver(web)
    try:
        flow = validate(f"""\
webrelay: 1
id: rowread00000
system: web
start: {{url: "{base}/demo/02-list.html"}}
items:
  from: page
  row: "#doc-body > tr"
  fields:
    名稱: {{css: "td:nth-of-type(1)"}}
  key: [名稱]
pick: {{mode: all}}
each:
  - read:
      標題: {{css: "td:nth-of-type(1)"}}
""")
        res = BatchRunner(col).run(flow, run_id="rr", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out_rr")
        assert res.ok >= 5
        titles = [r.values["標題"] for r in res.results if r.status == "ok"]
        assert len(set(titles)) == len(titles), f"expected distinct per-row values, got {titles}"
    finally:
        col.close()
        host.close()
        httpd.shutdown()



@pytest.mark.parametrize("only_new,limit", [(False, None), (True, None), (True, 4)])
def test_a26_plan_restore(tmp_path, only_new, limit):
    from webrelay.contracts.batch import FieldSpec
    flow = _simple_dl_flow(only_new=only_new)
    flow.pick.limit = limit
    flow.items.fields["day"] = FieldSpec(css=".day", type="date")
    flow.each[0].filename = "{序號}"
    rows = [dict(id=str(i), url=f"https://example.com/{i}.pdf", day="2026-12-20") for i in range(7)]
    hist = HistoryStore(tmp_path / "state")
    stop = threading.Event()
    config = dict(history_load=hist.load, history_record=hist.record)
    args = dict(run_id="run", runs_dir=tmp_path, output_dir=tmp_path / "out")
    BatchRunner(FakeBatchDriver(rows[1:]), stop_event=stop, **config).run(
        flow, **args, on_item_done=lambda r: stop.set() if r.index == 2 else None)
    driver = FakeBatchDriver(rows)
    summary = BatchRunner(driver, **config).run(flow, **args, resume=True)
    n = limit or 6
    assert [v for k, v in driver.calls if k == "fetch_url"] == [r["url"] for r in rows[4:n+1]]
    assert [r.key for r in summary.results if r.status == "ok"] == list("123456"[:n])
    assert summary.results[0].values["day"] == date(2026, 12, 20)
    assert sorted(p.name for p in (tmp_path / "out").glob("*.pdf")) == [f"{i}.pdf" for i in range(1, n+1)]
    assert len((tmp_path / "run/plan.jsonl").read_text().splitlines()) == n


def test_retry_ignores_history_after_reorder(tmp_path):
    flow = _simple_dl_flow(only_new=True)
    hist = HistoryStore(tmp_path / "state")
    config = dict(history_load=hist.load, history_record=hist.record)
    rows = [dict(id=str(i), url=f"https://example.com/{i}.pdf") for i in range(3)]
    args = dict(runs_dir=tmp_path, output_dir=tmp_path / "out")
    BatchRunner(FakeBatchDriver(rows, fail_keys={"0.pdf"}), **config).run(flow, run_id="a", **args)
    driver = FakeBatchDriver(rows[::-1])
    result = BatchRunner(driver, **config).run(flow, run_id="b", **args, rerun_failed_from=tmp_path / "a/items.jsonl")
    assert [v for k, v in driver.calls if k == "fetch_url"] == [rows[0]["url"]]
    assert result.ok == 3


def test_detail_login_keeps_tab_and_accepts_password(tmp_path):
    from webrelay.contracts.batch import OpenAction, ReadAction, FieldSpec
    flow = _simple_dl_flow()
    flow.each = [OpenAction(css="a", then="tab"), ReadAction({"price": FieldSpec(css=".price")})]
    driver = FakeBatchDriver([{"id": "1"}, {"id": "2"}], login_on_call=2)
    driver.wait_for_login = lambda *args: None
    prompts = []

    def confirm(item):
        prompts.append(driver.calls[-1])
        return len(prompts) == 1

    result = BatchRunner(driver, on_login_needed=confirm).run(flow, run_id="a", runs_dir=tmp_path, output_dir=tmp_path)
    assert prompts == [("open_item", "1")]
    assert result.ok == 2


def test_missing_empty_and_driver_error(tmp_path):
    from webrelay.contracts.batch import ReadAction, FieldSpec
    from webrelay.contracts.driver import DriverError
    flow = _simple_dl_flow()
    flow.each = [ReadAction({"a": FieldSpec(css="a"), "b": FieldSpec(css="b")})]

    class Driver(FakeBatchDriver):
        def read_fields(self, fields, *, item, **kw):
            if item.index == 2:
                raise DriverError("清單上找不到這一筆")
            return {"a": ""} if item.index == 0 else {}

    d = Driver([{"id": str(i)} for i in range(3)])
    result = BatchRunner(d).run(flow, run_id="a", runs_dir=tmp_path, output_dir=tmp_path)
    one, two, three = result.results
    assert one.flagged == {"b": "找不到"} and one.status == "ok"
    assert two.status == "failed" and two.reason == "這一頁找不到任何要抓的內容"
    assert three.reason == "清單上找不到這一筆"


@pytest.mark.parametrize("case", ["limit", "error", "ask", "partial", "retry"])
def test_collection_outcomes(tmp_path, case):
    from webrelay.contracts.batch import CollectedBatch
    from webrelay.contracts.driver import DriverError
    from webrelay.drivers.web_collect import PageLoadError
    flow = _simple_dl_flow()
    if case == "ask":
        flow.pick.mode = "ask"

    class Driver(FakeBatchDriver):
        def collect(self, spec):
            if case == "error":
                raise DriverError("找不到 iframe")
            yield CollectedBatch(rows=[{"id": "x", "url": "https://example.com/x.pdf"}],
                                 limit_reached="已達 1 頁上限" if case == "limit" else None)
            if case in ("partial", "retry") and not self.empty_once:
                self.empty_once = True
                raise PageLoadError("第 2 頁沒有載入完成")

    options = {}
    if case in ("partial", "retry"):
        options["on_page_timeout"] = lambda msg, count: case
    result = BatchRunner(Driver(), **options).run(flow, run_id="a", runs_dir=tmp_path, output_dir=tmp_path)
    if case == "limit":
        assert "已達 1 頁上限" in result.warnings
    elif case in ("partial", "retry"):
        assert result.ok == 1
    else:
        assert result.status == "failed" and result.stop_reason and not result.ok
        assert (tmp_path / "a/status.json").exists()


def test_resume_uses_result_keys_and_ignores_new_rows_in_plan(tmp_path):
    rows = [dict(id=str(i), url=f"https://example.com/{i}.pdf") for i in range(3)]
    flow = _simple_dl_flow()
    args = dict(runs_dir=tmp_path, output_dir=tmp_path / "out")
    BatchRunner(FakeBatchDriver(rows, fail_keys={"0.pdf"})).run(flow, run_id="old", **args)
    path = tmp_path / "old/items.jsonl"
    records = [json.loads(line) for line in path.read_text().splitlines()]
    for record in records:
        record["index"] = 2 - record["index"]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    driver = FakeBatchDriver([dict(id="new", url="https://example.com/new.pdf"), *rows])
    result = BatchRunner(driver).run(flow, run_id="new", rerun_failed_from=path, **args)
    assert [v for k, v in driver.calls if k == "fetch_url"] == [rows[0]["url"]]
    assert result.ok == 3
    assert (tmp_path / "new/plan.jsonl").read_bytes() == (tmp_path / "old/plan.jsonl").read_bytes()


def test_records_from_an_older_version_still_match(tmp_path):
    """舊版的紀錄把辨認欄存成小寫；升級後只重跑失敗的，仍只做那一筆。"""
    rows = [dict(id=f"A{i}", url=f"https://example.com/{i}.pdf") for i in range(3)]
    args = dict(runs_dir=tmp_path, output_dir=tmp_path / "out")
    BatchRunner(FakeBatchDriver(rows, fail_keys={"1.pdf"})).run(_simple_dl_flow(), run_id="old", **args)
    for name in ("items", "plan"):
        path = tmp_path / f"old/{name}.jsonl"
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        assert [r["key"] for r in records] == ["A0", "A1", "A2"]
        path.write_text("".join(json.dumps({**r, "key": r["key"].lower()}) + "\n" for r in records), encoding="utf-8")
    driver = FakeBatchDriver(rows)
    result = BatchRunner(driver).run(_simple_dl_flow(), run_id="new", rerun_failed_from=tmp_path / "old/items.jsonl", **args)
    assert [v for k, v in driver.calls if k == "fetch_url"] == [rows[1]["url"]] and result.ok == 3


def test_run_inputs_filter_plan_and_resume(tmp_path):
    flow = validate("""
webrelay: 1
id: aabbccddeeff
system: web
inputs: {年度: {label: 年度, default: "115"}}
start: {url: "https://example.org/{年度}"}
items: {from: page, row: tr, fields: {年: {css: td}}, key: [年]}
pick: {mode: rules, where: [{field: 年, op: is, value: "{年度}"}]}
each:
  - read: {名稱: {css: b}}
output:
  table: {file: "公司_{年度}.xlsx", columns: [年, 名稱]}
""")
    assert isinstance(flow, BatchFlow), flow
    driver = FakeBatchDriver([{"年": "114"}, {"年": "115"}])
    asked = []
    runner = BatchRunner(driver, table_writer=write_batch_table,
                         on_input=lambda label, default: asked.append(label) or "114")
    for resume in (False, True):
        result = runner.run(flow, run_id="inputs", runs_dir=tmp_path, output_dir=tmp_path, resume=resume)
        assert result.ok == 1 and result.results[0].values["年"] == "114", result
        assert result.output_files[0].name.startswith("公司_114")
    assert asked == ["年度"] and flow.pick.where[0].value == "{年度}"
    plan = json.loads((tmp_path / "inputs/plan.jsonl").read_text(encoding="utf-8"))
    assert plan["inputs"] == {"年度": "114"} and plan["position"] == 1
    assert ("open_url", "https://example.org/114") in driver.calls
