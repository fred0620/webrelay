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
    assert len(web.page.context.pages) == 1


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
