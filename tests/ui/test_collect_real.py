"""0.5.0 建立「網頁抓資料」：真的側邊欄＋真的服務＋真的引擎＋真的瀏覽器，走測試場的網頁。

使用者在目標網頁上的點擊由 real.click() 排隊，在引擎的工作執行緒上點（Playwright 只能在自己的執行緒用）。
"""
from __future__ import annotations

import queue
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import webrelay.server as server  # noqa: E402
from webrelay import model  # noqa: E402
from webrelay.drivers.browser import BrowserHost  # noqa: E402
from webrelay.drivers.web import WebDriver  # noqa: E402
from webrelay.engine import Engine  # noqa: E402
from webrelay.hub import Hub  # noqa: E402
from webrelay.model.folders import FlowFolderStore, HistoryStore  # noqa: E402
from webrelay.outputs import make_output  # noqa: E402
from webrelay.outputs.batch import write_batch_table, write_result_workbook  # noqa: E402
from webrelay.wiring import make_collector  # noqa: E402


class Real:
    def __init__(self, page, engine, base, tmp, clicks, folders):
        self.page, self.engine, self.base, self.tmp, self.clicks, self.folders = page, engine, base, tmp, clicks, folders

    def card(self, title):
        expect(self.page.locator(".c-card").get_by_role("heading", name=title)).to_be_visible(timeout=30_000)

    def press(self, name):
        self.page.locator(".answer-bar").get_by_role("button", name=name, exact=True).click()

    def click(self, css, asked):
        expect(self.page.locator(".chat-log")).to_contain_text(asked, timeout=30_000)
        self.clicks.put(css)


@pytest.fixture()
def real(tmp_path, monkeypatch, browser):
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS", "FLOWS"):
        monkeypatch.setattr(server.paths, name, tmp_path / name.lower())
    clicks: queue.Queue = queue.Queue()

    class Driver(WebDriver):
        def watch_user(self, timeout=300):
            if not clicks.empty():
                self.page.locator(clicks.get()).first.click()
            return super().watch_user(timeout)

        def next_step(self, timeout=0):
            if not clicks.empty():
                clicks.get()(self.page)
            return super().next_step(timeout)

    folders = FlowFolderStore(tmp_path / "flows", tmp_path / "state", tmp_path / "trash", tmp_path / "settings.json", tmp_path / "output")
    history = HistoryStore(tmp_path / "state")
    host = BrowserHost(root=tmp_path / "browser", headless=True)
    engine = Engine(None, lambda _system: Driver(output_dir=tmp_path / "output", headless=True, host=host), make_output(), tmp_path / "runs",
                    tmp_path / "output", host=host, collector=make_collector, folders=folders, history=history,
                    table_writer=write_batch_table, result_writer=write_result_workbook)
    store = model.FileStore(tmp_path / "old", tmp_path / "dictionary.json", tmp_path / "pending.json", tmp_path / "runs")
    server.configure(store, engine, Hub(engine, None), model, folders=folders, history=history)
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    context = browser.new_context(viewport={"width": 400, "height": 860}, device_scale_factor=2)
    problems: list[str] = []
    context.on("weberror", lambda error: problems.append(f"JavaScript 錯誤：{error.error}"))
    # 重新整理時，首頁先讀設定；有流程在進行時服務會回 409，舊流程也一樣
    context.on("console", lambda msg: problems.append(f"console：{msg.text}") if msg.type == "error" and "409" not in msg.text else None)
    page = context.new_page()
    page.goto(base)
    page.wait_for_selector("body[data-ready]")
    assert page.request.post(f"{base}/api/session", data={"kind": "collect"}, headers={"Origin": base}).ok
    yield Real(page, engine, base, tmp_path, clicks, folders)
    session = engine.current()
    if session is not None:
        session.stop()
        session.wait_until_ended(30)
    engine.shutdown()
    context.close()
    server.configure(None, None, None, None)
    httpd.shutdown()
    server._clients.clear()
    server._live.clear()
    assert not problems, "\n".join(problems)


def test_build_try_and_save(real, screens):
    page = real.page
    real.card("要抓的東西在哪裡？")
    page.get_by_label("網址", exact=True).fill(f"{real.base}/demo/02-list.html")
    real.press("下一步")
    real.press("不用，已經看到了")
    real.click("#doc-body a.doc-link", "請在網頁上點其中一筆")
    real.card("找到 5 筆，對嗎？")
    screens(page, "real-2-list-400")
    real.press("對")
    real.card("要哪幾筆？")
    page.get_by_role("radio", name="照條件").click()
    page.get_by_role("button", name="加一個條件").click()
    page.get_by_role("combobox", name="欄位").select_option("名稱")
    page.get_by_role("combobox", name="條件").select_option("starts_with")
    page.get_by_role("textbox", name="內容").fill("客戶")
    expect(page.get_by_role("radio", name="要做 2")).to_be_visible(timeout=10_000)
    screens(page, "real-3-pick-400")
    real.press("下一步")
    real.card("每一筆要做什麼？")
    page.get_by_role("button", name="其他…").click()
    page.get_by_role("button", name="先點進去").click()
    real.click("#doc-body a.doc-link", "請點要打開的連結")
    expect(page.get_by_role("button", name="「點進去」的其他選項")).to_be_visible(timeout=30_000)
    page.get_by_role("button", name="下載檔案", exact=True).click()
    real.click("#dl-pdf", "請在網頁上按你要下載的檔案")
    expect(page.get_by_role("button", name="「下載檔案」的其他選項")).to_be_visible(timeout=30_000)
    page.get_by_role("button", name="抓一個值", exact=True).click()
    real.click("#doc-meta", "請點你要抓的值")
    real.card("抓到這個值，這樣對嗎？")
    page.get_by_label("欄位名稱").fill("說明")
    screens(page, "real-4-value-400")
    real.press("對")
    expect(page.get_by_role("button", name="打開「抓「說明」」")).to_be_visible(timeout=30_000)
    screens(page, "real-4-actions-400")
    real.press("下一步")
    real.card("要交出什麼？")
    page.get_by_role("button", name="{名稱}", exact=True).click()
    expect(page.locator(".c-card")).to_contain_text("例如 檔案客戶訂單彙總表", timeout=10_000)
    screens(page, "real-5-output-400")
    real.press("先試做 2 筆")
    real.card("試做完成")
    screens(page, "real-6-trial-400")
    assert len(list(real.tmp.glob("output/試做/*/*.pdf"))) == 2
    # 回頭改前面的：試做重新跑，用新的條件
    page.get_by_role("button", name="修改「要哪幾筆」").click()
    real.card("要哪幾筆？")
    page.get_by_role("textbox", name="內容").fill("客戶對帳")
    real.press("下一步")
    expect(page.get_by_role("list", name="試做結果").get_by_role("listitem")).to_have_count(1, timeout=30_000)
    real.press("存起來")
    page.get_by_label("流程名稱").fill("客戶文件")
    page.locator(".answer-bar").get_by_role("button").last.click()
    expect(page.locator(".chat-log")).to_contain_text("存好了：「客戶文件」", timeout=30_000)
    assert [e.name for e in real.folders.scan()] == ["客戶文件"]


def test_reload_shows_the_same_conversation(real):
    page = real.page
    real.card("要抓的東西在哪裡？")
    page.get_by_label("網址", exact=True).fill(f"{real.base}/demo/02-list.html")
    real.press("下一步")
    real.press("不用，已經看到了")
    real.click("#doc-body a.doc-link", "請在網頁上點其中一筆")
    real.card("找到 5 筆，對嗎？")
    page.reload()
    page.wait_for_selector("body[data-ready]")
    real.card("找到 5 筆，對嗎？")
    real.press("對")
    real.card("要哪幾筆？")


def test_every_page_of_a_list(real, screens):
    page = real.page
    real.card("要抓的東西在哪裡？")
    page.get_by_label("網址", exact=True).fill(f"{real.base}/demo/03-paged.html")
    real.press("下一步")
    real.press("不用，已經看到了")
    real.click("#paged-body td:nth-child(2)", "請在網頁上點其中一筆")
    real.card("對嗎？")
    expect(page.get_by_label("這份清單有幾頁")).to_have_value("next")
    screens(page, "real-2-pages-400")
    real.press("對")
    real.card("要哪幾筆？")
    expect(page.locator(".chat-log")).to_contain_text("讀好了，共")
    screens(page, "real-3-pages-read-400")


def test_pasted_list(real, screens):
    page = real.page
    real.card("要抓的東西在哪裡？")
    page.get_by_role("radio", name="有一份代碼或網址清單").click()
    page.get_by_label("從 Excel 複製後貼在這裡").fill("代碼\n02-list\n03-paged")
    expect(page.locator(".c-card")).to_contain_text("讀到 2 筆", timeout=10_000)
    page.get_by_label("第 1 個例子的網址").fill(f"{real.base}/demo/02-list.html")
    page.get_by_label("第 2 個例子的網址").fill(f"{real.base}/demo/03-paged.html")
    expect(page.locator(".c-card")).to_contain_text("/demo/{代碼}.html", timeout=10_000)
    screens(page, "real-1-pasted-400")
    page.get_by_label("從 Excel 複製後貼在這裡").fill(f"{real.base}/demo/02-list.html\n{real.base}/demo/03-paged.html")
    expect(page.locator(".c-card")).to_contain_text("會打開這 1 個網站", timeout=10_000)
    screens(page, "real-1-hosts-400")
    real.press("下一步")
    real.card("每一筆要做什麼？")


def test_codes_typed_into_a_form(real, screens):
    """清單的代碼輸入網頁，結果另開視窗。"""
    page = real.page
    real.card("要抓的東西在哪裡？")
    page.get_by_role("radio", name="有一份代碼或網址清單").click()
    page.get_by_label("從 Excel 複製後貼在這裡").fill("代碼\n0050\n2330")
    page.get_by_role("radio", name="在網頁上輸入").click()
    page.get_by_label("網址", exact=True).fill(f"{real.base}/demo/22-form.html")
    expect(page.locator(".c-card")).to_contain_text("第 1／5 步", timeout=10_000)
    screens(page, "real-1-typed-400")
    real.press("下一步")
    real.card("請操作一次給我看")
    real.clicks.put(lambda web: web.locator("#prepare").click())
    real.clicks.put(lambda web: (web.locator("#code").click(), web.keyboard.type("0050")))
    expect(page.locator(".c-card")).to_contain_text("按「開啟查詢」", timeout=20_000)
    real.clicks.put(lambda web: web.locator("#query").click())
    expect(page.locator(".c-card")).to_contain_text("按「查詢」", timeout=20_000)
    screens(page, "real-2-recording-400")
    real.press("到了")
    expect(page.get_by_role("list", name="每一筆都做").get_by_role("listitem")).to_have_count(2, timeout=20_000)
    expect(page.get_by_label("「0050」下次從哪裡來")).to_have_value("col:代碼")
    screens(page, "real-2-steps-400")
    real.press("可以了")
    real.card("每一筆要做什麼？")


def test_stop_ends_it(real):
    real.card("要抓的東西在哪裡？")
    session = real.engine.current()
    assert real.page.request.post(f"{real.base}/api/session/control", data={"action": "stop"}, headers={"Origin": real.base}).ok
    session.wait_until_ended(30)
    expect(real.page.locator(".chat-log")).to_contain_text("已經停止")
