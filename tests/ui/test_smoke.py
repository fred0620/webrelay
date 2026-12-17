"""最基本的畫面測試（真正的本機服務）：頁面在正式的 CSP 下打得開、React 與 Stageshow 載入成功。

第 7 部分接上 API 之前，流程清單會顯示讀取失敗的提示；整合者在這裡補上真正 API 的端對端測試。
"""
from playwright.sync_api import expect


def test_page_opens_under_real_server(page):
    expect(page.locator(".bar__flow")).to_have_text("WebRelay")
    expect(page.get_by_role("tab", name="流程")).to_be_visible()
    assert page.evaluate("() => typeof window.Stageshow.Button") == "function"
