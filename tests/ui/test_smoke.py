"""最基本的畫面測試：頁面打得開、版本號看得到、範例功能能用。換成工具真正的操作流程。

新功能或修 bug 時，在這裡補上對應的操作測試。
"""
from playwright.sync_api import expect

from webrelay import __version__


def test_page_opens_and_shows_version(page):
    expect(page.locator("#version")).to_have_text(f"v{__version__}")


def test_example_round_trip(page):
    page.fill("#exampleInput", "你好")
    page.click("button[type=submit]")
    expect(page.locator("#result")).to_have_text("收到：你好")
