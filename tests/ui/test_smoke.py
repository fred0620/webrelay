"""畫面測試：Studio 打得開、能進到執行前表單；引導層能完成一次建立範本的對話。"""
from playwright.sync_api import expect

from webrelay import __version__


def test_studio_lists_flows_and_opens_form(page):
    expect(page.locator("#version")).to_have_text(f"v{__version__}")
    expect(page.get_by_text("客戶訂單清單下載")).to_be_visible()
    page.get_by_text("客戶訂單清單下載").click()
    expect(page.locator(".flowchart svg")).to_be_visible()
    page.get_by_role("link", name="執行").click()
    expect(page.locator("input[name='起日']")).to_have_value("2026-12-01")


def test_relay_build_conversation(page, app_url):
    page.goto(app_url + "/#/flows")
    with page.context.expect_page() as popup:
        page.get_by_role("button", name="建立新流程").click()
    relay = popup.value
    relay.get_by_role("button", name="SAP").click()
    relay.locator(".msg.active input").fill("VA05")
    relay.locator(".msg.active").get_by_role("button", name="送出").click()
    relay.locator(".msg.active").get_by_role("button", name="自動：點一個按鈕").click()
    relay.locator(".screen .el[data-name='執行']").click()
    expect(relay.locator(".screen .mark")).to_be_visible()
    relay.locator(".msg.active").get_by_role("button", name="是").click()
    relay.get_by_role("button", name="覆蓋模式").click()
    expect(relay.locator("body")).to_have_class("relay mode-overlay")
    relay.locator(".msg.active").get_by_role("button", name="完成建立").click()
    relay.locator(".msg.active input").fill("測試流程")
    relay.locator(".msg.active input").press("Enter")
    expect(relay.locator(".msg.done")).to_contain_text("建好了")
