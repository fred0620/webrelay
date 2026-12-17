"""網頁驅動的真瀏覽器整合測試：headless Chrome／Edge 操作示範網站。

示範網站用 werkzeug make_server 在 127.0.0.1 的隨機埠、背景執行緒啟動，只掛 demo blueprint，
並加上和本機服務相同的 CSP（確認示範網站與錄製腳本在 CSP 下都能用）。
整個檔案共用一個瀏覽器（module scope：結束時關掉，避免和 tests/ui 的 Playwright 同時存在於同一個執行緒）。
找不到瀏覽器時整組跳過；跳過不算通過。指定瀏覽器：環境變數 WEBRELAY_BROWSER 設為執行檔路徑。
"""
from __future__ import annotations

import csv
import os
import threading

import pytest
from flask import Flask

sync_api = pytest.importorskip("playwright.sync_api", reason="沒有安裝 playwright")

from webrelay.contracts.driver import Ambiguous, Driver, DriverError, NotFound  # noqa: E402
from webrelay.contracts.model import Context, Cues, Near, Start  # noqa: E402
from webrelay.demo import bp  # noqa: E402
from webrelay.drivers import _web_logic as logic  # noqa: E402
from webrelay.drivers.web import WebDriver  # noqa: E402
from webrelay.server import CSP  # noqa: E402


@pytest.fixture(scope="module")
def demo_url():
    app = Flask(__name__)
    app.register_blueprint(bp)

    @app.get("/framed")
    def framed():  # 測試 context.frame 用：把查詢頁放進 iframe
        return '<!doctype html><p>外框</p><iframe id="inner" src="/demo/query" width="700" height="500"></iframe>'

    @app.after_request
    def csp(response):
        if response.mimetype == "text/html":
            response.headers["Content-Security-Policy"] = CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
        return response

    from werkzeug.serving import make_server
    httpd = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture(scope="module")
def shared_browser():
    with sync_api.sync_playwright() as playwright:
        attempts = logic.launch_attempts(None, dict(os.environ))
        try:
            browser = logic.launch_first(playwright.chromium.launch, attempts, headless=True)
        except DriverError:
            pytest.skip("找不到 Edge 或 Chrome，真瀏覽器測試沒有執行")
        yield browser
        browser.close()


@pytest.fixture()
def driver(shared_browser, tmp_path):
    d = WebDriver(output_dir=tmp_path / "output", headless=True, browser=shared_browser)
    yield d
    d.close()


def start(base, path="/demo/query"):
    return Start(system="web", url=base + path)


def go_result(driver, base, customer="C001", v2=False):
    driver.open(start(base, "/demo/query?v=2" if v2 else "/demo/query"))
    driver.input(driver.locate(Cues(id="customer")).element.ref, customer)
    driver.click(driver.locate(Cues(id="run")).element.ref)
    driver.wait_ready(10)


def test_satisfies_protocol(driver):
    assert isinstance(driver, Driver)


def test_open_and_scan_query_page(driver, demo_url):
    driver.open(start(demo_url))
    driver.wait_ready(10)
    elements = {e.cues.id: e for e in driver.scan()}
    assert {"customer", "date_from", "date_to", "status", "run"} <= set(elements)
    customer = elements["customer"]
    assert customer.kind == "field" and customer.label == "客戶" and customer.editable
    assert customer.cues.role == "textbox" and customer.cues.css == "#customer" and customer.value == ""
    assert customer.context.url.endswith("/demo/query") and "?" not in customer.context.url
    assert customer.box and customer.box[2] > 50 and customer.box[3] > 10
    assert elements["run"].kind == "button" and elements["run"].label == "執行"
    assert elements["status"].value == "全部"
    refs = [e.ref for e in elements.values()]
    assert len(refs) == len(set(refs))
    assert [e.ref for e in driver.scan()] == [e.ref for e in elements.values()]   # 再掃一次 ref 不變


def test_locate_with_each_kind_of_cue(driver, demo_url):
    driver.open(start(demo_url))
    by_id = driver.locate(Cues(id="customer"))
    assert (by_id.used, by_id.confidence, by_id.drift) == ("id", 1.0, None)
    by_label = driver.locate(Cues(label="日期迄"))
    assert by_label.used == "label" and by_label.element.cues.id == "date_to" and by_label.confidence == 0.85
    by_text = driver.locate(Cues(role="button", text="執行"))
    assert by_text.used == "text" and by_text.element.cues.id == "run" and by_text.confidence == 0.75
    by_css = driver.locate(Cues(css="form#query-form select"))
    assert by_css.used == "css" and by_css.element.cues.id == "status" and by_css.confidence == 0.7
    by_near = driver.locate(Cues(near=Near(label="日期起", side="right")))
    assert by_near.used == "near" and by_near.element.cues.id == "date_from" and by_near.confidence == 0.6
    with pytest.raises(Ambiguous) as info:
        driver.locate(Cues(role="textbox"), timeout=0)
    assert len(info.value.candidates) == 3
    with pytest.raises(NotFound):
        driver.locate(Cues(id="nothing", label="沒有這個"), timeout=0.5)


def test_locate_waits_for_element_to_appear(driver, demo_url):
    driver.open(start(demo_url))
    driver.page.evaluate("""() => setTimeout(() => {
        const b = document.createElement('button'); b.id = 'late'; b.textContent = '晚到';
        document.body.appendChild(b); }, 400)""")
    assert driver.locate(Cues(id="late"), timeout=5).element.label == "晚到"


def test_input_select_click_and_read_table(driver, demo_url):
    driver.open(start(demo_url))
    driver.input(driver.locate(Cues(id="customer")).element.ref, "C001")
    status = driver.locate(Cues(label="狀態")).element.ref
    driver.input(status, "已出貨")                       # 依選項文字
    assert driver.read(status) == "已出貨"
    driver.input(status, "all")                          # 依選項的 value
    assert driver.read(status) == "全部"
    with pytest.raises(DriverError, match="沒有這個選項"):
        driver.input(status, "不存在")
    assert driver.read(driver.locate(Cues(id="customer")).element.ref) == "C001"
    driver.click(driver.locate(Cues(id="run")).element.ref)
    driver.wait_ready(10)
    table_ref = driver.locate(Cues(id="result"), timeout=5).element.ref
    table = driver.read_table(table_ref)
    assert table.columns == ["訂單", "客戶", "日期", "狀態", "金額"]
    assert len(table.rows) == 30 and table.total_rows == 30
    assert table.rows[0][:2] == ["SO001001", "C001"]
    some = driver.read_table(table_ref, columns=["金額", "訂單"], max_rows=5)
    assert some.columns == ["金額", "訂單"] and len(some.rows) == 5 and some.rows[0][1] == "SO001001"
    with pytest.raises(DriverError):
        driver.read_table(table_ref, columns=["不存在的欄"])
    assert driver.read(table_ref).startswith("訂單")


def test_key_enter_submits_and_stale_ref_is_not_found(driver, demo_url):
    driver.open(start(demo_url))
    ref = driver.locate(Cues(id="customer")).element.ref
    driver.input(ref, "C999")
    driver.click(ref)
    driver.key("Enter")
    driver.wait_ready(10)
    table = driver.read_table(driver.locate(Cues(id="result"), timeout=5).element.ref)
    assert table.rows == [] and table.total_rows == 0
    with pytest.raises(NotFound):
        driver.click(ref)                                # 換頁之後舊的 ref 失效
    assert driver.screen_box(ref) is None


def test_demo_script_runs_under_csp(driver, demo_url):
    driver.open(start(demo_url))
    driver.input(driver.locate(Cues(id="customer")).element.ref, "abc")
    driver.click(driver.locate(Cues(id="run")).element.ref)
    error = driver.page.locator("#customer-error")
    sync_api.expect(error).to_contain_text("C 加 3 位數字")


def test_download_saves_without_overwriting(driver, demo_url, tmp_path):
    go_result(driver, demo_url)
    export = driver.locate(Cues(id="export", label="匯出")).element.ref
    first = driver.download(export, tmp_path / "out", "訂單.csv")
    second = driver.download(export, tmp_path / "out", "訂單.csv")
    assert first.name == "訂單.csv" and second.name == "訂單 (2).csv"
    raw = first.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
    assert rows[0][0] == "訂單" and len(rows) == 31
    relative = driver.download(driver.locate(Cues(id="download-xlsx")).element.ref, "sub", "../x.xlsx")
    assert relative == tmp_path / "output" / "sub" / "_x.xlsx" and relative.stat().st_size > 0


def test_redesigned_page_found_by_label_with_drift(driver, demo_url):
    go_result(driver, demo_url, v2=True)
    assert "v=2" in driver.page.url
    with pytest.raises(NotFound):
        driver.locate(Cues(id="export"), timeout=0.3)
    match = driver.locate(Cues(id="export", label="匯出", role="button"))
    assert match.used == "label" and match.confidence < 1
    assert match.drift is not None and match.drift.id == "export-v2" and match.drift.label == "匯出"
    assert match.element.cues.id == "export-v2"


def test_watch_user_click_input_key_and_timeout(driver, demo_url):
    driver.open(start(demo_url))
    assert driver.watch_user(timeout=0.4) is None
    driver.page.evaluate("() => setTimeout(() => document.getElementById('date_from').click(), 200)")
    action = driver.watch_user(timeout=5)
    assert action.kind == "click" and action.element.cues.id == "date_from" and action.element.label == "日期起"
    assert action.element.ref and action.element.box
    driver.click(action.element.ref)                     # 錄到的 ref 可以直接操作
    driver.page.evaluate("""() => setTimeout(() => {
        const s = document.getElementById('status'); s.value = 'open';
        s.dispatchEvent(new Event('change', {bubbles: true})); }, 200)""")
    action = driver.watch_user(timeout=5)
    assert action.kind == "input" and action.element.cues.id == "status" and action.value == "未出貨"
    driver.page.evaluate("""() => setTimeout(() => document.getElementById('customer').dispatchEvent(
        new KeyboardEvent('keydown', {key: 's', ctrlKey: true, bubbles: true})), 200)""")
    action = driver.watch_user(timeout=5)
    assert action.kind == "key" and action.value == "Ctrl+S"
    # 沒在等的時候的點擊不會留到下一次
    driver.click(driver.locate(Cues(id="customer")).element.ref)
    assert driver.watch_user(timeout=0.3) is None


def test_watch_user_click_that_navigates_keeps_cues(driver, demo_url):
    go_result(driver, demo_url)
    driver.page.evaluate("() => setTimeout(() => document.getElementById('back').click(), 200)")
    action = driver.watch_user(timeout=5)
    assert action.kind == "click" and action.element.cues.id == "back" and action.element.label == "返回"
    assert action.element.context.url.endswith(("/demo/result", "/demo/01-result.html"))


def test_screen_box_window_box_highlight(driver, demo_url):
    driver.open(start(demo_url))
    window = driver.window_box()
    assert window and window[2] >= 400 and window[3] >= 300
    element = driver.locate(Cues(id="customer")).element
    box = driver.screen_box(element.ref)
    assert box == element.box
    assert window[0] <= box[0] < window[0] + window[2] and window[1] <= box[1] < window[1] + window[3]
    metrics = logic.Metrics.from_js(driver.page.evaluate("() => ({screenX, screenY, outerWidth, outerHeight, "
                                                         "innerWidth, innerHeight, dpr: devicePixelRatio})"))
    rect = driver.page.locator("#customer").bounding_box()
    assert box == logic.to_screen_box((rect["x"], rect["y"], rect["width"], rect["height"]), metrics)
    driver.highlight(element.ref)
    assert "solid" in driver.page.eval_on_selector("#customer", "el => el.style.outline")
    driver.highlight(element.ref, on=False)
    assert driver.page.eval_on_selector("#customer", "el => el.style.outline") == ""
    driver.move_window((0, 0, 1000, 700))                # headless 可能不支援，但不能丟錯


def test_screenshot_and_reset_opens_fresh_context(driver, demo_url, tmp_path):
    driver.open(start(demo_url))
    old_context = driver._context
    ref = driver.locate(Cues(id="customer")).element.ref
    driver.input(ref, "C123")
    shot = driver.screenshot(tmp_path / "runs" / "s1.png")
    assert shot.read_bytes().startswith(b"\x89PNG")
    driver.reset(start(demo_url))
    assert driver._context is not old_context and old_context.pages == []
    fresh = driver.locate(Cues(id="customer")).element
    assert fresh.value == "" and fresh.ref != ref
    with pytest.raises(NotFound):
        driver.read(ref)


def test_frame_context(driver, demo_url):
    driver.open(start(demo_url, "/framed"))
    match = driver.locate(Cues(id="customer"), Context(frame="#inner"), timeout=5)
    assert match.element.context.frame == "#inner"
    driver.input(match.element.ref, "C001")
    assert driver.read(match.element.ref) == "C001"
    assert driver.page.frame_locator("#inner").locator("#customer").input_value() == "C001"
    outer = driver.page.locator("#inner").bounding_box()
    assert match.element.box[1] > outer["y"]
    with pytest.raises(NotFound):
        driver.locate(Cues(id="customer"), timeout=0.2)    # 不在主頁面上


def test_open_rejects_bad_urls(driver):
    with pytest.raises(DriverError, match="http"):
        driver.open(Start(url="file:///etc/passwd"))
    with pytest.raises(DriverError):
        driver.open(Start(url="http://127.0.0.1:1/"))


def test_driver_launches_its_own_browser_in_worker_thread(demo_url):
    """正式用法：驅動自己開瀏覽器，所有呼叫在同一個工作執行緒；別的執行緒呼叫會被擋。"""
    result: dict = {}
    driver = WebDriver(headless=True)

    def work():
        try:
            driver.open(start(demo_url))
            result["ids"] = [e.cues.id for e in driver.scan()]
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    worker = threading.Thread(target=work)
    worker.start()
    worker.join(60)
    try:
        if isinstance(result.get("error"), DriverError) and "找不到" in str(result["error"]):
            pytest.skip("找不到 Edge 或 Chrome")
        assert "customer" in result.get("ids", []), result
        with pytest.raises(DriverError, match="同一個工作執行緒"):
            driver.scan()
    finally:
        closer = threading.Thread(target=driver.close)
        closer.start()
        closer.join(30)


def test_start_watch_intercept_blocks_navigation_and_works_in_iframe(driver, demo_url):
    driver.open(start(demo_url, "/demo/02-list.html"))
    driver.start_watch(intercept=True)
    driver.page.locator("a.open-doc").first.click()
    action = driver.watch_user(timeout=5)
    assert action is not None and action.kind == "click" and action.intercepted
    assert action.element is not None and action.element.label == "檢視" and action.element.ref
    assert driver.page.url.endswith("/demo/02-list.html")   # 點擊被攔下，頁面沒有換
    driver.stop_watch()
    driver.click(action.element.ref)                        # stop_watch 之後工具自己點才換頁
    driver.wait_ready(5)
    assert "/demo/02-detail.html" in driver.page.url

    # iframe（情境 7）裡的點擊也要攔得住
    driver.open(start(demo_url, "/demo/07-iframe.html"))
    driver.wait_ready(5)
    driver.start_watch(intercept=True)
    inner = driver.page.frame_locator("#work-frame")
    inner.locator("#inner-submit").click()
    action = driver.watch_user(timeout=5)
    assert action is not None and action.intercepted
    assert action.element is not None and action.element.context.frame == "#work-frame"
    assert inner.locator("#inner-result").is_hidden()
    driver.stop_watch()
    driver.click(action.element.ref)
    sync_api.expect(inner.locator("#inner-result")).to_be_visible()


def test_start_watch_record_keeps_queued_events(driver, demo_url):
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.start_watch(intercept=False)
    driver.page.evaluate("""() => {
        document.getElementById('date_from').click();
        const s = document.getElementById('status');
        s.value = 'open';
        s.dispatchEvent(new Event('change', {bubbles: true}));
        document.getElementById('customer').dispatchEvent(
            new KeyboardEvent('keydown', {key: 's', ctrlKey: true, bubbles: true}));
    }""")
    first = driver.watch_user(timeout=5)
    second = driver.watch_user(timeout=5)
    third = driver.watch_user(timeout=5)
    assert (first.kind, first.element.cues.id) == ("click", "date_from")
    assert (second.kind, second.element.cues.id, second.value) == ("input", "status", "未出貨")
    assert (third.kind, third.value) == ("key", "Ctrl+S")
    assert driver.watch_user(timeout=0.2) is None
    driver.stop_watch()
    driver.stop_watch()


def test_similar_on_list_v1_v2_and_varying_counts(driver, demo_url):
    driver.open(start(demo_url, "/demo/02-list.html"))
    first_link = driver.locate(Cues(css="#doc-list tbody tr:first-child a.doc-link")).element.ref
    by_text = driver.similar(first_link)
    assert [e.label for e in by_text] == [
        "客戶訂單彙總表", "月度庫存盤點單", "客戶對帳通知書", "供應商交貨明細", "品檢異常追蹤表",
    ]
    assert all(e.ref and e.box for e in by_text)

    first_view = driver.locate(Cues(css="#doc-list tbody tr:first-child a.open-doc")).element.ref
    by_col = driver.similar(first_view)                       # 每個都寫「檢視」→ 改用第一個不重複欄（doc-01…）
    assert [e.label for e in by_col] == ["doc-01", "doc-02", "doc-03", "doc-04", "doc-05"]

    driver.open(start(demo_url, "/demo/02-list.html?count=3"))
    first_three = driver.locate(Cues(css="#doc-list tbody tr:first-child a.open-doc")).element.ref
    assert len(driver.similar(first_three)) == 3

    driver.open(start(demo_url, "/demo/02-list.html?v=2"))
    first_v2 = driver.locate(Cues(css="#doc-list-v2 tbody tr:first-child a.action-v2")).element.ref
    v2_items = driver.similar(first_v2)
    assert [e.label for e in v2_items] == [
        "客戶訂單彙總表", "月度庫存盤點單", "客戶對帳通知書", "供應商交貨明細", "品檢異常追蹤表",
    ]


def test_back_and_page_signature(driver, demo_url):
    driver.open(start(demo_url, "/demo/02-list.html?count=3"))
    sig_list = driver.page_signature()
    assert sig_list["url"].endswith("/demo/02-list.html") and sig_list["title"]
    first_view = driver.locate(Cues(css="#doc-list tbody tr:first-child a.open-doc")).element.ref
    driver.click(first_view)
    driver.wait_ready(5)
    sig_detail = driver.page_signature()
    assert sig_detail["url"].endswith("/demo/02-detail.html") and sig_detail != sig_list
    driver.back()
    assert driver.page_signature() == sig_list
    again = driver.locate(Cues(css="#doc-list tbody tr:first-child a.open-doc")).element.ref
    assert len(driver.similar(again)) == 3


def test_table_slot_add_row_and_scroll_table(driver, demo_url):
    driver.open(start(demo_url, "/demo/09-keyin.html"))
    code_cues = Cues(label="料號")                        # 3 列同 label，靠 _locate_any 不會因 Ambiguous 失敗
    qty_cues = Cues(label="數量")
    for r in range(3):
        slot = driver.table_slot(code_cues, r)
        assert slot is not None
        driver.input(slot.ref, f"MAT-{r + 1}")
        qslot = driver.table_slot(qty_cues, r)
        assert qslot is not None
        driver.input(qslot.ref, str((r + 1) * 2))
    assert driver.table_slot(code_cues, 3) is None          # 預設 3 列用完

    driver.click(driver.locate(Cues(id="add-row")).element.ref)
    fourth = driver.table_slot(code_cues, 3)
    assert fourth is not None
    driver.input(fourth.ref, "MAT-4")
    driver.input(driver.table_slot(qty_cues, 3).ref, "8")
    driver.click(driver.locate(Cues(id="submit-keyin")).element.ref)
    sync_api.expect(driver.page.locator("#keyin-summary")).to_contain_text("已送出 4 筆明細，總數量 20")

    driver.open(start(demo_url, "/demo/09-keyin.html?rows=8&v=2"))
    before = driver.page.evaluate("() => document.getElementById('entry-scroll').scrollTop")
    assert before == 0
    driver.scroll_table(Cues(label="數量"), 3)
    after = driver.page.evaluate("() => document.getElementById('entry-scroll').scrollTop")
    assert after > 0

    driver.open(start(demo_url, "/demo/01-query.html"))
    with pytest.raises(DriverError, match="不在表格"):
        driver.table_slot(Cues(id="customer"), 0)


def test_locate_and_read_non_interactive_text_v1_and_v2(driver, demo_url):
    driver.open(start(demo_url, "/demo/10-source.html"))
    m1 = driver.locate(Cues(id="ref-code"))
    assert m1.used == "id" and driver.read(m1.element.ref) == "VR-20261217-042"

    driver.open(start(demo_url, "/demo/10-source.html?v=2"))
    m2 = driver.locate(Cues(id="ref-code", css=".copybox"))
    assert m2.used == "css"
    assert m2.drift is not None and m2.drift.id == "ref-code-v2"
    assert driver.read(m2.element.ref) == "VR-20261217-042"

