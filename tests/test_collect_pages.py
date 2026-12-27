"""0.5.0 6b1：清單有好幾頁、貼上的代碼或網址清單（真的瀏覽器）。"""
from __future__ import annotations

import json
import threading
import time

import pytest
from openpyxl import load_workbook

sync_api = pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from test_collect_session import User  # noqa: E402

from webrelay.drivers.browser import BrowserHost  # noqa: E402
from webrelay.engine.util import Stopped  # noqa: E402

TOTAL, SIZE = 23, 10
NAMES = {i: f"案件{'甲乙丙丁戊己庚辛壬癸'[i % 10]}{'一二三'[i // 10]}" for i in range(TOTAL)}


@pytest.fixture(scope="module")
def site():
    from flask import Flask, request
    from werkzeug.serving import make_server

    app = Flask("pages")
    app.hits = []

    def page(body):
        return f"<!doctype html><meta charset=utf-8><title>假網站</title><body>{body}"

    def row(i, same=""):
        return f"<tr><td><a href='/d/{i}{same}'>{NAMES[i]}</a></td><td>{'結案' if i % 2 else '處理中'}</td><td><a href='/f/{i}.txt' download>下載</a></td></tr>"

    def table(rows, tid="t"):
        return f"<table id={tid}><thead><tr><th>名稱</th><th>狀態</th><th>檔案</th></tr></thead><tbody>{rows}</tbody></table>"

    pagers = {
        # 上下各一個，還有頁碼；最後一頁的「下一頁」變成純文字
        "link": lambda p, last: f"<nav>{'<a href=?p=%d>上一頁</a>' % (p - 1) if p > 1 else ''} {' '.join(f'<a href=?p={n}>{n}</a>' for n in range(1, 4))} " + (
            "<span class=off>下一頁</span>" if last else f"<a href=?p={p + 1}>下一頁 ›</a>") + "</nav>",
        "self": lambda p, last: f"<nav><a href=?p={p if last else p + 1}>下一頁</a></nav>",                  # 最後一頁連回自己
        "chevron": lambda p, last: f"<nav><a href=?p=1>«</a> <a href=?p={max(1, p - 1)}>‹</a> <a href=?p={min(3, p + 1)} {'class=disabled' if last else ''}>›</a> <a href=?p=3>»</a></nav>",
        "bootstrap": lambda p, last: f"<ul><li class='page-item'><a href=?p=1>1</a></li><li class='page-item {'disabled' if last else ''}'><a href=?p={min(3, p + 1)}>Next</a></li></ul>",
        "word": lambda p, last: "" if last else f"<nav><a href=?p={p + 1}>往後翻</a> <a href=?p=2>2</a></nav>",                      # 不常見的寫法：使用者自己指
    }

    @app.get("/s/<kind>")
    def server_side(kind):
        p = int(request.args.get("p", 1))
        rows = "".join(row(i) for i in range(TOTAL)[(p - 1) * SIZE:p * SIZE])
        nav = pagers[kind](p, p == 3)
        return page((nav if kind == "link" else "") + table(rows) + nav)

    scripts = {
        "ajax": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>setTimeout(()=>{p++;show(p*10-10,p*10);n.disabled=p==3},300)</script>",
        "ant": "<ul><li title='上一頁'><button><i></i></button></li><li title='下一頁' id=n><button><i></i></button></li></ul><script>let p=1;n.onclick=()=>{if(p==3)return;p++;show(p*10-10,p*10);if(p==3)n.setAttribute('aria-disabled','true')}</script>",
        "more": "<button id=n>載入更多</button><script>let p=1;n.onclick=()=>setTimeout(()=>{p++;show(0,p*10);if(p==3)n.remove()},300)</script>",
        "lazy": "<div style='height:900px'></div><script>let p=1;onscroll=()=>{if(p<3&&innerHeight+scrollY>=document.body.scrollHeight-5){p++;setTimeout(()=>show(0,p*10),200)}}</script>",
        "two": "<button id=n>下一頁</button><hr>" + table(row(0), "other") + "<button onclick='other.dataset.bad=1'>下一頁</button><script>let p=1;n.onclick=()=>{p++;show(p*10-10,p*10);n.disabled=p==3}</script>",
        # 資料先到，按鈕 0.8 秒後才能按；換頁時先放「載入中…」；按鈕上的筆數每次不同；動作寫在按鈕裡面那一層
        "late": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{n.disabled=true;setTimeout(()=>{p++;show(p*10-10,p*10);setTimeout(()=>n.disabled=p==3,800)},300)}</script>",
        "skeleton": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;n.disabled=true;document.querySelector('#t tbody').innerHTML='<tr><td>載入中…</td><td></td><td></td></tr>'.repeat(10);"
                    "setTimeout(()=>{show(p*10-10,p*10);n.disabled=p==3},900)}</script>",
        "count": "<button id=n>載入更多（13 筆）</button><script>let p=1;n.onclick=()=>{p++;show(0,p*10);n.textContent=`載入更多（${23-p*10} 筆）`;if(p==3)n.remove()}</script>",
        "nested": "<div id=o><span><span onclick='go()'>下一頁</span></span></div><script>let p=1;function go(){p++;show(p*10-10,p*10);if(p==3)o.remove()}</script>",
        "redraw": "<script>let k=0;if(sessionStorage.k){const id=setInterval(()=>{show(0,10);if(++k>25)clearInterval(id)},60)}sessionStorage.k=1</script>",
        # 第 2 頁分兩批到：後 5 筆和按鈕同時好（halves）、只標 aria-busy（busy）、什麼都沒標，按了下一頁才到（after）；向伺服器分兩次要（fetches）
        "halves": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;n.disabled=true;show(p*10-10,p*10-5);setTimeout(()=>{show(p*10-10,p*10);n.disabled=p==3},950)}</script>",
        "busy": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;t.setAttribute('aria-busy','true');show(p*10-10,p*10-5);setTimeout(()=>{show(p*10-10,p*10);t.removeAttribute('aria-busy');if(p==3)n.remove()},950)}</script>",
        "after": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;if(p==2){show(10,15);setTimeout(()=>show(10,20),950)}else setTimeout(()=>{show(20,30);n.remove()},1500)}</script>",
        "fetches": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;show(p*10-10,p*10-5);const q=p;fetch('/slow').then(()=>show(q*10-10,q*10));if(p==3)n.remove()}</script>",
        # 第 2 頁先到一半、什麼訊號都沒有，按下一頁就立刻換掉（staged）；永遠補不齊（stuck），網頁有寫總數（stuck9）；每頁筆數本來就不同（uneven）
        "staged": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;if(p==2){show(10,15);setTimeout(()=>p==2&&show(10,20),950)}else{show(20,30);n.remove()}}</script>",
        "stuck": "<button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;if(p==2)show(10,15);else{show(20,30);n.remove()}}</script>",
        "stuck9": "<p>共 <b>23</b> 筆</p><button id=n>下一頁</button><script>let p=1;n.onclick=()=>{p++;if(p==2)show(10,15);else{show(20,30);n.remove()}}</script>",
        "uneven": "<p>第 1-10 筆，共 23 筆</p><button id=n>下一頁</button><script>let p=0;const E=[0,10,13,17,19,23];n.onclick=()=>{p++;show(E[p],E[p+1]);if(p==4)n.remove()}</script>",
        "numbers": "<p>共 3 頁，23 筆</p><a href='#2' onclick='show(10,20)'>2</a>",
        "tail": "<button id=n>載入更多</button><script>let p=1;n.onclick=()=>{B.insertAdjacentHTML('beforeend','<tr><td>載入中…</td><td></td><td></td></tr>');setTimeout(()=>{p++;show(0,p*10);if(p==3)n.remove()},900)}</script>",
        "tall": "<div style='height:3000px'></div>",                                                  # 很長但沒有更多
    }

    @app.get("/j/<kind>")
    def script_side(kind):
        rows = json.dumps([row(i) for i in range(TOTAL)])
        return page(f"{table('')}<script>const R={rows},B=document.querySelector('#t tbody');function show(a,b){{B.innerHTML=R.slice(a,b).join('')}};show(0,10)</script>{scripts[kind]}")

    @app.get("/slow")
    def slow():
        time.sleep(1.2)
        return "ok"

    @app.get("/case")
    def case():
        app.hits.append(request.args["code"])
        return page(f"<dl><dt>摘要</dt><dd>回傳{request.args['code']}</dd></dl>")

    @app.get("/framed")
    def framed():
        return page("<h1>外框</h1><iframe id=list src='/j/tall' width=800 height=500></iframe>")

    @app.get("/d/<i>")
    def detail(i):
        app.hits.append(i)
        return page(f"<h1>{NAMES[int(i)]}</h1><dl><dt>金額</dt><dd>{1000 + int(i)}</dd></dl>")

    @app.get("/f/<name>")
    def file(name):
        return name.encode(), 200, {"Content-Type": "application/octet-stream", "Content-Disposition": f"attachment; filename={name}"}

    @app.get("/fund/<code>/info")
    def fund(code):
        app.hits.append(code)
        if code == "0099":
            return page("<p>查無資料</p>"), 404
        return page(f"<h1>基金 {code}</h1><dl><dt>淨值</dt><dd>{int(code) + 0.5}</dd></dl><a href='/f/{code}.txt' download>說明書</a>")

    httpd = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.url = f"http://127.0.0.1:{httpd.server_port}"
    yield app
    httpd.shutdown()


@pytest.fixture
def user(tmp_path):
    host = BrowserHost(root=tmp_path / "browser", headless=True)
    person = User(tmp_path, host)
    yield person
    person.session._close_driver()
    host.close()


def results(user):
    return user.session.cards.summary.results


def lists(user, site, path):
    user.open(f"{site.url}{path}").click("#t tbody td a")
    if not user.data["chosen"]:
        user.edit(chosen=user.data["choices"][0]["id"])
    return user


@pytest.mark.parametrize("path, value", [
    ("/s/link", "next"), ("/s/self", "next"), ("/s/chevron", "next"), ("/s/bootstrap", "next"),
    ("/j/ajax", "next"), ("/j/ant", "next"), ("/j/more", "next"), ("/j/two", "next"),
    ("/j/late", "next"), ("/j/skeleton", "next"), ("/j/count", "next"),
    ("/j/halves", "next"), ("/j/busy", "next"), ("/j/after", "next"), ("/j/fetches", "next"), ("/j/tail", "next"),
    ("/j/staged", "next"), ("/j/uneven", "next")])
def test_every_page_is_read_once(user, site, path, value):
    lists(user, site, path)
    assert user.data["pages"]["value"] == value, user.data["pages"]
    assert "這一頁有 10 筆" in user.now["text"]
    user.do("yes")
    assert user.card == "pick" and user.data["counts"]["in"] == TOTAL, user.now
    assert [i.raw["名稱"] for i in user.session.cards.items] == list(NAMES.values())
    assert not user.asked, user.asked


def test_all_pages_open_and_download(user, site):
    """條件挑出來的在後面幾頁也做得到；試做只讀需要的頁數，全部執行讀完全部。"""
    lists(user, site, "/s/link").do("yes")
    user.edit(mode="where", where=[{"id": "w", "field": "狀態", "op": "is", "value": "結案"}])
    user.do("next").do("add", kind="download").click("#t tbody a[download]", 1).do("add", kind="open").click("#t tbody td a", 2)
    user.do("add", kind="read").click("dd")
    assert [p[2] for p in user.data["preview"]] == ["1001", "1003", "1005"]
    user.do("next", "next", "next")
    assert user.card == "trial" and not user.data["notes"], user.data
    assert "全部是 11 筆" in user.data["estimate"]
    user.do("run")
    assert [r.values["金額"] for r in results(user)] == [str(1000 + i) for i in range(1, TOTAL, 2)]
    assert [f for r in results(user) for f in r.files] == [f"{i}.txt" for i in range(1, TOTAL, 2)]


@pytest.mark.parametrize("path", ["/j/ajax", "/j/more", "/j/two"])
def test_items_on_later_pages_without_an_address(user, site, path):
    lists(user, site, path).do("yes")
    user.edit(mode="where", where=[{"id": "w", "field": "名稱", "op": "ends_with", "value": "三"}]).do("next")
    user.do("add", kind="open").click("#t tbody td a", 20 if path == "/j/more" else 0).do("add", kind="read").click("dd").do("next", "next", "next", "run")
    assert [r.values["金額"] for r in results(user)] == ["1020", "1021", "1022"]


@pytest.mark.parametrize("path", ["/j/halves", "/j/staged"])
def test_a_page_that_comes_in_two_parts_is_downloaded_whole(user, site, path):
    """Antigravity 驗收 PR #45 找到的：第二頁分兩批出現，全部執行少做、卻顯示成功。"""
    lists(user, site, path).do("yes", "next").do("add", kind="download").click("#t tbody a[download]").do("next", "next", "run")
    assert [f for r in results(user) for f in r.files] == [f"{i}.txt" for i in range(TOTAL)]


@pytest.mark.parametrize("path, words", [("/j/stuck", "第 2 頁的筆數比別頁少"), ("/j/stuck9", "網頁寫共 23 筆，只讀到 18 筆")])
def test_missing_rows_are_never_a_silent_success(user, site, path, words):
    """補不齊的頁沒有辦法讀到，但挑項目時和全部執行完都要說。"""
    lists(user, site, path).do("yes")
    assert words in user.data["partial"]
    user.do("next").do("add", kind="download").click("#t tbody a[download]").do("next", "next", "run")
    done = [m["text"] for m in user.session.shown.values() if m["kind"] == "done"][-1]
    assert "成功 18 筆" in done and words in done


def test_pages_of_different_sizes_do_not_slow_every_page(user, site):
    began = time.monotonic()
    lists(user, site, "/j/uneven").do("yes")
    assert user.data["counts"]["in"] == TOTAL and "partial" not in user.data and time.monotonic() - began < 25


def test_only_page_numbers_says_what_is_missing(user, site):
    """只有頁碼、翻不了頁：至少說出還有幾筆沒讀到。"""
    lists(user, site, "/j/numbers").do("yes")
    assert user.card == "pick" and "共 23 筆，只讀到 10 筆" in user.data["partial"]


def test_items_further_down_a_growing_list_open(user, site):
    """打開後回來，清單重新載入、只剩前 10 筆：要捲到那一筆出現為止。"""
    lists(user, site, "/j/lazy").do("yes", "yes")
    user.edit(mode="where", where=[{"id": "w", "field": "名稱", "op": "ends_with", "value": "三"}]).do("next")
    user.do("add", kind="open").click("#t tbody td a", 20).do("add", kind="read").click("dd").do("next", "next", "next", "run")
    assert [r.values["金額"] for r in results(user)] == ["1020", "1021", "1022"]


def test_a_list_that_redraws_while_loading_still_opens(user, site):
    """清單載入後又重畫好幾次：標記好的列不見了，要重新找，不是等到逾時。"""
    lists(user, site, "/j/redraw").do("yes", "next").do("add", kind="open").click("#t tbody td a").do("add", kind="read").click("dd").do("next", "next", "next")
    assert [r.values.get("金額") for r in results(user)] == ["1000", "1001", "1002"], [r.reason for r in results(user)]


def test_the_action_inside_the_button_is_pressed(user, site):
    lists(user, site, "/j/nested").do("paged").click("#o span span").do("yes")
    assert user.data["counts"]["in"] == TOTAL


def test_stop_while_reading_pages(user, site):
    lists(user, site, "/j/skeleton")
    threading.Timer(0.5, user.session._stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        user.do("yes")
    assert time.monotonic() - began < 2


def test_a_list_and_its_pages_inside_an_iframe(user, site):
    def click(css):
        s, mid = user.session, user.session.state.waiting
        s.driver.page.frame_locator("#list").locator(css).first.click()
        for _ in range(20):
            s.guard(s.look)
            if s.state.waiting != mid:
                return
    user.open(f"{site.url}/framed")
    click("#t tbody td a")
    user.do("yes").edit(mode="where", where=[{"id": "w", "field": "名稱", "op": "is", "value": NAMES[0]}]).do("next").do("add", kind="open")
    click("#t tbody td a")
    user.do("add", kind="read")
    click("dd")
    if user.now["kind"] == "choices":                      # 只有一筆，沒有別筆可以比
        user.do("all")
    assert [p[2] for p in user.data["preview"]] == ["1000"]


def test_the_user_points_at_an_unusual_next_button(user, site):
    lists(user, site, "/s/word")
    assert user.data["pages"]["value"] == "one"
    user.do("paged").click("nav a")
    assert user.card == "list" and user.data["pages"]["value"] == "next" and "往後翻" in str(user.data["pages"]), user.now
    user.do("yes")
    assert user.data["counts"]["in"] == TOTAL


def test_a_page_number_is_not_the_next_button(user, site):
    lists(user, site, "/s/word").do("paged").click("nav a", 1)
    assert user.now["kind"] == "point" and "不要點頁碼" in user.now["text"]


def test_a_list_that_grows_is_not_cut_short(user, site):
    """沒有下一頁、往下捲才出現：不會只做前 10 筆又說成功。使用者堅持只要這一頁也可以。"""
    lists(user, site, "/j/lazy").do("yes")
    assert user.card == "list" and "往下捲還會出現更多" in user.now["payload"]["error"] and user.data["pages"]["value"] == "scroll"
    user.do("yes")
    assert user.data["counts"]["in"] == TOTAL
    user.reopen("list").edit(pages={"value": "one"}).do("yes")
    assert user.card == "pick" and user.data["counts"]["in"] == SIZE


def test_a_long_page_without_more_items_asks_nothing(user, site):
    lists(user, site, "/j/tall").do("yes")
    assert user.card == "pick" and user.data["counts"]["in"] == SIZE


def test_a_very_long_list_can_be_set_up_with_the_first_pages(user, site, monkeypatch):
    monkeypatch.setattr("webrelay.engine.collect.READ_FIRST", (1, 1000))
    lists(user, site, "/s/link").do("yes")
    assert len(user.asked) == 1 and user.data["counts"]["in"] == SIZE and "執行時會做全部" in user.data["partial"]
    user.do("next").do("add", kind="open").click("#t tbody td a").do("add", kind="read").click("dd").do("next", "next", "next")
    assert "超過 10 筆" in user.data["estimate"]
    user.do("run")
    assert len(results(user)) == TOTAL


def test_first_pages_can_still_become_all_pages(user, site, monkeypatch):
    """先用前幾頁設定，條件要的卻在後面：回清單按「對」，再問一次，改成全部讀完。"""
    monkeypatch.setattr("webrelay.engine.collect.READ_FIRST", (1, 1000))
    lists(user, site, "/s/link").do("yes")
    user.session.ask_now = lambda text, choices: "all"
    user.reopen("list").do("yes")
    assert user.data["counts"]["in"] == TOTAL and "partial" not in user.data


def test_one_more_example_after_reading_all_pages(user, site):
    lists(user, site, "/s/link").do("yes").reopen("list").do("more").click("#t tbody td a")
    assert user.card == "list" and user.data["pages"]["value"] == "next"


def test_saved_flow_keeps_the_next_page(user, site):
    lists(user, site, "/s/link").do("yes", "next").do("add", kind="open").click("#t tbody td a").do("add", kind="read").click("dd").do("next", "next", "next", "save")
    user.send(values={"name": "好幾頁"})
    saved = user.folders.scan()[0].flow.items.more.to_dict()
    assert saved == {"next": "a[href]", "text": "下一頁", "size": 10}


# ---------- 貼上的清單 ----------

def paste(user, site, codes, **more):
    return user.edit(**{"from": "list", "text": codes, "examples": [f"{site.url}/fund/0050/info", f"{site.url}/fund/0056/info"], **more})


def test_pasted_codes(user, site):
    paste(user, site, "代碼\t名稱\n0050\t甲\n0056\t乙\n0099\t丙\n0061\t丁\n0050\t甲")
    where = user.now["payload"]
    assert (where["total"], where["data"]["count"], where["data"]["template"]) == (4, 5, f"{site.url}/fund/{{代碼}}/info")
    assert where["data"]["previews"][1] == f"{site.url}/fund/0056/info" and "1 筆重複" in where["data"]["note"]
    user.do("next")
    assert user.card == "actions" and user.data["more"] == [] and user.now["payload"]["n"] == 2, user.now
    user.do("add", kind="read").click("dd")
    assert [p[2] for p in user.data["preview"]] == ["50.5", "56.5", ""]
    user.do("next").do("add", kind="download").click("a[download]").do("next")
    assert [c["name"] for c in user.data["sheets"][0]["columns"]] == ["代碼", "名稱", "淨值"]
    user.edit(filename="{代碼}_{名稱}_{原檔名}").do("next", "run")
    assert [(r.values["代碼"], r.status) for r in results(user)] == [("0050", "ok"), ("0056", "ok"), ("0099", "failed"), ("0061", "ok")]
    assert results(user)[3].files == ["0061_丁_0061.txt"]
    assert user.now["kind"] == "choices"
    user.do("save").send(values={"name": "基金"})
    assert user.folders.scan()[0].flow.to_dict()["items"] == {
        "from": "list", "source": {"kind": "paste"}, "url": f"{site.url}/fund/{{代碼}}/info", "fields": {"代碼": {"css": ""}, "名稱": {"css": ""}}, "key": ["代碼"]}


def test_examples_that_do_not_match_are_explained(user, site):
    paste(user, site, "0050\n0056", examples=[f"{site.url}/fund/0050/info", ""])
    assert "兩筆的網址" in user.now["payload"]["blocked"]
    user.edit(examples=[f"{site.url}/fund/0050/info", f"{site.url}/etf/0056/info"])
    assert "其他地方都一樣" in user.now["payload"]["blocked"]
    user.do("next")
    assert user.card == "where"


def test_pasted_addresses_list_their_hosts(user, site):
    other = site.url.replace("127.0.0.1", "localhost")
    paste(user, site, f"{site.url}/fund/0050/info\n{other}/fund/0056/info")
    assert user.data["whole"] and user.data["hosts"] == ["127.0.0.1", "localhost"]
    user.do("next").do("add", kind="read").click("dd").do("next", "next", "next")
    assert [r.values["淨值"] for r in results(user)] == ["50.5", "56.5"]
    flow = user.session.cards.flow().items
    assert flow.url == "{網址}" and flow.hosts == ["127.0.0.1", "localhost"]


def test_an_address_that_does_not_open_stays_on_the_card(user, site):
    user.edit(**{"from": "list", "text": "http://127.0.0.1:9/a\nhttp://127.0.0.1:9/b"}).do("next")
    assert user.card == "where" and "打不開" in user.now["payload"]["error"]


def test_switching_between_a_page_and_a_list(user, site):
    """換來源：打開之後才做的留著；在清單那一列做的拿掉，並說明。"""
    lists(user, site, "/s/link").do("yes", "next").do("add", kind="download").click("#t tbody a[download]").do("next", "next")
    assert user.card == "trial"
    user.reopen("where")
    paste(user, site, "0050\n0056").do("next")
    assert user.card == "actions" and user.data["actions"] == [], user.now
    assert any("已經拿掉" in m["text"] for m in user.session.shown.values())
    user.do("add", kind="read").click("dd").do("next", "next", "next")
    assert user.card == "trial" and [r.values["淨值"] for r in results(user)] == ["50.5", "56.5"]
    user.reopen("where").edit(text="0061\n0056\n0050").do("next")
    assert user.card == "trial" and [r.values["淨值"] for r in results(user)] == ["61.5", "56.5", "50.5"], user.now
    user.reopen("where").edit(**{"from": "page"}).do("next", "no").click("#t tbody td a").do("yes", "next")
    assert user.card == "actions" and "要打開之後才做得到" in user.now["payload"]["blocked"]


def test_a_failed_switch_keeps_what_was_there(user, site):
    """換地方打不開：原來設定好的都還在，後面的卡片照樣能打開，換回去也能繼續。"""
    lists(user, site, "/s/link").do("yes", "next").do("add", kind="open").click("#t tbody td a").do("add", kind="read").click("dd").do("next", "next", "next")
    user.reopen("where").edit(**{"from": "list", "text": "http://127.0.0.1:9/a\nhttp://127.0.0.1:9/b"}).do("next")
    assert "打不開" in user.now["payload"]["error"]
    user.reopen("output")
    assert user.card == "output" and [c["name"] for c in user.data["sheets"][0]["columns"]][-1] == "金額"
    user.do("next")
    assert user.card == "where"
    user.edit(**{"from": "page"}).do("next")
    for _ in range(4):
        if user.card == "trial":
            break
        user.do("yes" if user.card == "list" else "next")
    assert user.card == "trial" and [r.values["金額"] for r in results(user)] == ["1000", "1001", "1002"], user.now


def test_later_cards_wait_until_the_new_list_is_chosen(user, site):
    paste(user, site, "0050\n0056").do("next").do("add", kind="read").click("dd").do("next", "next", "next")
    assert user.card == "trial"
    user.reopen("where").edit(**{"from": "page", "tab": "url", "url": f"{site.url}/s/link"}).do("next", "no")
    user.reopen("output")
    assert user.now["kind"] == "point"
    assert any("請先選好清單" in str(m["payload"].get("error")) for m in user.session.shown.values() if m["kind"] == "card")
    user.click("#t tbody td a").do("yes")
    assert user.card == "pick"


def test_every_pasted_column_reaches_excel(user, site, tmp_path):
    """「日期」要改名時，不能蓋掉原本就叫「項目日期」的那一欄；和抓的值同名的也一樣。"""
    text = "代碼\t日期\t項目日期\n001\t2026-01-01\t2026-02-01\n002\t2026-01-02\t2026-02-02"
    paste(user, site, text, examples=[f"{site.url}/case?code=001", f"{site.url}/case?code=002"])
    assert "「日期」這一欄改叫「項目日期2」" in user.data["note"] and "是欄名" in user.data["note"]
    user.do("next").do("add", kind="read").click("dd").do("next", "next", "next", "run")
    books = [list(load_workbook(p).active.values) for p in tmp_path.rglob("*.xlsx")]      # 另一個是執行結果（狀態、原因）
    rows = next(b for b in books if "摘要" in b[0] and len(b) == 3)
    assert rows[0][:4] == ("代碼", "項目日期2", "項目日期", "摘要") and [r[3] for r in rows[1:]] == ["回傳001", "回傳002"]
    assert [str(r[1])[:10] for r in rows[1:]] == ["2026-01-01", "2026-01-02"] and str(rows[1][2])[:10] == "2026-02-01"
    user.reopen("where").edit(text="代碼\t摘要\n001\t原來的\n002\t另一個").do("next")
    assert list(user.session.cards.spec.fields) == ["代碼", "項目摘要"]


def test_upper_and_lower_case_are_different_items(user, site):
    paste(user, site, "\n".join(f"{site.url}/case?code={c}" for c in ("A01", "B02", "a01", "A01")))
    assert user.data["count"] == 4 and "1 筆重複" in user.data["note"]
    user.do("next").do("add", kind="read").click("dd").do("next", "next", "next", "run")
    assert [r.values["摘要"] for r in results(user)] == ["回傳A01", "回傳B02", "回傳a01"]
