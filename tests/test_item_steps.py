"""0.4.2 實際瀏覽器與檔案驗收。"""
from types import SimpleNamespace
import pytest

from test_web_collect import query_site
from webrelay.contracts.model import Cues, Start, Step, ITEM, Flow
from webrelay.contracts.driver import DriverError
from webrelay.drivers.browser import BrowserHost
from webrelay.drivers.web import WebDriver
from webrelay.engine import Session


@pytest.fixture
def web(tmp_path, query_site):
    host = BrowserHost(headless=True, root=tmp_path / "browser")
    host.downloads.directory = tmp_path / "Downloads"
    driver = WebDriver(headless=True, host=host, output_dir=tmp_path / "out")
    query_site.pages["/page"] = '<a download="報告" href="data:application/pdf,%25PDF-1.4-a">下載</a>'
    driver.open(Start(system="web", url=str(query_site)))
    yield driver
    driver.close()
    host.close()


@pytest.mark.parametrize("mode", ["same", "tab", "beside"])
def test_relative_item_steps(web, query_site, tmp_path, mode):
    target = 'target="_blank"' if mode == "tab" else ""
    rows = []
    for i in range(1, 6):
        query_site.pages[f"/r{i}"] = f'<a download="f.pdf" href="data:application/pdf,%25PDF-{i}">檔案</a>'
        rows.append(f'<li><a href="/r{i}" {target}>標題{i}</a><button onclick="location.href=\'/r{i}\'">開啟</button></li>')
    query_site.pages["/page"] = "<ul>" + "".join(rows) + "</ul>"
    web.page.reload()
    def item(n):
        return web.locate(Cues(css=f"li:nth-of-type({n}) a")).element
    demo = item(2)
    clicked = web.locate(Cues(css="li:nth-of-type(4) " + ("button" if mode == "beside" else "a"))).element
    hit, path = web.item_target(demo.ref, clicked.ref)
    assert hit.label == "標題4"
    assert all(x not in str(path) for x in ("標題", "r4", "nth-of-type"))
    for i in range(1, 6):
        step = Step(element=ITEM, action="click", args={"item_path": path})
        session = Session(SimpleNamespace(), lambda *_: None, "build")
        session.driver, session.current_item = web, item(i)
        session._highlight = session.mark_element = lambda *a, **kw: None
        match = session.find(step, "auto", {})
        web.act(match.element.ref)
        assert web.page.url.endswith(f"/r{i}")
        path_out = web.download(web.locate(Cues(css="a")).element.ref, tmp_path, f"報告{i}")
        assert path_out.name == f"報告{i}.pdf" and path_out.read_bytes() == f"%PDF-{i}".encode()
        if not web.close_popup():
            web.back()
    assert [p.url for p in web.page.context.pages if p.url != "edge://downloads-hub/"] == [str(query_site)]


def test_trial_duplicate_stops_before_third(tmp_path):
    session = Session(SimpleNamespace(), lambda *_: None, "build")
    asked = []
    session.choose = lambda text, choices, **kw: asked.append((text, [c.label for c in choices])) or "accept"
    session.say = lambda *a, **kw: None
    loop = Step(id="s1", action="loop", loop="elements", steps=[Step(id="s2", action="download")])
    file = tmp_path / "a"
    file.write_bytes(b"same")
    session._check_trial_pair(loop, 1, [], [file])
    second = tmp_path / "b"
    second.write_bytes(b"same")
    session._check_trial_pair(loop, 2, [], [second])
    assert "第 2 筆和第 1 筆" in asked[0][0]
    assert asked[0][1] == ["重新示範", "這是對的"]
    assert loop.args["trial_notes"]


def test_manual_and_step(web, tmp_path):
    host = web._host
    files = []
    host.downloads.notify = lambda path, manual: files.append((path, manual))
    out = tmp_path / "out"
    host.downloads.set_run(out)
    for i in range(2):
        tab = web.page if not i else web.page.context.new_page()
        tab.set_content(f'<a download="報告" href="data:application/pdf,%25PDF-{i}">下載</a>')
        with tab.expect_download() as pending:
            tab.locator("a").click()
        pending.value.failure()
        host.pump()
    web.download(web.locate(Cues(css="a")).element.ref, out, "另存")
    host.pump()
    host.close()
    assert [(p.name, manual, p.read_bytes()) for p, manual in files] == [
        ("報告.pdf", True, b"%PDF-0"), ("報告 (2).pdf", True, b"%PDF-1"), ("另存.pdf", False, b"%PDF-0")]
    assert len(list(out.iterdir())) == 3


def test_build_keeps_file_after_close(web):
    host = web._host
    web.page.set_content('<a download="building.pdf" href="data:application/pdf,%25PDF-B">檔</a>')
    with web.page.expect_download() as dl:
        web.page.locator("a").click()
    dl.value.failure()
    host.pump()
    host.close()
    assert (host.downloads.directory / "building.pdf").read_bytes() == b"%PDF-B"


def test_login_rejected(web, tmp_path):
    web.page.set_content('<a download="a.pdf" href="data:text/html,%3Chtml%3Elogin">下載</a>')
    with pytest.raises(DriverError, match="網頁|登入"):
        web.download(web.locate(Cues(css="a")).element.ref, tmp_path, "a.pdf")
    assert not (tmp_path / "a.pdf").exists()


def test_open_by_id(tmp_path, monkeypatch):
    from webrelay.downloads import DownloadRegistry
    out = tmp_path / "out"
    out.mkdir()
    registry = DownloadRegistry(out, tmp_path / "Downloads")
    opened = []
    monkeypatch.setattr(registry, "_launch", lambda *a: opened.append(a))
    for name in ("memo.pdf", "program.EXE", "a.bat", "a.lnk", "script.js"):
        p = out / name
        p.write_bytes(b"data")
        file = registry.register(p)
        registry.open(file["id"], folder=True)
        assert opened[-1] == (p, True)
        if name == "memo.pdf":
            registry.open(file["id"], folder=False)
            assert opened[-1] == (p, False)
        else:
            assert not file["can_open"]
            with pytest.raises(ValueError):
                registry.open(file["id"], folder=False)
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"outside")
    with pytest.raises(ValueError):
        registry.register(outside)
    with pytest.raises(ValueError):
        registry.open(str(outside), folder=True)


@pytest.mark.parametrize("duplicate", [False, True])
def test_prove_demo_then_two_more(web, query_site, tmp_path, duplicate):
    from webrelay.contracts.model import Element
    from webrelay.engine import text as T

    query_site.pages["/page"] = "<ul>" + "".join(
        f'<li><a href="/r{i}">標題{i}</a><button onclick="location.href=\'/r{i}\'">開啟</button></li>'
        for i in range(1, 6)) + "</ul>"
    for i in range(1, 6):
        query_site.pages[f"/r{i}"] = f'<a id="get" download="f.pdf" href="data:application/pdf,%25PDF-{0 if duplicate else i}">檔案</a>'
    web.page.reload()
    demo = web.locate(Cues(css="li:nth-of-type(2) a")).element
    clicked = web.locate(Cues(css="li:nth-of-type(4) button")).element
    dictionary = {"入口": Element(cues=demo.cues), "檔案": Element(cues=Cues(css="#get"))}
    engine = SimpleNamespace(store=SimpleNamespace(dictionary=lambda: dictionary), output_dir=tmp_path)
    s = Session(engine, lambda *_: None, "build")
    s.driver = web
    s.active_loop = loop = Step(id="s1", action="loop", loop="elements", item="入口")
    s.flow = Flow(steps=[loop])
    s.active_item = s.current_item = demo
    s._list_page, s._list_url = web.page, web.page.url
    s.saved, s.try_values, s.overrides, s.status, s._demo, s.outputs = {}, {}, {}, {}, {}, []
    s._highlight = s.mark_element = s.unlight = s.emit_steps = lambda *a, **kw: None
    messages = []
    s.say = lambda msg, **kw: messages.append(msg)
    s.pick_element = lambda *a, **kw: clicked
    step = s._define(T.CLICK)
    assert step.element == ITEM and "標題4" not in str(step.to_dict())
    assert "已換成用這一筆示範" in messages
    step.id = "s2"
    loop.steps = [step, Step(id="s3", action="download", element="檔案", args={"filename": "報告"})]
    questions = []
    def choose(text, choices, **kw):
        if "同一個內容" in text:
            questions.append((text, len(list(tmp_path.glob("*.pdf")))))
            return "accept"
        return T.YES
    s.choose = choose
    loop.anchor = s._current_anchor(marker="入口")
    for child in loop.steps:
        s._try(child)
    s._end_loop()
    assert s.active_loop is None, messages
    assert web.page.url == str(query_site)
    assert [p.read_bytes() for p in (tmp_path / "報告.pdf", tmp_path / "報告 (2).pdf", tmp_path / "報告 (3).pdf")] == [
        f"%PDF-{0 if duplicate else n}".encode() for n in (4, 1, 2)]
    if duplicate:
        assert questions[0] == ("第 2 筆和第 1 筆打開了同一個內容（第 2 步）", 2)
        assert loop.args["trial_notes"][0] == questions[0][0]
    else:
        assert not questions
    # 經過序列化後，用執行器跑完整清單，驗證下載通知和完成卡對應同一批檔案。
    from webrelay.engine import Engine
    out = tmp_path / "run"
    dictionary["入口"] = web.list_anchor(web.locate(Cues(css="li:nth-of-type(2) a")).element)
    engine.store.save_run = lambda record: None
    host = web._host
    runner = Engine(engine.store, None, None, tmp_path / "runs", out, host=host)
    loop.pick = "all"
    run_flow = Flow.from_dict(s.flow.to_dict())
    events = []
    run = runner._session = Session(runner, lambda *a: events.append(a), "run", flow=run_flow)
    run.driver = web
    run._ask_repair_question = lambda _, exc, *rest: pytest.fail(str(exc))
    run.choose = lambda *a, **kw: T.NO
    run.main_run(run_flow, [{}], "auto")
    card = next(data["payload"] for kind, data in events if kind == "message" and data["kind"] == "done")
    assert card["files"] == [data for kind, data in events if kind == "download"]
    assert len(card["files"]) == 5 and all(not f["manual"] for f in card["files"])
    for i, file in enumerate(card["files"], 1):
        expected = out / ("報告.pdf" if i == 1 else f"報告 ({i}).pdf")
        assert runner.files.files[file["id"]] == expected
        assert expected.read_bytes() == f"%PDF-{0 if duplicate else i}".encode()


def test_table_field_changes_per_item(web):
    web.page.set_content("<table><thead><tr><th>名稱</th><th>代碼</th></tr></thead><tbody>" +
                         "".join(f"<tr><td><a href='#'>{i}號</a></td><td>C{i}</td></tr>" for i in range(3)) +
                         "</tbody></table>")
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.driver = web
    rows = web.similar(web.locate(Cues(css="tbody tr:first-child a")).element.ref)
    s.active_item, _ = web.item_target(rows[1].ref, rows[1].ref)
    value = s._literal("C1")
    assert value.column == "代碼" and not value.value
    values = []
    for row in rows:
        s.current_item = row
        values.append(s.value_of(value, {}))
    assert values == ["C0", "C1", "C2"]


def test_attached_step_restores_native_downloads(tmp_path):
    import json
    import os
    from playwright.sync_api import sync_playwright
    from webrelay.drivers.browser import installed_browsers
    exe = os.getenv("WEBRELAY_BROWSER") or os.getenv("UI_TEST_BROWSER")
    channels = installed_browsers()
    if not exe and not channels:
        pytest.skip("找不到已安裝的 Chrome 或 Edge")
    options = {"executable_path": exe} if exe else {"channel": channels[0]}
    profile = tmp_path / "profile"
    native = tmp_path / "native"
    native.mkdir()
    (profile / "Default").mkdir(parents=True)
    (profile / "Default/Preferences").write_text(json.dumps({"download": {"default_directory": str(native)}}))
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(profile, **options,
                                                       args=["--remote-debugging-port=0"], headless=True)
        try:
            page = context.pages[0]
            page.set_content('<a download="site.pdf" href="data:application/pdf,%25PDF-X">檔</a>')
            context.new_cdp_session(page).send("Browser.setDownloadBehavior", {"behavior": "default"})
            port = (profile / "DevToolsActivePort").read_text().splitlines()[0]
            host = BrowserHost()
            host.mode = "attached"
            host.connection = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", no_defaults=True)
            host.context = host.connection.contexts[0]
            host.selected = host.context.pages[0]
            driver = WebDriver(host=host)
            driver._context = host.context
            driver._page = host.selected
            el = driver.locate(Cues(css="a")).element
            result = driver.download(el.ref, tmp_path / "out", "step", timeout=5)
            assert result.name == "step.pdf" and result.read_bytes() == b"%PDF-X"
            assert (native / "site.pdf").read_bytes() == b"%PDF-X"
            page.set_content('<a download="next.pdf" href="data:application/pdf,%25PDF-Y">檔</a>')
            with page.expect_download(timeout=5000) as pending:
                page.locator("a").click()
            pending.value.failure()
            assert (native / "next.pdf").read_bytes() == b"%PDF-Y"
            host.connection.close()
        finally:
            context.close()


def test_record_before_navigation(web, query_site):
    query_site.pages["/page"] = "<ul>" + "".join(
        f'<li><a href="/r{i}">標題{i}</a><button onclick="location.href=\'/r{i}\'">開啟</button></li>'
        for i in range(1, 6)) + "</ul>"
    web.page.reload()
    demo = web.locate(Cues(css="li:nth-of-type(2) a")).element
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.driver = web
    s.active_loop = Step(id="s1", action="loop", loop="elements")
    s.active_item = s.current_item = demo
    s._list_page, s._list_url = web.page, web.page.url
    s.ask_multi = lambda *a: ["a1"]
    s.mark_element = s.emit_steps = lambda *a, **kw: None
    s.pending_safe, s.insert_at, s.status, s._demo = False, None, {}, {}
    def record(*a, **kw):
        web.start_watch(False)
        web.page.locator("li button").nth(3).click()
        action = web.watch_user(1)
        web.stop_watch()
        return None, [action]
    s.ask_point = record
    s._manual()
    child = s.active_loop.steps[0]
    assert child.element == ITEM and child.args["item_path"]["parts"] == [["BUTTON", 0]]
    assert s.active_item.label == "標題4"
    assert "標題4" not in str(child.to_dict())


def test_extension_from_response_or_signature(web, tmp_path):
    for n, mime, body, ext in [(1, "application/pdf", b"no magic", ".pdf"),
                               (2, "application/octet-stream", b"%PDF-data", ".pdf")]:
        url = web.page.url + f"/file{n}"
        web.page.route(url, lambda route: route.fulfill(
            content_type=mime, headers={"Content-Disposition": "attachment; filename=untitled"}, body=body))
        web.page.set_content(f'<a href="{url}">檔案</a>')
        dest = web.download(web.locate(Cues(css="a")).element.ref, tmp_path, f"a{n}", timeout=4)
        assert (dest.name, dest.read_bytes()) == (f"a{n}{ext}", body)


def test_idle_and_run_notifications(web, tmp_path):
    from webrelay.engine import Engine
    host = web._host
    events = []
    engine = Engine(None, None, None, tmp_path / "runs", tmp_path / "out", host=host)
    engine.idle_emit = lambda *a: events.append(a)
    def download():
        with web.page.expect_download() as pending:
            web.page.locator("a").click()
        pending.value.failure()
        host.pump()
    download()
    assert events[-1][0] == "download"
    assert events[-1][1]["name"] == "報告.pdf"
    assert engine.files.files[events[-1][1]["id"]].parent == host.downloads.directory
    s = engine._session = Session(engine, lambda *a: events.append(a), "run", flow=Flow())
    s.outputs, s.download_files = [], []
    host.downloads.set_run(engine.output_dir)
    download()
    assert s.outputs == ["報告.pdf"] and s.download_files == [events[-1][1]]
    assert s.download_files[0]["manual"] and (engine.output_dir / "報告.pdf").read_bytes() == b"%PDF-1.4-a"


def test_anchor_survives_replacement_of_demo(web):
    web.page.set_content('<ul id="list"><li><a id="k1" href="/1">A</a></li><li><a id="k2" href="/2">B</a></li></ul>')
    demo = web.locate(Cues(css="#k2")).element
    anchor = web.list_anchor(demo)
    assert "k2" not in str(anchor.cues.to_dict()) and anchor.label != "B"
    web.page.set_content('<ul id="list"><li><a id="k3" href="/3">C</a></li><li><a id="k4" href="/4">D</a></li></ul>')
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.overrides = {}
    s.element_of = lambda name: anchor
    s.driver = web
    assert [key for key, _, _ in s._scan_loop_items(Step(action="loop", item="入口"))] == ["C", "D"]


def test_repeat_url_can_redo():
    session = Session(SimpleNamespace(), lambda *_: None, "build")
    prompts = []
    session.choose = lambda text, choices: prompts.append(text) or "redo"
    loop = Step(action="loop", loop="elements", steps=[Step(action="click")])
    assert session._check_trial_pair(loop, 1, ["https://example.org/a"], [])
    assert not session._check_trial_pair(loop, 2, ["https://example.org/a"], [])
    assert prompts == ["第 2 筆和第 1 筆打開了同一個內容（第 1 步）"]
    assert "trial_notes" not in loop.args


def test_open_endpoint_accepts_only_registered_files(tmp_path, monkeypatch):
    from webrelay import server
    from webrelay.downloads import DownloadRegistry
    root = tmp_path / "saved"
    root.mkdir()
    registry = DownloadRegistry(root)
    monkeypatch.setattr(server.services, "engine", SimpleNamespace(files=registry))
    calls = []
    monkeypatch.setattr(registry, "_launch", lambda *a: calls.append(a))
    doc = root / "one.pdf"
    doc.write_bytes(b"test")
    file_id = registry.register(doc)["id"]
    client = server.app.test_client()
    url = "/api/download/open"
    for payload in ({"path": str(doc)}, {"id": str(doc), "folder": True},
                    {"id": file_id, "folder": "false"}, {"id": file_id, "folder": True, "path": str(doc)}):
        assert client.post(url, json=payload).status_code == 400
    assert calls == []
    assert client.post(url, json={"id": file_id, "folder": False}).status_code == 200
    assert calls == [(doc, False)]
    doc.unlink()
    assert client.post(url, json={"id": file_id, "folder": True}).status_code == 400
    assert calls == [(doc, False)]


def test_outside_button_asks_then_uses_current_item(web):
    from webrelay.engine import text as T
    web.page.set_content('<ul><li><a href="/1">甲</a></li><li><a href="/2">乙</a></li></ul>'
                         '<button id="a">下載甲</button><button id="b">下載乙</button>')
    first = web.locate(Cues(css="li:first-child a")).element
    outside = web.locate(Cues(css="#a")).element
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.active_loop = Step(action="loop", loop="elements")
    s.active_item = s.current_item = first
    s._list_page, s._list_url = web.list_location()
    s.driver = web
    s.pick_element = lambda *a, **kw: outside
    questions = []
    s.choose = lambda question, options: questions.append(question) or T.YES
    s._highlight = s.mark_element = lambda *a, **kw: None
    step = s._define(T.CLICK)
    assert len(questions) == 1 and "甲" not in str(step.to_dict())
    s.current_item = web.locate(Cues(css="li:last-child a")).element
    assert s.find(step, "auto", {}).element.cues.text == "下載乙"


def test_direct_item_save_is_not_automatically_replayed():
    from webrelay.contracts.driver import ScannedElement
    from webrelay.engine import text as T
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.active_loop = Step(action="loop", loop="elements")
    s.active_item = ScannedElement("w1", "button", Cues(text="儲存"), label="儲存")
    s.pick_element = lambda *a, **kw: ITEM
    step = s._define(T.CLICK)
    assert step.element == ITEM and step.saves_data


@pytest.mark.parametrize("demo,icons", [(1,False),(2,False),(3,True)])
def test_changed_buttons(web, tmp_path, demo, icons):
    rows = []
    for i, buttons in enumerate(["D","VD","DV","V"],1):
        row = f'<li><a href="#">{i}號</a>'
        for b in buttons:
            label = "下載" if b == "D" else "檢視"
            inside = f'<i class="icon-{b}"></i>' if icons else label
            row += f"""<button onclick="window.last='{b}{i}';let a=document.createElement('a');a.download='x.pdf';a.href='data:application/pdf,%25PDF-{b}{i}';a.click()">{inside}</button>"""
        rows.append(row+"</li>")
    web.page.set_content("<ul>"+"".join(rows)+"</ul>")
    anchor = web.locate(Cues(css=f"li:nth-child({demo}) a")).element
    clicked = web.locate(Cues(css=f"li:nth-child({demo}) button:nth-of-type({2 if demo==2 else 1})")).element
    _, path = web.item_target(anchor.ref, clicked.ref)
    actual = []
    for i, item in enumerate(web.similar(anchor.ref),1):
        if i == 4:
            with pytest.raises(DriverError):
                web.resolve_item(item.ref,path)
            break
        target = web.resolve_item(item.ref,path)
        file = web.download(target.ref,tmp_path,str(i),timeout=3)
        actual.append((web.page.evaluate("last"),file.read_bytes()))
    assert actual == [(f"D{i}",f"%PDF-D{i}".encode()) for i in range(1,4)]


def test_dynamic_detail_links(web,tmp_path):
    from webrelay.engine import text as T
    s = Session(SimpleNamespace(),lambda *_:None,"build")
    s.driver = web
    s.active_loop = Step(action="loop",loop="elements")
    s._list_page,s._list_url = web.list_location()
    s._highlight = s.mark_element = lambda *a,**kw:None
    s.choose = lambda text, options, **kw: options[0].id
    s.ask_text = lambda *a,**kw:"報告"
    for i in [2,1,3,4,5]:
        s.active_item = s.current_item = SimpleNamespace(label=f"課程{i}")
        web.page.evaluate(f"history.replaceState(null,'','/detail/{i}')")
        links = [f"""<section><h3>{title}</h3><a onclick="window.last='{key}{i}'" id="{key}_7100{i}" download="{name}{i}.pdf" href="data:application/pdf,%25PDF-{key}{i}">下載 {name}{i}.pdf</a></section>"""
                 for title,key,name in [("教材","file","講義"),("說明","other","須知")]]
        web.page.set_content("".join(links[::1 if i%2 else -1]))
        if i==2:
            s.pick_element = lambda *a,**kw:web.locate(Cues(css="#file_71002")).element
            step = s._define(T.DOWNLOAD)
            assert all(x not in str(step.to_dict()) for x in ["71002","講義2","/detail/2"])
        hit = s.find(step,"auto",{}).element
        file = web.download(hit.ref,tmp_path,str(i),timeout=3)
        assert (web.page.evaluate("last"),file.read_bytes()) == (f"file{i}",f"%PDF-file{i}".encode())


def test_pending_does_not_wait(tmp_path):
    from webrelay.downloads import Downloads
    manager = Downloads()
    calls = []
    manager.pending.append((SimpleNamespace(failure=lambda: calls.append(True)),tmp_path,SimpleNamespace(done=lambda:False)))
    manager.flush()
    assert manager.pending and not calls


def test_office_extensions(tmp_path):
    from webrelay.downloads import DownloadRegistry
    registry = DownloadRegistry(tmp_path)
    for ext in "xls doc ppt zip odt ods xml".split():
        path = tmp_path / ("a."+ext)
        path.touch()
        assert registry.register(path)["can_open"]


@pytest.mark.serial
def test_slow_manual_download(web):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    import time

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Disposition", "attachment; filename=slow.pdf")
            self.send_header("Content-Type", "application/pdf")
            self.end_headers()
            self.wfile.write(b"%PDF-start")
            time.sleep(2)
            self.wfile.write(b"-end")

    server = ThreadingHTTPServer(("127.0.0.1",0), Slow)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        notices = []
        web._host.downloads.progress = notices.append
        web.page.set_content(f'<a href="http://127.0.0.1:{server.server_port}/">取檔</a>')
        with web.page.expect_download(timeout=5000) as pending:
            web.page.locator("a").click()
        start = time.monotonic()
        web.watch_user(.1)
        assert time.monotonic()-start < 1
        assert "下載中" in notices
        from webrelay.engine.util import Stopped
        s = Session(SimpleNamespace(), lambda *_: None, "build")
        web._host.downloads.check_stop = s.check_stop
        timer = threading.Timer(0.1, s.stop)
        timer.start()
        start = time.monotonic()
        with pytest.raises(Stopped):
            web._host.downloads.wait_pending()
        assert time.monotonic()-start < 1
        timer.join()
        pending.value.failure()
        web._host.pump()
        assert (web._host.downloads.directory/"slow.pdf").read_bytes() == b"%PDF-start-end"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("needs_point", [False, True])
def test_detail_trial_recovery(web, query_site, tmp_path, needs_point):
    from webrelay.contracts.model import Element
    from webrelay.engine import text as T

    query_site.pages["/page"] = "<ul>"+"".join(
        f'<li><a href="/unit{i}">課程{i}</a></li>' for i in range(1,6))+"</ul>"
    for i in range(1,6):
        first = i == 1 or not needs_point
        heading, name = ("教材", "筆記") if first else ("講義", "投影片")
        tag = "a" if i == 1 else "button"
        query_site.pages[f"/unit{i}"] = f"""
        <section><h3>說明</h3><a download="misc.pdf" href="data:application/pdf,%25PDF-wrong">下載 說明.pdf</a></section>
        <section><h3>{heading}</h3><{tag} id="file_7100{i}" onclick="localStorage.last='{i}';let a=document.createElement('a');a.download='file.pdf';a.href='data:application/pdf,%25PDF-{i}';a.click()">下載 {name}{i}.pdf</{tag}></section>"""
    web.page.reload()
    demo = web.locate(Cues(css="li:first-child a")).element
    anchor = web.list_anchor(demo)
    store = SimpleNamespace(dictionary=lambda: {"入口": Element(cues=anchor.cues)})
    s = Session(SimpleNamespace(store=store, output_dir=tmp_path), lambda *_: None, "build")
    s.driver = web
    s._list_page, s._list_url = web.list_location()
    s.active_item = s.current_item = demo
    loop = s.active_loop = Step(id="s1", action="loop", loop="elements", item="入口")
    loop.anchor = s._current_anchor(marker="入口")
    s._highlight = s.mark_element = s.unlight = lambda *a, **kw: None
    s.saved, s.try_values, s.overrides, s._demo, s.outputs = {}, {}, {}, {}, []
    web.act(demo.ref)
    s.choose = lambda text, options, **kw: options[0].id
    s.say = lambda *a, **kw: None
    s.ask_text = lambda *a, **kw: "報告"
    picks = []
    def pick(*a, **kw):
        picks.append(web.page.url)
        return web.locate(Cues(css='[id^="file_"]')).element
    s.pick_element = pick
    step = s._define(T.DOWNLOAD)
    step.id = "s3"
    loop.steps = [Step(id="s2",action="click",element=ITEM), step]
    clicked = []
    def saved(path, manual):
        clicked.append((web.page.evaluate("localStorage.last"), path.read_bytes()))
    web._host.downloads.notify = saved
    s.do_action(step,s.find(step,"build",{}),{},"build")
    s._demo[step.id] = s._trial_result(step)
    web.back()
    assert s._prove_items(loop)
    assert len(picks) == 1 + int(needs_point)
    for i in (4,5):
        web.act(web.locate(Cues(css=f"li:nth-child({i}) a")).element.ref)
        s.do_action(step,s.find(step,"auto",{}),{},"auto")
        web.back()
    assert clicked == [(str(i),f"%PDF-{i}".encode()) for i in range(1,6)]


@pytest.mark.parametrize("detail",[False,True])
def test_download_purpose_survives_reordering(web,tmp_path,detail):
    def controls(i, names):
        return "".join(f"""<button onclick="window.last='{key}{i}';let a=document.createElement('a');a.download='x.pdf';a.href='data:application/pdf,%25PDF-{key}{i}';a.click()">下載 {label}{i}.pdf</button>"""
                       for key,label in names)
    right, wrong = ("doc","講義"), ("other","解答")
    cases = [[right,wrong] if detail else [right], [wrong,right], [wrong]]
    if not detail:
        web.page.set_content("<ul>"+"".join(f'<li><a href="#">課程{i}</a>{controls(i,c)}</li>'
                                             for i,c in enumerate(cases,1))+"</ul>")
        items = web.similar(web.locate(Cues(css="li:first-child a")).element.ref)
        clicked = web.locate(Cues(css="li:first-child button")).element
        _, path = web.item_target(items[0].ref,clicked.ref)
    for i, names in enumerate(cases,1):
        if detail:
            web.page.set_content("<section><h3>教材</h3>"+controls(i,names)+"</section>")
            if i == 1:
                path = web.detail_path(web.locate(Cues(css="button:first-of-type")).element.ref)
        ref = None if detail else items[i-1].ref
        if i == 3:
            with pytest.raises(DriverError):
                web.resolve_item(ref,path)
            return
        hit = web.resolve_item(ref,path)
        out = web.download(hit.ref,tmp_path,str(i),timeout=3)
        assert (web.page.evaluate("last"),out.read_bytes()) == (f"doc{i}",f"%PDF-doc{i}".encode())


def _shown(el):
    return (el.cues.text or el.label or "").strip()


def _press(call):
    try:
        return _shown(call())
    except DriverError:
        return None


@pytest.mark.parametrize("word", ["匯出", "明細", "取件", "調閱", "Retrieve", "下載"])
@pytest.mark.parametrize("demo", [1, 2])
def test_row_button_is_never_replaced_by_position(web, word, demo):
    """按鈕的字不在任何清單裡也要認得；沒有的那一列就是找不到，不可以按同位置的另一個。"""
    rows = [[word], ["核對", word], [word, "核對"], ["核對"]]
    web.page.set_content("<ul>" + "".join(
        f"<li><a href='#'>標題{i}</a>" + "".join(f"<button>{b}</button>" for b in r) + "</li>"
        for i, r in enumerate(rows, 1)) + "</ul>")
    items = web.similar(web.locate(Cues(css="li:first-child a")).element.ref)
    clicked = web.locate(Cues(css=f"li:nth-child({demo}) button:nth-of-type({demo})")).element
    _, path = web.item_target(items[0].ref, clicked.ref)
    assert [_press(lambda i=i: web.resolve_item(i.ref, path)) for i in items] == [word, word, word, None]


def _details(web, site, pages, demo_css="#t", frame=None):
    """在第 1 頁示範，回傳每一頁按到的東西與路徑。"""
    base = str(site).rsplit("/", 1)[0]
    for i, body in enumerate(pages, 1):
        site.pages[f"/d{i}"] = "<!doctype html><meta charset=utf-8>" + body
    web.page.goto(base + "/d1")
    from webrelay.contracts.model import Context
    el = web.locate(Cues(css=demo_css), Context(frame=frame)).element
    path = web.detail_path(el.ref, ["課程1"])
    out = []
    for i in range(1, len(pages) + 1):
        web.page.goto(f"{base}/d{i}")
        out.append(_press(lambda i=i: web.resolve_item(None, path, [f"課程{i}"], timeout=.6)))
    return path, out


@pytest.mark.parametrize("names", [
    ["lec_1.pdf", "lec_2.pptx", "syllabus.docx"],
    ["第一章講義.pdf", "HW1.pdf", "作業1解答.pdf"],
    ["課程1 說明.pdf", "課程2 說明.pdf", "課程3.zip"],
    ["lec_1.pdf", "My Notes on Consensus.pdf", "第 3 章 補充.docx"],
    ["My Notes on Consensus.pdf", "lec_1.pdf", "第 3 章 補充.docx"],
    ["講義(1).pdf", "作業（二）.docx", "第3章：補充.pdf"],
])
@pytest.mark.parametrize("word", ["下載", "取件", ""])
def test_detail_file_names_and_types_do_not_matter(web, query_site, names, word):
    pages = [f"""<nav><a href=/>首頁</a><a href=/x>說明</a></nav><h2>{n}</h2>
      <a {'id=t' if i == 1 else ''} download=true href="/files/99{i}07/download?frd=1">{word} {n}</a> (9 MB)"""
             for i, n in enumerate(names, 1)]
    path, out = _details(web, query_site, pages)
    assert out == [f"{word} {n}".strip() for n in names]
    assert not any(x in str(path) for x in ("lec", "第一章", "課程1", "9907", "99107", "pdf"))


def test_long_item_name_is_not_part_of_the_button(web):
    """清單上的名稱超過 80 字會被截斷，明細頁是完整的，仍然是同一個「調閱」。"""
    title = "Impossibility of distributed consensus with one faulty process. Fischer, Lynch, Paterson, Journal of the ACM"
    web.page.set_content('<button id=t>調閱 甲類</button>')
    path = web.detail_path(web.locate(Cues(css="#t")).element.ref, ["甲類"])
    web.page.set_content(f'<button>核對 {title}</button><button>調閱 {title}</button>')
    assert _shown(web.resolve_item(None, path, [title[:80]])).startswith("調閱")


def test_detail_chooses_by_name_not_order(web, query_site):
    def page(*names):
        return "<h2>附件</h2>" + "".join(
            f'<p><a {"id=t" if i == 0 else ""} href="/f/{n}.pdf">{n}.pdf</a></p>' for i, n in enumerate(names))
    path, out = _details(web, query_site, [
        page("合併財報A", "個別財報A"), page("個別財報B", "合併財報B"),
        page("更正公告C", "合併財報C", "個別財報C"), page("個別財報D")])
    assert out == ["合併財報A.pdf", "合併財報B.pdf", "合併財報C.pdf", None]
    assert path["choices"][0] == {"by": "name", "text": "合併"} and path["count"] == 2


def test_detail_two_alike_is_not_guessed(web, query_site):
    """示範的那一頁只有一個，這一頁有兩個：分不出來就說，不可以挑一個。"""
    one = '<a id=t download href="/f/a.pdf">下載 a.pdf</a>'
    path, out = _details(web, query_site, [one, one.replace("id=t", "") + '<a download href="/f/b.pdf">下載 b.pdf</a>'])
    assert out == ["下載 a.pdf", None]
    with pytest.raises(DriverError, match="2 個一樣的"):
        web.resolve_item(None, path, timeout=.3)


def test_detail_in_iframe_that_loads_late(web, query_site):
    for i in (1, 2):
        query_site.pages[f"/in{i}"] = f'<meta charset=utf-8><a id=t download href="/f{i}.pdf">調閱 f{i}.pdf</a>'
    base = str(query_site).rsplit("/", 1)[0]
    query_site.pages["/o1"] = '<iframe id=fr src="/in1"></iframe>'
    query_site.pages["/o2"] = """<script>setTimeout(() => {
        document.body.innerHTML = '<iframe id=fr src="/in2"></iframe>'; }, 700)</script>"""
    from webrelay.contracts.model import Context
    web.page.goto(base + "/o1")
    path = web.detail_path(web.locate(Cues(css="#t"), Context(frame="#fr")).element.ref)
    web.page.goto(base + "/o2")
    assert _shown(web.resolve_item(None, path, timeout=5)) == "調閱 f2.pdf"


def _build_and_run(web, query_site, tmp_path, pages, shown, choice=None):
    """從示範、試做、存檔再讀回，到正式執行。回傳下載到的內容、執行時的錯誤與建立時問的問題。"""
    from webrelay.contracts.model import Element
    from webrelay.engine import Engine, text as T
    query_site.pages["/page"] = "<ul>" + "".join(f'<li><a href="/c{i}">公司{i}</a></li>' for i in pages) + "</ul>"
    for i, names in pages.items():
        query_site.pages[f"/c{i}"] = "<h2>附件</h2>" + "".join(
            f'<p><a class="doc" id="f{n}{i}" download="{n}{i}.pdf" href="data:application/pdf,%25PDF-{n}{i}">'
            f'{shown.format(n=n, i=i)}</a></p>' for n in names)
    web.page.reload()
    demo = web.locate(Cues(css="li:first-child a")).element
    store = SimpleNamespace(dictionary=lambda: {"入口": Element(cues=anchor.cues)}, save_run=lambda record: None)
    anchor = web.list_anchor(demo)
    s = Session(SimpleNamespace(store=store, output_dir=tmp_path / "trial"), lambda *_: None, "build")
    s.driver = web
    s._list_page, s._list_url = web.list_location()
    s.active_item = s.current_item = web.item_target(demo.ref, demo.ref)[0]
    loop = s.active_loop = Step(id="s1", action="loop", loop="elements", item="入口", pick="all")
    s.flow = Flow(name="財報", start=Start(system="web", url=str(query_site)), steps=[loop])
    loop.anchor = s._current_anchor(marker="入口")
    s._highlight = s.mark_element = s.unlight = s.emit_steps = lambda *a, **kw: None
    s.saved, s.try_values, s.overrides, s._demo, s.outputs = {}, {}, {}, {}, []
    said, asked = [], []
    s.say = lambda text, **kw: said.append(text)
    s.ask_text = lambda *a, **kw: "報告"

    def choose(text, options, **kw):
        asked.append((text, [o.label for o in options]))
        return next(o.id for o in options if o.label == choice)
    s.choose = choose
    s.pick_element = lambda *a, **kw: web.locate(Cues(css=f"#f{pages[1][0]}1")).element
    web.act(demo.ref)
    step = s._define(T.DOWNLOAD)
    step.id = "s3"
    assert not any(x in str(step.to_dict()) for x in (f"f{pages[1][0]}1", "公司1", "財報1"))
    loop.steps = [Step(id="s2", action="click", element=ITEM), step]
    s.do_action(step, s.find(step, "build", {}), {}, "build")
    s._demo[step.id] = s._trial_result(step)
    web.back()
    assert s._prove_items(loop), said
    assert any(x.startswith("第 2 筆「公司2」：按「公司2」，按「") and x.endswith(".pdf") for x in said), said

    flow = Flow.from_dict(s.flow.to_dict())
    runner = Engine(store, None, None, tmp_path / "runs", tmp_path / "out", host=web._host)
    events = []
    run = runner._session = Session(runner, lambda *a: events.append(a), "run", flow=flow)
    run.driver = web
    errors = []

    def repair(_, exc, *rest):
        errors.append(str(exc))
        raise exc
    run._ask_repair_question = repair
    run.choose = lambda *a, **kw: T.NO
    try:
        run.main_run(flow, [{}], "auto")
    except DriverError:
        assert errors
    done = [runner.files.files[d["id"]].read_bytes().decode() for kind, d in events if kind == "download"]
    return done, errors, asked


@pytest.mark.parametrize("choice,expected", [
    ("名稱有「合併」的", [["合併1"], ["合併2"], ["合併3"], ["合併4"]]),
    ("全部下載", [["合併1", "個別1"], ["個別2", "合併2"], ["更正3", "合併3", "個別3"], ["個別4", "合併4"]]),
])
def test_build_trial_and_run_every_item(web, query_site, tmp_path, choice, expected):
    """逐筆比對檔案內容，並看得到試做時按了什麼。"""
    pages = {1: ["合併", "個別"], 2: ["個別", "合併"], 3: ["更正", "合併", "個別"], 4: ["個別", "合併"]}
    done, errors, asked = _build_and_run(web, query_site, tmp_path, pages, "{n}財報{i}.pdf", choice)
    assert asked == [("這一頁有 2 個一樣的按鈕或連結，每一筆要怎麼選？",
                      ["名稱有「合併」的", "第 1 個", "名稱有別的字…", "全部下載"])]
    assert not errors and done == ["%PDF-" + n for names in expected for n in names]


@pytest.mark.parametrize("shown", ["下載 {n} r{i}.pdf", "下載 {n}：r{i}.pdf", "下載 {n}（r{i}.pdf）", "下載 {n}(r{i}.pdf)",
                                   "下載 【{n}】r{i}.pdf", "下載 （{n}）r{i}.pdf", "{n}、r{i}.pdf"])
def test_run_stops_when_an_item_only_has_another_file(web, query_site, tmp_path, shown):
    """前三筆都有正式版，第四筆只有草稿：不可以下載草稿當成正式版。"""
    pages = {1: ["正式版"], 2: ["正式版"], 3: ["正式版"], 4: ["草稿"]}
    done, errors, asked = _build_and_run(web, query_site, tmp_path, pages, shown)
    assert done == ["%PDF-正式版1", "%PDF-正式版2", "%PDF-正式版3"]
    assert errors and "沒有示範的元素" in errors[0] and not asked


def test_teach_again_learns_from_two_examples(web, query_site):
    """一頁看不出固定文字時，再指一次就用兩筆的共同點，第三筆不用再指。"""
    names = ["My Notes on Consensus.pdf", "Reading List.pdf", "lec_3.pptx"]
    base = str(query_site).rsplit("/", 1)[0]
    for i, n in enumerate(names, 1):
        query_site.pages[f"/d{i}"] = f'<meta charset=utf-8><a href="/x">說明</a><a id=t{i} download href="/f/{i}">{n}</a>'
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.driver, s.current_item = web, SimpleNamespace(label="", ref="")
    s._highlight = s.mark_element = lambda *a, **kw: None
    said = []
    s.say = lambda text, **kw: said.append(text)
    web.page.goto(base + "/d1")
    path = s._settle_choice(web.detail_path(web.locate(Cues(css="#t1")).element.ref))
    step = Step(id="s2", action="download", element=ITEM, args={"detail_path": path, "find_timeout": .5})
    web.page.goto(base + "/d2")
    with pytest.raises(DriverError):
        s.find(step, "build", {})
    s.pick_element = lambda *a, **kw: web.locate(Cues(css="#t2")).element
    assert _shown(s._teach_again(step, {}, 2).element) == names[1]
    web.page.goto(base + "/d3")
    assert _shown(s.find(step, "auto", {}).element) == names[2]
    web.page.goto(base + "/d1")
    assert _shown(s.find(step, "auto", {}).element) == names[0]      # 第一筆也還認得


def _icon_rows(web, bodies, demo=1):
    """每一列一個按鈕（內容由 bodies 給），示範第 demo 列，回傳每一列實際按到的是第幾列的按鈕。"""
    web.page.set_content("<ul>" + "".join(
        f"<li><a href='#'>課程{i}</a>{body}</li>" for i, body in enumerate(bodies, 1)) + "</ul>")
    web.page.evaluate("""document.querySelectorAll('li').forEach((li, i) =>
        li.querySelectorAll('button').forEach((b) => { b.onclick = () => { window.clicked = i + 1; }; }))""")
    items = web.similar(web.locate(Cues(css="li:first-child a")).element.ref)
    clicked = web.locate(Cues(css=f"li:nth-child({demo}) button")).element
    _, path = web.item_target(items[0].ref, clicked.ref)
    out = []
    for item in items:
        web.page.evaluate("window.clicked = null")
        try:
            web.act(web.resolve_item(item.ref, path).ref)
        except DriverError:
            pass
        out.append(web.page.evaluate("window.clicked"))
    return out


SVG = '<svg width="12" height="12"><path d="M 0 0 {}"/></svg>'


@pytest.mark.parametrize("right,wrong", [
    ('<button class="tool"><i class="download"></i></button>', '<button class="tool"><i class="preview"></i></button>'),
    ('<button class="tool"><span class="download"></span></button>', '<button class="tool"><span class="preview"></span></button>'),
    ('<button class="tool download"></button>', '<button class="tool preview"></button>'),
    ('<button class="tool act-101"></button>', '<button class="tool act-102"></button>'),
    ('<button aria-label="download">操作</button>', '<button aria-label="preview">操作</button>'),
    ('<button title="download">操作</button>', '<button title="preview">操作</button>'),
    ('<button aria-label="download">操作</button>', '<button>操作</button>'),
    ('<style>.go:before{content:"↓"}.look:before{content:"○"}</style><button class="tool go">操作</button>',
     '<button class="tool look">操作</button>'),
    ('<b id="x1" hidden>下載</b><button aria-labelledby="x1">操作</button>',
     '<b id="x2" hidden>預覽</b><button aria-labelledby="x2">操作</button>'),
    (f'<button>{SVG.format("H 5")}</button>', f'<button>{SVG.format("H 10")}</button>'),
    (f'<button>{SVG.format("H 5")}操作</button>', f'<button>{SVG.format("H 10")}操作</button>'),
    ('<button><svg width="9" height="9"><use href="#download"/></svg></button>',
     '<button><svg width="9" height="9"><use href="#preview"/></svg></button>'),
    ('<button><img width="9" height="9" src="/icon?name=download"></button>',
     '<button><img width="9" height="9" src="/icon?name=preview"></button>'),
    ('<button class="tool" style="width:9px;height:9px;background-image:url(/download.png)"></button>',
     '<button class="tool" style="width:9px;height:9px;background-image:url(/preview.png)"></button>'),
])
@pytest.mark.parametrize("demo", [1, 3])
def test_other_icon_or_label_is_another_button(web, right, wrong, demo):
    """文字、class 或位置相同，但圖示或標籤不同，就不是同一個按鈕。"""
    size = "<style>button,i,span{display:inline-block;min-width:9px;min-height:9px}</style>"
    assert _icon_rows(web, [size + right, size + wrong, size + right], demo) == [1, None, 3]


@pytest.mark.parametrize("bodies", [
    ['<button class="tool active"><i class="download"></i></button>', '<button class="tool"><i class="download"></i></button>'],
    ['<button class="b_103741"><i class="download"></i></button>', '<button class="b_103742"><i class="download"></i></button>'],
    ['<button title="下載 a1.pdf">下載</button>', '<button title="下載 b2.docx">下載</button>'],
    ['<button title="下載 課程1">下載</button>', '<button title="下載 課程2">下載</button>'],
])
def test_state_numbers_and_names_are_not_another_button(web, bodies):
    size = "<style>button,i{display:inline-block;min-width:9px;min-height:9px}</style>"
    assert _icon_rows(web, [size + b for b in bodies]) == [1, 2]


def test_detail_words_before_file_name_must_match(web, query_site):
    """「下載 正式版 r1.pdf」與「下載 草稿 r4.pdf」不是同一個；只有頁面能證明是檔名的字才可以不同。"""
    def link(i, word, name):
        return (f'<a {"id=t" if i == 1 else ""} class="doc" download="{name}{i}.pdf" '
                f'href="data:application/pdf,%25PDF-{name}{i}">{word} r{i}.pdf</a>')
    _, out = _details(web, query_site, [link(1, "下載 正式版", "正式版"), link(2, "下載 正式版", "正式版"),
                                        link(3, "下載 草稿", "草稿"), link(4, "下載", "草稿")])
    assert out == ["下載 正式版 r1.pdf", "下載 正式版 r2.pdf", None, None]


@pytest.mark.parametrize("where", ["download", "url", "heading"])
def test_detail_file_name_with_spaces_is_known_from_page(web, query_site, where):
    from urllib.parse import quote
    names = ["My Notes on Consensus.pdf", "lec_2.pdf", "第 3 章 補充.docx"]
    pages = []
    for i, n in enumerate(names, 1):
        href = f"/f/{quote(n)}" if where == "url" else f"/f/{i}"
        pages.append((f"<h2>{n}</h2>" if where == "heading" else "") +
                     f'<a {"id=t" if i == 1 else ""} download="{n if where == "download" else ""}" href="{href}">下載 {n}</a>')
    path, out = _details(web, query_site, pages)
    assert out == [f"下載 {n}" for n in names]
    assert "notes" not in str(path).lower()


def test_detail_file_type_icon_does_not_matter(web, query_site):
    icons = [("pdf", "a.pdf"), ("ppt", "b.pptx"), ("word", "c.docx")]
    pages = [f'<a {"id=t" if i == 1 else ""} href="/f/{n}"><i class="fa fa-file-{t}"></i> {n}</a>'
             for i, (t, n) in enumerate(icons, 1)]
    assert _details(web, query_site, pages)[1] == ["a.pdf", "b.pptx", "c.docx"]


def test_teach_again_keeps_what_both_share(web, query_site):
    """第二筆的 class 不同、圖示相同：再指一次後只要求共同的圖示，換了圖示的仍然找不到。"""
    def page(i, cls, icon):
        return f'<style>i{{display:inline-block;width:9px;height:9px}}</style><button id=t{i} class="{cls}"><i class="{icon}"></i></button>'
    base = str(query_site).rsplit("/", 1)[0]
    for i, (cls, icon) in enumerate([("tool big", "download"), ("tool", "download"), ("tool new", "download"),
                                     ("tool", "preview")], 1):
        query_site.pages[f"/d{i}"] = page(i, cls, icon)
    s = Session(SimpleNamespace(), lambda *_: None, "build")
    s.driver, s.current_item = web, SimpleNamespace(label="", ref="")
    s._highlight = s.mark_element = s.say = lambda *a, **kw: None
    web.page.goto(base + "/d1")
    path = s._settle_choice(web.detail_path(web.locate(Cues(css="#t1")).element.ref))
    step = Step(id="s2", action="click", element=ITEM, args={"detail_path": path, "find_timeout": .5})
    web.page.goto(base + "/d2")
    with pytest.raises(DriverError):
        s.find(step, "build", {})
    s.pick_element = lambda *a, **kw: web.locate(Cues(css="#t2")).element
    s._teach_again(step, {}, 2)
    web.page.goto(base + "/d3")
    assert s.find(step, "auto", {}).element.cues.id == "t3"
    web.page.goto(base + "/d4")
    with pytest.raises(DriverError):
        s.find(step, "auto", {})
