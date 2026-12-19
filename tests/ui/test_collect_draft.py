"""v0.5.0 PR 5 前端畫面草稿測試：首頁分組、建立選單與「網頁抓資料」6 張卡片。

用 scripts/dev_mock.py 假伺服器在本機 Chrome／Edge 實際操作；
open_page 結束時自動檢查零 JS 錯誤、零 console error（含 CSP 違規）與零對外請求。
UI_SCREENS=1 時輸出 v05-*.png 給負責人確認截圖（PR 6 接後端前的停等關卡）。
"""
from __future__ import annotations

from playwright.sync_api import expect


def _assert_layout_400(page):
    """確認 400px 寬度沒有水平捲軸，且畫面上最多只有一個 primary 按鈕。"""
    overflow = page.evaluate("document.documentElement.scrollWidth")
    assert overflow <= 400, f"400px 寬度出現水平溢出：{overflow}px"
    primaries = page.locator('.ss-button[data-variant="primary"]:visible')
    assert primaries.count() <= 1, f"同畫面出現超過一個 primary 按鈕：{primaries.count()}"


def _assert_no_forbidden_ids(page):
    text = page.locator("body").inner_text()
    for internal in ("k3v9q2m7x4pd", "f8m2c4p9q1xw", "d4r7t2n8b5yk", "b1x9k3v7m2zq", "demo-orders"):
        assert internal not in text, f"畫面不該露出內部 id：{internal}"


def test_home_groups_badges_search_menu_and_create(open_page, screens):
    page = open_page(width=400, height=760)
    _assert_layout_400(page)
    _assert_no_forbidden_ids(page)

    # 分組卡片：常用流程、財務、行政
    expect(page.get_by_role("region", name="常用流程")).to_be_visible()
    expect(page.get_by_role("region", name="財務")).to_be_visible()
    expect(page.get_by_role("region", name="行政")).to_be_visible()

    # 標籤：草稿、舊版、這個流程檔有問題
    expect(page.get_by_text("草稿", exact=True)).to_be_visible()
    expect(page.get_by_text("舊版", exact=True).first).to_be_visible()
    expect(page.get_by_text("這個流程檔有問題")).to_be_visible()

    # 損毀原因展開
    page.get_by_role("button", name="這個流程檔有問題 查看原因").click()
    expect(page.get_by_text("第 4 行：網址必須是 http:// 或 https:// 開頭")).to_be_visible()
    expect(page.get_by_text("第 12 行：不認得的變數 {未知欄}")).to_be_visible()

    # 400px 截圖（展開原因後先收合，保持乾淨首頁截圖）
    page.get_by_role("button", name="這個流程檔有問題 收合原因").click()
    screens(page, "v05-home-400")

    # 720px 首頁截圖（點「展開寬版」呈現真正的 720px 寬度）
    wide = open_page(width=720, height=760)
    wide.get_by_role("button", name="展開寬版").click()
    expect(wide.locator(".sidebar--wide")).to_be_visible()
    expect(wide.get_by_role("region", name="財務")).to_be_visible()
    _assert_no_forbidden_ids(wide)
    screens(wide, "v05-home-720")

    # 搜尋流程
    search = page.get_by_label("搜尋流程")
    search.fill("財務")
    expect(page.get_by_role("region", name="財務")).to_be_visible()
    expect(page.get_by_role("region", name="行政")).to_have_count(0)
    search.fill("不存在的關鍵字")
    expect(page.get_by_text("找不到符合的流程")).to_be_visible()
    search.fill("")

    # ⋯ 選單：分享、開啟資料夾、刪除（新版）＋ Esc 關閉
    page.get_by_role("button", name="「課程檔案」的更多操作").click()
    menu = page.get_by_role("menu")
    expect(menu.get_by_role("menuitem", name="分享")).to_be_visible()
    expect(menu.get_by_role("menuitem", name="開啟資料夾")).to_be_visible()
    expect(menu.get_by_role("menuitem", name="刪除")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("menu")).to_have_count(0)
    page.get_by_role("button", name="「課程檔案」的更多操作").click()
    page.get_by_role("menu").get_by_role("menuitem", name="分享").click()
    expect(page.get_by_text("不含執行歷史與登入資料")).to_be_visible()
    expect(page.get_by_text("條件固定值")).to_be_visible()

    # 建立新流程選單：Esc 可關閉，再打開選「網頁抓資料」
    page.get_by_role("button", name="建立新流程").click()
    chooser = page.get_by_role("region", name="選擇流程類型")
    expect(chooser.get_by_role("button", name="網頁抓資料")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("region", name="選擇流程類型")).to_have_count(0)
    page.get_by_role("button", name="建立新流程").click()
    chooser = page.get_by_role("region", name="選擇流程類型")
    expect(chooser.get_by_role("button", name="其他（舊版）")).to_be_visible()
    chooser.get_by_role("button", name="網頁抓資料").click()
    expect(page.get_by_role("region", name="從哪裡開始？")).to_be_visible()


def test_home_delete_flow(open_page):
    page = open_page(width=400, height=760)
    expect(page.get_by_text("廠商清單（未完成）")).to_be_visible()
    page.get_by_role("button", name="「廠商清單（未完成）」的更多操作").click()
    page.get_by_role("menuitem", name="刪除").click()
    page.get_by_role("button", name="確認刪除").click()
    expect(page.get_by_text("廠商清單（未完成）")).to_have_count(0)


def test_collect_cards_screenshots_and_400px_budget(open_page, screens):
    expected = [
        (1, "從哪裡開始？", "v05-card1-start"),
        (2, "找到 42 筆，對嗎？", "v05-card2-list"),
        (3, "要哪幾筆？", "v05-card3-pick"),
        (4, "每一筆要做什麼？", "v05-card4-actions"),
        (5, "要交出什麼？", "v05-card5-output"),
        (6, "先試 3 筆", "v05-card6-trial"),
    ]
    for card_no, title, shot_name in expected:
        page = open_page(path=f"/?draft=collect&card={card_no}", width=400, height=760)
        expect(page.get_by_role("region", name=title)).to_be_visible()
        _assert_layout_400(page)
        # 每個卡片的頂層選項組最多 3 個主選項
        groups = page.locator(".collect__choices .collect__choice")
        if groups.count() > 0:
            assert groups.count() <= 3, f"卡片 {card_no} 主選項超過 3 個：{groups.count()}"
        screens(page, shot_name)


def test_collect_interactive_walkthrough(open_page):
    page = open_page(path="/?draft=collect&card=1", width=400, height=760)

    # 卡片 1：YAML 切換與註解不保留提示
    page.get_by_role("button", name="規則").click()
    expect(page.get_by_text("YAML 註解不會保留")).to_be_visible()
    expect(page.get_by_label("YAML 規則")).to_be_visible()
    page.get_by_role("button", name="規則").click()
    page.get_by_role("button", name="用清單裡的網址").click()
    expect(page.get_by_label("網址樣板")).to_be_visible()
    page.get_by_role("button", name="下一步").click()

    # 卡片 2：已收合卡片 1 摘要 + 其他…展開
    expect(page.locator(".c-card--done").first).to_contain_text("從哪裡開始？")
    page.get_by_role("button", name="其他…").click()
    expect(page.get_by_label("還有下一頁")).to_be_visible()
    expect(page.get_by_label("往下捲會載入更多")).to_be_visible()
    page.get_by_role("button", name="對", exact=True).click()

    # 卡片 3：無法判斷篩選、切換欄位重設運算子、新增條件、清除紀錄
    expect(page.get_by_text("無法判斷 1 筆")).to_be_visible()
    page.locator(".cond-row").first.get_by_label("欄位").select_option("金額")
    expect(page.locator(".cond-row").first.get_by_label("條件", exact=True)).to_have_value("gt")
    expect(page.locator(".cond-row").first.get_by_label("條件值")).to_have_value("1000")
    expect(page.get_by_label("只抓上次之後新增的")).to_be_checked()
    page.get_by_role("button", name="清除紀錄").click()
    expect(page.get_by_role("button", name="已清除紀錄")).to_be_visible()
    page.get_by_role("button", name="無法判斷", exact=True).click()
    expect(page.locator(".collect__preview-row")).to_have_count(1)
    expect(page.locator(".collect__preview-row")).to_contain_text("無法判斷")
    page.get_by_role("button", name="新增條件").click()
    expect(page.locator(".cond-row")).to_have_count(3)
    page.get_by_role("button", name="下一步").click()

    # 卡片 4：清理步驟上移／下移／新增 + 前 3 筆預覽
    expect(page.locator(".clean-row__label").first).to_have_text("取「NT$」之後")
    page.locator(".clean-row").first.get_by_role("button", name="下移").click()
    expect(page.locator(".clean-row__label").first).to_have_text("只留數字")
    page.get_by_role("button", name="新增清理").click()
    expect(page.locator(".clean-row")).to_have_count(3)
    expect(page.get_by_text("清理前後預覽（前 3 筆）")).to_be_visible()
    page.get_by_role("button", name="下一步").click()

    # 卡片 5：插入變數與即時檔名預覽
    file_input = page.get_by_label("下載檔名")
    expect(file_input).to_have_value("{原檔名}_{日期時間}")
    page.get_by_role("button", name="{序號:3}", exact=True).click()
    expect(file_input).to_have_value("{原檔名}_{日期時間}{序號:3}")
    expect(page.get_by_text("預覽：doc-01_20261219160405001.pdf")).to_be_visible()
    page.get_by_role("button", name="其他…").click()
    expect(page.get_by_label("用我的樣板（.xlsx）")).to_be_visible()
    page.get_by_role("button", name="下一步：先試 3 筆").click()

    # 卡片 6：試跑結果 + 存起來
    expect(page.get_by_text("試跑結果")).to_be_visible()
    page.get_by_role("button", name="存起來").click()
    expect(page.get_by_label("流程名稱")).to_have_value("課程下載中心")
    page.get_by_role("button", name="儲存流程").click()
    expect(page.get_by_text("已存草稿示範")).to_be_visible()

    # 點收合摘要可重開該張卡片
    page.locator(".c-card--done").first.locator(".c-card__summary").click()
    expect(page.get_by_role("region", name="從哪裡開始？")).to_be_visible()


def test_home_delete_confirmation(open_page, screens):
    page = open_page()
    deleted = []
    page.on("request", lambda r: deleted.append(r.url) if r.method == "DELETE" else None)

    def request_delete():
        page.get_by_role("button", name="「課程檔案」的更多操作").click()
        page.get_by_role("menuitem", name="刪除").click()

    request_delete()
    confirm = page.get_by_role("button", name="確認刪除")
    expect(confirm).to_be_visible(timeout=1500)
    _assert_layout_400(page)
    screens(page, "v05-delete-400")
    page.get_by_role("button", name="取消", exact=True).click()
    expect(confirm).to_have_count(0)
    request_delete()
    page.keyboard.press("Escape")
    expect(confirm).to_have_count(0)
    assert deleted == []
    request_delete()
    confirm.click()
    expect(page.get_by_role("button", name="「課程檔案」的更多操作")).to_have_count(0)
    assert len(deleted) == 1 and deleted[0].endswith("/api/flows2/k3v9q2m7x4pd")


def test_home_opens_flow_output(open_page):
    page = open_page()
    page.get_by_role("button", name="「各部門報表」的更多操作").click()
    with page.expect_request("**/output/open") as req:
        page.get_by_role("menuitem", name="開啟資料夾").click()
    assert req.value.url.endswith("/api/flows2/f8m2c4p9q1xw/output/open")


def test_home_existing_draft_badge(open_page):
    page = open_page()
    expect(page.get_by_text("有未完成的修改", exact=True)).to_be_visible(timeout=1500)
    _assert_layout_400(page)
