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

    @app.get("/persistent-password")
    def persistent_password():
        return '<input type="password"><button id="run">執行</button>'

    @app.get("/wrapped-done")
    def wrapped_done():
        return '<!doctype html><p id="done">DONE</p>'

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


def test_screenshot_and_reset_opens_fresh_page(driver, demo_url, tmp_path):
    driver.open(start(demo_url))
    old_context = driver._context
    old_page = driver.page
    old_page.evaluate("""() => {
        localStorage.setItem('remember', 'yes')
        sessionStorage.setItem('temporary', 'yes')
        document.cookie = 'test_session=demo'
    }""")
    ref = driver.locate(Cues(id="customer")).element.ref
    driver.input(ref, "C123")
    shot = driver.screenshot(tmp_path / "runs" / "s1.png")
    assert shot.read_bytes().startswith(b"\x89PNG")
    driver.reset(start(demo_url))
    assert driver._context is old_context and old_page.is_closed()
    assert driver.page.evaluate("localStorage.getItem('remember')") == "yes"
    assert driver.page.evaluate("sessionStorage.getItem('temporary')") is None
    assert "test_session=demo" in driver.page.evaluate("document.cookie")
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


_GROUPS = """<!doctype html><meta charset=utf-8><nav><ul class=menu><li class=item><a href=#>首頁</a></ul></nav>""" + "".join(
    f"""<div class="module"><h2>第 {w} 週</h2><ul class="items module-{w}00{w}">""" + "".join(
        f"""<li class="item student-view {kind} Attachment_{w}00{i}"><div class=row><span class=icon>圖</span>
        <a class=title href="#{w}-{i}">講義 {w}-{i}</a></div></li>"""
        for i, kind in enumerate(("attachment", "attachment", "quiz"), 1)) + "</ul></div>"
    for w in (1, 2, 3))


def test_similar_ignores_ids_in_class_names_and_finds_other_groups(driver, demo_url):
    """課程網站常見的寫法：每一列的 class 帶自己的編號，而且每一週是一個清單。"""
    driver.open(start(demo_url, "/demo/02-list.html"))
    driver.page.set_content(_GROUPS)
    ref = driver.locate(Cues(css=".module:nth-of-type(2) li:nth-of-type(2) a")).element.ref
    assert [e.label for e in driver.similar(ref)] == ["講義 2-1", "講義 2-2", "講義 2-3"]
    assert [e.label for e in driver.similar_page(ref)] == [f"講義 {w}-{i}" for w in (1, 2, 3) for i in (1, 2, 3)]

    driver.page.set_content("<ul>" + "".join(f"<li class='x{i}00{i}'><a href=#>第 {i} 個</a></li>" for i in (1, 2, 3)) + "</ul>")
    only = driver.locate(Cues(css="li:nth-of-type(1) a")).element.ref
    assert len(driver.similar(only)) == 3 and driver.similar_page(only) == []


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


# ---------- v0.3.1 效能量測與新分頁 ----------

def _descendant_browser_cpu() -> float:
    """回傳目前行程底下所有 Chromium 子行程的累積 CPU 秒數（Linux /proc）。"""
    import glob
    children: dict[int, list[int]] = {}
    comms: dict[int, str] = {}
    for status_path in glob.glob("/proc/[0-9]*/status"):
        try:
            pid = int(status_path.split("/")[2])
            ppid = -1
            name = ""
            with open(status_path, encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("Name:"):
                        name = line.split(":", 1)[1].strip().lower()
                    elif line.startswith("PPid:"):
                        ppid = int(line.split(":", 1)[1].strip())
                        break
            comms[pid] = name
            children.setdefault(ppid, []).append(pid)
        except (OSError, ValueError):
            continue
    stack = list(children.get(os.getpid(), []))
    desc: list[int] = []
    seen: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        desc.append(pid)
        stack.extend(children.get(pid, []))
    browser_pids = [p for p in desc if "chrom" in comms.get(p, "")]
    targets = browser_pids or desc
    clk = os.sysconf("SC_CLK_TCK")
    total = 0
    for pid in targets:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                raw = fh.read()
            rest = raw.rsplit(")", 1)[1].split()
            total += int(rest[11]) + int(rest[12])
        except (OSError, ValueError, IndexError):
            continue
    return total / clk


@pytest.mark.serial
def test_wait_ready_on_polling_page_and_dom_cap(driver, demo_url):
    import time
    driver.open(start(demo_url, "/demo/11-polling.html"))
    t0 = time.monotonic()
    driver.wait_ready(10)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.5, f"polling page wait_ready took {elapsed:.3f}s"

    # 持續每 100 ms 新增 DOM 節點時，達到 2 秒上限仍會正常返回不丟錯
    driver.page.evaluate("""() => {
        window.__churn = setInterval(() => {
            const s = document.createElement('span');
            s.textContent = '.';
            document.body.appendChild(s);
        }, 100);
    }""")
    t1 = time.monotonic()
    driver.wait_ready(10)
    cap_elapsed = time.monotonic() - t1
    driver.page.evaluate("() => clearInterval(window.__churn)")
    assert 1.8 <= cap_elapsed <= 3.5, f"DOM churn cap took {cap_elapsed:.3f}s"


@pytest.mark.serial
def test_locate_by_id_on_2000_rows_median_under_50ms(driver, demo_url):
    import statistics
    import time
    driver.open(start(demo_url, "/demo/12-long.html"))
    driver.wait_ready(10)
    cues = Cues(id="item-1500", label="項目 1500", text="項目 1500")
    samples = []
    for _ in range(9):
        t0 = time.monotonic()
        m = driver.locate(cues, timeout=5)
        samples.append((time.monotonic() - t0) * 1000)
        assert m.used == "id" and m.element.label == "項目 1500"
        assert driver._last_locate_full_scans == 0  # noqa: SLF001
    med = statistics.median(samples)
    assert med < 50.0, f"median locate by id = {med:.1f} ms ({samples})"


@pytest.mark.serial
def test_locate_missing_element_2000_rows_scan_cap_and_low_cpu(driver, demo_url):
    import sys
    import time
    driver.open(start(demo_url, "/demo/12-long.html"))
    driver.wait_ready(10)
    is_linux = sys.platform.startswith("linux")
    cpu0 = _descendant_browser_cpu() if is_linux else 0.0
    t0 = time.monotonic()
    with pytest.raises(NotFound):
        driver.locate(Cues(id="missing-id", label="不存在的項目"), timeout=10)
    elapsed = time.monotonic() - t0
    assert elapsed >= 9.5, f"missing locate returned too early: {elapsed:.2f}s"
    if is_linux:
        cpu_pct = ((_descendant_browser_cpu() - cpu0) / max(elapsed, 0.001)) * 100
        assert cpu_pct < 15.0, f"missing locate browser CPU = {cpu_pct:.1f}% (scans={driver._last_locate_full_scans})"  # noqa: SLF001

    # 持續 DOM 變動時也要守住頻率限制（3 秒內最多 2–3 次完整掃描；10 秒低 CPU 另於基準量測驗證）
    driver.page.evaluate("""() => {
        window.__churn2 = setInterval(() => {
            const s = document.createElement('span');
            s.textContent = 'x';
            document.body.appendChild(s);
        }, 400);
    }""")
    try:
        with pytest.raises(NotFound):
            driver.locate(Cues(id="still-missing", label="還是不存在"), timeout=3)
    finally:
        driver.page.evaluate("() => clearInterval(window.__churn2)")
    assert driver._last_locate_full_scans <= 3, f"churn scans = {driver._last_locate_full_scans}"  # noqa: SLF001


@pytest.mark.serial
def test_similar_2000_rows_fast_and_viewport_geometry_only(driver, demo_url):
    import time
    driver.open(start(demo_url, "/demo/12-long.html"))
    driver.wait_ready(10)
    first_link = driver.locate(Cues(id="item-0001", label="項目 0001")).element.ref
    t0 = time.monotonic()
    items = driver.similar(first_link)
    elapsed_ms = (time.monotonic() - t0) * 1000
    assert elapsed_ms < 300.0, f"similar(2000 rows) took {elapsed_ms:.1f} ms"
    assert len(items) == 2000
    assert items[0].label == "項目 0001" and items[-1].label == "項目 2000"
    assert items[0].box is not None
    assert items[-1].box is None
    assert items[0].cues.css == "#item-0001"

    first_action = driver.locate(Cues(css="#long-list tbody tr:first-child a.open-doc")).element.ref
    actions = driver.similar(first_action)
    assert len(actions) == 2000
    assert actions[0].label == "ITEM-0001" and actions[-1].label == "ITEM-2000"


def test_locate_stolen_id_not_clicked_and_falls_through(driver, demo_url):
    # 情況 A：原元素改了 id，舊 id 被別的按鈕搶走
    go_result(driver, demo_url)
    driver.page.evaluate("""() => {
        const real = document.getElementById('export');
        real.id = 'export-new';
        const other = document.createElement('button');
        other.id = 'export';
        other.type = 'button';
        other.textContent = '刪除';
        real.parentElement.insertBefore(other, real);
    }""")
    cues = Cues(id="export", label="匯出", text="匯出", css="#export")
    m = driver.locate(cues, timeout=2)
    assert m.element.cues.id == "export-new"
    assert m.used == "label" and m.confidence < 1
    assert m.drift is not None and m.drift.id == "export-new"

    # 情況 B：舊 id 被搶走，原元素已經消失
    driver.page.evaluate("() => document.getElementById('export-new').remove()")
    with pytest.raises(NotFound):
        driver.locate(cues, timeout=0.4)

    # 情況 B2：只有 css（沒有 id）被另一按鈕搶走且文字不符，不得誤點
    with pytest.raises(NotFound):
        driver.locate(Cues(css="#export", label="匯出", text="匯出"), timeout=0.4)

    # 情況 B3：CSS 捷徑指向 role 不符的元素時，應退回完整掃描，不會直接誤點 wrong-link
    driver.page.evaluate("""() => {
        const wrong = document.createElement('a');
        wrong.id = 'wrong-link';
        wrong.href = '#';
        wrong.textContent = '確認送出';
        const right = document.createElement('button');
        right.id = 'right-btn';
        right.type = 'button';
        right.textContent = '確認送出';
        document.body.append(wrong, right);
    }""")
    with pytest.raises(Ambiguous):
        driver.locate(Cues(id="old-send", label="確認送出", role="button", css="#wrong-link"), timeout=0.4)
    m_role = driver.locate(
        Cues(id="old-send", label="確認送出", role="button", type="button", css="#wrong-link"), timeout=2)
    assert m_role.element.cues.id == "right-btn"

    # 情況 C：輸入框只有 label（沒有 text）
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const real = document.getElementById('customer');
        real.id = 'customer-new';
        const lbl = document.querySelector('label[for="customer"]');
        if (lbl) lbl.setAttribute('for', 'customer-new');
        const other = document.createElement('input');
        other.id = 'customer';
        other.type = 'text';
        other.setAttribute('aria-label', '金額');
        real.parentElement.insertBefore(other, real);
    }""")
    m_in = driver.locate(Cues(id="customer", label="客戶", css="#customer"), timeout=2)
    assert m_in.element.cues.id == "customer-new"
    assert m_in.used == "label" and m_in.drift is not None and m_in.drift.id == "customer-new"


def test_redesigned_2000_row_page_v2_drift(driver, demo_url):
    driver.open(start(demo_url, "/demo/12-long.html?v=2"))
    driver.wait_ready(10)
    m = driver.locate(Cues(id="target-btn", label="匯出清單", role="button", text="匯出清單", css="#target-btn"))
    assert m.used == "label" and m.confidence < 1
    assert m.element.cues.id == "target-btn-v2"
    assert m.drift is not None and m.drift.id == "target-btn-v2"


def test_click_instant_scroll_on_smooth_page_and_overlay_fallback(driver, demo_url):
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        document.documentElement.style.scrollBehavior = 'smooth';
        const spacer = document.createElement('div');
        spacer.style.height = '2400px';
        const btn = document.createElement('button');
        btn.id = 'far-btn';
        btn.type = 'button';
        btn.textContent = '遠處按鈕';
        btn.addEventListener('click', () => { window.__farClicked = true; });
        document.body.append(spacer, btn);
    }""")
    ref = driver.locate(Cues(id="far-btn", label="遠處按鈕")).element.ref
    driver.click(ref)
    assert driver.page.evaluate("() => !!window.__farClicked")

    # 加上短暫遮罩驗證 elementFromPoint fallback 到 Playwright click 仍能點擊
    driver.page.evaluate("""() => {
        window.__farClicked = false;
        const ov = document.createElement('div');
        ov.id = 'temp-ov';
        ov.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,0.01);';
        document.body.appendChild(ov);
        setTimeout(() => ov.remove(), 120);
    }""")
    driver.click(ref)
    assert driver.page.evaluate("() => !!window.__farClicked")


def test_close_popup_immediate_and_late_newtab(driver, demo_url):
    driver.open(start(demo_url, "/demo/13-newtab-list.html"))
    driver.wait_ready(10)
    assert len(driver._context.pages) == 1  # noqa: SLF001

    first_view = driver.locate(Cues(css="#doc-list tbody tr:nth-child(1) a.open-doc")).element.ref
    driver.click(first_view)
    dl = driver.locate(Cues(id="dl-pdf", label="下載 PDF"), timeout=5)
    assert "02-detail.html" in driver.page.url and dl.element.label == "下載 PDF"
    assert driver.close_popup() is True
    assert len([p for p in driver._context.pages if not p.is_closed()]) == 1  # noqa: SLF001
    assert "13-newtab-list.html" in driver.page.url
    assert driver.close_popup() is False

    # 第 3 筆會延遲 1.5 秒才 window.open 開新分頁
    third_view = driver.locate(Cues(css="#doc-list tbody tr:nth-child(3) a.open-doc")).element.ref
    assert driver.act(third_view).kind == "none"
    dl3 = driver.locate(Cues(id="dl-pdf", label="下載 PDF"), timeout=5)
    assert "doc-03" in driver.page.url and dl3.element.label == "下載 PDF"
    assert driver.close_popup() is True
    assert len([p for p in driver._context.pages if not p.is_closed()]) == 1  # noqa: SLF001
    assert "13-newtab-list.html" in driver.page.url


# ---------- v0.3.1 PR #15 驗收修正迴歸測試 ----------

def test_locate_changing_text_elements_and_button_count(driver, demo_url):
    """PR #15 必修 #1：純文字與數字會變的按鈕在最後一層仍找得到，但被搶走的 id／改標籤的欄位／改 tag 的元素仍要拒絕。"""
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const box = document.createElement('div');
        box.innerHTML = [
            '<p id="amt">222</p>',
            '<p class="amt-only">222</p>',
            '<button id="inbox" type="button">待審核 (222)</button>',
            '<button id="stolen-btn" type="button">刪除</button>',
            '<input id="stolen-in" type="text" aria-label="金額">',
            '<div id="changed-tag">222</div>',
        ].join('');
        document.body.appendChild(box);
    }""")
    m_amt = driver.locate(Cues(id="amt", type="p", text="111", css="#amt"), timeout=1)
    assert m_amt.used == "id" and m_amt.confidence == 1.0 and m_amt.drift is None
    assert driver.read(m_amt.element.ref) == "222"

    m_css = driver.locate(Cues(css=".amt-only", type="p", text="111"), timeout=1)
    assert m_css.used == "css" and m_css.confidence == 0.7 and m_css.drift is None
    assert driver.read(m_css.element.ref) == "222"

    m_inbox = driver.locate(
        Cues(id="inbox", label="待審核 (111)", type="button", role="button", text="待審核 (111)", css="#inbox"),
        timeout=1,
    )
    assert m_inbox.used == "id" and m_inbox.confidence == 1.0 and m_inbox.drift is None

    with pytest.raises(NotFound):
        driver.locate(
            Cues(id="stolen-btn", label="匯出", type="button", role="button", text="匯出", css="#stolen-btn"),
            timeout=0.3,
        )
    with pytest.raises(NotFound):
        driver.locate(
            Cues(id="stolen-in", label="部門", type="input", role="textbox", css="#stolen-in"),
            timeout=0.3,
        )
    with pytest.raises(NotFound):
        driver.locate(
            Cues(id="changed-tag", type="p", text="111", css="#changed-tag"),
            timeout=0.3,
        )


@pytest.mark.serial
def test_locate_no_timeout_stall_on_animation_text_change_race_and_chunks(driver, demo_url):
    """PR #15 必修 #2：動畫持續變 style、characterData 改字、競態出現、分段長出且 id 改版，都不能白等到逾時。"""
    import time

    # a. 每 100 ms 改 style，按鈕 1 秒後出現
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        window.__animTimer = setInterval(() => {
            document.body.style.opacity = document.body.style.opacity === '0.99' ? '1' : '0.99';
        }, 100);
        setTimeout(() => {
            const b = document.createElement('button');
            b.id = 'anim-btn';
            b.type = 'button';
            b.textContent = '動畫按鈕';
            document.body.appendChild(b);
        }, 1000);
    }""")
    try:
        t0 = time.monotonic()
        m_a = driver.locate(Cues(id="anim-btn"), timeout=6)
        elapsed_a = time.monotonic() - t0
    finally:
        driver.page.evaluate("() => clearInterval(window.__animTimer)")
    assert m_a.element.cues.id == "anim-btn"
    assert elapsed_a < 3.0, f"case a took {elapsed_a:.2f}s"

    # b. 1 秒後以 firstChild.nodeValue 改變按鈕文字（characterData）
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const b = document.createElement('button');
        b.id = 'mut-txt';
        b.type = 'button';
        b.textContent = '處理中';
        document.body.appendChild(b);
        setTimeout(() => {
            document.getElementById('mut-txt').firstChild.nodeValue = '下載';
        }, 1000);
    }""")
    t0 = time.monotonic()
    m_b = driver.locate(Cues(label="下載"), timeout=6)
    elapsed_b = time.monotonic() - t0
    assert m_b.element.cues.id == "mut-txt"
    assert elapsed_b < 3.0, f"case b took {elapsed_b:.2f}s"

    # c. 元素在第一次掃描期間出現（2,000 列 10× 耗時冷卻後即找到，不等到 12 s 逾時）
    driver.open(start(demo_url, "/demo/12-long.html"))
    driver.wait_ready(10)
    driver.page.evaluate("""() => {
        setTimeout(() => {
            const b = document.createElement('button');
            b.id = 'race-btn';
            b.type = 'button';
            b.textContent = '競態按鈕';
            document.body.appendChild(b);
        }, 40);
    }""")
    t0 = time.monotonic()
    m_c = driver.locate(Cues(label="競態按鈕"), timeout=12)
    elapsed_c = time.monotonic() - t0
    assert m_c.element.cues.id == "race-btn"
    assert elapsed_c < 9.0, f"case c (2000 rows) took {elapsed_c:.2f}s"

    # c2. 一般頁面競態出現時應在 1.5 秒內找到
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        setTimeout(() => {
            const b = document.createElement('button');
            b.id = 'race-fast';
            b.type = 'button';
            b.textContent = '快速競態';
            document.body.appendChild(b);
        }, 20);
    }""")
    t0 = time.monotonic()
    m_c2 = driver.locate(Cues(label="快速競態"), timeout=6)
    elapsed_c2 = time.monotonic() - t0
    assert m_c2.element.cues.id == "race-fast"
    assert elapsed_c2 < 1.5, f"case c2 (fast page) took {elapsed_c2:.2f}s"

    # d. 每 0.6 秒長出一段，共 4 次，目標在最後一段且 id 已改版
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        for (let i = 1; i <= 3; i++) {
            setTimeout(() => {
                const d = document.createElement('div');
                d.className = 'chunk';
                d.textContent = 'chunk ' + i;
                document.body.appendChild(d);
            }, i * 600);
        }
        setTimeout(() => {
            const b = document.createElement('button');
            b.id = 'chunk-target-v2';
            b.type = 'button';
            b.textContent = '最後一段按鈕';
            document.body.appendChild(b);
        }, 2400);
    }""")
    t0 = time.monotonic()
    m_d = driver.locate(Cues(id="chunk-target-v1", label="最後一段按鈕"), timeout=6)
    elapsed_d = time.monotonic() - t0
    assert m_d.element.cues.id == "chunk-target-v2"
    assert m_d.drift is not None and m_d.drift.id == "chunk-target-v2"
    assert elapsed_d < 4.5, f"case d took {elapsed_d:.2f}s"


def test_click_wrapped_link_and_moving_button(driver, demo_url):
    """PR #15 必修 #3：折行連結不可點到父元素；連續兩幀移動中的元素要退回 Playwright click。"""
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const div = document.createElement('div');
        div.innerHTML = '<div style="width:200px;font:16px/24px monospace">12345678901234567 <a id="w" href="/wrapped-done">ab cdef</a></div>';
        document.body.appendChild(div);
    }""")
    ref = driver.locate(Cues(id="w")).element.ref
    driver.click(ref)
    driver.wait_ready(5)
    assert driver.page.url.endswith("/wrapped-done")

    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const b = document.createElement('button');
        b.id = 'moving-btn';
        b.type = 'button';
        b.textContent = '移動中';
        b.style.cssText = 'position:fixed;left:20px;top:20px;z-index:1000;';
        b.addEventListener('click', () => { window.__movedClicked = true; });
        document.body.appendChild(b);
        let x = 20;
        const start = performance.now();
        const step = () => {
            if (performance.now() - start > 200) return;
            x += 4;
            b.style.left = x + 'px';
            requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    }""")
    moving_ref = driver.locate(Cues(id="moving-btn")).element.ref
    driver.click(moving_ref)
    assert driver.page.evaluate("() => !!window.__movedClicked")


def test_start_watch_captures_first_click_immediately_after_navigation(driver, demo_url):
    """PR #15 應修 #4：start_watch 換頁後立刻點擊新頁元素，不能漏掉第一下。"""
    driver.open(start(demo_url, "/demo/02-list.html"))
    driver.start_watch(intercept=False)
    driver.page.locator("a.open-doc").first.click()
    driver.page.wait_for_url("**/02-detail.html**")
    driver.page.locator("#back-list").click()
    first = driver.watch_user(timeout=3)
    second = driver.watch_user(timeout=3)
    driver.stop_watch()
    assert first is not None and first.kind == "click"
    assert second is not None and second.kind == "click"
    assert second.element is not None and second.element.cues.id == "back-list"


def test_highlight_scrolls_element_inside_inner_scroll_container(driver, demo_url):
    """PR #15 應修 #5：highlight 對內層 overflow:auto 容器裡看不見的元素也要捲到看得到。"""
    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const box = document.createElement('div');
        box.id = 'inner-scroll';
        box.style.cssText = 'position:fixed;top:0;left:0;width:300px;height:100px;overflow:auto;background:#fff;z-index:9999';
        box.innerHTML = '<div style="height:400px"></div><button id="deep-btn" type="button">深層按鈕</button>';
        document.body.appendChild(box);
    }""")
    ref = driver.locate(Cues(id="deep-btn")).element.ref
    assert driver.page.evaluate("() => document.getElementById('inner-scroll').scrollTop") == 0
    driver.highlight(ref, on=True)
    info = driver.page.evaluate("""() => {
        const c = document.getElementById('inner-scroll');
        const b = document.getElementById('deep-btn');
        const cr = c.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return { scrollTop: c.scrollTop, cTop: cr.top, cBottom: cr.bottom, bTop: br.top, bBottom: br.bottom };
    }""")
    assert info["scrollTop"] > 0
    assert info["bTop"] >= info["cTop"] - 1 and info["bBottom"] <= info["cBottom"] + 1


def test_close_popup_closes_multiple_tabs_from_single_click(driver, demo_url):
    """PR #15 應修 #6：一次點擊開兩個分頁時，close_popup 要一併關掉並回到原分頁。"""
    import time

    driver.open(start(demo_url, "/demo/01-query.html"))
    driver.page.evaluate("""() => {
        const b = document.createElement('button');
        b.id = 'open-two';
        b.type = 'button';
        b.textContent = '開兩個分頁';
        b.addEventListener('click', () => {
            window.open('/demo/02-detail.html?id=doc-01', '_blank');
            window.open('/demo/02-detail.html?id=doc-02', '_blank');
        });
        document.body.appendChild(b);
    }""")
    ref = driver.locate(Cues(id="open-two")).element.ref
    driver.click(ref)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        open_pages = [p for p in driver._context.pages if not p.is_closed()]  # noqa: SLF001
        if len(open_pages) >= 3:
            break
        driver.page.wait_for_timeout(50)
    assert len([p for p in driver._context.pages if not p.is_closed()]) == 3  # noqa: SLF001
    assert driver.close_popup() is True
    assert len([p for p in driver._context.pages if not p.is_closed()]) == 1  # noqa: SLF001
    assert "01-query.html" in driver.page.url
    assert driver.close_popup() is False


@pytest.mark.parametrize("target", ["first", "second"])
def test_locate_across_delayed_siblings(driver, demo_url, target):
    driver.open(start(demo_url))
    driver.page.evaluate("""() => {
        const btn = document.createElement('button');
        btn.id = 'siblings';
        btn.textContent = '開啟';
        btn.onclick = () => {
            window.open('/wrapped-done?first');
            setTimeout(() => window.open('/wrapped-done?second'), 140);
        };
        document.body.prepend(btn);
    }""")
    driver._context.add_init_script("""window.addEventListener('DOMContentLoaded', () => {
        if (!location.search) return;
        setTimeout(() => {
            const btn = document.createElement('button');
            btn.id = location.search.slice(1);
            btn.textContent = btn.id;
            document.body.append(btn);
        }, 350);
    });""")
    driver.act(driver.locate(Cues(id="siblings")).element.ref)
    assert driver.locate(Cues(id=target), timeout=4).element.ref
    assert driver.page.url.endswith("?" + target)
    assert driver.close_popup()


def test_import_cookie_scope_in_chrome(shared_browser, tmp_path):
    from webrelay.drivers.browser import BrowserHost
    host = BrowserHost(root=tmp_path, browser=shared_browser)
    try:
        host.connect()
        host.context.route("**/*", lambda route: route.fulfill(body="ok", content_type="text/html"))
        raw = b".one.test\tTRUE\t/\tTRUE\t0\ta\t1\n.other.test\tTRUE\t/\tTRUE\t0\tb\t2"
        preview = host.login_import.inspect(host, raw)
        host.login_import.apply(host, preview["token"], ["one.test"])
        page = host.context.new_page()
        for domain, expected in [("www.one.test", "a=1"), ("app.one.test", "a=1"), ("other.test", "")]:
            page.goto("https://" + domain + "/")
            assert page.evaluate("document.cookie") == expected
    finally:
        host.close()


def test_persistent_password_across_rows_and_expired_login(driver, demo_url):
    from unittest.mock import Mock
    from webrelay.engine.actions import ActionsMixin

    actions = ActionsMixin()
    actions.driver = driver
    actions.flow = Mock(start=start(demo_url, "/persistent-password"))
    actions.overrides = {}
    actions.element_of = Mock(return_value=Mock(cues=Cues(id="run"), context=None))
    actions.choose = Mock(return_value="continue")
    actions.open_start()
    for row in range(4):
        if row:
            actions.reset_start(actions.flow.start)
        driver.click(actions.locate("run", timeout=1).element.ref)
        driver.step_finished()
    assert actions.choose.call_count == 1

    # 同一列第一步找不到按鈕，登入後繼續原步驟。
    actions.reset_start(actions.flow.start)
    driver.page.locator("#run").evaluate("button => button.remove()")

    def login(*args):
        driver.page.reload()
        return "continue"

    actions.choose.side_effect = login
    assert actions.locate("run", timeout=.3).element.ref
    assert actions.choose.call_count == 2


@pytest.mark.parametrize("sibling", [False, True])
def test_self_closing_popup_returns_to_opener(driver, demo_url, sibling):
    driver.open(start(demo_url))
    opener = driver.page
    opener.evaluate("""sibling => {
        const button = document.createElement('button');
        button.id = 'process';
        button.textContent = '處理';
        button.onclick = () => {
            if (sibling) window.open('/wrapped-done?other');
            const popup = window.open('/wrapped-done');
            setTimeout(() => popup.close(), 700);
            setTimeout(() => button.id = 'ready', 1800);
        };
        document.body.prepend(button);
    }""", sibling)
    driver.act(driver.locate(Cues(id="process")).element.ref)
    assert driver.page != opener
    assert driver.locate(Cues(id="ready"), timeout=4).element.ref
    assert driver.page == opener


def test_late_tab_opened_from_popup_is_found(driver, demo_url):
    driver.open(start(demo_url))
    driver.page.evaluate("""() => {
        const button = document.createElement('button');
        button.id = 'detail';
        button.textContent = '明細';
        button.onclick = () => window.open('/persistent-password');
        document.body.prepend(button);
    }""")
    driver.act(driver.locate(Cues(id="detail")).element.ref)
    run = driver.locate(Cues(id="run"))
    popup = driver.page
    popup.evaluate("() => { document.getElementById('run').onclick = "
                   "() => setTimeout(() => window.open('/wrapped-done'), 1200); }")
    driver.act(run.element.ref)
    assert driver.locate(Cues(id="done"), timeout=4).element.ref
    assert driver.page != popup and driver.page.url.endswith("/wrapped-done")


def test_last_page_closes_during_locate(driver, demo_url):
    driver.open(start(demo_url))
    page = driver.page
    page.once("console", lambda _: page.close())
    page.evaluate("() => { setTimeout(() => console.log('close'), 300); }")
    with pytest.raises(DriverError, match="瀏覽器.*已經關閉"):
        driver.locate(Cues(id="missing"), timeout=2)
