"""v0.5.0 PR 3：WebCollectDriver、推論清單、分頁／延遲／虛擬清單（A3）、iframe、Shadow DOM 與 AJAX（A16b）。"""
from __future__ import annotations

import threading
import time

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="需要 playwright")

import webrelay.server as server
from webrelay.contracts.batch import FieldSpec, Item, ItemsSpec, MoreSpec, OpenAction
from webrelay.contracts.driver import DriverError
from webrelay.contracts.model import Start
from webrelay.drivers.browser import BrowserHost
from webrelay.drivers.web import WebDriver
from webrelay.drivers.web_collect import WebCollectDriver, _guess_field_type


@pytest.fixture(scope="module")
def demo_url():
    from werkzeug.serving import make_server

    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture()
def collector(tmp_path):
    host = BrowserHost(headless=True, root=tmp_path / "browser")
    driver = WebDriver(output_dir=tmp_path / "out", headless=True, host=host)
    col = WebCollectDriver(driver)
    yield col
    col.close()
    host.close()


def test_guess_field_type_80_percent_and_leading_zero():
    assert _guess_field_type(["00123", "00124", "00125"]) == "text"
    assert _guess_field_type(["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "無"]) == "date"
    assert _guess_field_type(["100", "200.5", "300", "400", "N/A"]) == "number"
    assert _guess_field_type(["100", "200", "abc", "def", "ghi"]) == "text"


def test_infer_row_19_rowspan_totals_hidden_nested(collector, demo_url):
    collector.open_url(f"{demo_url}/demo/19-rowspan-totals.html")
    inferred = collector.infer_row(["#complex-body > tr:first-child td:nth-of-type(2)"])
    assert "complex-table" in inferred.row
    assert ":nth-of-type" not in inferred.row.split(">")[-1]
    assert inferred.count == 3, inferred.sample_rows
    spec = ItemsSpec(from_kind="page", row=inferred.row, fields=inferred.fields)
    rows = [r for b in collector.collect(spec) for r in b.rows]
    assert len(rows) == 3
    # rowspan 部門值向下補齊
    assert [r["部門"] for r in rows] == ["財務部", "財務部", "人資部"]
    assert [r["項目"] for r in rows] == ["辦公用品", "影印費", "教育訓練"]
    # 金額自動推論為 number
    assert inferred.fields["金額"].type == "number"


def test_infer_row_two_examples_override(collector, demo_url):
    collector.open_url(f"{demo_url}/demo/02-list.html")
    inferred = collector.infer_row([
        "#doc-body > tr:nth-of-type(1) td:first-child",
        "#doc-body > tr:nth-of-type(2) td:first-child",
    ])
    assert inferred.count >= 5
    assert "doc-list" in inferred.row


def test_a3_paged_lazy_and_virtual_1000(collector, demo_url):
    # 1. 分頁（03-paged.html，25 筆分 3 頁）
    collector.open_url(f"{demo_url}/demo/03-paged.html")
    inferred = collector.infer_row(["table tbody tr td"])
    key_col = next(iter(inferred.fields))
    spec_paged = ItemsSpec(
        from_kind="page",
        row=inferred.row,
        fields=inferred.fields,
        more=MoreSpec(next="#next-page, a.next, button.next", max_pages=10),
        key=[key_col],
    )
    # 取得實際的下一頁按鈕選擇器
    next_sel = collector.page.evaluate(
        "() => { const b = Array.from(document.querySelectorAll('a,button')).find(e => e.textContent.includes('下一頁')); return b ? (b.id ? '#' + b.id : 'button') : ''; }"
    )
    spec_paged.more = MoreSpec(next=next_sel, max_pages=10)
    paged_rows = [r for b in collector.collect(spec_paged) for r in b.rows]
    assert len(paged_rows) == 25, f"got {len(paged_rows)}"
    assert len({r[key_col] for r in paged_rows}) == 25

    # 2. 延遲載入（14-lazy.html，60 筆）
    collector.open_url(f"{demo_url}/demo/14-lazy.html")
    lazy_spec = ItemsSpec(
        from_kind="page",
        row="#lazy-list > li.lazy-item",
        fields={"code": FieldSpec(css=".code"), "title": FieldSpec(css=".title")},
        more=MoreSpec(scroll=True, max_items=200),
        key=["code"],
    )
    lazy_rows = [r for b in collector.collect(lazy_spec) for r in b.rows]
    assert len(lazy_rows) == 60
    assert len({r["code"] for r in lazy_rows}) == 60

    # 3. 虛擬化清單（15-virtual.html，1000 筆）
    collector.open_url(f"{demo_url}/demo/15-virtual.html?count=1000")
    virt_spec = ItemsSpec(
        from_kind="page",
        row="#v-window > div.v-row",
        fields={"code": FieldSpec(css=".code"), "name": FieldSpec(css=".name")},
        more=MoreSpec(scroll=True, max_items=2000),
        key=["code"],
    )
    virt_rows = [r for b in collector.collect(virt_spec) for r in b.rows]
    assert len(virt_rows) == 1000, f"got {len(virt_rows)}"
    assert len({r["code"] for r in virt_rows}) == 1000


def test_iframe_and_shadow_dom(collector, demo_url):
    # 同網域 iframe（07-iframe.html）
    collector.open_url(f"{demo_url}/demo/07-iframe.html")
    frame_sel = collector.page.evaluate("() => document.querySelector('iframe')?.id ? '#' + document.querySelector('iframe').id : 'iframe'")
    frame = collector._target_frame(collector.page, frame_sel)
    assert frame != collector.page.main_frame

    # open shadow root 可讀；closed shadow root 給明確中文訊息
    collector.page.set_content('<div id="open-host"></div><my-closed-widget id="closed-host"></my-closed-widget>')
    collector.page.evaluate("""() => {
      const open = document.getElementById('open-host').attachShadow({mode: 'open'});
      open.innerHTML = '<ul class="s-list"><li>A</li><li>B</li></ul>';
      const closed = document.getElementById('closed-host').attachShadow({mode: 'closed'});
      closed.innerHTML = '<p>secret</p>';
    }""")
    spec = ItemsSpec(from_kind="page", row="ul.s-list > li", fields={"txt": FieldSpec(css="")})
    rows = [r for b in collector.collect(spec) for r in b.rows]
    assert [r["txt"] for r in rows] == ["A", "B"]
    with pytest.raises(DriverError, match="Shadow DOM"):
        collector.infer_row(["#closed-host"])


@pytest.mark.serial
def test_collect_2000_rows_under_300ms(collector, demo_url):
    collector.open_url(f"{demo_url}/demo/12-long.html")
    inferred = collector.infer_row(["#item-0003"])
    spec = ItemsSpec(from_kind="page", row=inferred.row, fields=inferred.fields)
    # 暖機一次後量測中位數
    list(collector.collect(spec))
    t0 = time.perf_counter()
    rows = [r for b in collector.collect(spec) for r in b.rows]
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert len(rows) == 2000
    assert elapsed_ms <= 300, f"collect 2000 rows took {elapsed_ms:.1f} ms"


def test_a16b_ajax_list_change_wait(collector, demo_url):
    collector.open_url(f"{demo_url}/demo/20-ajax-search.html")
    spec = ItemsSpec(
        from_kind="page",
        row="#ajax-body > tr",
        fields={"id": FieldSpec(css="td:nth-of-type(1)"), "name": FieldSpec(css="td:nth-of-type(2)")},
        key=["id"],
    )
    snap1 = collector.list_snapshot(spec)
    collector.page.click("#q-btn")
    changed = collector.wait_list_change(spec, snap1, quiet_ms=300, timeout_s=5.0)
    assert changed is True
    rows = [r for b in collector.collect(spec) for r in b.rows]
    assert [r["id"] for r in rows] == ["NEW-1", "NEW-2", "NEW-3"]

    # 搜尋結果完全相同：等待後回傳 False，不拋例外
    snap2 = collector.list_snapshot(spec)
    collector.page.fill("#q-input", "same")
    collector.page.click("#q-btn")
    same_changed = collector.wait_list_change(spec, snap2, quiet_ms=300, timeout_s=2.0)
    assert same_changed is False


def test_demo_flaky_429_endpoint(demo_url, collector, tmp_path):
    collector.open_url(f"{demo_url}/demo/02-list.html")
    collector.page.request.post(f"{demo_url}/demo/api/flaky-429-reset")
    r1 = collector.fetch_url(f"{demo_url}/demo/api/flaky-429/item1?fails=1&retry_after=1", tmp_path / "a.pdf")
    assert not r1.ok and r1.status == 429 and r1.retry_after == 1.0
    r2 = collector.fetch_url(f"{demo_url}/demo/api/flaky-429/item1?fails=1&retry_after=1", tmp_path / "a.pdf")
    assert r2.ok and r2.status == 200 and r2.size > 0
    assert (tmp_path / "a.pdf").is_file()


def test_cjk_totals_and_row_scoped_read(collector, demo_url):
    collector.open_url(f"{demo_url}/demo/02-list.html")
    collector.page.set_content("""
      <table id="t"><tbody>
        <tr><td class="name">合計表說明</td><td class="val">10</td></tr>
        <tr><td class="name">項目一</td><td class="val">20</td></tr>
        <tr><td class="name">項目二</td><td class="val">30</td></tr>
        <tr><td class="name">合計</td><td class="val">60</td></tr>
        <tr><td class="name">合計 100</td><td class="val">100</td></tr>
        <tr><td class="name">總計：</td><td class="val">160</td></tr>
      </tbody></table>
    """)
    spec = ItemsSpec(
        from_kind="page",
        row="#t tbody tr",
        fields={"name": FieldSpec(css=".name"), "val": FieldSpec(css=".val")},
    )
    rows = [r for b in collector.collect(spec) for r in b.rows]
    assert [r["name"] for r in rows] == ["合計表說明", "項目一", "項目二"]

    # Major #1：read_fields 在 on_detail=False 時必須依 item.row_ref 讀各自那一列
    r0 = collector.read_fields({"val": FieldSpec(css=".val")}, on_detail=False, item=Item(0, row_ref=0))
    r1 = collector.read_fields({"val": FieldSpec(css=".val")}, on_detail=False, item=Item(1, row_ref=1))
    r2 = collector.read_fields({"val": FieldSpec(css=".val")}, on_detail=False, item=Item(2, row_ref=2))
    assert [r0["val"], r1["val"], r2["val"]] == ["10", "20", "30"]


def test_open_item_same_page_new_tab_and_then_none(collector, demo_url):
    # same-page click via action.css 不應再丟出 TimeoutError
    collector.open_url(f"{demo_url}/demo/02-list.html")
    spec = ItemsSpec(from_kind="page", row="#doc-body > tr", fields={"title": FieldSpec(css="td")})
    list(collector.collect(spec))
    mode_same = collector.open_item(Item(0, row_ref=0), OpenAction(css="a"))
    assert mode_same in ("same", "tab")
    collector.close_item(mode_same)

    # direct_url + then="none" 不可開新分頁
    tabs_before = len(collector.page.context.pages)
    mode_none = collector.open_item(
        Item(0, raw={"url": f"{demo_url}/demo/02-list.html"}),
        OpenAction(field="url", then="none"),
        direct_url=f"{demo_url}/demo/02-list.html",
    )
    assert mode_none == "none"
    assert len(collector.page.context.pages) == tabs_before

    # action.css 開新分頁時需追蹤該分頁（host.track）
    collector.page.set_content(
        f'<ul class="links"><li><a href="{demo_url}/demo/02-list.html" target="_blank">go</a></li></ul>'
    )
    list(collector.collect(ItemsSpec(from_kind="page", row="ul.links > li", fields={"t": FieldSpec(css="a")})))
    mode_tab = collector.open_item(Item(0, row_ref=0), OpenAction(css="a"))
    assert mode_tab == "tab"
    if getattr(collector._web, "_host", None) is not None:
        assert collector._detail_page in collector._web._host.pages
    collector.close_item("tab")


def test_more_scroll_non_virtualized_over_500(collector, demo_url):
    collector.open_url(f"{demo_url}/demo/14-lazy.html?count=520&batch=200")
    lazy_spec = ItemsSpec(
        from_kind="page",
        row="#lazy-list > li.lazy-item",
        fields={"code": FieldSpec(css=".code"), "title": FieldSpec(css=".title")},
        more=MoreSpec(scroll=True, max_items=1000),
        key=["code"],
    )
    lazy_rows = [r for b in collector.collect(lazy_spec) for r in b.rows]
    assert len(lazy_rows) == 520, f"got {len(lazy_rows)}"
    assert len({r["code"] for r in lazy_rows}) == 520



def _paged(collector, demo_url, delay=0):
    collector.open_url(demo_url + "/demo/02-list.html")
    html = """<main></main><button>下一頁</button><script>
    let n = 0;
    function render() {
      document.querySelector('main').innerHTML = [1,2,3].map(i => {
        const k = String(n*3+i);
        return '<div class="row"><b>'+k+'</b><a download="test.pdf" href="data:application/pdf,'+k+'">下載</a></div>';
      }).join('');
      document.querySelector('button').disabled = n === 2;
    }
    document.querySelector('button').onclick = () => {
      n++;
      if (DELAY) history.pushState({}, '', '?p='+n);
      setTimeout(render, DELAY);
    };
    render();
    </script>""".replace("DELAY", str(delay))
    collector.page.route("**/test-pages*", lambda r: r.fulfill(content_type="text/html", body=html))
    collector.page.goto(demo_url + "/test-pages")
    return ItemsSpec(from_kind="page", row=".row", fields={"id": FieldSpec(css="b")},
                     key=["id"], more=MoreSpec(next="button"))


@pytest.mark.parametrize("reverse", [False, True])
def test_a24_download_contents(collector, demo_url, tmp_path, reverse):
    from webrelay.contracts.batch import DownloadAction
    spec = _paged(collector, demo_url)
    rows = [(b, r) for b in collector.collect(spec) for r in b.rows]
    assert len(rows) == 9
    for i in sorted(range(9), reverse=reverse):
        batch, raw = rows[i]
        item = Item(i, raw=raw, row_ref=i, page_url=batch.page_url)
        path = collector.download_item(DownloadAction(css="a"), tmp_path, raw["id"], item=item, timeout=3)
        assert path.read_text() == raw["id"]


@pytest.mark.parametrize("delay", [800, 7000])
def test_a25_wait_for_rows(collector, demo_url, delay):
    spec = _paged(collector, demo_url, delay)
    assert [r["id"] for b in collector.collect(spec) for r in b.rows] == list("123456789")


def test_virtual_key_and_missing_row(collector, demo_url):
    collector.open_url(demo_url + "/demo/15-virtual.html?count=60")
    spec = ItemsSpec(from_kind="page", row=".v-row", fields={"id": FieldSpec(css=".code")},
                     key=["id"], more=MoreSpec(scroll=True, max_items=60))
    rows = [r for b in collector.collect(spec) for r in b.rows]
    assert len(rows) == 60
    for i in [0, 58, 25]:
        assert collector.read_fields(spec.fields, item=Item(i, raw=rows[i])) == rows[i]
    with pytest.raises(DriverError, match="清單上找不到這一筆"):
        collector.read_fields(spec.fields, item=Item(0, raw={"id": "gone"}))


def test_a27_login_in_detail(collector, demo_url):
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.open_item(Item(0), OpenAction(then="tab"), direct_url=demo_url + "/demo/02-list.html")
    collector._detail_page.set_content('<input type="password">')
    assert collector.login_needed()
    assert not collector._detail_page.is_closed()


def test_page_timeout_and_item_metadata(collector, demo_url, monkeypatch):
    from webrelay.contracts.batch import BatchFlow
    from webrelay.rules.conditions import evaluate_pick
    spec = _paged(collector, demo_url, 7000)
    monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", .2)
    batches = collector.collect(spec)
    assert len(next(batches).rows) == 3
    with pytest.raises(DriverError, match="第 2 頁沒有載入完成"):
        next(batches)
    item = Item(3, raw={"id": "4"}, page=2, page_url=demo_url)
    chosen = evaluate_pick([item], BatchFlow(id="abc", items=spec)).selected[0].item
    assert (chosen.page, chosen.page_url) == (2, demo_url)


@pytest.mark.parametrize("click", [False, True, "stream", "navigate"])
@pytest.mark.serial
def test_cancel_slow_download(collector, demo_url, tmp_path, click):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from webrelay.engine.batch_run import BatchRunner
    from webrelay.contracts.batch import BatchFlow, DownloadAction

    stop = threading.Event()

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self):
            if click == "navigate":
                threading.Timer(.1, stop.set).start()
                time.sleep(2)
                return
            self.send_response(200)
            if click == "stream":
                self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", "attachment; filename=slow.pdf")
            self.end_headers()
            if click == "stream":
                self.wfile.write(b"%PDF" * 4096)
                self.wfile.flush()
            threading.Timer(.1, stop.set).start()
            time.sleep(2)
            self.wfile.write(b"pdf")

    with ThreadingHTTPServer(("127.0.0.1", 0), Slow) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        collector.open_url(demo_url + "/demo/02-list.html")
        flow = BatchFlow(id="cancel", items=ItemsSpec(from_kind="list", key=["url"]),
                         each=[DownloadAction(field="url")])
        if click == "navigate":
            flow.items.url = f"http://127.0.0.1:{httpd.server_port}/slow.pdf"
        elif click:
            collector.page.set_content(f'<a href="http://127.0.0.1:{httpd.server_port}/slow.pdf">download</a>')
            flow.each = [DownloadAction(css="a")]
        started = time.monotonic()
        result = BatchRunner(collector, stop_event=stop).run(
            flow, run_id="test", runs_dir=tmp_path, output_dir=tmp_path / "out",
            input_rows=[{"url": f"http://127.0.0.1:{httpd.server_port}/slow.pdf"}])
        elapsed = time.monotonic() - started
        httpd.shutdown()
        assert elapsed < 1.1 and result.status == "stopped"
        assert not list((tmp_path / "out").glob(".tmp-*"))


def test_a27_runner_login_and_missing(collector, demo_url, tmp_path):
    from webrelay.engine.batch_run import BatchRunner
    from webrelay.contracts.batch import BatchFlow, ReadAction
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.context.route("**/private", lambda r: r.fulfill(
        content_type="text/html", body='<input type="password">'))
    collector.page.set_content(f'<div class="row"><a href="{demo_url}/private">go</a></div>')
    flow = BatchFlow(id="a27", items=ItemsSpec(from_kind="page", row=".row", key=["url"],
                     fields={"url": FieldSpec(css="a", attr="href")}),
                     each=[OpenAction(field="url", then="tab"),
                           ReadAction({"value": FieldSpec(css="b"), "missing": FieldSpec(css="em")})])
    prompts = []

    def login(item):
        tab = collector._detail_page
        prompts.append(tab is not None and not tab.is_closed())
        tab.set_content("<b>已登入</b>")
        return True

    result = BatchRunner(collector, on_login_needed=login).run(
        flow, run_id="login", runs_dir=tmp_path, output_dir=tmp_path)
    assert prompts == [True] and result.ok == 1
    assert result.results[0].values["value"] == "已登入"
    assert result.results[0].flagged == {"missing": "找不到"}


def test_a24_batch_reverse_order_and_plan(collector, demo_url, tmp_path):
    import json
    from webrelay.engine.batch_run import BatchRunner
    from webrelay.contracts.batch import BatchFlow, DownloadAction, OrderSpec
    spec = _paged(collector, demo_url)
    flow = BatchFlow(id="order", items=spec, each=[DownloadAction(css="a", filename="{id}")])
    flow.pick.order = OrderSpec(by="id", desc=True)
    result = BatchRunner(collector).run(flow, run_id="order", runs_dir=tmp_path, output_dir=tmp_path)
    assert result.ok == 9
    assert [r.key for r in result.results] == list("987654321")
    for r in result.results:
        assert (tmp_path / (r.key + ".pdf")).read_text() == r.key
    plan = [json.loads(line) for line in (tmp_path / "order/plan.jsonl").read_text().splitlines()]
    assert [r["page"] for r in plan] == [3, 3, 3, 2, 2, 2, 1, 1, 1]
    assert all(r["page_url"].endswith("/test-pages") for r in plan)


def _details(collector, base, mode, count):
    from webrelay.contracts.batch import BatchFlow, ReadAction
    collector.open_url(base + "/demo/02-list.html")
    collector.page.set_content("".join(f'<div class="row"><a href="{base}/d/{i}">{i}</a></div>'
                                       for i in range(count)))
    return BatchFlow(id="login", items=ItemsSpec(from_kind="page", row=".row", key=["url"],
                     fields={"url": FieldSpec(css="a", attr="href")}),
                     each=[OpenAction(field="url", then=mode), ReadAction({"value": FieldSpec(css="b")})])


@pytest.mark.parametrize("mode", ["tab", "same"])
def test_login_redirect_reopens_detail(collector, demo_url, tmp_path, mode):
    from webrelay.engine.batch_run import BatchRunner
    flow = _details(collector, demo_url, mode, 2)
    accepted = []
    collector.page.context.route("**/d/*", lambda r: r.fulfill(content_type="text/html",
        body=f"<b>{r.request.url[-1]}</b>" if accepted else '<input type="password">'))

    def login(item):
        accepted.append(item.index)
        collector._detail_page.goto(demo_url + "/demo/02-list.html?home")
        return True

    result = BatchRunner(collector, on_login_needed=login).run(flow, run_id="x", runs_dir=tmp_path, output_dir=tmp_path)
    assert accepted == [0]
    assert [r.values.get("value") for r in result.results] == ["0", "1"]


def test_direct_download_agent(collector, demo_url, tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = []

    class File(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers["User-Agent"])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"pdf")

    collector.open_url(demo_url + "/demo/02-list.html")
    collector.set_stop_event(threading.Event())
    with ThreadingHTTPServer(("127.0.0.1", 0), File) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            assert collector.fetch_url(f"http://127.0.0.1:{server.server_port}/file", tmp_path / "file").ok
        finally:
            server.shutdown()
    assert seen == [collector.page.evaluate("navigator.userAgent")]


def test_login_confirm_detail_host(collector, demo_url, tmp_path):
    from webrelay.engine.batch_run import BatchRunner
    flow = _details(collector, demo_url, "tab", 4)
    collector.page.context.route("**/d/*", lambda r: r.fulfill(
        content_type="text/html", body='<input type="password"><b>ok</b>'))
    prompts = []
    result = BatchRunner(collector, on_login_needed=lambda i: prompts.append(i.index) or True).run(
        flow, run_id="x", runs_dir=tmp_path, output_dir=tmp_path)
    assert result.ok == 4 and prompts == [0]


def test_page_cycle(collector, demo_url):
    spec = _paged(collector, demo_url)
    spec.more.max_pages = 5
    collector.page.evaluate("""() => {
      document.querySelector('button').onclick = () => {
        n = (n+1)%3; render(); document.querySelector('button').disabled = false;
      };
    }""")
    batches = list(collector.collect(spec))
    assert [b.page for b in batches] == [1, 2, 3]
    assert not any(b.limit_reached for b in batches)


def test_duplicate_key_first(collector, demo_url):
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.set_content("<div><b>同名</b><i>first</i></div><div><b>同名</b><i>second</i></div>")
    spec = ItemsSpec(row="div", fields={"name": FieldSpec(css="b")}, key=["name"])
    rows = list(collector.collect(spec))[0].rows
    assert collector.read_fields({"v": FieldSpec(css="i")}, item=Item(0, rows[0])) == {"v": "first"}


def _steps(body):
    from webrelay.rules import validate
    flow = validate("webrelay: 1\nid: aabbccddeeff\nsystem: web\npick: {mode: all}\n" + body)
    assert not isinstance(flow, list), flow
    assert type(flow).from_dict(flow.to_dict()).to_dict() == flow.to_dict()
    return flow


def _run_steps(collector, tmp_path, flow, codes=(), *, run="one", callbacks=None, **kwargs):
    from webrelay.engine.batch_run import BatchRunner
    return BatchRunner(collector, **(callbacks or {})).run(
        flow, run_id=run, runs_dir=tmp_path, output_dir=tmp_path,
        input_rows=[{"代碼": c, "網址": c} for c in codes], **kwargs)


def test_a18_reports(collector, demo_url, tmp_path):
    flow = _steps(f"""
start: {{url: "{demo_url}/demo/21-reports.html"}}
inputs: {{年度: {{label: 年度, default: "115"}}}}
enter:
  - click: {{css: "#reports", text: 財務報告}}
  - select: {{css: "#year", value: "{{年度}}"}}
  - select: {{css: "#quarter", value: "2"}}
  - click: {{css: "#search", text: 查詢}}
items:
  from: page
  row: "#reports-list li"
  fields: {{名稱: {{css: a}}, 連結: {{css: a, attr: href}}}}
  key: [名稱]
each:
  - download: {{field: 連結, filename: "{{名稱}}"}}
""")
    asked = []
    for run in ("one", "two"):
        result = _run_steps(collector, tmp_path, flow, run=run,
                            callbacks={"on_input": lambda label, default: asked.append(label) or default})
        assert result.ok == 3, result
        assert all(f"2026-Q2-{i}" in str(r.files) for i, r in enumerate(result.results, 1))
    assert asked == ["年度", "年度"]


def _form(demo_url, lose=False):
    return _steps(f"""
start: {{url: "{demo_url}/demo/22-form.html{'?lose=1' if lose else ''}"}}
enter:
  - click: {{css: "#prepare", text: 開啟查詢}}
items: {{from: list, source: {{kind: paste}}, key: [代碼]}}
each:
  - fill: {{css: "#code", value: "{{代碼}}"}}
  - click: {{css: "#query", text: 查詢, then: tab}}
  - wait: {{css: "#result", no_data: "#empty"}}
  - read: {{公司: {{css: "#name"}}}}
""")


def test_a20_form(collector, demo_url, tmp_path):
    codes = [str(i) for i in range(11)] + ["NONE"]
    result = _run_steps(collector, tmp_path, _form(demo_url), codes)
    assert result.ok == 12, result
    assert [r.values["公司"] for r in result.results[:-1]] == ["公司 " + c for c in codes[:-1]]
    assert result.results[-1].notes == ["查無資料"]
    assert len(collector.page.context.pages) == 1


@pytest.mark.parametrize("lose", [True, False])
def test_a21_form(collector, demo_url, tmp_path, lose):
    flow = _form(demo_url, lose)
    result = _run_steps(collector, tmp_path, flow, ["1", "2", "3"], trial=True)
    assert result.ok == 3, result
    assert flow.run.between_items == ("reload" if lose else "stay")


def _company(demo_url, actions, output=""):
    return _steps(f"""
items:
  from: list
  source: {{kind: paste}}
  key: [代碼]
  url: "{demo_url}/demo/23-company.html?code={{代碼}}"
each:
{actions}
{output}
""")


def test_a19_urls(collector, demo_url, tmp_path):
    from webrelay.rules.steps import infer_url_template, confirm_hosts
    base = demo_url + "/demo/23-company.html?code="
    codes = [f"{i:03}" for i in range(12)]
    template = infer_url_template("代碼", [(c, base + c) for c in codes[:2]])
    flow = _company(demo_url, '  - read: {公司: {css: "#name"}}')
    assert template == flow.items.url
    result = _run_steps(collector, tmp_path, flow, codes)
    assert [r.values["公司"] for r in result.results] == ["公司 " + c for c in codes]
    urls = [(base if i % 2 else base.replace("127.0.0.1", "localhost")) + c for i, c in enumerate(codes)]
    prompts = []
    hosts = confirm_hosts(urls, lambda h: prompts.append(h) or True)
    assert prompts == [["localhost", "127.0.0.1"]]
    flow = _steps(f"""
items: {{from: list, source: {{kind: paste}}, key: [網址], url: "{{網址}}", hosts: {hosts}}}
each:
  - read: {{公司: {{css: "#name"}}}}
""")
    result = _run_steps(collector, tmp_path, flow, urls + ["https://example.org"], run="two")
    assert result.ok == 12 and result.failed == 1, result
    assert "已確認" in result.results[-1].reason


def test_a22_files(collector, demo_url, tmp_path, monkeypatch):
    from webrelay.contracts.batch import FetchResult
    flow = _company(demo_url, '  - download: {css: "#files a.pdf", all: true, filename: "{代碼}_{檔序}_{原檔名}"}')
    fetch = collector.fetch_url
    seen = []

    def broken(url, *args, **kwargs):
        seen.append(url)
        if url.endswith("doc-03.pdf?code=B"):
            return FetchResult(False, status=500, error="讀取失敗")
        return fetch(url, *args, **kwargs)

    monkeypatch.setattr(collector, "fetch_url", broken)
    result = _run_steps(collector, tmp_path, flow, "ABC", callbacks={"backoff": ()})
    assert result.failed == 1 and result.ok == 2, result
    assert "1 份" in result.results[1].reason
    assert len(list(tmp_path.glob("*.pdf"))) == 17
    monkeypatch.setattr(collector, "fetch_url", lambda url, *a, **kw: seen.append(url) or fetch(url, *a, **kw))
    seen.clear()
    result = _run_steps(collector, tmp_path, flow, run="two", rerun_failed_from=tmp_path / "one/items.jsonl")
    assert len(seen) == 1 and seen[0].endswith("doc-03.pdf?code=B"), result
    assert len(list(tmp_path.glob("*.pdf"))) == 18


def test_a23_table(collector, demo_url, tmp_path):
    from openpyxl import load_workbook
    from webrelay.outputs.batch import write_batch_table
    flow = _company(demo_url, """
  - read_table:
      name: 月營收
      row: "#monthly tbody tr"
      fields: {月份: {css: "td:first-child"}, 金額: {css: "td:last-child", type: number}}
""", """
output:
  table: {file: 公司.xlsx, columns: [代碼]}
  tables: [{from: 月營收, sheet: 月營收, columns: [代碼, 月份, 金額]}]
""")
    result = _run_steps(collector, tmp_path, flow, "ABC", callbacks={"table_writer": write_batch_table})
    assert result.ok == 3, result
    wb = load_workbook(result.output_files[0])
    assert list(wb["月營收"].values)[1:] == [(c, f"{i} 月", i * 100) for c in "ABC" for i in range(1, 13)]


@pytest.mark.parametrize("word", (
    "存檔 儲存 送出 刪除 簽核 過帳 核准 確認 申請 更新 新增 匯入 "
    "save submit send delete remove sign post approve reject confirm apply update add new create insert import upload"
).split())
def test_a28_guard_and_duplicate_fields(word):
    from webrelay.contracts.batch import PageStep
    from webrelay.rules.steps import confirm_click
    from webrelay.rules import validate
    step = PageStep("click", css="#button", text=word)
    prompts = []
    explanations = []
    assert confirm_click(step, lambda q, choices: prompts.append(q) or choices[0], explanations.append) is None
    assert "只能收集資料" in explanations[0]
    assert prompts == ["按這個會改到網站上的資料嗎？"]
    assert confirm_click(step, lambda q, choices: choices[1]).query
    body = """
webrelay: 1
id: aabbccddeeff
system: web
start: {url: "https://example.org"}
items: {from: page, row: tr, fields: {代碼: {css: td}}, key: [代碼]}
pick: {mode: all}
each:
  - click: {css: "#button", text: WORD}
  - read: {代碼: {css: b}}
"""
    body = body.replace("WORD", word)
    problems = validate(body)
    assert "query: true" in str(problems) and "重複" in str(problems)
    assert not isinstance(validate(body.replace(word + "}", word + ", query: true}").replace("read: {代碼", "read: {公司")), list)


def test_a30_pause(collector, demo_url, tmp_path):
    from webrelay.contracts.batch import PageStep
    flow = _form(demo_url)
    flow.start.url += "?captcha=1"
    flow.each[1:1] = [PageStep("key", css="#code", value="Tab"),
                      PageStep("pause", message="請輸入驗證碼 {代碼}")]
    prompts = []

    def resume(message, item):
        prompts.append(message)
        collector.page.locator("#captcha").fill("1234")
        return True

    result = _run_steps(collector, tmp_path, flow, "AB", callbacks={"on_pause": resume})
    assert prompts == ["請輸入驗證碼 A", "請輸入驗證碼 B"]
    assert [r.values["公司"] for r in result.results] == ["公司 A", "公司 B"]


def test_steps_missing_and_empty(collector, demo_url, tmp_path):
    from webrelay.outputs.batch import write_result_workbook
    from openpyxl import load_workbook
    flow = _company(demo_url, '  - read: {淨值: {css: "#value"}, 備註: {css: "#blank"}}')
    result = _run_steps(collector, tmp_path, flow, ["MISS"], callbacks={"result_writer": write_result_workbook})
    assert result.ok == 1 and result.results[0].flagged == {"淨值": "找不到"}, result
    assert "淨值=找不到" in str(list(load_workbook(result.output_files[0]).active.values))
    del flow.each[0].fields["備註"]
    result = _run_steps(collector, tmp_path, flow, ["MISS"], run="two")
    assert result.results[0].reason == "這一頁找不到任何要抓的內容"


def test_steps_repoint(collector, demo_url, tmp_path):
    from dataclasses import replace
    flow = _form(demo_url)
    original = flow.enter[0]
    flow.enter[0] = replace(original, text="錯誤文字")
    result = _run_steps(collector, tmp_path, flow, ["1"])
    assert not result.results and "前置操作第 1 步" in result.stop_reason
    assert (tmp_path / "one/status.json").is_file()
    updates = []
    result = _run_steps(collector, tmp_path, flow, ["1"], run="two", callbacks={
        "on_enter_error": lambda i, step, reason: original,
        "confirm_repoint": lambda old, new: True, "on_flow_updated": updates.append})
    assert updates == [flow] and flow.enter == [original] and result.ok == 1


def test_steps_learn_no_data(collector, demo_url, tmp_path):
    from webrelay.contracts.batch import PageStep
    flow = _company(demo_url, '  - read: {公司: {css: "#name"}}')
    asked = []

    def point(item):
        asked.append(item.raw["代碼"])
        return PageStep("wait", css="#result", no_data="#empty")

    result = _run_steps(collector, tmp_path, flow, ["NONE", "A"], trial=True, callbacks={"on_no_data": point})
    assert result.ok == 2 and asked == ["NONE"] and flow.each[0].no_data == "#empty", result
    assert result.results[0].notes == ["查無資料"]


def test_steps_download_click_only(collector, demo_url, tmp_path):
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.route("**/23-company.html*", lambda r: r.fulfill(content_type="text/html", body="".join(
        f'<a download="{i}.pdf" href="data:application/pdf,{i}">get {i}</a>' for i in (1, 2))))
    flow = _company(demo_url, '  - download: {css: a, all: true, filename: "{檔序}.pdf"}')
    result = _run_steps(collector, tmp_path, flow, ["1"])
    assert result.ok == 1, result
    assert [(tmp_path / f"{i}.pdf").read_bytes() for i in (1, 2)] == [b"1", b"2"]


def test_steps_empty_children(collector, demo_url, tmp_path):
    flow = _company(demo_url, """
  - read_table: {name: 空表, row: ".nothing", fields: {名稱: {css: b}}}
  - download: {css: ".nothing", all: true, empty: ok}
""")
    result = _run_steps(collector, tmp_path, flow, ["1"])
    assert result.ok == 1 and result.results[0].flagged == {"空表": "明細 0 筆"}
    flow.each[-1].empty = "fail"
    assert _run_steps(collector, tmp_path, flow, ["1"], run="two").failed == 1


def test_steps_password(collector, demo_url):
    from webrelay.contracts.batch import PageStep
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.set_content('<input id="pw" type="password" value="private">')
    with pytest.raises(DriverError, match="密碼"):
        collector.page_step(PageStep("fill", css="#pw", value="other"))
    assert "private" not in str(collector.read_fields({"test": FieldSpec(css="#pw", attr="value")}))


def test_steps_stay_fallback(collector, demo_url, tmp_path):
    flow = _form(demo_url, lose=True)
    flow.run.between_items = "stay"
    updates = []
    result = _run_steps(collector, tmp_path, flow, ["A", "B"], callbacks={"on_flow_updated": updates.append})
    assert [r.values["公司"] for r in result.results] == ["公司 A", "公司 B"]
    assert updates == [flow] and flow.run.between_items == "reload"


@pytest.mark.parametrize("partial", [False, True])
def test_steps_detail_pagination(collector, demo_url, tmp_path, monkeypatch, partial):
    flow = _steps(f"""
items: {{from: list, source: {{kind: paste}}, key: [代碼], url: "{demo_url}/demo/24-slow-pages.html?delay=800"}}
each:
  - read_table:
      name: 明細
      row: "#rows li"
      fields: {{項目: {{css: ""}}}}
      more: {{next: "#next"}}
""")
    if partial:
        monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", .15)
    prompts = []
    result = _run_steps(collector, tmp_path, flow, ["A"], callbacks={
        "on_page_timeout": lambda reason, count: prompts.append((reason, count)) or "partial"})
    assert result.ok == 1, result
    assert prompts == ([("第 2 頁沒有載入完成", 3)] if partial else [])
    assert bool(result.warnings) == partial
    assert [r.values["項目"] for r in result.results[0].children["明細"]] == [
        f"項目 {i}" for i in range(1, 4 if partial else 10)]


@pytest.mark.parametrize("fragment,wait,equal", [
    ("", True, False), ("#query", True, False), ("", False, False), ("", True, True),
])
def test_inline_query_values(collector, demo_url, tmp_path, fragment, wait, equal):
    from webrelay.contracts.batch import PageStep

    collector.open_url(demo_url + "/demo/02-list.html")
    page = """<meta charset=utf-8><button id=prepare onclick="formBox.hidden=false">開啟查詢</button>
      <div id=formBox hidden><input id=code><button id=query>查詢</button></div><div id=res></div>
      <script>query.onclick = () => {
        const c = code.value;
        setTimeout(() => {
          res.innerHTML = '<div id=result><b id=name>公司' + CODE + '</b></div>';
        }, 800);
      };</script>""".replace("CODE", "(c === 'B' ? 'A' : c)" if equal else "c")
    collector.page.route("**/inline*", lambda route: route.fulfill(content_type="text/html", body=page))
    flow = _form(demo_url)
    flow.start.url = demo_url + "/inline" + fragment
    flow.each[1] = PageStep("click", css="#query", then="none")
    if not wait:
        del flow.each[2]
    flow.run.trial = 4
    expected = [(c, "公司" + ("A" if equal and c == "B" else c)) for c in "ABCD"]
    actual = []
    for trial in (True, False):
        if not trial and not fragment:
            # 舊版試跑可能已經把同頁查詢記成 stay。
            flow.run.between_items = "stay"
        result = _run_steps(collector, tmp_path, flow, "ABCD", run=str(trial), trial=trial)
        assert result.ok == 4 and flow.run.between_items == "reload", result
        actual.append([(r.values["代碼"], r.values.get("公司")) for r in result.results])
    assert actual == [expected, expected]


@pytest.mark.parametrize("stop", [False, True])
@pytest.mark.serial
def test_late_result_tab(collector, demo_url, tmp_path, stop):
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.route("**/22-form.js", lambda r: r.fulfill(content_type="application/javascript", body="""
        document.querySelector('#prepare').onclick = () => document.querySelector('#form').hidden = false;
        document.querySelector('#query').onclick = () => {
            console.log('waiting');
            setTimeout(() => window.open('23-company.html?code=' + document.querySelector('#code').value), 3000);
        };
    """))
    event = threading.Event()
    started = []

    def waiting(msg):
        if msg.text == "waiting":
            started.append(time.monotonic())
            if stop:
                threading.Timer(.3, event.set).start()

    collector.page.on("console", waiting)
    result = _run_steps(collector, tmp_path, _form(demo_url), ["A"], callbacks={"stop_event": event})
    if stop:
        assert result.status == "stopped" and time.monotonic() - started[0] < 1.3
    else:
        assert result.ok == 1 and result.results[0].values["公司"] == "公司 A", result
        assert len(collector.page.context.pages) == 1


def test_resume_download_all(collector, demo_url, tmp_path, monkeypatch):
    flow = _company(demo_url, '  - download: {css: "#files a:nth-child(-n+4)", all: true, filename: "{代碼}_{檔序}.pdf"}')
    event = threading.Event()
    fetch = collector.fetch_url
    requested = []

    def interrupt(url, *args, **kwargs):
        response = fetch(url, *args, **kwargs)
        requested.append(url)
        if len(requested) == 6:
            event.set()
        return response

    monkeypatch.setattr(collector, "fetch_url", interrupt)
    result = _run_steps(collector, tmp_path, flow, "ABC", callbacks={"stop_event": event})
    assert result.status == "stopped" and len(list(tmp_path.glob("*.pdf"))) == 6
    result = _run_steps(collector, tmp_path, flow, resume=True)
    assert result.ok == 3, result
    assert sorted(p.name for p in tmp_path.glob("*.pdf")) == [f"{c}_{i}.pdf" for c in "ABC" for i in range(1, 5)]
    assert len(requested) == len(set(requested)) == 12
    assert result.results[1].files == [f"B_{i}.pdf" for i in range(1, 5)]


def _async_query(collector, demo_url, actions, *, initial=True, frame=False):
    collector.open_url(demo_url + "/demo/02-list.html")
    html = """<meta charset=utf-8><input id=code><button id=go>查詢</button>
        <div id=spinner></div><div id=res></div>
        <script>
        function render(c) {
          res.innerHTML = c === "NONE" ? '<div id=empty>查無資料</div>' :
            '<div id=result><b id=name>公司' + c + '</b><table><tbody><tr><td>明細' + c +
            '</td></tr></tbody></table><a class=pdf download="file.pdf" href="data:application/pdf,' +
            c + '-1">下載</a></div>';
        }
        INITIAL
        go.onclick = () => {
          const c = code.value;
          spinner.textContent = "載入中";
          console.log("started");
          if (c !== "STOP") setTimeout(() => { render(c); spinner.textContent = ""; }, 800);
        };
        </script>""".replace("INITIAL", 'render("DEFAULT");' if initial else '')
    if frame:
        collector.page.route("**/inside", lambda r: r.fulfill(content_type="text/html", body=html))
        outer = '<b id=name>wrong frame</b><iframe id=panel src="/inside"></iframe>'
    else:
        outer = html
    collector.page.route("**/async-query", lambda r: r.fulfill(content_type="text/html", body=outer))
    target = ', frame: "#panel"' if frame else ''
    return _steps(f"""
start: {{url: "{demo_url}/async-query"}}
items: {{from: list, source: {{kind: paste}}, key: [代碼]}}
each:
  - fill: {{css: "#code", value: "{{代碼}}"{target}}}
  - click: {{css: "#go", then: none{target}}}
{actions}
""")


_READ_NAME = '  - read: {公司: {css: "#name"}}'
_WAIT_RESULT = '  - wait: {css: "#result", no_data: "#empty"}'
_DETAIL_ROWS = '  - read_table: {name: 明細, row: "tbody tr", fields: {值: {css: td}}}'
_FILES = '  - download: {css: "a.pdf", all: true, filename: "{代碼}_{檔序}.pdf"}'


@pytest.mark.parametrize("actions,initial", [
    (_WAIT_RESULT + "\n" + _READ_NAME, True), (_READ_NAME, True),
    (_DETAIL_ROWS, True), (_DETAIL_ROWS, False), (_FILES, True), (_FILES, False),
])
def test_async_query_content(collector, demo_url, tmp_path, actions, initial):
    flow = _async_query(collector, demo_url, actions, initial=initial)
    codes = "ABCD"
    result = _run_steps(collector, tmp_path, flow, codes)
    assert [r.values["代碼"] for r in result.results] == list(codes), result
    if actions == _FILES:
        assert [(p.name, p.read_bytes()) for p in sorted(tmp_path.glob("*.pdf"))] == [
            (f"{c}_1.pdf", f"{c}-1".encode()) for c in codes]
    elif actions == _DETAIL_ROWS:
        assert [[row.values["值"] for row in r.children["明細"]] for r in result.results] == [
            ["明細" + c] for c in codes]
    else:
        assert [r.values["公司"] for r in result.results] == ["公司" + c for c in codes]
    assert result.ok == 4


def test_async_query_unchanged(collector, demo_url, tmp_path):
    flow = _async_query(collector, demo_url, _READ_NAME)
    result = _run_steps(collector, tmp_path, flow, ["DEFAULT"])
    assert result.ok == 1 and result.results[0].values["公司"] == "公司DEFAULT"
    assert "內容沒有變" in result.results[0].notes


@pytest.mark.serial
@pytest.mark.parametrize("frame,initial", [(False, True), (False, False), (True, True)])
def test_async_query_no_data(collector, demo_url, tmp_path, frame, initial):
    wait = _WAIT_RESULT.replace('css:', 'frame: "#panel", css:') if frame else _WAIT_RESULT
    flow = _async_query(collector, demo_url, wait + "\n" + _READ_NAME, initial=initial, frame=frame)
    start = time.monotonic()
    result = _run_steps(collector, tmp_path, flow, ["NONE", "B"])
    assert time.monotonic() - start < 8
    assert result.ok == 2, result
    empty, valid = result.results
    assert empty.notes == ["查無資料"] and "公司" not in empty.values
    assert valid.values["公司"] == "公司B"


@pytest.mark.serial
def test_async_query_stop(collector, demo_url, tmp_path):
    flow = _async_query(collector, demo_url, _READ_NAME)
    event = threading.Event()
    collector.page.on("console", lambda m: threading.Timer(.4, event.set).start() if m.text == "started" else None)
    started = time.monotonic()
    result = _run_steps(collector, tmp_path, flow, ["STOP"], callbacks={"stop_event": event})
    assert result.status == "stopped" and not result.ok and time.monotonic() - started < 2


@pytest.mark.parametrize("text", ["btnSave", "SAVE", "save-as", "btnXMLUpload", "send2", "請先確認內容"])
def test_button_word_boundaries(text):
    from webrelay.rules.steps import needs_query_confirmation
    assert needs_query_confirmation(text)


@pytest.mark.parametrize("text", ["address", "news", "important", "design", "saved", "postage"])
def test_button_substrings(text):
    from webrelay.rules.steps import needs_query_confirmation
    assert not needs_query_confirmation(text)


def test_button_selector_and_title(collector, demo_url):
    from webrelay.contracts.batch import PageStep
    from webrelay.rules import confirm_click, validate
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.set_content("""
      <div id="new"><button id="address">查詢</button></div>
      <button id="go" title="Approve" onclick="this.remove()">查詢</button>
      <label for="op">Upload</label><input type=button id="op" value="Go">
    """)
    safe = PageStep("click", css="#new > #address")
    assert confirm_click(safe, lambda *_: pytest.fail("不能比對父層")) == safe
    collector.page_step(safe)
    for css in ("#go", "#op"):
        with pytest.raises(DriverError, match="改動"):
            collector.page_step(PageStep("click", css=css))
        assert collector.page.locator(css).count() == 1
    assert confirm_click(PageStep("click", css="form #btnUpload"), lambda *_: "會") is None
    body = """
webrelay: 1
id: aabbccddeeff
system: web
start: {url: "https://example.org"}
items: {from: list, source: {kind: paste}, key: [代碼]}
each:
  - click: {css: "#new > #address"}
  - read: {公司: {css: b}}
"""
    assert not isinstance(validate(body), list)
    assert "query: true" in str(validate(body.replace("#address", "#btnUpload")))
    titled = body.replace('click: {css:', 'click: {title: "Approve", css:')
    assert "query: true" in str(validate(titled))
    assert validate(titled.replace('title:', 'query: true, title:')).each[0].title == "Approve"


def test_async_query_late_frame(collector, demo_url, tmp_path):
    collector.open_url(demo_url + "/demo/02-list.html")
    collector.page.route("**/outer", lambda r: r.fulfill(content_type="text/html", body="""
      <meta charset=utf-8><input id=code><button id=go>Go</button><b id=name>wrong frame</b>
      <script>go.onclick = () => {
        const frame = document.createElement("iframe");
        frame.id = "panel";
        frame.srcdoc = '<div id=result><b id=name>載入中</b></div>';
        document.body.append(frame);
        const c = code.value;
        setTimeout(() => {
          frame.contentDocument.querySelector("#result").innerHTML = '<b id=name>' + c +
            '</b><table><tbody><tr><td>row-' + c +
            '</td></tr></tbody></table><a class=pdf download="x.pdf" href="data:application/pdf,' + c + '">get</a>';
        }, 1100);
      }</script>"""))
    flow = _steps(f"""
start: {{url: "{demo_url}/outer"}}
items: {{from: list, source: {{kind: paste}}, key: [代碼]}}
each:
  - fill: {{css: "#code", value: "{{代碼}}"}}
  - click: {{css: "#go", then: none}}
  - wait: {{css: "#result", frame: "#panel"}}
{_READ_NAME}
{_DETAIL_ROWS}
{_FILES}
""")
    result = _run_steps(collector, tmp_path, flow, "AB")
    assert [r.values.get("公司") for r in result.results] == ["A", "B"], result
    for code, row in zip("AB", result.results):
        assert row.children["明細"][0].values["值"] == "row-" + code
        assert (tmp_path / f"{code}_1.pdf").read_bytes() == code.encode()


class QuerySite(str):
    """預設頁的網址；pages 可以換成別的網頁內容。"""

    def __new__(cls, url, pages):
        site = super().__new__(cls, url)
        site.pages = pages
        return site


@pytest.fixture
def query_site():
    """真的用 fetch 查詢的網頁。一打開就有預設內容，用來抓「讀到舊資料卻標成功」。"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit

    html = """<!doctype html><meta charset=utf-8>
      <form id=f onsubmit="return MODE === 'submit'" action=/page><input id=code name=c>
      <input type=hidden name=mode value=submit></form>
      <select id=pick><option value="">請選</option><option>A</option><option>B</option></select>
      <button id=go>查詢</button>
      <div id=res></div><ul id=list><li><b>113甲</b><li><b>113乙</b></ul>
      <script>
      const q = new URLSearchParams(location.search), MODE = q.get("mode");
      const name = c => `<b id=name>公司${c}</b>`, rows = c => `<table><tr><td>明細${c}</td></tr></table>`;
      const start = q.get("c") || "預設";
      res.innerHTML = MODE === "blank" ? "" : MODE === "empty" ? "<i id=empty>查無資料</i>" :
        `<div id=top>${name(start)}</div><div id=bottom>${rows(start)}</div>`;
      if (MODE === "poll") (async () => { for (;;) await fetch("/wait?s=60"); })();
      async function query(c) {
        if (MODE === "push") history.pushState({}, "", "/page?mode=push&x=" + c);
        if (MODE === "poll") fetch("/wait?s=60");
        await fetch("/wait?s=" + (MODE === "slow" ? 6.5 : .6));
        if (c === "NONE") { res.innerHTML = "<i id=empty>查無資料</i>"; return; }
        if (MODE === "parts") {
          document.querySelector("#top").innerHTML = name(c);
          await fetch("/wait?s=1.2");
          document.querySelector("#bottom").innerHTML = rows(c);
        } else res.innerHTML = name(c) + rows(c);
        list.innerHTML = `<li><b>${c}甲</b><li><b>${c}乙</b>`;
      }
      go.onclick = () => query(code.value);
      code.onkeydown = e => { if (e.key === "Enter" && MODE !== "submit") query(code.value); };
      pick.onchange = () => query(pick.value);
      </script>"""

    pages = {"/page": html}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/wait":
                time.sleep(float(parse_qs(url.query)["s"][0]))
            body = (pages.get(url.path) or "ok").encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass   # 網頁已經離開

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.block_on_close = False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield QuerySite(f"http://127.0.0.1:{server.server_port}/page", pages)
    server.shutdown()
    server.server_close()


_FILL = '  - fill: {css: "#code", value: "{代碼}"}\n'
_GO = '  - click: {css: "#go", then: none}\n'
_ROWS = '  - read_table: {name: 明細, row: "#res tr", fields: {值: {css: td}}}'


def _query_flow(url, mode, steps):
    return _steps(f"""
start: {{url: "{url}?mode={mode}"}}
items: {{from: list, source: {{kind: paste}}, key: [代碼]}}
each:
{steps}{_READ_NAME}
{_ROWS}
""")


def _seen(result):
    return [(r.values.get("公司"), [c.values["值"] for c in r.children.get("明細", [])]) for r in result.results]


@pytest.mark.parametrize("mode,steps", [
    ("plain", _FILL + _GO),
    ("plain", _FILL + '  - key: {css: "#code", value: Enter}\n'),
    ("plain", '  - select: {css: "#pick", value: "{代碼}"}\n'),
    ("push", _FILL + _GO),
    ("push", _FILL + _GO.replace("none", "same")),
    ("submit", _FILL + '  - key: {css: "#code", value: Enter}\n'),
    ("parts", _FILL + _GO),
    ("slow", _FILL + _GO),
    ("poll", _FILL + _GO),
    ("empty", _FILL + _GO + _WAIT_RESULT.replace("#result", "#name") + "\n"),
], ids=["click", "enter", "select", "push-none", "push-same", "submit", "parts", "slow", "poll", "default-empty"])
def test_query_never_reads_default_content(collector, query_site, tmp_path, mode, steps):
    result = _run_steps(collector, tmp_path, _query_flow(query_site, mode, steps), "AB")
    assert _seen(result) == [("公司A", ["明細A"]), ("公司B", ["明細B"])], result
    assert result.ok == 2 and not any(r.notes for r in result.results)


def test_query_list_made_by_enter(collector, query_site, tmp_path):
    flow = _steps(f"""
start: {{url: "{query_site}?mode=plain"}}
enter:
  - fill: {{css: "#code", value: "114"}}
  - click: {{css: "#go", then: none}}
items: {{from: page, row: "#list li", fields: {{名稱: {{css: b}}}}, key: [名稱]}}
each:
  - read: {{公司: {{css: b}}}}
""")
    result = _run_steps(collector, tmp_path, flow)
    assert [r.values["名稱"] for r in result.results] == ["114甲", "114乙"], result


def test_query_background_connection_keeps_unchanged_result(collector, query_site, tmp_path, monkeypatch):
    """背景一直連線時等到上限，用當時的內容並註記，不算失敗。"""
    monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", 3)
    result = _run_steps(collector, tmp_path, _query_flow(query_site, "poll", _FILL + _GO), ["預設"])
    assert result.ok == 1 and result.results[0].notes == ["內容沒有變"], result


def test_query_pause_before_result(collector, query_site, tmp_path):
    """查詢後要先由人處理（例如驗證碼），不可以先等結果而逾時。"""
    asked = []

    def pause(message, item):
        asked.append(message)
        collector.page.wait_for_selector("#name")
        return True

    started = time.monotonic()
    flow = _query_flow(query_site, "blank", _FILL + _GO + "  - pause: {message: 請輸入驗證碼}\n")
    result = _run_steps(collector, tmp_path, flow, "A", callbacks={"on_pause": pause})
    assert _seen(result) == [("公司A", ["明細A"])] and asked == ["請輸入驗證碼"], result
    assert time.monotonic() - started < 8


@pytest.mark.parametrize("wait", ["", '  - wait: {css: "#name"}\n'])
def test_query_learns_no_data_in_trial(collector, query_site, tmp_path, monkeypatch, wait):
    from webrelay.contracts.batch import PageStep
    monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", 3)
    asked = []

    def point(item):
        asked.append(item.raw["代碼"])
        return PageStep("wait", css="#name", no_data="#empty")

    flow = _query_flow(query_site, "blank", _FILL + _GO + wait)
    result = _run_steps(collector, tmp_path, flow, ["NONE", "A"], trial=True, callbacks={"on_no_data": point})
    assert asked == ["NONE"] and result.ok == 2, result
    assert [a.no_data for a in flow.each if getattr(a, "kind", "") == "wait"] == ["#empty"]
    assert result.results[0].notes == ["查無資料"] and result.results[1].values["公司"] == "公司A"


def _custom(site, body, steps, *, enter="", items="{from: list, source: {kind: paste}, key: [代碼]}"):
    site.pages["/page"] = ("<!doctype html><meta charset=utf-8><input id=code>" + body).replace(
        "<script>", "<script>const wait = s => fetch('/wait?s=' + s).then(r => r.text());"
        "const pause = ms => new Promise(r => setTimeout(r, ms));")
    return _steps(f"""
start: {{url: "{site}"}}
{enter}
items: {items}
each:
{steps}
""")


_BATCHES = """<div id=host></div><script>
  const root = SHADOW ? host.attachShadow({mode: "open"}) : host;
  root.innerHTML = [1,2,3].map(i => `<table><tr><td>OLD${i}</td></tr></table>
    <a class=pdf download=doc.pdf href="data:application/pdf,OLD${i}">doc</a>`).join("");
  code.oninput = async () => {
    const c = code.value;
    for (let i = 0; i < 3; i++) {
      GAP
      root.querySelectorAll("td")[i].textContent = c + (i + 1);
      root.querySelectorAll("a")[i].href = "data:application/pdf," + c + (i + 1);
    }
  };</script>"""


@pytest.mark.parametrize("shadow", ["false", "true"])
@pytest.mark.parametrize("gap", ["await wait(1);", "await pause(800);", "await wait(.1); await pause(800);"],
                         ids=["fetch", "timer", "fetch-then-timer"])
def test_query_rows_and_files_in_three_batches(collector, query_site, tmp_path, gap, shadow):
    flow = _custom(query_site, _BATCHES.replace("SHADOW", shadow).replace("GAP", gap), _FILL + _FILES + """
  - read_table: {name: 明細, row: tr, fields: {值: {css: td}}}""")
    result = _run_steps(collector, tmp_path, flow, "AB")
    assert [rows for _, rows in _seen(result)] == [["A1", "A2", "A3"], ["B1", "B2", "B3"]], result
    assert {p.name: p.read_bytes().decode() for p in tmp_path.glob("*.pdf")} == {
        f"{c}_{i}.pdf": f"{c}{i}" for c in "AB" for i in (1, 2, 3)}
    assert not any(r.notes for r in result.results)


@pytest.mark.parametrize("script", [
    # 先驗證代碼，再延遲查公司
    "wait(.1).then(() => x.textContent = c); setTimeout(async () => { await wait(.5); n.textContent = c; }, 800);",
    # 輸入後延遲才查詢
    "setTimeout(async () => { await wait(.5); x.textContent = n.textContent = c; }, 800);",
], ids=["validate-first", "debounce"])
def test_query_sent_later(collector, query_site, tmp_path, script):
    flow = _custom(query_site, "<b id=x>OLD</b><b id=n>OLD</b><script>code.oninput = () => { const c = code.value;"
                   + script + "}</script>", _FILL + '  - read: {甲: {css: "#x"}, 乙: {css: "#n"}}')
    result = _run_steps(collector, tmp_path, flow, "AB")
    assert [(r.values["甲"], r.values["乙"]) for r in result.results] == [("A", "A"), ("B", "B")], result


def test_query_old_content_is_always_noted(collector, query_site, tmp_path):
    """等完仍留著查詢前的內容時照讀，但不可以無聲無息地成功。"""
    flow = _custom(query_site, "<b id=x>OLD</b><b id=n>OLD</b><script>code.oninput = async () => {"
                   "await wait(.1); x.textContent = code.value; await pause(9000); n.textContent = code.value; }</script>",
                   _FILL + '  - read: {甲: {css: "#x"}, 乙: {css: "#n"}}')
    result = _run_steps(collector, tmp_path, flow, "A")
    assert result.results[0].values["乙"] == "OLD"
    assert result.results[0].notes == ["有些內容和查詢前一樣"]


def test_query_inside_list_row(collector, query_site, tmp_path):
    """別列先變不算；同一筆的內容才算。"""
    row = "".join(f"<div class=row><b>{c}</b><button onclick=go(this)>Go</button><i>OLD</i></div>" for c in "AB")
    flow = _custom(query_site, row + """<script>async function go(button) {
        const mine = button.parentNode;
        for (const other of document.querySelectorAll(".row"))
          if (other !== mine) other.querySelector("i").textContent = "other" + Math.random();
        await wait(1);
        mine.querySelector("i").textContent = "值" + mine.querySelector("b").textContent;
      }</script>""", """
  - click: {css: button, then: none}
  - read: {名: {css: i}}""", items="{from: page, row: .row, fields: {id: {css: b}}, key: [id]}")
    result = _run_steps(collector, tmp_path, flow)
    assert [r.values["名"] for r in result.results] == ["值A", "值B"], result
    assert not any(r.notes for r in result.results)


def test_query_enter_no_data_ignores_old_list(collector, query_site, tmp_path):
    flow = _custom(query_site, """<ul><li><b>OLD</b></li></ul><script>code.oninput = () => setTimeout(() =>
        document.body.insertAdjacentHTML("beforeend", "<p id=empty>NONE</p>"), 600);</script>""",
                   "  - read: {名: {css: b}}", enter="""enter:
  - fill: {css: "#code", value: A}
  - wait: {css: ul, no_data: "#empty"}""", items="{from: page, row: li, fields: {id: {css: b}}, key: [id]}")
    result = _run_steps(collector, tmp_path, flow)
    assert not result.results and result.status == "done" and "查無資料" in result.warnings, result


def test_query_nested_iframe(collector, query_site, tmp_path):
    query_site.pages["/outer"] = """<iframe id=leaf src=/inside></iframe><script>
        onmessage = e => document.querySelector("#leaf").contentWindow.postMessage(e.data, "*")</script>"""
    query_site.pages["/inside"] = """<table><tr><td>OLD</td></tr></table><script>onmessage = async e => {
        await fetch("/wait?s=.7"); document.querySelector("td").textContent = e.data; }</script>"""
    flow = _custom(query_site, """<iframe id=outer src=/outer></iframe><script>code.oninput = () =>
        document.querySelector("#outer").contentWindow.postMessage(code.value, "*")</script>""",
                   _FILL + '  - read_table: {frame: "#leaf", name: 明細, row: tr, fields: {值: {css: td}}}')
    result = _run_steps(collector, tmp_path, flow, "AB")
    assert [rows for _, rows in _seen(result)] == [["A"], ["B"]], result


@pytest.mark.parametrize("action", [_FILES, _DETAIL_ROWS], ids=["files", "rows"])
def test_query_busy_second_result(collector, query_site, tmp_path, action):
    """第二個結果仍在更新，不能因第一個已換新就讀取舊列或下載舊檔。"""
    flow = _custom(query_site, """
      <table><tr><td>OLD1</td></tr><tr><td>OLD2</td></tr></table>
      <a class=pdf download=doc.pdf href="data:application/pdf,OLD1">doc</a>
      <a class=pdf download=doc.pdf href="data:application/pdf,OLD2">doc</a>
      <script>
      const rows = document.querySelectorAll("tr"), links = document.querySelectorAll("a");
      code.oninput = async () => {
        const c = code.value;
        rows[0].cells[0].textContent = c + "1";
        links[0].href = "data:application/pdf," + c + "1";
        for (const el of [rows[1], links[1]]) el.setAttribute("aria-busy", "true");
        await pause(2000);
        rows[1].cells[0].textContent = c + "2";
        links[1].href = "data:application/pdf," + c + "2";
        for (const el of [rows[1], links[1]]) el.removeAttribute("aria-busy");
      };</script>""", _FILL + action)
    result = _run_steps(collector, tmp_path, flow, "AB")
    assert result.ok == 2, result
    if action == _FILES:
        assert {p.name: p.read_bytes() for p in tmp_path.glob("*.pdf")} == {
            f"{c}_{i}.pdf": f"{c}{i}".encode() for c in "AB" for i in (1, 2)}
    else:
        assert [rows for _, rows in _seen(result)] == [["A1", "A2"], ["B1", "B2"]]
    assert not any(r.notes for r in result.results)


def test_query_busy_parent_after_validation(collector, query_site, tmp_path):
    flow = _custom(query_site, """
      <b id=x>OLD</b><section id=panel><b id=n>OLD</b></section>
      <script>code.oninput = async () => {
        panel.setAttribute("aria-busy", "true");
        await wait(.1);
        x.textContent = code.value;
        await pause(3300);
        n.textContent = code.value;
        panel.removeAttribute("aria-busy");
      };</script>""", _FILL + '  - read: {代號: {css: "#x"}, 公司: {css: "#n"}}')
    result = _run_steps(collector, tmp_path, flow, "AB")
    assert [(r.values["代號"], r.values["公司"]) for r in result.results] == [("A", "A"), ("B", "B")]
    assert result.ok == 2 and not any(r.notes for r in result.results)


@pytest.mark.parametrize("change,note", [(True, "有些內容和查詢前一樣"), (False, "內容沒有變")])
def test_query_busy_at_deadline(collector, query_site, tmp_path, monkeypatch, change, note):
    monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", 1.5)
    body = """<b id=x>OLD</b><b id=n>OLD</b>
      <script>code.oninput = () => {
        n.setAttribute("aria-busy", "true");
        CHANGE
      };</script>""".replace("CHANGE", "x.textContent = code.value;" if change else "")
    flow = _custom(query_site, body, _FILL + '  - read: {代號: {css: "#x"}, 公司: {css: "#n"}}')
    result = _run_steps(collector, tmp_path, flow, "A")
    assert result.ok == 1 and result.results[0].values["公司"] == "OLD"
    assert note in result.results[0].notes


def test_query_busy_shadow_host_at_deadline(collector, query_site, tmp_path, monkeypatch):
    monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", 1.5)
    flow = _custom(query_site, """<section id=panel></section><script>
      const root = panel.attachShadow({mode: "open"});
      root.innerHTML = "<b id=n>OLD</b>";
      code.oninput = () => {
        panel.setAttribute("aria-busy", "true");
        root.querySelector("#n").textContent = code.value;
      };</script>""", _FILL + '  - read: {公司: {css: "#n"}}')
    result = _run_steps(collector, tmp_path, flow, "A")
    assert result.ok == 1 and result.results[0].values["公司"] == "A"
    assert "等待逾時，網頁仍在更新" in result.results[0].notes
