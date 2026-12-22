"""規格 A42 的 12 個假網頁：點哪裡、第一個選項應該是哪些項目。全部是假資料。

expected 是「真的要抓到的項目文字」，不是數量；ok 是也可以接受的第一名（兩種都合理時）。
"""
from dataclasses import dataclass, field


@dataclass
class Page:
    name: str
    html: str
    click: str
    expected: list[str]
    alternatives: list[list[str]] = field(default_factory=list)   # 也要出現在前三個選項
    text: str = "a"                                              # 每一列用哪個元素的文字核對


NAV = "<nav><ul class=menu>" + "".join(f"<li class=item><a href=/n{i}>選單{i}</a></li>" for i in range(6)) + "</ul></nav>"
FOOT = "<footer><ul><li><a href=/p>隱私權</a></li><li><a href=/c>聯絡我們</a></li></ul></footer>"


def _weeks(groups=11, extra=""):
    """課程頁：每週一個清單，class 混著編號，種類混合，最後有一個藏起來的空白範本。"""
    out, names, n = [], {}, 0
    for w in range(1, groups + 1):
        size = 6 if w != 5 else 12
        if w == 3:
            size = 0
        rows = []
        for i in range(1, size + 1):
            n += 1
            ext, kind = (("pdf", "attachment") if i % 3 else ("pptx", "attachment")) if i % 4 else ("", "quiz")
            title = f"第{w}週 講義{i}" + (f".{ext}" if ext else "")
            names.setdefault(w, []).append(title)
            rows.append(f"""<li class="context_module_item {kind} student-view {kind.title()}_{10370000 + n}">
              <div class=ig-row><span class=type_icon>圖</span><div class=ig-info>
              <a class="ig-title title item_link" href="/courses/1/modules/items/{2370000 + n}">{title}</a>
              <span class=points>{i} 分</span></div></div></li>""")
        out.append(f"""<div class="item-group-condensed context_module" id="context_module_{33000 + w}">
          <div class="ig-header header"><span class=name title="第 {w} 週">第 {w} 週</span></div>
          <div class=content><ul class="ig-list items context_module_items module-items-{33000 + w}">{''.join(rows)}</ul></div></div>""")
    template = """<div class="item-group-condensed context_module" style="display:none"><ul class="ig-list items">
      <li class="context_module_item" style="display:none"><a class="ig-title title item_link" href="#"></a></li></ul></div>"""
    return NAV + f"<div id=context_modules>{''.join(out)}</div>" + template + FOOT + extra, names


WEEKS, WEEK_NAMES = _weeks()
ALL_WEEKS = [t for w in sorted(WEEK_NAMES) for t in WEEK_NAMES[w]]


def _table(rows, cls="data", head=("日期", "標題", "檔案"), tid=""):
    return (f"<table class={cls} {tid}><thead><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")


_NEWS = [(f"2026-12-{i:02d}", f"公告標題{i}", f"<a href=/f/{i}.pdf>下載</a>") for i in range(1, 16)]
_MIXED = [(f"2026-12-{i:02d}", f"文件{i}", f"<a href=/f/{i}>{'下載' if i % 3 else '檢視'}</a>") for i in range(1, 13)]

PAGES = [
    Page("table", NAV + _table(_NEWS) + FOOT, "table.data tbody tr:nth-child(3) a",
         [f"公告標題{i}" for i in range(1, 16)], text="td:nth-child(2)"),
    Page("weeks", WEEKS, "#context_module_33005 li:nth-child(5) a", WEEK_NAMES[5], [ALL_WEEKS]),
    Page("cards", NAV + "<main><div class=grid>" + "".join(
        f"<div class='card c{i}001'><img alt=''><h3><a href=/p/{i}>產品{i}</a></h3><p>說明{i}</p><button>加入</button></div>"
        for i in range(1, 10)) + "</div></main>" + FOOT, ".card:nth-child(2) h3 a", [f"產品{i}" for i in range(1, 10)], text="h3 a"),
    Page("same-label", NAV + "<ul class=docs>" + "".join(
        f"<li><span class=t>合約{i}</span> <a class=btn href=/v/{i}>檢視</a> <a class=btn href=/d/{i}>下載</a></li>"
        for i in range(1, 9)) + "</ul>", "ul.docs li:nth-child(3) a:nth-of-type(2)", [f"合約{i}" for i in range(1, 9)], text=".t"),
    Page("mixed-label", NAV + _table(_MIXED), "table.data tbody tr:nth-child(2) a",
         [f"文件{i}" for i in range(1, 13)], [[f"文件{i}" for i in range(1, 13) if i % 3]], text="td:nth-child(2)"),
    Page("headings-flat", "<div id=list>" + "".join(
        f"<h2>{y} 年</h2>" + "".join(f"<p class=doc><a href=/r/{y}{q}>{y} 第{q}季</a></p>" for q in range(1, 5))
        for y in (113, 114, 115)) + "</div>", "p.doc:nth-of-type(6) a", [f"114 第{q}季" for q in range(1, 5)],
        [[f"{y} 第{q}季" for y in (113, 114, 115) for q in range(1, 5)]]),
    Page("beside-sidebar", "<aside><ul>" + "".join(f"<li><a href=/s/{i}>分類{i}</a></li>" for i in range(1, 9)) + "</ul></aside>"
         "<main><ul>" + "".join(f"<li><a href=/a/{i}>文章{i}</a></li>" for i in range(1, 7)) + "</ul></main>",
         "main li:nth-child(2) a", [f"文章{i}" for i in range(1, 7)]),
    Page("nested-list", "<ul id=tree>" + "".join(
        f"<li><a href=/d/{d}>部門{d}</a><ul>" + "".join(f"<li><a href=/u/{d}{u}>人員{d}{u}</a></li>" for u in range(1, 5)) + "</ul></li>"
        for d in "ABC") + "</ul>", "#tree > li:nth-child(2) > ul > li:nth-child(3) > a",
        [f"人員{d}{u}" for d in "ABC" for u in range(1, 5)]),
    Page("div-grid", "<div role=table>" + "".join(
        f"<div role=row><div role=cell>{i}</div><div role=cell><a href=/x/{i}>單號{i}</a></div></div>" for i in range(1, 11)) + "</div>",
        "[role=row]:nth-child(4) a", [f"單號{i}" for i in range(1, 11)]),
    Page("bare-links", NAV + "<main><div class=files>" + "".join(
        f"<a class=file href=/f/{i}.{e}>檔案{i}.{e}</a><br>" for i, e in enumerate(["pdf", "pdf", "docx", "pdf", "xlsx", "pdf"], 1))
        + "</div></main>", "a.file:nth-of-type(2)", [f"檔案{i}.{e}" for i, e in enumerate(["pdf", "pdf", "docx", "pdf", "xlsx", "pdf"], 1)],
        [["檔案1.pdf", "檔案2.pdf", "檔案4.pdf", "檔案6.pdf"]], text=""),
    Page("layout-table", "<table id=layout><tr><td>" + NAV + "</td><td>" + _table(_NEWS[:8], cls="inner") + "</td></tr>"
         "<tr><td>頁尾</td><td>2026</td></tr></table>", "table.inner tbody tr:nth-child(5) td:nth-child(2)",
         [f"公告標題{i}" for i in range(1, 9)], text="td:nth-child(2)"),
    Page("big", NAV + _table([(f"{i}", f"項目{i}", f"<a href=/b/{i}>開啟</a>") for i in range(1, 2001)]),
         "table.data tbody tr:nth-child(900) a", [f"項目{i}" for i in range(1, 2001)], text="td:nth-child(2)"),
]
