"""0.5.0 建立引導的卡片：用假引擎（scripts/dev_collect.py）在對話裡真的走一次。"""
from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from uihelpers import wait_until


class Guide:
    def __init__(self, page, mock, mock_url):
        self.page, self.mock = page, mock
        assert page.request.post(f"{mock_url}/api/session", data={"kind": "collect"}).ok

    def card(self, title):
        card = self.page.locator(".c-card")
        expect(card.get_by_role("heading", name=title)).to_be_visible()
        return card

    def press(self, name, exact=True):
        self.page.locator(".answer-bar").get_by_role("button", name=name, exact=exact).click()

    def to_list(self):
        self.card("要抓的東西在哪裡？")
        self.press("下一步")
        self.card("要先操作才看得到資料嗎？")
        self.press("不用，已經看到了")
        self.card("找到 12 家公司，對嗎？")

    def to_actions(self):
        self.to_list()
        self.press("對")
        self.card("要哪幾家公司？")
        self.press("下一步")
        self.card("每一家公司要做什麼？")

    def suggest(self):
        self.page.locator(".c-soft").get_by_role("button", name="要", exact=True).click()

    def down(self, title, question):
        self.suggest()
        self.card(title)
        self.press("對")
        self.card(question)
        self.press("下一步")


@pytest.fixture()
def guide(open_page, mock, mock_url):
    mock.point_delay = 0.05
    return lambda path="/", **size: Guide(open_page(path, **size), mock, mock_url)


@pytest.mark.parametrize("width", [400, 720])
def test_three_levels_from_start_to_save(guide, screens, width):
    g = guide(width=width, height=860 if width == 400 else 900)
    page = g.page
    if width == 720:
        page.get_by_role("button", name="展開寬版").click()

    def shot(name):
        page.mouse.move(0, 0)
        screens(page, f"card-{name}-{width}")

    g.card("要抓的東西在哪裡？")
    shot("1-where")
    g.press("下一步")
    g.card("要先操作才看得到資料嗎？")
    shot("2-before")
    g.press("不用，已經看到了")
    g.card("找到 12 家公司，對嗎？")
    shot("3-list")
    g.press("對")
    g.card("要哪幾家公司？")
    shot("4-pick")
    g.press("下一步")
    g.card("每一家公司要做什麼？")
    expect(page.locator(".answer-bar").get_by_role("button", name="下一步")).to_have_attribute("aria-disabled", "true")
    shot("5-actions")

    g.down("找到 8 份報告，對嗎？", "要哪幾份報告？")
    g.card("每一份報告要做什麼？")
    bar = page.get_by_role("navigation", name="目前在哪一層")
    expect(bar.get_by_role("listitem")).to_have_text(["公司", "報告"])
    g.down("找到 3 份附件，對嗎？", "要哪幾份附件？")
    g.card("每一份附件要做什麼？")
    expect(bar.locator("[aria-current]")).to_have_text("附件")
    page.locator(".c-card").get_by_role("button", name="下載檔案").click()
    expect(page.get_by_role("list", name="會做的事")).to_contain_text("下載檔案")
    expect(page.locator(".c-line").filter(has_text="每一份附件要做的事")).to_have_count(0)     # 同一張只留最後一次
    expect(page.get_by_role("tab")).to_have_count(0)
    shot("5-inner")
    g.press("這一層好了，回到「報告」")
    g.card("每一份報告要做什麼？")
    expect(page.get_by_role("list", name="會做的事")).to_contain_text("每一份附件：下載檔案")
    g.press("這一層好了，回到「公司」")
    g.card("每一家公司要做什麼？")
    expect(bar).to_have_count(0)
    page.locator(".c-card").get_by_role("button", name="抓幾個值").click()
    g.card("抓到這個值，這樣對嗎？")
    shot("5-value")
    g.press("對")
    g.card("每一家公司要做什麼？")
    shot("5-done")
    g.press("下一步")
    g.card("要交出什麼？")
    shot("6-output")
    g.press("先試做 3 筆")
    g.press("沒有就跳過")
    expect(page.locator(".chat-log")).to_contain_text("連續 3 份報告打開的內容都一樣")
    shot("7-same")
    g.press("這是對的，繼續")
    g.card("試做完成")
    shot("7-trial")
    g.press("存起來")
    page.get_by_role("button", name="送出").click()
    expect(page.locator(".answer-end")).to_contain_text("完成")


def test_list_of_codes_and_showing_the_steps(guide, screens):
    g = guide(height=860)
    page = g.page
    card = g.card("要抓的東西在哪裡？")
    card.get_by_role("radio", name=re.compile("有一份代碼或網址清單")).click()
    expect(page.locator(".answer__why")).to_have_text("請先貼上清單。")
    card.get_by_label("從 Excel 複製後貼在這裡").fill("代碼\t名稱\n0050\t甲\n0056\t乙\n00878\t丙\n006208\t丁")
    expect(card).to_contain_text("讀到 4 筆：0050、0056、00878…")
    card.get_by_label("第 1 個例子的網址").fill("https://fund.example.com/fund/0050/overview")
    card.get_by_label("第 2 個例子的網址").fill("https://fund.example.com/fund/0056/overview")
    expect(card).to_contain_text("https://fund.example.com/fund/{代碼}/overview")
    expect(page.locator(".answer__why")).to_be_empty()
    screens(page, "card-1-codes-400")

    card.get_by_role("radio", name="在網頁上輸入").click()
    g.press("下一步")
    card = g.card("請操作一次給我看")
    expect(card.get_by_role("list", name="記下的步驟").get_by_role("listitem").first).to_be_visible()
    expect(card.get_by_role("listitem")).to_have_count(4)
    screens(page, "card-2-showing-400")
    g.press("到了")
    expect(card.get_by_role("list", name="每一筆都做").get_by_role("listitem")).to_have_count(2)
    expect(card.get_by_label("「0050」下次從哪裡來")).to_have_value("col:代碼")
    expect(card.get_by_label("「115」下次從哪裡來")).to_have_value("ask")
    screens(page, "card-2-steps-400")
    card.get_by_role("button", name="從上一步開始就每一筆都做").click()
    expect(card.get_by_role("list", name="每一筆都做").get_by_role("listitem")).to_have_count(3)
    # 「…」選單可以用鍵盤：打開、關掉後焦點回到按鈕
    more = card.get_by_role("button", name="「按「查詢」」的其他選項")
    more.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("menuitem", name="重新指一次")).to_be_focused()
    page.keyboard.press("Escape")
    expect(more).to_be_focused()
    assert page.locator(".answer-end").count() == 0          # Esc 只關選單
    more.click()
    page.get_by_role("menuitem", name="刪除").click()
    expect(card.get_by_role("listitem")).to_have_count(3)
    g.press("可以了")
    g.card("每一筆要做什麼？")


def test_edits_are_kept_by_the_engine_and_shown_in_both_views(guide, open_page, screens):
    g = guide(height=860)
    page = g.page
    g.to_list()
    g.press("對")
    card = g.card("要哪幾家公司？")
    expect(card.get_by_role("radio", name="要做 7")).to_be_visible()
    card.get_by_role("radio", name="無法判斷 1").click()
    expect(card.get_by_role("list", name="無法判斷")).to_contain_text("示範化工")
    card.get_by_role("button", name="加一個條件").click()
    expect(page.locator(".answer__why")).to_have_text("條件的內容還沒填。")
    card.get_by_label("內容").nth(1).fill("示範")
    expect(card.get_by_role("radio", name="要做 1")).to_be_visible()
    dialog = open_page("/?view=dialog", width=420, height=220)
    expect(dialog.locator(".dialog__msg")).to_contain_text("12 家中要 1 家")
    expect(dialog.get_by_role("button", name="在側邊欄編輯")).to_be_in_viewport()
    screens(dialog, "card-pick-dialog")
    page.reload()
    expect(page.locator(".c-card").get_by_label("內容").nth(1)).to_have_value("示範")
    dialog.get_by_role("button", name="下一步").click()       # 在另一個外觀回答也可以
    g.card("每一家公司要做什麼？")


def test_whole_dialog_can_answer_list_pointing_and_recording(guide, screens):
    g = guide("/?view=dialog", width=420, height=220)
    page = g.page
    g.mock.point_delay = 0.6

    def press(name):
        button = page.get_by_role("button", name=name, exact=True)
        expect(button).to_be_in_viewport(ratio=1)
        button.click()

    press("下一步")
    press("要，我操作一次給你看")
    expect(page.locator(".dialog__msg")).to_contain_text("記下 3 步")
    screens(page, "card-showing-dialog")
    press("到了")
    g.mock.point_delay = 2
    press("可以了")
    expect(page.get_by_role("button", name="先不要")).to_be_in_viewport()
    screens(page, "card-point-dialog")
    expect(page.locator(".dialog__msg")).to_contain_text("找到 12 家公司，對嗎？")
    for name in ("對", "再點一個也要的", "進階調整"):
        expect(page.get_by_role("button", name=name, exact=True)).to_be_in_viewport(ratio=1)
    screens(page, "card-list-dialog")


def test_change_an_earlier_card(guide, screens):
    g = guide(height=860)
    page = g.page
    g.to_actions()
    page.get_by_role("button", name="修改「公司清單」").click()
    card = g.card("找到 12 家公司，對嗎？")
    card.get_by_role("radio", name=re.compile("只有「電子業」的公司")).click()
    g.card("找到 5 家公司，對嗎？")
    g.press("對")
    card = g.card("要哪幾家公司？")                       # 受影響的那張重新問
    expect(card).to_contain_text("需要再確認")
    expect(card).to_contain_text("因為「公司清單」改了")
    screens(page, "card-stale-400")
    expect(page.locator(".c-line[data-later]")).to_contain_text("改好後再回來")
    expect(card.get_by_role("radio", name="要做 4")).to_be_visible()
    g.press("下一步")
    g.card("每一家公司要做什麼？")                           # 回到原來那一張
    expect(page.locator(".c-line[data-stale]")).to_have_count(0)
    # 沒改就按下一步：後面的不用再確認
    page.get_by_role("button", name="修改「公司清單」").click()
    g.press("對")
    g.card("每一家公司要做什麼？")


def test_adjust_the_list(guide, screens):
    g = guide(height=860)
    g.to_list()
    g.press("進階調整")
    card = g.card("進階調整")
    card.get_by_label("範圍").select_option("group")
    expect(card).to_contain_text("這樣會有 5 筆")
    expect(card.locator("[data-state=removed]")).to_have_count(7)
    screens(g.page, "card-3-adjust-400")
    g.press("用這一種")
    g.card("找到 12 家公司，對嗎？")


def test_rules_and_card_are_the_same_thing(guide, screens):
    g = guide(height=860)
    page = g.page
    g.to_list()
    g.press("對")
    card = g.card("要哪幾家公司？")
    card.get_by_role("button", name="規則").click()
    box = card.get_by_label("這張卡片的規則")
    expect(box).to_have_value(re.compile("field: 日期"))
    card.get_by_role("radio", name="全部", exact=True).click()
    expect(box).to_have_value("pick:\n  mode: all")
    box.fill("pick:\n  mode all")
    expect(card.get_by_role("alert")).to_have_text("第 2 行：這一行要寫成「名稱: 內容」。")
    expect(page.locator(".answer-bar").get_by_role("button", name="下一步")).to_have_attribute("aria-disabled", "true")
    screens(page, "card-rules-400")
    box.fill("pick:\n  mode: all")
    expect(card.get_by_role("alert")).to_have_count(0)


def test_answer_right_after_typing_keeps_the_text(guide):
    g = guide(height=860)
    g.to_actions()
    g.page.locator(".c-card").get_by_role("button", name="抓幾個值").click()
    card = g.card("抓到這個值，這樣對嗎？")
    card.get_by_label("欄位名稱").fill("實收資本")
    g.press("對")                                              # 還沒等 0.25 秒就送出
    g.card("每一家公司要做什麼？")
    expect(g.page.get_by_role("list", name="會做的事")).to_contain_text("抓「實收資本」")
    # 編輯和回答同時在路上時，編輯可能比較晚到（合約 5.1 允許），所以不看順序
    wait_until(lambda: any(a.get("option") == "next" and a.get("message") == g.mock.answers[-1].get("message") for a in g.mock.answers))


@pytest.mark.parametrize("width", [400, 720])
def test_nothing_is_wider_than_the_page(guide, width):
    g = guide(width=width, height=860)
    g.to_actions()
    for title in ("找到 8 份報告，對嗎？",):
        g.suggest()
        g.card(title)
    g.press("進階調整")
    g.card("進階調整")
    assert g.page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert g.page.evaluate("[...document.querySelectorAll('.chat-scroll')].every(e => e.scrollWidth <= e.clientWidth)")


def test_show_one_item_instead_of_adding_actions(guide, screens):
    """示範一筆：照平常的方式做一次，做完把看到的變成動作。"""
    g = guide(height=860)
    page = g.page
    g.to_actions()
    page.locator(".c-card").get_by_role("button", name="示範一次給我看").click()
    card = g.card("用「示範電子」示範一次")
    expect(card.get_by_role("listitem")).to_have_count(3)
    screens(page, "card-5-demo-400")
    g.press("這一筆做完了")
    expect(page.locator(".chat-log")).to_contain_text("這一頁有 3 個「下載」，要哪一個？")
    screens(page, "card-5-which-400")
    g.press("名稱有「合併」的")
    g.card("每一家公司要做什麼？")
    expect(page.get_by_role("list", name="會做的事")).to_contain_text("按名稱有「合併」的「下載」")


def test_only_new_items(guide, screens):
    g = guide(height=860)
    page = g.page
    g.to_actions()
    g.suggest()
    g.card("找到 8 份報告，對嗎？")
    g.press("對")
    card = g.card("要哪幾份報告？")
    card.get_by_text("只做上次之後新增的").click()
    key = card.get_by_label("用什麼分辨是不是新的")
    expect(card).to_contain_text("沒有重複，也沒有空白")
    key.select_option(label="報告的名稱")
    expect(card).to_contain_text("有 2 筆名稱一樣")
    screens(page, "card-4-new-400")
    card.get_by_role("button", name="清除紀錄…").click()
    card.get_by_role("button", name="清除 24 筆紀錄").click()
    expect(card).to_contain_text("還沒有紀錄，第一次會全部做")


def test_pasted_addresses_need_no_examples(guide):
    g = guide(height=860)
    card = g.card("要抓的東西在哪裡？")
    card.get_by_role("radio", name=re.compile("有一份代碼或網址清單")).click()
    card.get_by_label("從 Excel 複製後貼在這裡").fill("https://fund.example.com/a\nhttps://fund.example.com/b")
    expect(card).to_contain_text("貼的就是網址")
    expect(card.get_by_label("第 1 個例子的網址")).to_have_count(0)
    g.press("下一步")
    g.card("每一筆要做什麼？")


def test_text_for_a_cleaning_step(guide):
    g = guide(height=860)
    g.to_actions()
    g.page.locator(".c-card").get_by_role("button", name="抓幾個值").click()
    card = g.card("抓到這個值，這樣對嗎？")
    card.get_by_role("button", name="刪除「只留數字」").click()
    card.get_by_label("加一種整理方式").select_option(label="只留這個字前面的")
    expect(card.get_by_role("table")).to_contain_text("新台幣 1,250,000")
    card.get_by_label("「只留這個字前面的」的字").fill(",")
    expect(card.get_by_role("cell", name="890", exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [400, 720])
def test_the_question_is_readable_when_later_cards_are_asked_again(guide, width):
    """在第三層改最前面的卡片：每一張重問的，題目都要在對話可視區裡，不用自己捲。"""
    g = guide(width=width, height=860)
    page = g.page
    if width == 720:
        page.get_by_role("button", name="展開寬版").click()
    g.to_actions()
    g.down("找到 8 份報告，對嗎？", "要哪幾份報告？")
    g.card("每一份報告要做什麼？")
    g.down("找到 3 份附件，對嗎？", "要哪幾份附件？")
    g.card("每一份附件要做什麼？")

    def readable(title):
        g.card(title)
        page.wait_for_timeout(1000)                  # 等捲動與動畫都停下來
        box = page.locator(".chat-scroll").bounding_box()
        head = page.locator(".c-card").get_by_role("heading", name=title).bounding_box()
        assert box["y"] <= head["y"] and head["y"] + head["height"] <= box["y"] + box["height"], (title, box, head)

    page.get_by_role("button", name="修改「資料在哪裡」").click()
    readable("要抓的東西在哪裡？")
    page.get_by_label("從哪個分頁開始").select_option("t2")
    # 連點兩下：第二下落在換題的動畫中，不能讓題目停在畫面外
    button = page.locator(".answer-bar").get_by_role("button", name="下一步", exact=True).bounding_box()
    page.mouse.move(button["x"] + button["width"] / 2, button["y"] + button["height"] / 2)
    page.mouse.click(button["x"] + button["width"] / 2, button["y"] + button["height"] / 2, click_count=2, delay=60)
    readable("找到 12 家公司，對嗎？")
    g.press("對")
    readable("要哪幾家公司？")
    g.press("下一步")
    readable("每一份附件要做什麼？")
