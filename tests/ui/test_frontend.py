"""前端畫面測試（第 6 部分）：用 scripts/dev_mock.py 的假伺服器，在本機 Chrome／Edge 實際操作三種外觀。

每個測試的頁面都由 open_page 開，結束時會檢查沒有 JavaScript 錯誤、console error（含 CSP 違規）與對外部網址的請求。
UI_SCREENS=1 時把截圖存到 tests/ui/screens/ 給整合者檢查視覺。
"""
from __future__ import annotations

from playwright.sync_api import expect

from uihelpers import wait_until


def start_run(page, mock_url, rows=3, mode="auto"):
    response = page.request.post(f"{mock_url}/api/session", data={
        "kind": "run", "flow": "demo-orders", "rows": [{"客戶": f"C00{i + 1}"} for i in range(rows)], "mode": mode})
    assert response.ok


# ---------- 首頁 ----------

def test_home_lists_flows(open_page, screens):
    page = open_page()
    flows = page.get_by_role("list", name="流程清單")
    expect(flows.get_by_role("listitem")).to_have_count(3)
    expect(flows).to_contain_text("示範：查客戶訂單")
    expect(flows).to_contain_text("SAP：未清訂單匯出")
    expect(flows).to_contain_text("還沒執行過")
    expect(page.get_by_role("button", name="執行「示範：查客戶訂單」")).to_be_visible()
    expect(page.get_by_role("button", name="修改「示範：查客戶訂單」")).to_be_visible()
    expect(page.get_by_role("button", name="建立新流程")).to_be_visible()
    # 時間顯示成「今天 下午 5:30」，不顯示 id
    expect(flows).to_contain_text("下午 5:30")
    expect(flows).not_to_contain_text("demo-orders")
    screens(page, "sidebar-home")


# ---------- 建立對話 ----------

def test_build_conversation_flow(open_page, mock, screens):
    page = open_page()
    page.get_by_role("button", name="建立新流程").click()
    expect(page.locator(".bar__flow")).to_have_text("建立新流程")

    # choices → 按選項
    page.get_by_role("button", name="網頁", exact=True).click()
    # 回答區換成文字框，Enter 送出
    box = page.get_by_role("textbox", name="網址是什麼？我會開一個瀏覽器視窗，等它載入完成。")
    expect(box).to_be_focused()
    # 引擎拒絕回答（只補一則說明）時，回答區不能卡在「送出中」
    box.fill("!拒絕")
    box.press("Enter")
    expect(page.locator(".chat-log")).to_contain_text("請輸入內容。")
    expect(box).to_be_enabled()
    mock.answers.clear()
    box.fill("http://127.0.0.1:8765/demo/query")
    box.press("Enter")
    chat = page.locator(".chat-log")
    expect(chat.locator("[data-from=me]").last).to_have_text("http://127.0.0.1:8765/demo/query")
    wait_until(lambda: len(mock.answers) == 1)
    assert mock.answers[0] == {"message": "m4", "text": "http://127.0.0.1:8765/demo/query"}

    # 步驟出現第一步
    expect(page.get_by_role("tab", name="步驟")).to_contain_text("1")
    page.get_by_role("button", name="自動：我來做").click()
    # point：請在畫面上點（假伺服器 0.4 秒後自動「點好」）
    expect(page.locator(".answer-point")).to_contain_text("請到目標畫面上點一下")
    page.get_by_role("button", name="對", exact=True).click()

    # form：表單有預設值，送出
    expect(page.get_by_label("變數名稱")).to_have_value("客戶")
    expect(page.get_by_label("來源")).to_have_value("執行前填寫")
    page.get_by_label("變數名稱").fill("")
    page.get_by_role("button", name="送出").click()
    expect(page.get_by_text("這一格必填")).to_be_visible()
    page.get_by_label("變數名稱").fill("客戶")
    page.get_by_role("button", name="送出").click()
    expect(chat.locator("[data-from=me]").last).to_have_text("來源：執行前填寫，變數名稱：客戶")

    # confirm：清空 Excel 的確認
    expect(page.get_by_role("button", name="清空並寫入")).to_be_visible()
    screens(page, "sidebar-build")

    # 步驟與流程圖更新成兩步
    page.get_by_role("tab", name="步驟").click()
    steps = page.get_by_role("list", name="步驟")
    expect(steps.get_by_role("listitem")).to_have_count(2)
    expect(steps).to_contain_text("輸入客戶")
    expect(steps).to_contain_text("變數")
    page.get_by_role("tab", name="流程圖").click()
    chart = page.get_by_role("list", name="流程圖")
    expect(chart).to_contain_text("開啟查詢頁")
    expect(chart).to_contain_text("輸入客戶")
    expect(chart).to_contain_text("安全點")
    screens(page, "sidebar-build-chart")


def test_reconnect_rebuilds_without_duplicates(open_page, mock):
    page = open_page()
    page.get_by_role("button", name="建立新流程").click()
    page.get_by_role("button", name="網頁", exact=True).click()
    expect(page.get_by_role("textbox")).to_be_visible()
    before = page.locator(".chat-log .ss-bubble").count()
    page.reload()
    page.wait_for_selector("body[data-ready]")
    expect(page.get_by_role("textbox")).to_be_visible()
    expect(page.locator(".chat-log .ss-bubble")).to_have_count(before)


# ---------- 執行前表單 ----------

def test_run_form_checks_and_paste(open_page, mock, screens):
    page = open_page()
    page.get_by_role("button", name="執行「示範：查客戶訂單」").click()
    field = page.get_by_label("客戶編號")
    expect(field).to_have_value("C001")
    field.fill("X1")
    expect(page.get_by_text("格式不對：例如 C001")).to_be_visible()
    field.fill("C002")
    expect(page.get_by_text("格式不對：例如 C001")).to_have_count(0)

    paste = page.get_by_label("貼上清單")
    paste.fill("客戶\nC001\nC0x2\nC003")
    expect(page.get_by_text("第 2 列「客戶」：格式不對，例如 C001")).to_be_visible()
    paste.fill("客戶\tdummy\nC001\ta\nC002\tb\nC003\tc")
    preview = page.locator(".paste-preview")
    expect(preview).to_contain_text("共 3 列")
    expect(preview.locator("tbody tr")).to_have_count(3)
    expect(page.locator(".paste-errors")).to_have_count(0)
    page.get_by_role("radio", name="逐步確認").click()
    expect(page.get_by_role("radio", name="逐步確認")).to_have_attribute("aria-checked", "true")
    screens(page, "sidebar-run-form")

    page.get_by_role("button", name="開始").click()
    wait_until(lambda: mock.session is not None and mock.session.kind == "run")
    assert [r["客戶"] for r in mock.session.rows] == ["C001", "C002", "C003"]
    assert mock.session.mode == "step"
    expect(page.locator(".bar__flow")).to_have_text("示範：查客戶訂單")


# ---------- 出錯、重跑、截圖 ----------

def test_error_options_and_rerun_to_step(open_page, mock, mock_url, screens):
    page = open_page()
    start_run(page, mock_url)
    expect(page.get_by_text("找不到「匯出」按鈕。畫面可能改版了。")).to_be_visible()
    expect(page.locator(".bar")).to_contain_text("出錯")
    for name in ("重開並重跑到第 5 步", "指給我看", "停止", "重跑到別的步驟"):
        expect(page.locator(".answer-bar").get_by_role("button", name=name, exact=True)).to_be_visible()

    # 截圖縮圖點開放大；Esc 關掉大圖，不算停止
    page.get_by_role("button", name="放大出錯當下的畫面").click()
    dialog = page.get_by_role("dialog", name="出錯當下的畫面")
    expect(dialog).to_be_visible()
    assert page.evaluate("() => document.querySelector('.lightbox img').naturalWidth") > 0
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    screens(page, "sidebar-error")

    # 「重跑到別的步驟」切到步驟分頁；每列都有「重跑到這一步」
    page.get_by_role("button", name="重跑到別的步驟").click()
    expect(page.get_by_role("tab", name="步驟")).to_have_attribute("aria-selected", "true")
    expect(page.locator(".step__rerun")).to_have_count(5)
    page.get_by_role("button", name="重跑到第 4 步：複製結果到 Excel").click()
    wait_until(lambda: mock.answers, message="沒有送出重跑")
    assert mock.answers[-1] == {"message": "m3", "option": "rerun_to", "values": {"step": "s4"}}
    assert not any(c.get("action") == "stop" for c in mock.controls)

    # 跑完：done 顯示產出檔案與「開啟資料夾」
    page.get_by_role("tab", name="對話").click()
    expect(page.get_by_role("list", name="產出的檔案")).to_contain_text("訂單_C001_20261216.xlsx")
    page.get_by_role("button", name="開啟資料夾").click()
    wait_until(lambda: mock.opened_output == 1)
    expect(page.get_by_role("button", name="回到流程清單")).to_be_visible()
    page.get_by_role("button", name="回到流程清單").click()
    expect(page.get_by_role("button", name="建立新流程")).to_be_visible()


# ---------- 字典 ----------

def test_dictionary_approve_pending(open_page, mock, screens):
    page = open_page()
    page.get_by_role("tab", name="字典").click()
    card = page.get_by_role("group", name="「匯出」的線索更新")
    expect(card).to_contain_text("export")
    expect(card).to_contain_text("export-v2")
    expect(card).to_contain_text("示範：查客戶訂單 · 第 5 步「匯出」")
    screens(page, "sidebar-dictionary")
    page.get_by_role("button", name="核准「匯出」的更新").click()
    wait_until(lambda: mock.decisions == [("u1", True)])
    expect(card).to_have_count(0)
    row = page.get_by_role("button", name="匯出").first
    row.click()
    expect(row).to_have_attribute("aria-expanded", "true")
    expect(page.locator(".cues")).to_contain_text("export-v2")


# ---------- 外觀 ----------

def test_view_toggle_and_wide(open_page, mock, mock_url):
    page = open_page()
    mock.run_pause = 30
    start_run(page, mock_url)
    # 執行預設是覆蓋模式；沒有外殼時在側邊欄上方顯示對話框樣式的卡片
    card = page.get_by_role("region", name="覆蓋模式對話框")
    expect(card).to_be_visible()
    expect(card).to_contain_text("第 1／3 列")
    card.get_by_role("button", name="展開成側邊欄").click()
    expect(card).to_have_count(0)
    page.get_by_role("button", name="切換成覆蓋模式").click()
    expect(card).to_be_visible()
    views = [c["view"] for c in mock.controls if c.get("action") == "view"]
    assert views == ["sidebar", "overlay"]
    page.get_by_role("button", name="展開寬版").click()
    expect(page.locator(".sidebar")).to_have_class("sidebar sidebar--wide")
    wait_until(lambda: {"action": "width", "width": 720} in mock.controls)


def test_dialog_fits_window(open_page, mock, mock_url, screens):
    mock.run_pause = 30
    page = open_page("/?view=dialog", width=520, height=220)
    expect(page.locator(".dialog__msg")).to_contain_text("目前沒有進行中的工作")
    start_run(page, mock_url)
    expect(page.locator(".dialog__name")).to_have_text("示範：查客戶訂單")
    expect(page.locator(".dialog__steps")).to_contain_text("第 1／3 列")
    expect(page.locator(".dialog__msg")).to_contain_text("檢查點：結果表")
    size = page.evaluate("""() => {
      const d = document.querySelector('.dialog');
      return {sw: document.documentElement.scrollWidth, h: d.getBoundingClientRect().height, w: d.scrollWidth};
    }""")
    assert size["sw"] <= 520 and size["w"] <= 520, size
    assert size["h"] <= 220, size
    expect(page.get_by_role("button", name="停止（連按兩下 Esc 也可以）")).to_be_visible()
    screens(page, "dialog")
    page.get_by_role("button", name="展開成側邊欄").click()
    wait_until(lambda: {"action": "view", "view": "sidebar"} in mock.controls)


def test_marks_layer_draws_at_screen_coordinates(open_page, mock, mock_url, screens):
    mock.run_pause = 30
    mock.shell.update(scale=2, screen=[100, 50, 1800, 1000])
    page = open_page("/?view=marks", width=900, height=500)
    colors = page.evaluate("() => [getComputedStyle(document.documentElement).backgroundColor,"
                           " getComputedStyle(document.body).backgroundColor]")
    assert colors == ["rgba(0, 0, 0, 0)", "rgba(0, 0, 0, 0)"]
    start_run(page, mock_url)
    box = page.locator(".mark-box")
    expect(box).to_have_count(1)
    expect(box).to_contain_text("客戶 ← C001")
    rect = box.evaluate("e => [e.offsetLeft, e.offsetTop, e.offsetWidth, e.offsetHeight]")
    # 驅動給 [120, 160, 220, 30]（螢幕像素）→ css = (px - screen) / scale
    assert rect == [10, 55, 110, 15]
    expect(page.locator(".mark-cursor .ss-cursor")).to_have_count(1)
    expect(page.locator(".screen-toast .ss-toast[data-show]")).to_contain_text("第 1 列完成")
    assert page.evaluate("() => getComputedStyle(document.querySelector('.marks')).pointerEvents") == "none"
    assert page.evaluate("() => getComputedStyle(document.querySelector('.mark-box')).pointerEvents") == "none"
    page.evaluate("() => document.documentElement.style.setProperty('background', '#e4e7ec', 'important')")
    screens(page, "marks")


def test_double_escape_sends_stop(open_page, mock):
    page = open_page()
    page.get_by_role("button", name="建立新流程").click()
    expect(page.get_by_role("button", name="網頁", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    page.wait_for_timeout(800)
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    assert not any(c.get("action") == "stop" for c in mock.controls)
    page.keyboard.press("Escape")
    wait_until(lambda: {"action": "stop"} in mock.controls, message="連按兩下 Esc 沒有送出停止")
    expect(page.get_by_role("button", name="回到流程清單")).to_be_visible()
