"""0.5.0 6b2：先操作幾步才看得到清單、把代碼輸入網頁（真的瀏覽器）。"""
from __future__ import annotations

import json
import threading
import time

import pytest
import yaml

sync_api = pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from test_collect_session import User  # noqa: E402

from webrelay.drivers.browser import BrowserHost  # noqa: E402

COMPANY = {"0050": "甲公司", "2330": "乙公司", "00123": "丙公司"}


@pytest.fixture(scope="module")
def site():
    from flask import Flask, request
    from werkzeug.serving import make_server

    app = Flask("steps")
    app.hits, app.writes = [], []

    def page(body):
        return f"<!doctype html><meta charset=utf-8><title>假查詢站</title><body>{body}"

    def table(year, n=3):
        return "<table id=t><thead><tr><th>報告</th><th>檔案</th></tr></thead><tbody>" + "".join(
            f"<tr><td>{year} 年報告{i}</td><td><a href='/f/{year}-{i}.txt' download>下載</a></td></tr>" for i in range(1, n + 1)) + "</tbody></table>"

    def card(code):
        name = COMPANY.get(code)
        return f"<dl><dt>公司名稱</dt><dd>{name}</dd><dt>代號</dt><dd>N{code}</dd></dl><a href='/f/{code}.txt' download>財報</a>" if name else "<p>查無資料</p>"

    @app.get("/")
    def home():
        return page("<nav><div onmouseover='m.style.display=\"block\"'>選單<ul id=m style='display:none'><li><a href=/query>財務報告</a></li></ul></div></nav>")

    # 類別選了之後，年度的選項 0.6 秒才到，而且會換回預設；頁面一開始就有預設年度的清單
    @app.get("/query")
    def query():
        return page(f"""<label>類別 <select id=kind><option>全部</option><option>年報</option></select></label>
            <label>年度 <select id=year><option value=y114>114</option><option value=y115>115</option></select></label>
            <button id=go>查詢</button><div id=out>{table(114)}</div>
            <script>kind.onchange=()=>fetch('/years').then(r=>r.text()).then(t=>year.innerHTML=t);
            go.onclick=()=>fetch('/list?y='+year.value.slice(1)+'&k='+encodeURIComponent(kind.value)).then(r=>r.text()).then(t=>out.innerHTML=t)</script>""")

    @app.get("/years")
    def years():
        time.sleep(.6)
        return "<option value=y114>114</option><option value=y115>115</option><option value=y113>113</option>"

    @app.get("/list")
    def listed():
        time.sleep(.8)
        app.hits.append(f"{request.args['y']}{request.args['k']}")
        return table(request.args["y"])

    # 一般表單：按 Enter 或查詢都會換頁；結果頁沒有表單
    @app.get("/plain")
    def plain():
        return page("<form action=/result><label>關鍵字 <input name=q></label><button name=b value=1>查詢</button></form>")

    @app.get("/result")
    def result():
        return page(f"<h1>{request.args['q']}</h1>{table(request.args['q'])}")

    @app.get("/popup")
    def popup():
        return page("<form action=/result target=_blank><label>關鍵字 <input name=q></label><button>查詢</button></form>")

    # 查出來的清單：點一筆在同一頁打開，回來時清單不見了；有好幾頁
    @app.get("/deep")
    def deep():
        return page("""<label>年度 <input id=year></label><button id=go>查詢</button><table id=t></table><button id=n hidden>下一頁</button><script>
            let p=0;const show=()=>{t.innerHTML='<tr><th>名稱</th><th>狀態</th></tr>'+[1,2,3].map(i=>`<tr><td><a href="/d/${year.value}-${p*3+i}">${year.value} 案件${'一二三四五六'[p*3+i-1]}</a></td><td>結案</td></tr>`).join('');n.hidden=p==1};
            go.onclick=()=>setTimeout(()=>{p=0;show()},500);n.onclick=()=>{p++;show()}</script>""")

    @app.get("/same-names")
    def same_names():
        return page("""<label>年度 <input id=year></label><button id=go>查詢</button><table id=t></table><script>
            const show=(y)=>{t.innerHTML='<tr><th>名稱</th><th>狀態</th></tr>'+[1,2,3].map(i=>`<tr><td><a href="#" onclick="location.href='/d/${y}-${i}';return false">報告${'一二三'[i-1]}</a></td><td>結案</td></tr>`).join('')};
            show(114);go.onclick=()=>setTimeout(()=>show(year.value),500)</script>""")

    @app.get("/d/<name>")
    def detail(name):
        return page(f"<h1>{name}</h1><dl><dt>金額</dt><dd>{name} 元</dd></dl>")

    # 打字後出現建議清單，要點了才算
    @app.get("/suggest")
    def suggest():
        return page("""<label>公司 <input id=q autocomplete=off></label><div id=s></div><button id=go>查詢</button><div id=out></div><script>let id='';
            q.oninput=()=>{id='';setTimeout(()=>{s.innerHTML=q.value?`<div class=hit style="cursor:pointer">${q.value} 甲公司</div>`:'';if(s.firstChild)s.firstChild.onclick=()=>{id=q.value;q.value=s.textContent;s.innerHTML=''}},300)};
            go.onclick=()=>fetch('/list?k=&y='+(id||'114')).then(r=>r.text()).then(t=>out.innerHTML=t)</script>""")

    # 輸入代碼：同一頁換內容（先放別家的）、換頁、另開視窗、放在 iframe
    @app.get("/code/<kind>")
    def code(kind):
        form = "<label>公司代碼 <input id=code name=code></label>"
        if kind == "ajax":
            return page(f"""{form}<button id=go>查詢</button><div id=out>{card('0050')}</div>
                <script>go.onclick=()=>fetch('/card?code='+code.value).then(r=>r.text()).then(t=>out.innerHTML=t)</script>""")
        target = {"same": "", "tab": "target=_blank", "frame": "target=res"}[kind]
        return page(f"<form action=/card {target}><label>市場 <select name=m><option>上市</option><option>上櫃</option></select></label>{form}<button>查詢</button></form>"
                    + ("<iframe name=res id=res width=600 height=300></iframe>" if kind == "frame" else ""))

    @app.get("/card")
    def carded():
        time.sleep(.5)
        app.hits.append(request.args["code"] + request.args.get("m", ""))
        return page(card(request.args["code"]))

    # 按了查詢之後才看得出做錯的網頁：每一種各有一個陷阱
    @app.get("/trap/<kind>")
    def trap(kind):
        go = "<button id=go>查詢</button><div id=out></div><script>const list=(y)=>fetch('/list?k=&y='+y).then(r=>r.text()).then(t=>out.innerHTML=t);const live=()=>window.name!=='rec';"
        bodies = {
            # 選單多了一項：同一個位置變成別的年度
            "menu": f"<div id=box style='cursor:pointer' onclick='m.hidden=false'>選年度</div><ul id=m hidden></ul>{go}let y='';m.innerHTML=(live()?['116']:[]).concat(['115','114']).map(v=>`<li style='cursor:pointer'>${{v}}</li>`).join('');"
                    "m.onclick=e=>{y=e.target.textContent;m.hidden=true};go.onclick=()=>list(y)</script>",
            "radio": f"<label>類別 <input id=k></label><label><input type=radio name=r id=r1 checked>114</label><label><input type=radio name=r id=r2>115</label>{go}k.onchange=()=>live()&&setTimeout(()=>r1.checked=true,300);go.onclick=()=>list(r2.checked?115:114)</script>",
            "twelve": f"<label>月份 <input id=mm></label><label>備註 <input id=memo></label>{go}let n=0;memo.oninput=()=>live()&&n++<1&&setTimeout(()=>mm.value='12',30);go.onclick=()=>list(mm.value)</script>",
            "offset": f"<label>月份 <select id=mm><option value=1>2</option><option value=0>1</option></select></label><label>備註 <input id=memo></label>{go}let n=0;memo.oninput=()=>live()&&n++<1&&setTimeout(()=>mm.value='1',30);go.onclick=()=>list(mm.selectedOptions[0].text)</script>",
            "arrows": f"<label>公司 <input id=q autocomplete=off></label>{go}q.onkeydown=e=>{{if(e.key=='Enter')q.value='115 甲公司'}};go.onclick=()=>list(115)</script>",
            "hidden": f"<style>.x input{{position:absolute;opacity:0;width:0;height:0}}.y input{{display:none}}</style><label class=x><input type=checkbox id=a><span>含舊資料</span></label><label class=y><input type=radio id=b><span>個體</span></label>{go}go.onclick=()=>list(a.checked&&b.checked?115:114)</script>",
            "save": "<form method=post action=/write><label>備註 <input name=q></label><button>送出申請</button></form>",
            "icon": "<button id=x onclick='fetch(`/write`,{method:`POST`})'><img alt=刪除 src=data:, width=20 height=20></button>",
            "eye": f"<form id=f onsubmit='return false'><input id=acc placeholder=帳號><input type=password id=pw><span id=eye style='cursor:pointer' onclick='pw.type=`text`'>顯示</span><button>登入</button></form><label>年度 <input id=year></label>{go}go.onclick=()=>list(year.value)</script>",
            "loose": "<div><label>公司別 <input id=co></label></div><div><label>帳號 <input id=acc></label></div><div><label>密碼 <input type=password id=pw></label></div><button id=lg>登入</button>",
        }
        return page(bodies[kind])

    @app.post("/write")
    def written():
        app.writes.append(1)
        return page(table(115))

    # 選了建議，欄位換成公司名稱；網頁自己的預設公司 1.5 秒才載入
    @app.get("/names")
    def names():
        return page("""<label>公司 <input id=q autocomplete=off></label><div id=s></div><button id=go>查詢</button><div id=out></div><script>let id='';const N=%s;
            q.oninput=()=>{id='';const v=q.value;s.innerHTML=N[v]?`<div style="cursor:pointer">${v} ${N[v]}</div>`:'';if(s.firstChild)s.firstChild.onclick=()=>{id=v;q.value=N[v];s.innerHTML=''}};
            go.onclick=()=>out.innerHTML=`<dl><dt>公司名稱</dt><dd>${N[id]||'預設公司'}</dd></dl>`</script>""" % json.dumps(COMPANY, ensure_ascii=False))

    @app.get("/own")
    def own():
        return page("""<label>公司代碼 <input id=code></label><button id=go>查詢</button><p id=msg></p><div id=out></div><script>
            const get=(u)=>fetch(u).then(r=>r.text()).then(t=>{if(t.includes('查無'))msg.textContent='沒有這家';else out.innerHTML=t});get('/default');go.onclick=()=>get('/card?code='+code.value)</script>""")

    @app.get("/default")
    def default():
        time.sleep(1.5)
        return card("0050")

    # 每次開都有不同 id 的選單（select2 這類）、用標籤勾選、日曆、送出鈕、登入框
    @app.get("/widgets")
    def widgets():
        return page("""<div id=box style='cursor:pointer;width:120px'>請選年度</div><ul id=menu hidden></ul>
            <label><input type=checkbox id=old> 含舊資料</label>
            <label>日期 <input id=day></label><div id=cal hidden><button type=button>28</button></div>
            <form id=login onsubmit='return false'><input id=acc placeholder=帳號><input type=password id=pw><button>登入</button></form>
            <button id=btnSubmit>送出查詢</button><p id=blank style='width:300px;height:60px'>說明文字</p><div id=out></div><script>
            let y='';const k=Math.random().toString(36).slice(2);
            box.onclick=()=>{menu.hidden=false;menu.innerHTML=['113','114','115'].map(v=>`<li role=option id="o-${k}-${v}" style="cursor:pointer">${v}</li>`).join('');
              menu.querySelectorAll('li').forEach(l=>l.onclick=()=>{y=l.textContent;box.textContent=y;menu.hidden=true})};
            day.onfocus=()=>cal.hidden=false;cal.onclick=()=>{day.value='2026/12/28';cal.hidden=true};
            btnSubmit.onclick=()=>fetch(`/list?y=${y}&k=${old.checked}${day.value.replaceAll('/','')}`).then(r=>r.text()).then(t=>out.innerHTML=t)</script>""")

    @app.get("/readonly")
    def readonly():
        return page("<label>日期 <input id=day readonly></label><div id=cal hidden><button type=button>28</button></div>"
                    "<script>day.onfocus=()=>cal.hidden=false;cal.onclick=()=>{day.value='2026/12/28';cal.hidden=true}</script>")

    # 填好之後，網站晚一點自己把年度換掉一次（reset），或每次都換掉（stubborn）
    @app.get("/reset/<kind>")
    def reset(kind):
        return page(f"""<label>年度 <select id=year><option>114</option><option>115</option></select></label><label>備註 <input id=memo></label><button id=go>查詢</button><div id=out></div>
            <script>let n=0;memo.oninput=()=>{{if({'true' if kind == 'stubborn' else 'n++<1'}&&window.name!=='rec')setTimeout(()=>year.value='114',50)}};
            {'year.onchange=()=>setTimeout(()=>{if(window.name!=="rec")year.value="114"},60);' if kind == 'stubborn' else ''}
            go.onclick=()=>fetch('/list?y='+year.value+'&k=').then(r=>r.text()).then(t=>out.innerHTML=t)</script>""")

    @app.get("/f/<name>")
    def file(name):
        return name.encode(), 200, {"Content-Type": "application/octet-stream", "Content-Disposition": f"attachment; filename={name}"}

    httpd = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.url = f"http://127.0.0.1:{httpd.server_port}"
    yield app
    httpd.shutdown()


class Person(User):
    @property
    def page(self):
        return self.session.driver.page

    def work(self, *acts):
        """在網頁上操作，工具在旁邊記。"""
        for act in acts:
            act(self.page)
            for _ in range(3):
                self.session.guard(self.session.look)
        return self

    def texts(self):
        return [s["text"] for s in self.data["steps"]]

    def files(self):
        return sorted(f for r in self.session.cards.summary.results for f in r.files)


@pytest.fixture
def user(tmp_path):
    host = BrowserHost(root=tmp_path / "browser", headless=True)
    person = Person(tmp_path, host)
    yield person
    person.session._close_driver()
    host.close()


def press(css):
    return lambda page: page.locator(css).first.click()


def pick(css, label):
    """用鍵盤選，和使用者操作一樣是真的事件（select_option 是程式改的，錄製時不算）。"""
    def act(page):
        box = page.locator(css)
        box.focus()
        labels = box.evaluate("e => [...e.options].map(o => o.text)")
        for _ in range(abs(labels.index(label) - box.evaluate("e => e.selectedIndex"))):
            page.keyboard.press("ArrowDown")
    return act


def write(css, text):
    def act(page):
        page.locator(css).click()
        page.keyboard.type(text)
    return act


def start(user, url):
    return user.edit(tab="url", url=url).do("next", "record")


def error(user):
    return user.now["payload"].get("error") or user.now["payload"].get("blocked") or ""


def why(user):
    if user.now["kind"] != "card":
        return json.dumps(user.now, ensure_ascii=False)[:1500]
    return f"{user.card}：{error(user)} {json.dumps(user.now, ensure_ascii=False)[:1500]}"


def test_a_list_behind_a_menu_and_a_query(user, site, tmp_path):
    """A18：移到選單、選類別與年度、查詢；每次都重做，年度可以每次問。"""
    site.hits.clear()
    start(user, f"{site.url}/")
    assert user.data["recording"] and user.now["payload"]["n"] == 2 and user.now["payload"]["total"] == 7, why(user)
    user.work(lambda p: p.get_by_text("選單").hover(), press("a"), pick("#kind", "年報"), lambda p: p.wait_for_timeout(900), pick("#year", "115"), press("#go"), lambda p: p.wait_for_timeout(1000)).do("arrived")
    assert user.texts() == ["按「財務報告」", "「類別」選 年報", "「年度」選 115", "按「查詢」"], why(user)
    steps = [dict(s, source="ask") if "年度" in s["text"] else s for s in user.data["steps"]]
    user.edit(steps=steps).do("next")
    assert user.card == "point", why(user)
    user.click("#t tbody td")
    user.do("yes", "next").do("add", kind="download").click("#t tbody a").do("next")
    assert "{年度}" in user.data["vars"], user.data
    user.edit(filename="{年度}_{原檔名}").do("next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok"] * 3, why(user)
    assert user.files() == ["115_115-1.txt", "115_115-2.txt", "115_115-3.txt"]
    assert set(site.hits[1:]) == {"115年報"}, site.hits
    user.do("save").send(values={"name": "年報"})
    saved = yaml.safe_load(next((tmp_path / "flows").rglob("flow.yaml")).read_text(encoding="utf-8"))
    assert saved["inputs"] == {"年度": {"label": "年度", "default": "115"}} and saved["enter"][2]["select"]["value"] == "{年度}", saved
    assert saved["enter"][0]["click"]["then"] == "same", saved


@pytest.mark.parametrize(("path", "acts"), [
    ("/plain", (write("[name=q]", "115"), lambda p: p.keyboard.press("Enter"))),
    ("/plain", (write("[name=q]", "115"), press("button"))),
    ("/popup", (write("[name=q]", "115"), press("button"), lambda p: p.wait_for_timeout(600))),
], ids=["enter-key", "button", "new-tab"])
def test_a_form_that_opens_the_list(user, site, path, acts):
    start(user, site.url + path).work(*acts).do("arrived", "next")
    assert user.card == "point", why(user)
    user.click("#t tbody td").do("yes", "next").do("add", kind="download").click("#t tbody a").do("next", "next")
    assert user.card == "trial" and user.files() == ["115-1.txt", "115-2.txt", "115-3.txt"], why(user)
    user.do("run")
    assert user.files() == ["115-1.txt", "115-2.txt", "115-3.txt"], user.session.cards.summary.warnings


@pytest.mark.parametrize("kind", ["ajax", "same", "tab", "frame"])
def test_codes_typed_into_the_page(user, site, kind):
    """A20：每一筆輸入代碼、查詢，結果在同一頁、換頁、另開視窗、iframe。0 開頭的代碼不變。"""
    site.hits.clear()
    user.edit(**{"from": "list", "text": "代碼\n0050\n2330\n00123", "how": "type", "tab": "url", "url": f"{site.url}/code/{kind}"})
    assert user.now["payload"]["total"] == 5 and not user.now["payload"]["blocked"], why(user)
    user.do("next")
    assert user.data["recording"] and "0050" in user.data["hint"], why(user)
    user.work(write("#code", "0050"), press("button"), lambda p: p.wait_for_timeout(800)).do("arrived")
    first = user.data["steps"][0]
    assert (first["source"], first["column"], first["where"]) == ("column", "代碼", "each"), user.data
    user.do("next")
    assert user.card == "actions", why(user)
    inside = "iframe >> internal:control=enter-frame >> " if kind == "frame" else ""
    user.do("add", kind="read").click(f"{inside}dd")
    assert [row[2] for row in user.data["preview"]] == ["甲公司", "乙公司", "丙公司"], why(user)
    user.do("next").do("add", kind="download").click(f"{inside}a").do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok"] * 3, why(user)
    got = [(r.key, r.values["公司名稱"], r.files) for r in user.session.cards.summary.results]
    assert got == [(c, n, [f"{c}.txt"]) for c, n in COMPANY.items()], got
    assert len(user.session.driver._host.pages) <= 2, "查詢結果的分頁沒有關掉"
    user.do("run")
    assert user.session.cards.summary.ok == 3


def test_a_step_before_the_code_is_done_once(user, site):
    user.edit(**{"from": "list", "text": "0050\n2330", "how": "type", "tab": "url", "url": f"{site.url}/code/same"}).do("next")
    user.work(pick("[name=m]", "上櫃"), write("#code", "0050"), press("button"), lambda p: p.wait_for_timeout(700)).do("arrived")
    assert [s["where"] for s in user.data["steps"]] == ["once", "each", "each"], user.data
    user.edit(steps=[dict(s, where="each") for s in user.data["steps"]])
    assert [s["where"] for s in user.data["steps"]] == ["each"] * 3
    user.edit(steps=[dict(s, where="once") for s in user.data["steps"]])
    assert [s["where"] for s in user.data["steps"]] == ["once", "each", "each"], "輸入代碼的那一步一定是每一筆都做"
    user.edit(steps=[dict(s, source="fixed") if s.get("source") == "column" else s for s in user.data["steps"]])
    assert "清單的代碼要填在哪一格" in error(user)


def test_widgets_labels_calendars_and_login(user, site):
    """選單的 id 每次不同、用標籤勾選、從日曆選、看起來會送出的按鈕；帳號不能記進流程。"""
    site.hits.clear()
    start(user, f"{site.url}/widgets").work(
        write("#acc", "someone"), write("#pw", "secret"), press("#blank"),
        press("#box"), press("li:last-child"), press("label:has(#old)"), press("#day"), press("#cal button"), lambda p: p.wait_for_timeout(900), press("#btnSubmit"),
        lambda p: p.wait_for_timeout(1000)).do("arrived")
    assert user.texts() == ["按「請選年度」", "按「115」", "勾選「含舊資料」", "「日期」輸入 2026/12/28", "按「送出查詢」"], why(user)
    assert user.data["dropped"] == 1 and any("會改到網站上的資料嗎" in q for q in user.asked), (user.data, user.asked)
    assert "someone" not in json.dumps(user.session.snapshot(), ensure_ascii=False)
    user.do("replay")
    assert "每一步都做得到" in user.data["note"], why(user)
    assert site.hits[-1] == "115true20261228", site.hits
    user.do("next").click("#t tbody td").do("yes")
    assert user.card == "pick", why(user)


def test_a_field_that_cannot_be_typed_blocks(user, site):
    start(user, f"{site.url}/readonly").work(press("#day"), press("#cal button"), lambda p: p.wait_for_timeout(900)).do("arrived")
    assert "只能用點的選" in error(user), why(user)
    user.do("next")
    assert user.card == "steps"


@pytest.mark.parametrize("kind", ["once", "stubborn"])
def test_values_the_page_puts_back(user, site, kind):
    """填好的年度被網站換回去：按查詢之前重填；一直被換掉就說明，不能拿別年的資料當成功。"""
    site.hits.clear()
    start(user, f"{site.url}/reset/{kind}")
    user.page.evaluate("window.name='rec'")
    user.work(pick("#year", "115"), write("#memo", "x"), press("#go"), lambda p: p.wait_for_timeout(1000)).do("arrived")
    assert site.hits == ["115"], site.hits
    user.page.evaluate("window.name=''")
    user.do("next")
    if kind == "once":
        assert user.card == "point" and site.hits == ["115", "115"], (why(user), site.hits)
    else:
        assert user.card == "steps" and "又被網頁改掉了" in error(user) and site.hits == ["115"], (why(user), site.hits)


def test_a_missing_step_is_named_and_can_be_pointed_again(user, site):
    start(user, f"{site.url}/plain").work(write("[name=q]", "115"), press("button")).do("arrived")
    sid = user.data["steps"][1]["id"]
    user.session.cards.steps[sid].text = user.session.cards.steps[sid].label = "搜尋"
    user.do("next")
    assert user.card == "steps" and "第 2 步「按「查詢」」做不到" in error(user), why(user)
    user.do("point", id=sid)
    assert user.card == "point", why(user)
    user.click("button").do("next")
    assert user.card == "point" and "清單" in user.now["text"], why(user)


def test_changing_the_steps_reads_the_list_again(user, site):
    start(user, f"{site.url}/query").work(pick("#year", "115"), press("#go"), lambda p: p.wait_for_timeout(1000)).do("arrived", "next")
    user.click("#t tbody td").do("yes")
    assert "115" in user.data["items"][0]["text"], user.data
    user.reopen("before").do("no")
    assert user.card == "list" and "114" in user.data["choices"][0]["sample"][0], why(user)
    assert user.session.cards.flow_for(user.session.cards.picks()) and not user.session.cards.page_steps()


def test_items_open_in_the_same_tab_after_a_query(user, site):
    """打開一筆再回來，查出來的清單不見了：要重新查，不能少做。後面還有一頁。"""
    start(user, f"{site.url}/deep").work(write("#year", "115"), press("#go"), lambda p: p.wait_for_timeout(700)).do("arrived", "next")
    user.click("#t td a")
    assert user.data["pages"]["value"] == "next", why(user)
    user.do("yes", "next").do("add", kind="open").click("#t td a").do("add", kind="read").click("dd").do("next")
    assert [a["kind"] for a in user.data["actions"]] == ["open", "read"], why(user)
    user.do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok"] * 3, why(user)
    user.do("run")
    got = [r.values.get("金額") for r in user.session.cards.summary.results]
    assert got == [f"115-{i} 元" for i in range(1, 7)], (got, user.session.cards.summary.warnings)


def test_going_back_never_uses_the_page_before_the_query(user, site):
    """回到清單時網頁重新載入，先看到的是預設年度的清單，列的名稱一樣：不能拿那一份來按。"""
    start(user, f"{site.url}/same-names").work(write("#year", "115"), press("#go"), lambda p: p.wait_for_timeout(700)).do("arrived", "next")
    user.click("#t td a").do("yes", "next").do("add", kind="open").click("#t td a")
    if user.now["kind"] == "choices":
        user.do("w0")
    user.do("add", kind="read").click("dd")
    if user.now["kind"] == "choices":
        user.do("all")
    user.do("next", "next", "next")
    assert user.card == "trial", why(user)
    user.do("run")
    assert [r.values.get("金額") for r in user.session.cards.summary.results] == [f"115-{i} 元" for i in range(1, 4)], user.session.cards.summary.warnings


def test_a_code_without_data_is_never_another_company(user, site):
    user.edit(**{"from": "list", "text": "2330\n9999\n0050", "how": "type", "tab": "url", "url": f"{site.url}/code/ajax"}).do("next")
    user.work(write("#code", "2330"), press("#go"), lambda p: p.wait_for_timeout(900)).do("arrived", "next")
    user.do("add", kind="read").click("dd").do("next").do("next", "next")
    results = user.session.cards.summary.results
    assert [(r.key, r.values.get("公司名稱")) for r in results if r.key != "9999"] == [("2330", "乙公司"), ("0050", "甲公司")], why(user)
    empty = next(r for r in results if r.key == "9999")
    assert not empty.values.get("公司名稱") and (empty.flagged or empty.status != "ok"), empty


def test_a_suggestion_is_replayed(user, site):
    site.hits.clear()
    start(user, f"{site.url}/suggest").work(write("#q", "115"), lambda p: p.wait_for_timeout(500), press(".hit"), press("#go"), lambda p: p.wait_for_timeout(1000)).do("arrived")
    assert user.texts() == ["「公司」輸入 115", "按「115 甲公司」", "按「查詢」"], why(user)
    user.do("next")
    assert user.card == "point" and site.hits == ["115", "115"], (why(user), site.hits)


def test_starting_from_a_tab_that_is_already_open(user, site):
    """選已經開著的分頁：先前在那一頁做過的不算，從頭重來。"""
    host = user.session.driver._host
    user.session.driver.open(__import__("webrelay.contracts.model", fromlist=["Start"]).Start(system="web", url=f"{site.url}/query"))
    assert host.pages
    user.reopen("where") if user.card != "where" else None
    user.session.cards.cards[user.session.state.waiting]["data"]["tabs"] = tabs = user.session.cards.list_tabs()
    user.edit(tab=tabs[-1]["id"]).do("next", "record")
    user.work(pick("#year", "115"), press("#go"), lambda p: p.wait_for_timeout(1000)).do("arrived", "next")
    assert user.card == "point", why(user)
    user.click("#t tbody td").do("yes")
    assert "115" in user.data["items"][0]["text"], why(user)


@pytest.mark.parametrize(("kind", "acts", "wanted"), [
    ("menu", (press("#box"), lambda p: p.get_by_text("115").click()), "115"),
    ("radio", (write("#k", "a"), press("#r2")), "115"),
    ("twelve", (write("#mm", "1"), write("#memo", "x")), "1"),
    ("offset", (pick("#mm", "1"), write("#memo", "x")), "1"),
    ("hidden", (press(".x span"), press(".y span")), "115"),
])
def test_the_replay_asks_for_the_same_thing(user, site, kind, acts, wanted):
    """重做時網頁和示範時不一樣：選單多一項、選好的被換回去。查的要是同一個，不能默默查別的。"""
    site.hits.clear()
    start(user, f"{site.url}/trap/{kind}")
    user.page.evaluate("window.name='rec'")
    user.page.reload()
    user.work(*acts, press("#go"), lambda p: p.wait_for_timeout(1000)).do("arrived")
    assert site.hits == [wanted], (site.hits, why(user))
    user.page.evaluate("window.name=''")
    user.do("next")
    assert user.card == "point" and site.hits == [wanted] * 2, (site.hits, why(user))


@pytest.mark.parametrize(("kind", "acts"), [
    ("save", (write("[name=q]", "abc"), lambda p: p.keyboard.press("Enter"))), ("icon", (press("#x"),))])
def test_enter_and_icons_that_may_change_data_are_asked(user, site, kind, acts):
    """在表單按 Enter 等於按「送出申請」；圖示按鈕看說明文字。說會改資料，就不記也不重做。"""
    site.writes.clear()
    user.session.ask_now = lambda text, choices: user.asked.append(text) or "yes"
    start(user, f"{site.url}/trap/{kind}").work(*acts, lambda p: p.wait_for_timeout(300)).do("arrived")
    assert len(user.asked) == 1 and ("送出申請" in user.asked[0] or "刪除" in user.asked[0]), user.asked
    assert "會改到資料" in user.data["note"] and not any("Enter" in t or "刪除" in t for t in user.texts()), why(user)
    if user.data["steps"]:
        user.do("next")
    assert len(site.writes) == 1, "只有使用者自己按的那一次"


def test_a_suggestion_chosen_with_the_keyboard_blocks(user, site):
    start(user, f"{site.url}/trap/arrows").work(write("#q", "115"), lambda p: p.keyboard.press("ArrowDown"), lambda p: p.keyboard.press("Enter"), press("#go")).do("arrived")
    assert "用鍵盤從建議清單選" in error(user), why(user)


@pytest.mark.parametrize("kind", ["eye", "loose"])
def test_nothing_of_a_login_is_kept(user, site, kind):
    """顯示密碼之後是一般欄位；沒有表單也沒有外框。帳號、密碼都不能出現在畫面、事件或流程裡。"""
    first = (press("#eye"),) if kind == "eye" else (write("#co", "C1"),)
    start(user, f"{site.url}/trap/{kind}").work(*first, write("#acc", "someone"), write("#pw", "s3cret"), press("#f button, #lg"), lambda p: p.wait_for_timeout(800)).do("arrived")
    told = json.dumps([user.session.snapshot(), user.events], ensure_ascii=False, default=str)
    assert "s3cret" not in told and "someone" not in told
    assert "登入不會記進流程" in error(user) and user.data["steps"] == [], why(user)


@pytest.mark.parametrize(("path", "acts"), [("/names", (write("#q", "2330"), press("#s div"))), ("/own", (write("#code", "2330"),))], ids=["suggestion", "own-loading"])
def test_every_code_gets_its_own_company(user, site, path, acts):
    """每一筆的建議不一樣；網頁自己的預設公司比查詢結果晚到。"""
    user.edit(**{"from": "list", "text": "2330\n0050\n00123", "how": "type", "tab": "url", "url": site.url + path}).do("next")
    user.work(*acts, press("#go"), lambda p: p.wait_for_timeout(2500)).do("arrived", "next")
    user.do("add", kind="read").click("dd").do("next").do("next", "next")
    assert [(r.key, r.values.get("公司名稱")) for r in user.session.cards.summary.results] == [(c, COMPANY[c]) for c in ("2330", "0050", "00123")], why(user)


def test_unchanged_results_are_reported_at_the_end(user, site):
    """網站沒有這一筆，畫面還留著預設公司：做完要列出是哪幾筆。"""
    user.edit(**{"from": "list", "text": "2330\n9999", "how": "type", "tab": "url", "url": f"{site.url}/own"}).do("next")
    user.work(write("#code", "2330"), press("#go"), lambda p: p.wait_for_timeout(2500)).do("arrived", "next")
    user.do("add", kind="read").click("dd")
    if user.now["kind"] == "choices":
        user.do("all")
    user.do("next", "next", "next").do("run")
    assert any("9999" in w and "內容沒有變" in w for w in user.session.cards.summary.warnings), user.session.cards.summary.warnings
    assert any("9999" in m["text"] for m in user.session.shown.values() if m["kind"] == "done")
