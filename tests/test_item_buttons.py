"""每一列要按哪一個按鈕：寧可略過並說出來，也不能按到別的按鈕（刪除、撤回）。

D＝示範的按鈕，X／Y＝別的按鈕，數字是第幾列。"""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from test_item_choices import make  # noqa: F401
from test_item_steps import web  # noqa: F401
from test_web_collect import query_site  # noqa: F401
from webrelay.contracts.model import Cues
from webrelay.rules import describe, offer

NAMES = ["甲方", "乙方", "丙方", "丁方", "戊方"]


def a(text, code, cls="", attr=""):
    return f"<a class='{cls}' {attr} download=f href='data:text/plain,{code}'>{text}</a>"


def icon(name):
    return f"<i class='fa fa-{name}' style='display:inline-block;width:12px;height:12px;background:#333'></i>"


def ul(row):
    return "<ul class=docs>" + "".join(f"<li class=doc>{row(i, n)}</li>" for i, n in enumerate(NAMES)) + "</ul>"


def table(row):
    return ("<table><thead><tr><th>名稱<th>操作<th>其他</tr></thead><tbody>"
            + "".join(f"<tr>{row(i, n)}</tr>" for i, n in enumerate(NAMES)) + "</tbody></table>")


def named_icons(gone=()):
    return ul(lambda i, n: f"<b>{n}</b> " + ("" if i in gone else a(icon("download"), f"D{i}", "btn", f"aria-label='下載 {n}'"))
              + " " + a(icon("trash"), f"X{i}", "btn", f"aria-label='刪除 {n}'"))


def titles(extra=()):
    return ul(lambda i, n: (a("撤回", f"X{i}") + " " if i in extra else "") + a(n, f"D{i}"))


ALL, NOT_3RD = ["D0", "D1", "D2", "D3", "D4"], ["D0", "D1", "D3", "D4"]
LI, TD1, TD2 = "li:first-child a:first-of-type", "tbody tr:first-child td:nth-of-type(1) a", "tbody tr:first-child td:nth-of-type(2) a"
PAGES = {
    # 這一列沒有要按的，只剩別的按鈕
    "標題不是連結，只剩撤回": (ul(lambda i, n: a(n, f"D{i}") if i != 2 else f"<b>{n}</b> " + a("撤回", "X2")), LI, NOT_3RD),
    "標題不是連結，旁邊是帶名稱的刪除": (
        ul(lambda i, n: (a(n, f"D{i}") if i != 2 else f"<b>{n}</b>") + " " + a(f"刪除{n}", f"X{i}")), LI, NOT_3RD),
    "標題不是連結，旁邊是作者": (
        ul(lambda i, n: (a(n, f"D{i}") if i != 2 else f"<b>{n}</b>") + " " + a("作者" + "金木水火土"[i], f"X{i}")), LI, NOT_3RD),
    "帶名稱的圖示，缺一個下載": (named_icons((2,)), LI, NOT_3RD),
    "表格標題缺連結": (table(lambda i, n: f"<td>{a(n, f'D{i}') if i != 2 else n + ' ' + a('撤回', 'X2')}</td>"
                                     f"<td>{a('刪除', f'X{i}')}</td><td></td>"), TD1, NOT_3RD),
    "合併的格子裡是撤回": (
        table(lambda i, n: f"<td colspan=2>{n} {a('撤回', 'X2')}</td><td></td>" if i == 2
              else f"<td>{n}</td><td>{a('單' + n, f'D{i}')}</td><td></td>"), TD2, NOT_3RD),
    "示範的是已下載，第三列只有刪除和還原": (
        ul(lambda i, n: f"<b>{n}</b> " + (a("已下載" if i == 0 else "下載", f"D{i}", "btn") if i != 2 else "")
           + " " + a("刪除", f"X{i}", "btn") + (" " + a("還原", "Y2", "btn") if i == 2 else "")), LI, NOT_3RD),
    # 多了別的按鈕，位置錯開
    "標題前面多一個撤回": (titles((3,)), LI, ["D0", "D1", "D2", "D4"]),
    "帶名稱的圖示，前面多一個刪除": (
        ul(lambda i, n: f"<b>{n}</b> " + (a(icon("trash"), "X3", "btn", f"aria-label='刪除 {n}'") if i == 3 else "") + " "
           + a(icon("download"), f"D{i}", "btn", f"aria-label='下載 {n}'")), LI, ALL),
    # 常見頁面不能太嚴
    "標題有重複": (ul(lambda i, n: a("月報" if i in (0, 2) else n, f"D{i}") + " " + a("刪除", f"X{i}")), LI, ALL),
    "title 帶名稱": (ul(lambda i, n: f"<b>{n}</b> " + a("下載", f"D{i}", "btn", f"title='下載 {n}'") + " "
                      + a("刪除", f"X{i}", "btn", f"title='刪除 {n}'")), LI, ALL),
    "檔案類型的圖示不同": (
        ul(lambda i, n: f"<b>{n}</b> " + a(icon("file-pdf" if i % 2 else "file-word") + " 下載", f"D{i}", "btn")), LI, ALL),
    "未讀的 class 不同": (table(lambda i, n: f"<td>{a(n, f'D{i}', 'unread' if i % 2 else 'subject')}</td>"
                                       f"<td>{a('刪除', f'X{i}')}</td><td></td>"), TD1, ALL),
    "數字徽章": (ul(lambda i, n: f"<b>{n}</b> " + a("附件" + (f" <span>{i}</span>" if i % 2 else ""), f"D{i}", "btn") + " "
                  + a("刪除", f"X{i}", "btn")), LI, ALL),
    "有編號的標題": (ul(lambda i, n: a("說明" if i == 2 else f"合約 {i}", f"D{i}")), LI, ALL),
    "有編號的標題，旁邊有刪除": (ul(lambda i, n: a("說明" if i == 2 else f"合約 {i}", f"D{i}") + " " + a("刪除", f"X{i}")), LI, ALL),
    "表格裡還有表格": (table(lambda i, n: f"<td>{n}</td><td><table><tbody><tr><td>{a('檢視', f'X{i}')}</td>"
                                     f"<td>{a('下載', f'D{i}')}</td></tr></tbody></table></td><td></td>"),
                 "td td:nth-of-type(2) a", ALL),
}

# 操作欄每列一個按鈕、種類不同：只按示範的那一種
KINDS = ["核准", "退回", "核准", "刪除", "核准"]
PAGES["操作欄每列不同"] = (ul(lambda i, n: f"<b>訂單{n}</b> " + a(KINDS[i], f"D{i}", "btn")), LI, ["D0", "D2", "D4"])
PAGES["操作欄每列不同，示範的是少數"] = (
    ul(lambda i, n: f"<b>Order {'ABCDE'[i]}</b> " + a("Delete" if i in (0, 3) else "Edit", f"D{i}", "btn")), LI, ["D0", "D3"])
PAGES["狀態的字是按鈕字的一部分"] = (
    ul(lambda i, n: f"<b>單{n}</b> <i>{'取消' if i == 2 else '進行中'}</i> " + a("取消核准" if i == 2 else "核准", f"D{i}", "btn")), LI, NOT_3RD)
PAGES["還沒有檔案的寫上傳"] = (
    table(lambda i, n: f"<td>{n}</td><td>{a('上傳', f'X{i}') if i in (2, 3) else a(n + '報價單.pdf', f'D{i}')}</td><td></td>"),
    TD2, ["D0", "D1", "D4"])


def files(gone=(), text="上傳", name="{n}報價單.pdf"):
    return table(lambda i, n: f"<td>單{i}</td><td>{a(text, f'X{i}') if i in gone else a(name.format(n=n), f'D{i}')}</td><td></td>")


def years(third=(2024, 2023, 2022)):
    return ul(lambda i, n: f"<b>{n}</b> " + " ".join(
        a(y, f"{'D' if y == 2024 else 'X'}{i}", "btn") for y in (third if i == 2 else (2024, 2023, 2022))))


def kinds(swap=()):
    def one(i, n):
        both = [f"<span>PDF：</span>{a('下載', f'D{i}', 'btn')}", f"<span>Excel：</span>{a('下載', f'X{i}', 'btn')}"]
        return f"<b>{n}</b> " + " ".join(reversed(both) if i in swap else both)
    return ul(one)


def file_icons(third=("pdf", "excel")):
    return ul(lambda i, n: f"<b>{n}</b> " + " ".join(
        a(icon("file-" + k), f"{'D' if k == 'pdf' else 'X'}{i}", "btn") for k in (third if i == 2 else ("pdf", "excel"))))


def found(web, chosen):  # noqa: F811
    items = web.items_in_set(chosen.saved())
    urls = [web.page.evaluate("""r => {const e = document.querySelector(`[data-webrelay-ref="${r}"]`);
                               return (e.closest("a") || e.querySelector("a")).href.split(",")[1]}""", i.ref) for i in items]
    return urls, [i.label for i in items]


@pytest.mark.parametrize("name", list(PAGES))
def test_never_press_another_button(make, web, name):  # noqa: F811
    html, css, expected = PAGES[name]
    make(html, [], [])
    clicked = web.page.evaluate("css => { document.querySelector(css).id = 'pick'; return 1 }", css)
    assert clicked
    choice = offer(web.item_choices([web.locate(Cues(css="#pick")).element.ref]))
    first = choice.preselected or choice.choices[0][1]
    urls, labels = found(web, first)
    assert urls == expected
    assert web.items_left["missing"] == len(NAMES) - len(expected)          # 略過的一定要說
    assert len(set(labels)) == len(labels)


def test_items_are_called_by_their_name(make, web):  # noqa: F811
    make(PAGES["title 帶名稱"][0], [], [])
    choice = offer(web.item_choices([web.locate(Cues(css=LI)).element.ref]))
    assert found(web, choice.preselected)[1] == NAMES


def test_same_words_in_every_week_still_offer_the_week(make, web):  # noqa: F811
    """每週都是「投影片、作業、測驗」：那是項目名稱，不是按鈕字。"""
    make("".join(f"<section class=wk><h3>第 {w} 週</h3><ul class=l>" + "".join(
        f"<li class=it>{a(n, f'{w}{n}', 'item')}</li>" for n in ("投影片", "作業", "測驗")) + "</ul></section>" for w in (1, 2, 3)), [], [])
    sets = web.item_choices([web.locate(Cues(css="section:nth-of-type(2) li:first-child a")).element.ref])
    assert describe(offer(sets).preselected) == "「第 2 週」的 3 個"


@pytest.mark.parametrize("before, after, expected", [
    (named_icons(), named_icons((2,)), NOT_3RD),
    (titles(), titles((3,)), ["D0", "D1", "D2", "D4"]),
    (files(), files((2,)), NOT_3RD),
    (files(name="{n} quote"), files((2,), "Upload", "{n} quote"), NOT_3RD),
    (file_icons(), file_icons(("excel", "word")), NOT_3RD),
    (years(), years((2023, 2022, 2021)), NOT_3RD),
])
def test_page_changes_after_saving(make, query_site, before, after, expected):  # noqa: F811
    b = make(before, [TD2 if "<table" in before else LI], ["對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + after
    b.said.clear()
    assert b.run() == expected
    assert any("有 1 列認不出" in text for text in b.said)


@pytest.mark.parametrize("before, after", [(years(), years((2025, 2024, 2023))), (kinds(), kinds((2,)))])
def test_the_same_one_of_several_after_the_order_changes(make, query_site, before, after):  # noqa: F811
    b = make(before, [LI], ["對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + after
    assert b.run() == ALL


def test_a_done_mark_in_front_does_not_change_the_names(make, web):  # noqa: F811
    b = make(ul(lambda i, n: f"<b>{n}</b> " + a("下載", f"D{i}", "btn")), [LI], ["對", "全部自動做"])
    b.build()
    download = web.download

    def mark(ref, *args, **kw):
        result = download(ref, *args, **kw)
        web.page.evaluate("""r => document.querySelector(`[data-webrelay-ref="${r}"]`).closest("li")
                             .insertAdjacentHTML("afterbegin", "<i>已處理</i> ")""", ref)
        return result

    web.download = mark
    try:
        assert b.run() == ALL
    finally:
        web.download = download
