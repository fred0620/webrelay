"""0.5.0 建立「網頁抓資料」：真的瀏覽器走一次（engine/collect.py）。

不開工作執行緒：測試自己扮演使用者，回答用 handle()，點網頁用 click()。
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="需要 playwright")

import webrelay.server as server
from webrelay.contracts.messages import Answer
from webrelay.drivers.browser import BrowserHost
from webrelay.drivers.web import WebDriver
from webrelay.engine import Engine
from webrelay.engine.collect import CollectSession
from webrelay.model.folders import FlowFolderStore, HistoryStore
from webrelay.outputs.batch import write_batch_table, write_result_workbook
from webrelay.wiring import make_collector


@pytest.fixture(scope="module")
def demo_url():
    from werkzeug.serving import make_server

    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/demo"
    httpd.shutdown()


class User:
    def __init__(self, tmp: Path, host):
        self.folders = FlowFolderStore(tmp / "flows", tmp / "state", tmp / "trash", tmp / "settings.json", tmp / "output")
        self.history = HistoryStore(tmp / "state")
        self.engine = Engine(None, lambda system: WebDriver(output_dir=tmp / "output", headless=True, host=host), None, tmp / "runs", tmp / "output",
                             collector=make_collector, folders=self.folders, history=self.history,
                             table_writer=write_batch_table, result_writer=write_result_workbook)
        self.events = []
        self.asked = []
        self.session = s = CollectSession(self.engine, lambda name, data: self.events.append((name, data)))
        s.ask_now = lambda text, choices: self.asked.append(text) or choices[0]["id"]
        s.driver = s.make_driver("web")
        s.collector = self.engine.collector(s.driver)
        s.collector.set_stop_event(s._stop)
        s.cards.start()

    @property
    def now(self):
        return self.session.shown[self.session.state.waiting]

    @property
    def card(self):
        return self.now["payload"]["card"] if self.now["kind"] == "card" else self.now["kind"]

    @property
    def data(self):
        return self.now["payload"]["data"]

    def send(self, **body):
        self.session.handle(Answer.from_dict({"message": self.session.state.waiting, **body}))
        return self

    def edit(self, **values):
        return self.send(draft=True, values=values)

    def do(self, *options, **values):
        for option in options:
            self.send(option=option, values=values)
        return self

    def click(self, css, nth=0):
        assert self.now["kind"] == "point", (self.now["payload"].get("error"), self.now["payload"].get("blocked"), self.now)
        s, mid = self.session, self.session.state.waiting
        s.driver.page.locator(css).nth(nth).click()
        for _ in range(20):
            s.guard(s.look)
            if self.session.state.waiting != mid:
                break
        return self

    def reopen(self, card):
        mid = [m["id"] for m in self.session.shown.values() if m["kind"] == "card" and m["payload"]["card"] == card and not m["payload"].get("replaced")][-1]
        self.session.handle(Answer(message=mid, reopen=True))
        return self

    def open(self, url):
        self.edit(tab="url", url=url).do("next")
        return self.do("no") if self.card == "before" else self


def _table(rows):
    body = "".join(f"<tr><td>{name}</td><td>2026-01-0{i}</td><td>{cell}</td></tr>" for i, (name, cell) in enumerate(rows, 1))
    return f"<h1>清單</h1><table><thead><tr><th>名稱</th><th>日期</th><th>操作</th></tr></thead><tbody>{body}</tbody></table>"


@pytest.fixture(scope="module")
def site():
    """故意每一筆長得不一樣的小網站：只在本機，全部是假資料。"""
    from flask import Flask
    from werkzeug.serving import make_server

    app = Flask("site")
    app.deleted, app.visits = [], 0

    def page(body):
        return f"<!doctype html><meta charset=utf-8><title>假網站</title><body>{body}"

    def link(name, text):
        return f'<a href="/f/{name}" download>{text}</a> '

    @app.get("/files")
    def files():
        return page(_table([("甲案", link("a.pdf", "PDF") + link("a.xlsx", "Excel")), ("乙案", link("b.xlsx", "Excel")),
                            ("丙案", link("c.pdf", "PDF") + link("c.xlsx", "Excel"))]))

    @app.get("/danger")
    def danger():
        def buttons(n, both):
            remove = f"""<button onclick="fetch('/delete/{n}', {{method: 'POST'}})">刪除</button>"""
            return (f"""<button onclick="location.href='/f/{n}.pdf'">下載</button>""" if both else "") + remove
        return page(_table([("甲案", buttons("a", True)), ("乙案", buttons("b", False)), ("丙案", buttons("c", True))]))

    @app.post("/delete/<name>")
    def delete(name):
        app.deleted.append(name)
        return ""

    @app.get("/f/<name>")
    def file(name):
        return name.encode(), 200, {"Content-Type": "application/octet-stream", "Content-Disposition": f"attachment; filename={name}"}

    @app.get("/details")
    def details():
        return page(_table([(n, f'<a href="/d/{i}">看</a>') for i, n in enumerate("甲乙丙丁戊", 1)]))

    @app.get("/d/<int:i>")
    def detail(i):
        extra = f"<dt>備註</dt><dd>急件{i}</dd>" if i == 4 else ""
        cell = f"<td>急{i}</td>" if i == 2 else ""
        return page(f"<dl><dt>編號</dt><dd>N{i}</dd>{extra}<dt>金額</dt><dd>{i}00 元</dd></dl><table><tr>{cell}<td>第{i}頁</td><td>{i}0</td></tr></table>"
                    f"<a href='/f/{i}a.pdf' download>下載</a><p><a href='/f/{i}b.pdf' download>下載</a></p>")

    @app.get("/moving")
    def moving():
        app.visits += 1
        rows = [(f"項目{c}", link(f"{n}.pdf", "下載")) for n, c in enumerate("甲乙丙丁")]
        return page(_table(([("新的", link("new.pdf", "下載"))] if app.visits > 1 else []) + rows))

    def act(word, n):
        return f"""<button onclick="fetch('/delete/{word}{n}', {{method: 'POST'}}); location.href='/f/{n}.pdf'">{word}</button>"""

    def look(i, text="看"):
        return f'<a href="/x/{i}">{text}</a>'

    companies = [f"{n}公司" for n in "甲乙丙丁"]
    lists = {
        "verbs": _table([("甲案", act("會簽", "")), ("乙案", act("催辦", "")), ("丙案", act("撥款", ""))]),
        "quarter": _table([("甲公司", link("a1.pdf", "第1季") + link("a2.pdf", "第2季")), ("乙公司", link("b2.pdf", "第2季")),
                           ("丙公司", link("c1.pdf", "第1季") + link("c2.pdf", "第2季"))]),
        "years": _table([(n, link(f"{y}.pdf", f"{y} 年報")) for n, y in zip(companies, (2023, 2024, 2025))]),
        "icons": _table([("甲案", link("a.pdf", '<i class="fa fa-down">&nbsp;</i>') + '<a href="/f/del.pdf" download><i class="fa fa-trash">&nbsp;</i></a>'),
                         ("乙案", '<a href="/f/del.pdf" download><i class="fa fa-trash">&nbsp;</i></a>'), ("丙案", link("c.pdf", '<i class="fa fa-down">&nbsp;</i>'))]),
        "same_name": _table([(look(f"p{i}", n), "") for i, n in enumerate(("月報", "月報", "季報", "年報"), 1)]),
        "cards": "<div>" + "".join(f'<a class="card" href="/x/p{i}"><h3>{n}</h3><p>說明{i}</p></a>' for i, n in enumerate(companies, 1)) + "</div>",
        "script": "<ul>" + "".join(f'<li><a class="go" data-id="{i}" href="/nope/{i}">{n}公告</a></li>' for i, n in enumerate(companies, 1)) + """</ul>
            <script>document.querySelectorAll(".go").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); location.href = "/x/p" + a.dataset.id; }))</script>""",
        "todo": "<table><thead><tr><th>待辦</th><th>名稱</th></tr></thead><tbody>" + "".join(
            f"""<tr><td><a href="#" onclick="fetch('/delete/{w}', {{method: 'POST'}}); location.href='/f/{i}.pdf'; return false">{w}</a></td><td>{n}</td></tr>"""
            for i, (w, n) in enumerate(zip(("會簽", "催辦", "撥款", "用印"), companies))) + "</tbody></table>",
        "news": "<table><thead><tr><th>日期</th><th>公司</th><th>主旨</th></tr></thead><tbody>" + "".join(
            f'<tr><td>2026-01-0{i}</td><td>{n}</td><td><a href="/x/p{i}">公告{n}董事會決議內容</a></td></tr>' for i, n in enumerate(companies, 1)) + "</tbody></table>",
        "notes": _table([(n, look(f"n{i}")) for i, n in enumerate(companies, 1)]),
        "late": _table([(n, look(f"l{i}")) for i, n in enumerate(companies, 1)]),
        "reports": _table([(n, look(f"q{i}")) for i, n in enumerate(companies, 1)]),
        # 按鈕都寫「下載」，是哪一種寫在欄名或旁邊。第 4 筆只有草稿
        "columns": "<table><thead><tr><th>名稱</th><th>日期</th><th>正本</th><th>草稿</th></tr></thead><tbody>" + "".join(
            f"<tr><td>{n}</td><td>2026-01-0{i}</td><td>{link(f'new{i}.pdf', '下載') if i != 2 else ''}</td><td>{link(f'old{i}.pdf', '下載') if i == 2 else ''}</td></tr>"
            for i, n in enumerate(companies, 1)) + "</tbody></table>",
        "both": "<table><thead><tr><th>名稱</th><th>日期</th><th>正本</th><th>草稿</th></tr></thead><tbody>" + "".join(
            f"<tr><td>{n}</td><td>2026-01-0{i}</td><td>{link(f'new{i}.pdf', '下載') if i != 2 else ''}</td><td>{link(f'old{i}.pdf', '下載')}</td></tr>"
            for i, n in enumerate(companies, 1)) + "</tbody></table>",
        "beside": _table([(n, f"{'正本' if i != 2 else '草稿'} {link(f'{i}.pdf', '下載')}") for i, n in enumerate(companies, 1)]),
        "after": _table([(n, f"{link(f'{i}.pdf', '下載')} {'正本' if i != 2 else '草稿'}") for i, n in enumerate(companies, 1)]),
        "season": _table([(n, f"第{1 if i != 2 else 2}季 {link(f'{i}.pdf', '下載')}") for i, n in enumerate(companies, 1)]),
        "levels": "<table><thead><tr><th rowspan=2>名稱</th><th rowspan=2>日期</th><th>正本</th><th>草稿</th></tr><tr><th>PDF</th><th>PDF</th></tr></thead><tbody>" + "".join(
            f"<tr><td>{n}</td><td>2026-01-0{i}</td><td>{link(f'new{i}.pdf', '下載') if i != 2 else ''}</td><td>{link(f'old{i}.pdf', '下載') if i == 2 else ''}</td></tr>"
            for i, n in enumerate(companies, 1)) + "</tbody></table>",
        "grid": "<div><div class=head><b>名稱</b><b>正本</b><b>草稿</b></div>" + "".join(           # 不是表格，欄名在別的地方：只能看在第幾格
            f"<section class=line><p><a href='/x/p{i}'>{n}</a></p><p>{link(f'new{i}.pdf', '下載') if i != 2 else ''}</p><p>{link(f'old{i}.pdf', '下載') if i == 2 else ''}</p></section>"
            for i, n in enumerate(companies, 1)) + "</div>",
        "short": "<div>" + "".join(                          # 沒有的那一格整個不見，格數不同
            f"<section class=line><p><a href='/x/p{i}'>{n}</a></p>{'<p>' + link(f'new{i}.pdf', '下載') + '</p>' if i != 2 else ''}<p>{link(f'old{i}.pdf', '下載') if i == 2 else ''}</p></section>"
            for i, n in enumerate(companies, 1)) + "</div>",
        "labels": "<div>" + "".join(                         # 欄名用 CSS 顯示，寫在屬性裡
            f"<section class=line><p><a href='/x/p{i}'>{n}</a></p><p data-label={'正本' if i != 2 else '草稿'}>{link(f'{i}.pdf', '下載')}</p></section>"
            for i, n in enumerate(companies, 1)) + "</div>",
        "mb": _table([(n, f"{'正本' if i != 2 else '草稿'} <small>{i}.3 MB</small> {link(f'{i}.pdf', '下載')}") for i, n in enumerate(companies, 1)]),
        "wordy": _table([(n, ("正本，已經由主管機關備查並且公告於本公司網站，供各界下載使用 " if i != 2 else "草稿，尚未核定，內容仍然可能會修改，請勿對外引用或者轉寄 ")
                          + link(f"{i}.pdf", "下載")) for i, n in enumerate(companies, 1)]),
        "filenames": _table([(n, link(f"{i}.pdf", f"{n}_{'正本' if i != 2 else '草稿'}.pdf")) for i, n in enumerate(companies, 1)]),
        "dead": _table([(n, look(f"c{i}") if i != 2 else "<a href='http://127.0.0.1:9/no'>看</a>") for i, n in enumerate(companies, 1)]),
        "states": "<table><thead><tr><th>名稱</th><th>狀態</th><th>操作</th></tr></thead><tbody>" + "".join(
            f"<tr><td>{n}</td><td>{'核准' if i != 4 else '申請'}</td><td>{look(f'G{i}')}</td></tr>" for i, n in enumerate(companies, 1)) + "</tbody></table>",
        "people": _table([(n, f"{'王小明 李大同 陳美麗 林志強'.split()[i - 1]} {i * 2} 天前 {link(f'{i}.pdf', '下載')}") for i, n in enumerate(companies, 1)]),
        **{name: _table([(n, look(f"{code}{i}")) for i, n in enumerate(companies, 1)])
           for name, code in {"voided": "L", "voided2": "M", "glued": "N", "suffix": "P", "csharp": "Q", "band": "R", "bold": "S", "twoheads": "T", "gaps": "U", "seasons": "V", "approve": "G", "approve2": "H", "approve3": "I", "approve4": "J", "approve5": "K", "lead": "A", "divtitle": "B", "prices": "C", "twice": "D", "sideways": "E", "inputs": "F"}.items()},
        "sizes": _table([(n, f"{i}.{i} MB {link(f'{i}.pdf', '下載')} 2026-02-0{i}（{i * 7}）") for i, n in enumerate(companies, 1)]),
        "lectures": _table([(n, look(f"k{i}")) for i, n in enumerate(companies, 1)]),
        "years2": _table([(n, look(f"y{i}")) for i, n in enumerate(companies, 1)]),
        "orders": _table([(n, look(f"o{i}")) for i, n in enumerate(companies, 1)]),
        "orders2": _table([(n, look(f"O{i}")) for i, n in enumerate(companies, 1)]),
        "blocks": _table([(n, look(f"b{i}")) for i, n in enumerate(companies, 1)]),
        "serial": _table([(n, look(f"e{i}")) for i, n in enumerate(companies, 1)]),
        "single": _table([(n, look(f"g{i}")) for i, n in enumerate(companies, 1)]),
        "inside": _table([(n, look(f"i{i}")) for i, n in enumerate(companies, 1)]),
        "swapped": _table([(n, look(f"w{i}")) for i, n in enumerate(companies, 1)]),
        "pairs": _table([(n, look(f"c{i}")) for i, n in enumerate(companies, 1)]),
        "lines": _table([(n, look(f"m{i}")) for i, n in enumerate(companies, 1)]),
        "cardvalues": "<div>" + "".join(f"<article><h3><a href='/x/p{i}'>{n}</a></h3>" + (
            f"<div><strong>預算</strong><span>10{i}</span></div><div><strong>支出</strong><span>90{i}</span></div>" if i != 4 else
            f"<div><strong>支出</strong><span>90{i}</span></div><div><strong>預算</strong><span>10{i}</span></div>") + "</article>"
            for i, n in enumerate(companies, 1)) + "</div>",
        "sections": _table([(n, look(f"s{i}")) for i, n in enumerate(companies, 1)]),
        "cells": _table([(n, look(f"t{i}")) for i, n in enumerate(companies, 1)]),
        "longer": _table([(n, look(f"r{i}")) for i, n in enumerate(companies, 1)]),
    }

    @app.get("/list/<kind>")
    def kinds(kind):
        return page(lists[kind])

    @app.get("/x/<which>")
    def inner(which):
        kind, i = which[0], int(which[1])
        row = lambda k, v: f"<tr><td>{k}</td><td>{v}</td></tr>"  # noqa: E731
        if kind == "s":                                    # 第 4 筆沒有「本期」
            now = f"<h3>本期</h3><dl><dt>金額</dt><dd>{i}00</dd></dl>" if i != 4 else ""
            return page(f"{now}<h3>前期</h3><dl><dt>金額</dt><dd>9{i}</dd></dl>")
        if kind == "t":                                    # 第 4 筆少「電話」、多「備註」，列數一樣
            middle = row("電話", "02") + row("資本額", f"{i}00") if i != 4 else row("資本額", "400") + row("備註", "停業")
            return page(f"<table>{row('編號', which)}{middle}</table>")
        if kind == "n":                                    # 只有第 1 筆有資本額，其他筆同一列是備註
            return page(f"<table>{row('編號', which)}{row('資本額', '100') if i == 1 else row('備註', f'停業{i}')}</table>")
        if kind == "l":                                    # 每頁都只有一個金額，第 4 筆的是前期
            return page(f"<h3>{'本期' if i != 4 else '前期'}</h3><dl><dt>金額</dt><dd>{i}00</dd></dl>")
        if kind == "q":                                    # 第 1 筆是第 1 季，其他只有第 2 季
            return page(f"<h1>財報</h1><a href='/f/q{i}.pdf' download>第{1 if i == 1 else 2}季財報</a>")
        if kind == "i":                                    # 打開的頁面：第 2 筆那一列寫的是草稿
            return page(f"<table><tr><td>{'正本' if i != 2 else '草稿'}</td><td><a href='/f/i{i}.pdf' download>下載</a></td></tr></table>")
        both = [("預算", f"10{i}"), ("支出", f"90{i}")]
        both = both if i != 4 else both[::-1]              # 第 4 筆兩欄對調
        if kind in "LMNPQRSTUV":                             # 標題的各種寫法。第 4 筆不是要的那一種
            last, name, amount = i == 4, companies[i - 1], f"<dl><dt>金額</dt><dd>10{i}</dd></dl>"
            what = "申請" if last else "核准"
            if kind == "R":                                # 表格裡跨欄的一列
                return page(f"<table><tr><th colspan=2>{what}</th></tr><tr><th>金額</th><td><dfn>10{i}</dfn></td></tr><tr><th>檔案</th><td><a href='/f/G{i}.pdf' download>下載</a></td></tr></table>")
            if kind == "U" and i == 2:                     # 這一筆還沒有資料
                return page(f"<h1>{what}</h1><p>尚無資料</p>")
            void = "<h1>已作廢</h1>" if last else ""
            head = {"L": void, "M": f"{void}<h2>明細</h2>", "N": f"<h1>{name}{'不予' if last else ''}核准通知</h1>", "P": f"<h1>{'王李陳林'[i - 1]}記實業 {what}</h1>",
                    "Q": "<h1>C# 101 教材</h1>", "S": f"<p><strong>{what}</strong></p>", "T": f"<h2>{what}</h2><h2>基本資料</h2>",
                    "U": f"<h1>{'核准' if i == 1 else '申請'}</h1>", "V": f"<h1>第{[1, 1, 2, 3][i - 1]}季營收</h1>"}[kind]
            return page(f"{head}{amount}<p><a href='/f/G{i}.pdf' download>下載</a></p>")
        if kind in "GHIJK":                                 # 整頁的標題寫著是哪一種，前三筆都一樣，第 4 筆才不同
            what, name = ("核准", "申請")[i == 4], companies[i - 1]
            amount = f"<dl><dt>金額</dt><dd>10{i}</dd></dl>"
            return page({"G": f"<section><h1>{what}</h1>{amount}</section>", "H": f"<h1>{what}</h1><h2>明細</h2>{amount}",
                         "I": f"<h1>{name} {what}</h1>{amount}", "J": f"<h1>{what}</h1><p id=v>10{i}</p>", "K": f"<h1>訂單 {i} {what}</h1>{amount}"}[kind] + f"<a href='/f/G{i}.pdf' download>下載</a>")
        if kind == "A":                                    # 名稱和值寫在同一段
            return page("".join(f"<p>{k}：{v} 元</p>" for k, v in both))
        if kind == "B":                                    # 小標題只是 div，第 4 筆對調
            parts = [("本期", f"10{i}"), ("前期", f"90{i}")]
            return page("".join(f"<div>{k}</div><table><tr><th>類型</th><th>金額</th></tr><tr><td>合計</td><td>{v}</td></tr></table>" for k, v in (parts if i != 4 else parts[::-1])))
        if kind == "C":                                    # 前面的段落數不同，但 class 認得出來
            return page("<div>" + "".join(f"<p class=desc>這是第 {n} 段說明。</p>" for n in range(i)) + f"<p class=price>10{i}</p></div>")
        if kind == "D":                                    # 桌面版、手機版各一份，只顯示一份
            lines = ("<dt>備註</dt><dd>急</dd>" if i in (2, 4) else "") + f"<dt>金額</dt><dd>10{i}</dd>"
            return page(f"<div><dl>{lines}</dl></div><div style='display:none'><dl>{lines}</dl></div>")
        if kind == "E":                                    # 一列好幾組名稱和值
            return page("<table><tr>" + "".join(f"<th>{k}</th><td>{v}</td>" for k, v in both) + "</tr></table>")
        if kind == "F":
            return page("".join(f"<label>{k}</label><input value='{v}' readonly><br>" for k, v in both))
        if kind == "w":
            return page("<table><thead><tr><th>代碼</th>" + "".join(f"<th>{k}</th>" for k, _ in both) + "</tr></thead><tbody><tr><td>AB</td>"
                        + "".join(f"<td>{v}</td>" for _, v in both) + "</tr></tbody></table>")
        if kind == "c":
            return page("".join(f"<div><strong>{k}</strong><span>{v}</span></div>" for k, v in both))
        if kind == "m":                                    # 好幾列：要的是「合計」那一列的預算，列的順序會變
            lines = [("人事", 1), ("合計", 0)] if i != 4 else [("合計", 0), ("人事", 1)]
            return page("<table><tr><th>項目</th>" + "".join(f"<th>{k}</th>" for k, _ in both) + "</tr>"
                        + "".join(f"<tr><td>{n}</td>" + "".join(f"<td>{int(v) + 500 * extra}</td>" for _, v in both) + "</tr>" for n, extra in lines) + "</table>")
        if kind == "k":                                    # 每一筆的標題都是自己的課名
            return page(f"<h2>{['國文', '數學', '英文', '歷史'][i - 1]}</h2><a href='/f/k{i}.pdf' download>下載講義</a>")
        if kind == "y":                                    # 兩層表頭：第 4 筆的今年、去年對調
            years = [("今年", f"10{i}"), ("去年", f"90{i}")]
            years = years if i != 4 else years[::-1]
            return page("<table><thead><tr>" + "".join(f"<th colspan=2>{y}</th>" for y, _ in years) + "</tr><tr>" + "<th>預算</th><th>支出</th>" * 2
                        + "</tr></thead><tbody><tr>" + "".join(f"<td>{v}</td><td>5{i}</td>" for _, v in years) + "</tr></tbody></table>")
        if kind in "oO":                                   # 標題是每一筆自己的
            title = f"<h1>訂單 {i}</h1>" if kind == "o" else f"<h2>{'東西南北'[i - 1]}區客戶</h2>"
            return page(f"{title}<table><tr><th>類型</th><th>金額</th></tr><tr><td>未稅</td><td>10{i}</td></tr><tr><td>含稅</td><td>90{i}</td></tr></table>")
        if kind == "b":                                    # 名稱和值分開兩排，沒有表格
            return page("<div><div>" + "".join(f"<em>{k}</em>" for k, _ in both) + "</div><div>" + "".join(f"<u>{v}</u>" for _, v in both) + "</div></div>")
        if kind == "e":                                    # 第一欄是序號，第 4 筆的順序不同
            kinds = [("未稅", f"10{i}"), ("含稅", f"90{i}")]
            kinds = kinds if i != 4 else kinds[::-1]
            return page("<table><tr><th>序</th><th>類型</th><th>金額</th></tr>" + "".join(f"<tr><td>{n}</td><td>{k}</td><td>{v}</td></tr>" for n, (k, v) in enumerate(kinds, 1)) + "</table>")
        if kind == "g":                                    # 每頁只有一列，第 4 筆的是含稅
            return page(f"<table><tr><th>類型</th><th>金額</th></tr><tr><td>{'未稅' if i != 4 else '含稅'}</td><td>10{i}</td></tr></table>")
        if kind == "r":                                    # 每一筆的列數都不同
            return page(f"<table>{row('編號', which)}{row('資本額', f'{i}00')}{''.join(row(f'董事{n}', '某') for n in range(i))}</table>")
        return page(f"<h1>第{i}份</h1><p id=v>內容{i}</p>")

    @app.get("/articles")
    def articles():
        return page("<ul>" + "".join(f'<li><a href="/d/{i}">文章{i}</a> <span class=when>2026-03-0{i}</span></li>' for i in range(1, 6)) + "</ul>")

    httpd = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app.url = f"http://127.0.0.1:{httpd.server_port}"
    yield app
    httpd.shutdown()


@pytest.fixture()
def user(tmp_path):
    host = BrowserHost(headless=True, root=tmp_path / "browser")
    u = User(tmp_path, host)
    u.tmp = tmp_path
    yield u
    u.session._close_driver()
    host.close()


def test_download_from_a_page_with_a_list(user, demo_url):
    """A1 的主要路徑：點一筆 → 清單 → 條件 → 點進去 → 下載 → 試做 → 存起來。"""
    user.open(f"{demo_url}/02-list.html").click("#doc-body tr td", 1)
    assert user.card == "list" and user.now["text"] == "找到 5 筆，對嗎？"
    assert user.session.marks                                      # 網頁上框起來
    user.do("yes")
    assert user.card == "pick" and not user.session.marks
    names = [f["name"] for f in user.data["fields"]]
    assert "名稱" in names and "項目日期" in names and "日期" not in names       # {日期} 是執行當天，不能同名
    user.edit(mode="where", where=[{"id": "w1", "field": "名稱", "op": "starts_with", "value": "客戶"}])
    assert user.data["counts"] == {"in": 2, "out": 3, "unknown": 0}
    assert [i["text"] for i in user.data["items"] if i["state"] == "in"] == ["客戶訂單彙總表", "客戶對帳通知書"]
    user.do("next").do("add", kind="open").click("a.open-doc")
    assert user.card == "actions" and user.now["payload"]["blocked"].startswith("打開之後")
    user.do("add", kind="download")
    user.click("#dl-pdf")
    assert [a["title"] for a in user.data["actions"]] == ["點進去", "下載檔案"] and not user.data["more"]
    user.do("next")
    assert user.card == "output" and not user.data["sheets"][0]["on"]
    user.edit(filename="{名稱}_{沒有}")
    assert "{沒有}" in user.now["payload"]["blocked"]
    user.edit(filename="{名稱}_{日期:YYYY}")
    assert user.data["filename_preview"].startswith("客戶訂單彙總表_20") and user.now["options"][0]["label"] == "先試做 2 筆"
    user.do("next")
    assert user.card == "trial", user.now
    assert [(r["text"], r["status"]) for r in user.data["rows"]] == [("客戶訂單彙總表", "ok"), ("客戶對帳通知書", "ok")], user.data
    files = sorted(p.name for p in user.tmp.glob("output/試做/*/*.pdf"))
    assert [f[:7] for f in files] == ["客戶對帳通知書", "客戶訂單彙總表"]
    user.do("save")
    assert user.card == "form"
    user.send(values={"name": "", "group": ""})
    assert user.card == "form"                                     # 名稱沒填：留在同一題
    user.send(values={"name": "客戶文件", "group": "每月"})
    assert user.session.cards.finished
    entry = next(e for e in user.folders.scan() if e.name == "客戶文件")
    assert entry.group == "每月" and not entry.broken
    assert entry.flow.pick.where[0].to_dict() == {"field": "名稱", "op": "starts_with", "value": "客戶"}
    assert user.history.count(entry.id) == 2
    # 存好的流程自己再跑一次，結果一樣
    from webrelay.engine.batch_run import BatchRunner
    again = BatchRunner(user.session.collector).run(entry.flow, run_id="again", runs_dir=user.tmp / "runs", output_dir=user.tmp / "again")
    assert (again.status, again.ok, again.failed) == ("done", 2, 0)


def test_read_values_from_the_opened_page(user, demo_url):
    user.open(f"{demo_url}/02-list.html").click("#doc-body tr td", 1).do("yes", "next")
    user.do("add", kind="open").click("a.doc-link").do("add", kind="read").click("#doc-meta")
    assert user.card == "value"
    assert [row[0] for row in user.data["preview"]] == ["客戶訂單彙總表", "月度庫存盤點單", "客戶對帳通知書"]
    assert len({row[1] for row in user.data["preview"]}) == 3       # 三筆各讀自己的
    user.edit(name="發布", clean=[{"id": "k", "op": "after", "label": "", "arg": "發布日期"}, {"id": "k2", "op": "date", "label": ""}])
    assert [row[2] for row in user.data["preview"]] == ["2026-12-01", "2026-12-05", "2026-12-10"]
    user.do("next")
    aid = user.data["actions"][1]["id"]
    user.do("open", id=aid)
    assert user.data["name"] == "發布" and len(user.data["clean"]) == 2
    user.edit(name="名稱")
    assert "已經有了" in user.now["payload"]["blocked"]
    user.edit(name="發布日").do("next", "next")
    assert user.card == "output" and user.data["filename"] is None
    assert [c["name"] for c in user.data["sheets"][0]["columns"] if c["on"]]== ["文件編號", "名稱", "項目日期", "發布日"]      # 每筆都一樣的「操作」與網址不勾
    user.do("next")
    assert user.card == "trial" and all("發布日：2026-12-" in r["detail"] for r in user.data["rows"]), user.data
    user.do("run")
    done = [m for m in user.session.shown.values() if m["kind"] == "done"][-1]
    assert "成功 5 筆" in done["text"] and len(done["payload"]["files"]) == 2
    from openpyxl import load_workbook
    table = next(p for p in user.tmp.glob("output/網頁抓資料/*/*.xlsx") if p.name != "結果.xlsx")
    rows = list(load_workbook(table).active.values)
    assert rows[0][-1] == "發布日" and len(rows) == 6 and str(rows[1][-1]).startswith("2026-12-01")


def test_pointing_at_the_wrong_place_says_why_and_asks_again(user, demo_url):
    user.open(f"{demo_url}/02-list.html").click("h1")
    assert user.now["kind"] == "point" and "找不到同一種" in user.now["text"]
    user.click("#doc-body tr td", 1).do("yes", "next").do("add", kind="read").click("#list-summary")
    assert user.now["kind"] == "point" and "不在清單裡面" in user.now["text"]
    user.click("#doc-body tr td", 2)
    assert user.now["kind"] == "point" and "「項目日期」清單裡已經有了" in user.now["text"]
    user.do("cancel")
    assert user.card == "actions" and not user.now["payload"]["error"]


def test_changing_an_earlier_answer(user, demo_url):
    """回頭換網頁：清單在新網頁上重讀，之後試做用的是新的。"""
    user.open(f"{demo_url}/02-list.html").click("#doc-body tr td", 1).do("yes", "next")
    held = user.session.state.waiting
    user.reopen("where").edit(url=f"{demo_url}/02-list.html?count=3").do("next")
    assert user.card == "list" and user.now["text"] == "找到 3 筆，對嗎？" and user.now["payload"]["stale"]
    user.do("yes")
    assert user.card == "pick" and user.data["counts"]["in"] == 3
    user.do("next")
    assert user.session.state.waiting == held
    user.do("add", kind="open").click("a.doc-link").do("add", kind="read").click("#doc-title").do("next", "next", "next")
    assert user.card == "trial" and len(user.data["rows"]) == 3
    # 試做之後回頭改條件：重新試做
    user.reopen("pick").edit(mode="where", where=[{"id": "w", "field": "名稱", "op": "is", "value": "月度庫存盤點單"}]).do("next")
    assert user.card == "trial" and [r["text"] for r in user.data["rows"]] == ["月度庫存盤點單"]
    # 試做之後再加一個要點的：清單頁會自己重新打開
    user.reopen("actions").do("add", kind="read").click("#doc-meta")
    assert user.card == "value"


def test_groups_become_a_condition(user, demo_url):
    user.open(f"{demo_url}/27-weeks.html")
    user.click("li a", 0)
    assert user.card == "list"
    group = next((c for c in user.data["choices"] if "「" in c["label"]), None)
    assert group, user.data
    user.edit(chosen=group["id"]).do("yes")
    assert user.data["mode"] == "where" and user.data["where"][0]["field"] == "組別"
    assert user.data["counts"]["in"] == group["count"]
    user.edit(where=[])
    assert user.data["counts"]["in"] > group["count"]                # 之後可以改成整頁


def test_bad_answers_are_refused_on_the_card(user, demo_url):
    user.edit(url="reports")
    user.do("next")
    assert user.card == "where" and "http://" in user.now["payload"]["error"]
    user.send(option="run", rev={"id": "x", "n": 5})
    assert user.now["payload"]["error"] and user.now["payload"]["seen"] == {"x": 5}
    user.open("http://127.0.0.1:9/none")
    assert user.card == "where" and user.now["payload"]["error"]     # 打不開：留在這張說明
    user.open(f"{demo_url}/02-list.html").click("#doc-body tr td", 1).do("yes")
    user.edit(where="壞掉的內容", mode="where")
    assert user.data["where"] == [] and "還原" in user.now["payload"]["error"]
    user.edit(mode="where", where=[{"id": "a", "field": "項目日期", "op": "within", "value": "很久"}])
    assert "3 個月" in user.now["payload"]["blocked"]
    user.edit(where=[{"id": "a", "field": "項目日期", "op": "within", "value": "100 個月"}])
    assert user.data["counts"]["in"] == 5


def test_removing_open_blocks_what_depends_on_it(user, demo_url):
    user.open(f"{demo_url}/02-list.html").click("#doc-body tr td", 1).do("yes", "next")
    user.do("add", kind="open").click("a.doc-link").do("add", kind="download").click("#dl-pdf")
    user.do("remove", id=user.data["actions"][0]["id"])
    assert "要打開之後才做得到" in user.now["payload"]["blocked"]
    user.do("add", kind="open").click("a.doc-link")
    assert [a["kind"] for a in user.data["actions"]] == ["open", "download"] and not user.now["payload"]["blocked"]


def test_start_from_a_tab_that_is_open(user, demo_url):
    host = user.session.driver._driver._host
    first = host.fresh_page()
    first.goto(f"{demo_url}/02-list.html")
    second = first.context.new_page()
    host.track(second)
    second.goto(f"{demo_url}/27-weeks.html")
    cards = user.session.cards
    cards.current("where", 0)["data"]["tabs"] = cards.list_tabs()
    tabs = {t["title"][:4]: t["id"] for t in cards.current("where", 0)["data"]["tabs"]}
    assert len(tabs) == 2, tabs
    user.edit(tab=tabs["文件清單"]).do("next", "no").click("#doc-body tr td", 1).do("yes")
    held = user.session.state.waiting
    user.reopen("where")
    assert {t["title"][:4]: t["id"] for t in user.data["tabs"]} == tabs      # 代號不變，沒改就不用重新確認
    user.do("next")
    assert user.session.state.waiting == held
    user.do("next").do("add", kind="open").click("a.doc-link").do("add", kind="read").click("#doc-title").do("next", "next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok"] * 3, user.now


def test_buttons_that_open_a_new_tab(user, demo_url):
    user.open(f"{demo_url}/13-newtab-list.html").click("tbody tr td", 0).do("yes", "next")
    user.do("add", kind="open").click("tbody tr button, tbody tr a")
    assert user.card == "actions", user.now
    user.do("add", kind="read").click("h1")
    assert user.card == "value" and len(user.data["preview"]) == 3
    user.do("next", "next", "next")
    assert user.card == "trial" and all(r["status"] == "ok" for r in user.data["rows"]), user.data
    assert len(user.session.driver._driver._context.pages) <= 3               # 試做完不留一堆分頁


def test_wiring_gives_the_plain_web_driver():
    from webrelay.engine.timing import TimedDriver, Timings
    from webrelay.wiring import PlacedDriver

    raw = WebDriver.__new__(WebDriver)
    assert make_collector(TimedDriver(PlacedDriver(raw), Timings()))._web is raw


def test_login_then_download_from_the_rows(user, demo_url):
    """要登入的清單：停下來等，登入後接著做。檔案直接在清單那一列上，不用點進去。"""
    session = user.session

    def login(text, choices):
        user.asked.append(text)
        session.driver.page.click("#login-btn")
        return choices[0]["id"]

    session.ask_now = login
    user.open(f"{demo_url}/16-login-list.html")
    assert "先登入" in user.asked[0]
    user.click("#course-body a.doc-name").do("yes")
    user.edit(mode="where", where=[{"id": "a", "field": "名稱" if "名稱" in {f["name"] for f in user.data["fields"]} else user.data["fields"][0]["name"],
                                    "op": "starts_with", "value": "A"}])
    assert user.data["counts"]["in"] == 4
    user.do("next").do("add", kind="download").click("#course-body a.dl-link").do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok"] * 3, user.now
    assert sorted(p.name for p in user.tmp.glob("output/試做/*/*.pdf")) == ["doc-01.pdf", "doc-02.pdf", "doc-03.pdf"]


# ---------- 每一筆長得不一樣：寧可失敗，也不能做錯 ----------

def rows_of(user):
    return [(r["text"], r["status"]) for r in user.data["rows"]]


def test_never_presses_another_button_at_the_same_place(user, site):
    """甲列是［下載］［刪除］，乙列只有［刪除］：乙要失敗，不能按到刪除。"""
    user.open(f"{site.url}/danger").click("tbody tr td").do("yes", "next").do("add", kind="download").click("tbody button").do("next", "next")
    assert user.card == "trial", user.now
    assert site.deleted == []
    assert rows_of(user) == [("甲案", "ok"), ("乙案", "failed"), ("丙案", "ok")]
    assert "沒有示範的那個按鈕" in user.data["rows"][1]["detail"]
    # 說「有些筆沒有」之後就是略過
    aid = user.reopen("actions").data["actions"][0]["id"]
    user.edit(actions=[{"id": aid, "optional": True}]).do("next")
    while user.card != "trial":
        user.do("next")
    assert rows_of(user) == [("甲案", "ok"), ("乙案", "ok"), ("丙案", "ok")] and site.deleted == []


def test_a_different_file_type_is_not_the_same_button(user, site):
    user.open(f"{site.url}/files").click("tbody tr td").do("yes", "next").do("add", kind="download").click("tbody a").do("next", "next")
    assert rows_of(user) == [("甲案", "ok"), ("乙案", "failed"), ("丙案", "ok")]
    assert sorted(p.name for p in user.tmp.glob("output/試做/*/*.*") if p.name != "結果.xlsx") == ["a.pdf", "c.pdf"]


def test_values_are_found_by_the_name_beside_them(user, site):
    """第 4 筆多一欄「備註」：金額還是金額。沒有名稱的格子，多一格就算找不到。"""
    user.open(f"{site.url}/details").click("tbody tr td").do("yes", "next").do("add", kind="open").click("tbody a")
    user.do("add", kind="read").click("dd", 1)
    assert user.data["name"] == "金額"
    user.do("next").do("add", kind="read").click("table td", 1)
    assert [r[1] for r in user.data["preview"]] == ["10", "（找不到）", "30"]
    user.edit(name="頁碼").do("next", "next", "next", "run")
    from openpyxl import load_workbook
    table = next(p for p in user.tmp.glob("output/網頁抓資料/*/*.xlsx") if p.name != "結果.xlsx")
    rows = list(load_workbook(table).active.values)
    at = rows[0].index("金額")
    assert [r[at] for r in rows[1:]] == ["100 元", "200 元", "300 元", "400 元", "500 元"]
    assert not rows[2][rows[0].index("頁碼")]


def test_several_equal_buttons_are_asked(user, site):
    user.open(f"{site.url}/details").click("tbody tr td").do("yes", "next").do("add", kind="open").click("tbody a")
    user.do("add", kind="download").click("a", 1)
    assert user.now["kind"] == "choices" and "第 2 個" in [o["label"] for o in user.now["options"]][-1], user.now
    user.do(user.now["options"][-1]["id"])
    user.do("next", "next")
    assert user.card == "trial" and sorted(p.name for p in user.tmp.glob("output/試做/*/*.pdf")) == ["1b.pdf", "2b.pdf", "3b.pdf"]


def test_trial_names_belong_to_what_was_really_done(user, site):
    site.visits = 0
    user.open(f"{site.url}/moving").click("tbody tr td").do("yes", "next").do("add", kind="download").click("tbody a").do("next", "next")
    assert rows_of(user) == [("新的", "ok"), ("項目甲", "ok"), ("項目乙", "ok")], user.data


def test_closed_tab_is_opened_again(user, site):
    user.open(f"{site.url}/details").click("tbody tr td")
    user.session.driver.page.close()
    user.do("yes")
    assert user.card == "pick", user.now
    user.reopen("where")
    user.session.collector._list_page.close()
    user.do("next").do("next").do("add", kind="open").click("tbody a")
    assert user.card == "actions" and user.data["actions"], user.now


def test_new_list_renews_the_columns(user, site):
    user.open(f"{site.url}/details").click("tbody tr td").do("yes", "next").do("add", kind="open").click("tbody a")
    user.do("add", kind="read").click("dd", 1).do("next", "next")
    assert "操作" in [c["name"] for c in user.data["sheets"][0]["columns"]]
    user.reopen("where").edit(url=f"{site.url}/articles").do("next")
    assert "重新點" in user.now["payload"]["blocked"]
    user.do("more").click("li a").do("yes")
    for _ in range(4):
        if user.card == "output":
            break
        user.do("next")
    names = [c["name"] for c in user.data["sheets"][0]["columns"]]
    assert "操作" not in names and "金額" in names and "when" in names
    user.do("next")
    assert user.card == "trial" and not user.now["payload"].get("error"), user.now      # 走得下去；舊的連結找不到，由試做說明
    assert all("沒有示範的那個按鈕" in r["detail"] for r in user.data["rows"])


def test_late_and_broken_answers(user, site):
    user.edit(tab="url", url=f"{site.url}/details")
    where = user.session.state.waiting
    session, inner = user.session, user.session.cards.open_page

    def slow(data):
        session.answer(Answer.from_dict({"message": where, "draft": True, "values": {"url": "x"}, "rev": {"id": "k", "n": 1}}))
        inner(data)

    session.cards.open_page = slow
    user.send(option="next", rev={"id": "k", "n": 2})
    assert user.card == "before" and not session.shown[where]["payload"]["error"]      # 晚到的舊編輯不算數，也不留下錯誤
    user.do("no").click("tbody tr td").do("yes")
    user.edit(mode="where", where=[{"id": "a", "field": "名稱", "op": "is", "value": "甲"}])
    user.send(option="next", values={"where": [{"id": "a", "field": "名稱", "op": "is", "value": ""}]})
    assert user.card == "pick" and "還沒填" in user.now["payload"]["error"]                    # 清空後馬上按下一步：不能變成全部都要
    mid = user.session.state.waiting
    for bad in ({"option": "next", "values": {"where": "x"}}, {"draft": True, "rev": {"id": "k"}}, {"draft": True, "values": ["x"]}):
        user.session.handle(Answer(message=mid, **bad))
        assert user.card == "pick"
    user.edit(where=[{"id": "a", "field": "名稱", "op": "is", "value": "甲"}]).do("next")
    assert user.card == "actions"


def test_stop_closes_the_opened_page(user, site):
    user.open(f"{site.url}/details").click("tbody tr td").do("yes", "next").do("add", kind="open").click("tbody a").do("add", kind="read")
    detail = user.session.driver.page
    assert "/d/1" in detail.url
    context = detail.context
    user.session._close_driver()
    assert not [p for p in context.pages if "/d/" in p.url]       # 同一頁打開的退回清單，新分頁打開的關掉


def start(user, site, kind, first="tbody tr td"):
    site.deleted.clear()
    user.open(f"{site.url}/list/{kind}").click(first)
    if not user.data["chosen"]:
        user.edit(chosen=next(c["id"] for c in user.data["choices"] if c["count"] == 4))
    return user.do("yes", "next")


@pytest.mark.parametrize("kind, css, done", [
    ("quarter", "tbody a", ["ok", "failed", "ok"]),                 # 乙只有第 2 季，不能拿來當第 1 季
    ("icons", "tbody a i", ["ok", "failed", "ok"]),                 # 沒有字的按鈕看圖示
])
def test_only_the_same_button_is_pressed(user, site, kind, css, done):
    start(user, site, kind).do("add", kind="download").click(css).do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == done, user.now
    assert not list(user.tmp.glob("output/試做/*/del*"))


@pytest.mark.parametrize("choice, done", [("any", ["ok", "ok", "ok"]), ("exact", ["ok", "failed", "failed"])])
def test_buttons_that_differ_only_in_a_number_are_asked(user, site, choice, done):
    start(user, site, "years").do("add", kind="download").click("tbody a")
    assert [o["label"] for o in user.now["options"]] == ["數字不同也算，每一筆都按", "只要寫著「2023 年報」的"]
    user.do(user.now["options"][choice == "exact"]["id"]).do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == done, user.now


@pytest.mark.parametrize("kind, first, link", [
    ("same_name", "tbody tr td", "tbody a"),                        # 有兩筆都叫「月報」
    ("cards", "a.card h3", "a.card h3"),                            # 整張卡片就是連結
    ("news", "tbody tr td", "tbody a"),                             # 日期｜公司｜主旨：點的是主旨
    ("script", "li a", "li a"),                                     # 網站自己處理點擊，連結寫的網址是壞的
])
def test_common_lists_can_be_opened(user, site, kind, first, link):
    start(user, site, kind, first).do("add", kind="open").click(link)
    assert user.card == "actions", user.now                         # 網址只差編號，一定是名稱，不用問
    user.do("add", kind="read").click("#v")
    assert [r[1] for r in user.data["preview"]] == ["內容1", "內容2", "內容3"], user.now
    user.do("next", "next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok"] * 3, user.now


@pytest.mark.parametrize("kind, css, name, values", [
    ("sections", "dd", "金額", ["100", "200", "300", None]),         # 不能拿「前期」的金額
    ("cells", "tr:nth-child(3) td:nth-child(2)", "資本額", ["100", "200", "300", "400"]),
    ("longer", "tr:nth-child(2) td:nth-child(2)", "資本額", ["100", "200", "300", "400"]),
    ("notes", "tr:nth-child(2) td:nth-child(2)", "資本額", ["100", None, None, None]),       # 沒有就是沒有，不拿同一列的備註
    ("swapped", "td:nth-child(2)", "預算", ["101", "102", "103", "104"]),          # 第 4 筆欄位對調
    ("pairs", "span", "預算", ["101", "102", "103", "104"]),
    ("lines", "tr:nth-child(3) td:nth-child(2)", "預算", ["101", "102", "103", "104"]),
    ("years2", "td:nth-child(1)", "今年 預算", ["101", "102", "103", "104"]),
    ("orders", "tr:nth-child(2) td:nth-child(2)", "金額", ["101", "102", "103", "104"]),       # 標題每一筆不同，不影響
    ("orders2", "tr:nth-child(2) td:nth-child(2)", "金額", ["101", "102", "103", "104"]),
    ("serial", "tr:nth-child(2) td:nth-child(3)", "金額", ["101", "102", "103", "104"]),       # 認「未稅」，不認序號
    ("single", "tr:nth-child(2) td:nth-child(2)", "金額", ["101", "102", "103", None]),
    ("blocks", "u", "值", ["101", "102", "103", None]),              # 沒有名稱可以對：周圍的字換了順序就不拿
    ("approve", "dd", "金額", ["101", "102", "103", None]),
    ("approve2", "dd", "金額", ["101", "102", "103", None]),
    ("approve3", "dd", "金額", ["101", "102", "103", None]),
    ("voided", "dd", "金額", ["101", "102", "103", None]),           # 前三筆沒有標題，第 4 筆多了「已作廢」
    ("voided2", "dd", "金額", ["101", "102", "103", None]),
    ("glued", "dd", "金額", ["101", "102", "103", None]),            # 甲公司核准通知／丁公司不予核准通知
    ("suffix", "dd", "金額", ["101", "102", "103", None]),
    ("csharp", "dd", "金額", ["101", "102", "103", "104"]),
    ("band", "dfn", "金額", ["101", "102", "103", None]),
    ("bold", "dd", "金額", ["101", "102", "103", None]),
    ("twoheads", "dd", "金額", ["101", "102", "103", None]),
    ("approve5", "dd", "金額", ["101", "102", "103", None]),
    ("approve4", "#v", "值", ["101", "102", "103", None]),
    ("lead", "p", "預算", ["預算：101 元", "預算：102 元", "預算：103 元", "預算：104 元"]),
    ("divtitle", "td:nth-child(2)", "金額", ["101", "102", "103", "104"]),
    ("prices", "p.price", "值", ["101", "102", "103", "104"]),
    ("twice", "dd:last-of-type", "金額", ["101", "102", "103", "104"]),
    ("sideways", "td", "預算", ["101", "102", "103", "104"]),
    ("inputs", "input", "預算", ["101", "102", "103", "104"]),
    ("late", "dd", "金額", ["100", "200", "300", None]),             # 前幾筆都在「本期」，第 4 筆只有「前期」
])
def test_values_come_from_the_right_place(user, site, kind, css, name, values):
    start(user, site, kind).do("add", kind="open").click("tbody a").do("add", kind="read").click(css)
    assert user.data["name"] == name
    user.do("next", "next", "next", "run")
    results = {r.key_values[0]: r for r in user.session.cards.summary.results}
    assert [r.values.get(name) or None for r in results.values()] == values


@pytest.mark.parametrize("choice, pressed", [("w0", ["會簽", "催辦", "撥款"]), ("w1", ["會簽"])])
@pytest.mark.parametrize("kind, css", [("todo", "tbody a"), ("verbs", "tbody button")])
def test_names_or_actions_is_for_the_user_to_say(user, site, kind, css, choice, pressed):
    """每一筆寫的是「會簽、催辦、撥款」，在第一欄的連結或最後一欄的按鈕：分不出是名稱還是動作，列出來問，不自己猜。"""
    start(user, site, kind, "tbody tr td:nth-child(2)").do("add", kind="download").click(css)
    assert user.now["kind"] == "choices" and "「會簽」、「催辦」、「撥款」" in user.now["text"], user.now
    assert [o["label"] for o in user.now["options"]] == ["這是各筆的名稱，每一筆都按", "只按寫著「會簽」的"]
    assert site.deleted == []
    user.do(choice).do("next", "next")
    assert user.card == "trial" and site.deleted == pressed, user.now


def test_numbers_on_the_opened_page_are_asked(user, site):
    start(user, site, "reports").do("add", kind="open").click("tbody a").do("add", kind="download").click("a")
    assert "只要寫著「第1季財報」的" in [o["label"] for o in user.now["options"]], user.now
    user.do("w1").do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == ["ok", "failed", "failed"], user.now


@pytest.mark.parametrize("kind", ["columns", "beside", "inside", "after", "levels", "season", "grid", "short", "labels", "mb", "wordy", "filenames"])
@pytest.mark.parametrize("choice, done", [("w0", ["ok", "failed", "ok"]), ("w1", ["ok", "ok", "ok"])])
def test_the_same_word_in_another_place_is_asked(user, site, kind, choice, done):
    """按鈕都寫「下載」，但在「草稿」欄、旁邊寫「草稿」、或打開的那一頁寫「草稿」。"""
    cards = kind in ("grid", "short", "labels")
    start(user, site, kind, "section a" if cards else "tbody tr td")
    if kind == "inside":
        user.do("add", kind="open").click("tbody a")
    user.do("add", kind="download").click("section p:nth-child(2) a" if cards else "tbody a")
    mine, other = {"season": ("第1季", "第2季"), "grid": ("第 2 格", "第 3 格"), "short": ("第 2 格，共 3 格", "第 2 格，共 2 格")}.get(kind, ("正本", "草稿"))
    assert user.now["kind"] == "choices" and mine in user.now["text"] and other in user.now["text"], user.now
    assert user.now["options"][0]["label"].startswith(f"只按「{mine}")
    user.do(choice).do("next", "next")
    assert user.card == "trial" and [r["status"] for r in user.data["rows"]] == done, user.now


def test_the_column_tells_two_equal_buttons_apart(user, site):
    """每一列正本、草稿都有「下載」：照示範的那一欄，不用問；沒有正本的那一筆失敗。"""
    start(user, site, "both").do("add", kind="download").click("tbody a")
    assert user.card == "actions", user.now
    user.do("next", "next")
    assert [r["status"] for r in user.data["rows"]] == ["ok", "failed", "ok"]
    assert sorted(p.name for p in user.tmp.glob("output/試做/*/*.pdf")) == ["new1.pdf", "new3.pdf"]


def test_changing_another_card_comes_back_to_the_question(user, site):
    start(user, site, "columns").do("add", kind="download").click("tbody a")
    question = user.now["text"]
    assert all(find["near"].get("column") == "正本" for find in [user.session.cards.specs[a["id"]].find for a in user.session.cards.actions[0]])
    user.reopen("pick").do("next")
    assert user.now["text"] == question                            # 還沒回答之前照最嚴的，也不會漏掉這一題


def test_values_on_the_list_follow_their_name(user, site):
    user.open(f"{site.url}/list/cardvalues").click("article h3 a").do("yes", "next")
    user.do("add", kind="read").click("article span")
    if user.now["kind"] == "point":                                  # 清單自己已經認出這一欄，不用再抓
        assert "清單裡已經有了" in user.now["text"]
        return
    assert user.data["name"] == "預算"
    user.do("next", "next", "next", "run")
    assert [r.values["預算"] for r in user.session.cards.summary.results] == ["101", "102", "103", "104"]


@pytest.mark.parametrize("kind", ["sizes", "lectures", "people"])
def test_ordinary_lists_are_not_asked(user, site, kind):
    """旁邊的大小、日期、次數、上傳的人每一筆不同，或每一筆的標題是自己的課名：不用問，也不會失敗。"""
    start(user, site, kind)
    if kind == "lectures":
        user.do("add", kind="open").click("tbody a")
    user.do("add", kind="download").click("a[download]")
    assert user.card == "actions", user.now
    user.do("next", "next", "run")
    assert user.session.cards.summary.ok == 4, user.now


@pytest.mark.parametrize("kind", ["approve2", "approve5", "voided", "suffix", "band", "bold", "twoheads"])
def test_downloads_follow_the_title_of_the_page(user, site, kind):
    start(user, site, kind).do("add", kind="open").click("tbody a").do("add", kind="download").click("a[download]")
    assert user.card == "actions", user.now
    user.do("next", "next", "run")
    assert [r.status for r in user.session.cards.summary.results] == ["ok", "ok", "ok", "failed"]


@pytest.mark.parametrize("choice, values", [("same", ["101", "102", "103", None]), ("all", ["101", "102", "103", "104"])])
def test_titles_that_are_a_column_of_the_list_are_asked(user, site, choice, values):
    """頁面的標題就是清單的「狀態」：分不出是公司名稱還是核准、申請，問使用者。"""
    start(user, site, "states").do("add", kind="open").click("tbody a").do("add", kind="read").click("dd")
    assert user.now["kind"] == "choices" and "「核准」；「申請」" in user.now["text"], user.now
    user.do(choice)
    assert user.data["name"] == "金額"
    user.do("next", "next", "next", "run")
    assert [r.values.get("金額") or None for r in user.session.cards.summary.results] == values


@pytest.mark.parametrize("kind, strict", [("gaps", ["101", None, None, None]), ("seasons", ["101", "102", None, None])])
@pytest.mark.parametrize("choice", ["same", "all"])
def test_titles_the_program_cannot_judge_are_asked(user, site, kind, strict, choice):
    """只比得到兩筆，或有的一樣、有的不一樣：問，不自己猜。重新指一次也會再問。"""
    start(user, site, kind).do("add", kind="open").click("tbody a").do("add", kind="read").click("dd")
    assert user.now["kind"] == "choices", user.now
    user.do("all").do("point").click("dd")
    assert user.now["kind"] == "choices", user.now
    user.do(choice).do("next", "next", "next", "run")
    wanted = strict if choice == "same" else ["101", None if kind == "gaps" else "102", "103", "104"]
    assert [r.values.get("金額") or None for r in user.session.cards.summary.results] == wanted


def test_one_page_that_does_not_open_leaves_the_others_alone(user, site):
    start(user, site, "dead").do("add", kind="open").click("tbody a").do("add", kind="read").click("span")
    if user.now["kind"] == "choices":
        user.do("same")
    assert user.data["name"] == "預算"
    user.do("next", "next", "next", "run")
    assert [r.status for r in user.session.cards.summary.results] == ["ok", "failed", "ok", "ok"]
