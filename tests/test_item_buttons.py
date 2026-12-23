"""每一列要按哪一個按鈕：寧可略過並說出來，也不能按到別的按鈕（刪除、撤回）。

D＝示範的按鈕，X／Y＝別的按鈕，數字是第幾列。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright.sync_api", reason="需要 playwright")

from test_item_choices import make  # noqa: F401
from test_item_steps import web  # noqa: F401
from test_web_collect import query_site  # noqa: F401
from webrelay.contracts.model import Cues
from webrelay.engine import text as T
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
PAGES["操作欄每列都不同"] = (
    ul(lambda i, n: f"<b>訂單{n}</b> " + a(["核准", "退回", "刪除", "撤回", "駁回"][i], f"D{i}", "btn")), LI, ["D0"])
PAGES["操作欄每列都不同，沒有名稱"] = (
    ul(lambda i, n: f"<b>100{i}</b> " + a(["Approve", "Reject", "Delete", "Recall", "Void"][i], f"D{i}", "btn")), LI, ["D0"])
PAGES["標題像動作但不是"] = (
    ul(lambda i, n: a(["申請表.pdf", "新增功能說明", "Editorial notes", "下載須知", "Newsletter"][i], f"D{i}")), LI, ALL)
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


def one_kind(third):
    return ul(lambda i, n: f"<b>{n}</b> <span>{third if i == 2 else 'PDF'}：</span>"
              + a("下載", f"{'X' if i == 2 and third != 'PDF' else 'D'}{i}", "btn"))


def one_icon(third):
    return ul(lambda i, n: f"<b>{n}</b> " + a(icon(f"file-{third if i == 2 else 'pdf'}") + " 下載",
                                              f"{'X' if i == 2 and third != 'pdf' else 'D'}{i}", "btn"))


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
    # 名稱的位置換成帶名稱的刪除
    (titles(), ul(lambda i, n: a("刪除丙方", "X2") if i == 2 else a(n, f"D{i}")), NOT_3RD),
    (titles(), ul(lambda i, n: a("Delete Acme", "X2") if i == 2 else a(n, f"D{i}")), NOT_3RD),
    (titles(), ul(lambda i, n: a("丙方", "X2", attr="aria-label='刪除 丙方'") if i == 2 else a(n, f"D{i}")), NOT_3RD),
    (files(), files((2,), "刪除丙方報價單.pdf"), NOT_3RD),
    # 每一列都是 PDF，後來有一列是 Excel
    (one_kind("PDF"), one_kind("Excel"), NOT_3RD),
    (one_kind("PDF"), one_kind("PDF"), ALL),
    (one_icon("pdf"), one_icon("excel"), NOT_3RD),
])
def test_page_changes_after_saving(make, query_site, before, after, expected):  # noqa: F811
    b = make(before, [TD2 if "<table" in before else LI], ["對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + after
    b.said.clear()
    assert b.run() == expected
    assert any("有 1 列認不出" in text for text in b.said) == (expected != ALL)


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


def test_every_row_has_another_action(make, web, query_site):  # noqa: F811
    """訂單依序是核准、退回…：只按核准。存檔後多一筆核准會包含進來，別的動作不會。"""
    def page(words):
        return ul(lambda i, n: f"<b>訂單{n}</b> <button onclick='(window.log ||= []).push(this.textContent)'>{words[i]}</button>")

    make(page(["核准", "退回", "刪除", "撤回", "駁回"]), [], [])
    choices = offer(web.item_choices([web.locate(Cues(css="li:first-child button")).element.ref])).choices
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + page(["核准", "退回", "作廢", "核准", "駁回"])
    for _, chosen in choices:                       # 列出來的每一種都不能按到別的
        web.page.reload()
        for item in web.items_in_set(chosen.saved()):
            web.click(item.ref)
        assert web.page.evaluate("window.log") == ["核准", "核准"]
        assert web.items_left["missing"] == 3


def test_a_name_that_starts_with_an_action_can_be_added(make):  # noqa: F811
    """「取消辦法」是項目，不是按鈕：會先略過並說明，再點一次就加進來。"""
    names = ["甲方", "乙方", "取消辦法", "丁方", "戊方"]
    b = make(ul(lambda i, n: a(names[i], f"D{i}")), [LI, "li:nth-of-type(3) a"], ["其他", "再點一個也要的", "對", "全部自動做"])
    b.build()
    assert b.run() == ALL


def linked(change=lambda i, n: None, path="/doc/{i}"):
    """標題是一般的連結，不是直接下載。change 給某一列換成 (文字, 網址)。"""
    def one(i, n):
        text, url = change(i, n) or (n, path.format(i=i, n=n))
        return f"<a href=\"{url}\">{text}</a>"
    return ul(one)


@pytest.mark.parametrize("path, other, left", [
    ("/doc/{i}", "/doc/2/purge", 1), ("/doc/{i}", "/deleteDoc.do?id=2", 1), ("/view?id={i}", "/view?id=2&action=remove", 1),
    ("javascript:show({i})", "javascript:doDelete(2)", 1),
    # 網址不同但不是別的動作：新項目、另一種教材、多一個參數、文章名稱裡剛好有 cancel
    ("/doc/{i}", "/doc/9981", 0), ("/files/{n}.pdf", "/files/new-name.docx", 0), ("/view?id={i}", "/view?id=2&page=2&new=1", 0),
    ("/mod/resource/view?id={i}", "/mod/quiz/view?id=2", 0), ("/posts/q{i}-report", "/posts/cancel-policy", 0),
    ("/view.do;jsessionid=8F2A?id={i}", "/view.do?id=2", 0),
])
def test_only_an_action_in_the_link_is_left_out(make, web, query_site, path, other, left):  # noqa: F811
    """文字看不出是別的動作時，看連結裡有沒有動作字。"""
    make(linked(path=path), [], [])
    chosen = offer(web.item_choices([web.locate(Cues(css="li:first-child a")).element.ref])).preselected
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + linked(lambda i, n: ("清檔丙", other) if i == 2 else None, path)
    web.page.reload()
    assert len(web.items_in_set(chosen.saved())) == 5 - left
    assert web.items_left["missing"] == left


@pytest.mark.parametrize("words", [
    ["採購作業辦法", "取消訂單作業須知", "核准函範本", "停用帳號清單", "發票作廢"],
    ["Travel policy", "Edit guidelines", "Archive 2025", "Cancel policy", "Expense policy"],
])
def test_titles_that_start_with_an_action(make, web, words):  # noqa: F811
    make(linked(lambda i, n: (words[i], f"/doc/{i}")), [], [])
    assert len(web.items_in_set(offer(web.item_choices([web.locate(Cues(css="li:first-child a")).element.ref])).preselected.saved())) == 5


def customers(words, third=None):
    return table(lambda i, n: f"<td>PO-{'ABCDE'[i]}</td><td><button>{third if third and i == 2 else words[i]}</button></td><td></td>")


@pytest.mark.parametrize("words", [NAMES, ["Acme", "Globex", "Initech", "Umbrella", "Hooli"], ["會簽", "加簽", "催辦", "抽單", "結轉"]])
def test_short_buttons_may_be_names_or_actions(make, web, words):  # noqa: F811
    """看不出是客戶名稱還是動作：兩種都列，不預選。再點一個以後就是名稱。"""
    make(customers(words), [], [])
    refs = [web.locate(Cues(css=f"tbody tr:nth-of-type({i}) button")).element.ref for i in (1, 2)]
    choice = offer(web.item_choices(refs[:1]))
    assert choice.preselected is None and sorted(x.count for _, x in choice.choices) == [1, 5]
    assert max(x.count for _, x in offer(web.item_choices(refs)).choices) == 5


@pytest.mark.parametrize("third", ["＋ 上傳", "+ Upload", "請上傳", "補登"])
def test_an_upload_button_with_a_sign(make, web, query_site, third):  # noqa: F811
    words = [n + "報價合約" for n in NAMES]
    make(customers(words), [], [])
    chosen = offer(web.item_choices([web.locate(Cues(css="tbody tr:first-child button")).element.ref])).choices[0][1]
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + customers(words, third)
    web.page.reload()
    assert len(web.items_in_set(chosen.saved())) == 4 and web.items_left["missing"] == 1


def test_whole_list_includes_a_new_file_type(make, web, query_site):  # noqa: F811
    """選了整排：這週都是 PDF，下週多一份投影片也要。"""
    def page(third):
        return ul(lambda i, n: a(icon("file-" + (third if i == 2 else "pdf")) + f" 第{n}講義", f"D{i}"))

    make(page("pdf"), [], [])
    chosen = offer(web.item_choices([web.locate(Cues(css=LI)).element.ref])).preselected
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + page("powerpoint")
    web.page.reload()
    assert len(web.items_in_set(chosen.saved())) == 5


def test_another_action_can_be_added_when_every_row_differs(make):  # noqa: F811
    words = ["核准", "退回", "刪除", "撤回", "駁回"]
    b = make(ul(lambda i, n: f"<b>訂單{n}</b> " + a(words[i], f"D{i}", "btn")), [LI, "li:nth-of-type(2) a"],
             ["其他", "再點一個也要的", "這一排共 2 個", "對", "全部自動做"])
    b.build()
    assert b.run() == ["D0", "D1"]


def views(change=None, text="檢視", path="/doc/{i}/view"):
    return ul(lambda i, n: f"<b>訂單{n}</b> <a class=btn href='{change if change and i == 2 else path.format(i=i)}'>{text}</a>")



def a_link(i, does="view"):
    return f"<a href='/doc/{i}/{does}'>檢視</a>"


def whole_rows(change=None):
    return "<div class=docs>" + "".join(
        f"<a class=doc href='{change if change and i == 2 else f'/doc/{i}/view'}'><b>{n}</b> <span>檔案</span></a>" for i, n in enumerate(NAMES)) + "</div>"


@pytest.mark.parametrize("before, after, css", [
    (views(), views("/doc/2/delete"), LI),                                             # 字沒變，連結變成刪除
    (views(path="#/doc/{i}/view"), views("#/doc/2/delete"), LI),
    (views(path="javascript:show({i})"), views("javascript:deleteDoc(2)"), LI),
    (views(path="/doc?id={i}"), views("/delete-doc?id=2"), LI),
    (views(path="#doc/{i}/view"), views("#doc/2/delete"), LI),
    (views(path="javascript:if(ready()) show({i})"), views("javascript:if(confirm(1)) deleteDoc(2)"), LI),
    (table(lambda i, n: f"<td>{n}</td><td>{a_link(i)}</td><td></td>"),
     table(lambda i, n: f"<td>{n}</td><td>{a_link(i, 'delete' if i == 2 else 'view')}</td><td></td>"), "tbody tr:first-child td:nth-of-type(2)"),
    (whole_rows(), whole_rows("/doc/2/delete"), "a.doc:first-child"),                  # 整列就是連結
    (linked(), linked(lambda i, n: ("刪除丙方", "/app#/doc/2/delete") if i == 2 else None), LI),   # 網址寫在 # 後面
    (linked(), linked(lambda i, n: ("清檔丙", "/app#!/doc?action=delete&id=2") if i == 2 else None), LI),
    (linked(), linked(lambda i, n: ("刪除丙方", "/doc;lang=zh/2/delete") if i == 2 else None), LI),
    (linked(), linked(lambda i, n: ("清檔丙", "/doc/2;action=delete") if i == 2 else None), LI),
])
def test_a_delete_link_is_never_pressed(make, web, query_site, before, after, css):  # noqa: F811
    """真的按下去，看記錄：第 3 列不會收到點擊，而且會說。"""
    make(before, [], [])
    choice = offer(web.item_choices([web.locate(Cues(css=css)).element.ref]))
    saved = json.loads(json.dumps((choice.preselected or choice.choices[0][1]).saved()))
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + after
    web.page.reload()
    web.page.evaluate("""() => { window.log = []; document.addEventListener("click", (e) => {
        e.preventDefault(); window.log.push([...document.querySelectorAll("a")].indexOf(e.target.closest("a"))); }, true); }""")
    for item in web.items_in_set(saved):
        web.click(item.ref)
    assert web.page.evaluate("window.log") == [0, 1, 3, 4]
    assert web.items_left["missing"] == 1


@pytest.mark.parametrize("page, css", [
    (views(path="/doc/{i}/delete", text="刪除"), LI), (views(path="/doc/{i}/edit", text="編輯"), LI), (views(path="#/doc/{i}"), LI),
])
def test_the_demonstrated_action_is_still_pressed(make, web, page, css):  # noqa: F811
    make(page, [], [])
    choice = offer(web.item_choices([web.locate(Cues(css=css)).element.ref]))
    assert len(web.items_in_set((choice.preselected or choice.choices[0][1]).saved())) == 5


def test_a_row_that_is_a_link_gets_the_choices(make, web):  # noqa: F811
    """整列就是一個連結（卡片）：一樣列得出組合，不退回舊做法。"""
    make(whole_rows(), [], [])
    choice = offer(web.item_choices([web.locate(Cues(css="a.doc:first-child b")).element.ref]))
    assert choice.preselected and choice.preselected.count == 5


@pytest.mark.parametrize("wanted, expected", [("共 1 個", ["D0"]), ("共 5 個", ALL)])
def test_repoint_keeps_one_action_or_the_whole_row(make, query_site, wanted, expected):  # noqa: F811
    """建立時只要「會簽」1 個，改版後重新指，不能變成整排都按；反過來也一樣。"""
    words = ["會簽", "加簽", "催辦", "抽單", "結轉"]

    def page(cls):
        return ul(lambda i, n: f"<b>單{n}</b> <a role=button class={cls} download=f href='data:text/plain,D{i}'>{words[i]}</a>")

    b = make(page("old"), [LI], [f"這一排{wanted}", "對", "全部自動做"])
    b.build()
    query_site.pages["/page"] = "<!doctype html><meta charset=utf-8>" + page("new").replace("ul", "ol").replace("class=doc", "class=v2")

    def repair(run):
        run.pick_element = lambda *_a, **_k: b.el("li:first-child a")
        return SimpleNamespace(option=T.POINT, values={})

    b.replies = ["不是", *["做這一步"] * len(expected)]
    assert b.run(repair) == expected
    assert any(f"這一排{wanted}" in text for text in b.said)
