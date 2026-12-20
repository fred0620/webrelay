"""前端畫面測試（第 6 部分）：用 scripts/dev_mock.py 的假伺服器，在本機 Chrome／Edge 實際操作三種外觀。

每個測試的頁面都由 open_page 開，結束時會檢查沒有 JavaScript 錯誤、console error（含 CSP 違規）與對外部網址的請求。
UI_SCREENS=1 時把截圖存到 tests/ui/screens/ 給整合者檢查視覺。
"""
from __future__ import annotations

import pytest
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
    """自動執行中是一條（外殼把視窗縮成 340×44）；需要回答時展開（420×220），按鈕都在視窗內。"""
    mock.run_pause = 30
    page = open_page("/?view=dialog", width=420, height=220)
    expect(page.locator(".dialog__msg")).to_contain_text("目前沒有進行中的工作")
    page.set_viewport_size({"width": 340, "height": 44})
    start_run(page, mock_url)
    bar = page.locator(".dialog--bar")
    expect(bar.locator(".dialog__name")).to_have_text("示範：查客戶訂單")
    expect(bar.locator(".dialog__steps")).to_contain_text("第 1／3 列")
    size = page.evaluate("() => [document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
    assert size[0] <= 340 and size[1] <= 44, size
    stop = page.get_by_role("button", name="停止（連按兩下 Esc 也可以）")
    expect(stop).to_be_in_viewport(ratio=1)
    screens(page, "dialog-bar")

    page.set_viewport_size({"width": 420, "height": 220})
    page.evaluate("""async () => {
      const {store} = await import('/web/js/store.js');
      store.apply('message', {id: 'manual', role: 'relay', kind: 'choices', answered: false,
        text: '請你自己做：輸入帳號密碼。做完按「我做完了」。',
        options: [{id: 'done', label: '我做完了', tone: 'primary'}, {id: 'stop', label: '停止', tone: 'danger'}]});
    }""")
    done = page.get_by_role("button", name="我做完了")
    expect(done).to_be_in_viewport(ratio=1)
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 420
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


# ---------- v0.3 可編輯流程圖、變數、進階設定、Gemini #13/#14/#15、元素勾選與 SAP 截圖框 ----------

def test_flow_editor_edit_reorder_unwrap_revert_save_and_repoint(open_page, mock):
    page = open_page()
    page.get_by_role("button", name="修改「SAP：未清訂單匯出」").click()
    expect(page.get_by_role("region", name="步驟設定")).to_be_visible()

    # 改標題、模式、進階設定，再按「復原」回到載入版本
    page.get_by_label("步驟標題").fill("開啟 VA05 查詢")
    page.get_by_role("radio", name="確認後做").click()
    page.locator("summary", has_text="進階設定").click()
    page.get_by_label("等待逾時（秒）").fill("15")
    page.get_by_label("自動重試次數").fill("2")
    page.get_by_role("button", name="復原").click()
    expect(page.get_by_label("步驟標題")).to_have_value("進入 VA05")

    # 拖曳 s2（迴圈）到 s1（進入 VA05）之前、s4 到 s3 之前，與按鈕移進/移出迴圈、解除迴圈保留子步驟
    s1 = page.locator("[data-step-id='s1']")
    s2 = page.locator("[data-step-id='s2']")
    s2.drag_to(s1)
    first_id = page.locator("[data-step-id]").first.get_attribute("data-step-id")
    assert first_id == "s2"
    page.locator("[data-step-id='s4']").drag_to(page.locator("[data-step-id='s3']"))
    loop_children = page.locator(".chart-loop [data-step-id]").evaluate_all("els => els.map(e => e.dataset.stepId)")
    assert loop_children == ["s4", "s3", "s5"]
    s6 = page.locator("[data-step-id='s6']")
    s6.click()
    page.get_by_role("button", name="移進迴圈").click()
    expect(page.locator(".chart-loop [data-step-id='s6']")).to_have_count(1)
    page.get_by_role("button", name="移出迴圈").click()
    expect(page.locator(".chart-loop [data-step-id='s6']")).to_have_count(0)
    page.locator("[data-step-id='s2']").click()
    page.get_by_role("button", name="刪除迴圈（保留子步驟）").click()
    expect(page.locator("[data-step-id='s2']")).to_have_count(0)
    expect(page.locator("[data-step-id='s3']")).to_have_count(1)

    # 復原回原樣並實際儲存一次（帶上進階設定）
    page.get_by_role("button", name="復原").click()
    page.locator("[data-step-id='s1']").click()
    page.get_by_label("步驟標題").fill("開啟 SAP VA05")
    if not page.locator("details.editor-adv").evaluate("el => el.open"):
        page.locator("summary", has_text="進階設定").click()
    page.get_by_label("等待逾時（秒）").fill("18")
    page.get_by_label("自動重試次數").fill("2")
    page.get_by_role("button", name="儲存").click()
    expect(page.get_by_text("已儲存")).to_be_visible()
    assert mock.flows["sap-open-orders"].steps[0].title == "開啟 SAP VA05"
    assert mock.flows["sap-open-orders"].steps[0].args["timeout"] == 18
    assert mock.flows["sap-open-orders"].steps[0].args["retries"] == 2

    # 乾淨狀態下點「重新指定」→ POST /api/session {kind:"build", flow, step}
    page.locator("[data-step-id='s3']").click()
    page.get_by_role("button", name="重新指定").click()
    wait_until(lambda: mock.session is not None and mock.session.kind == "build")
    assert mock.session.flow == "sap-open-orders" and mock.session.step == "s3"


def test_flow_editor_validation_error_highlights_node(browser, mock_url):
    context = browser.new_context(viewport={"width": 400, "height": 760}, device_scale_factor=2)
    errors: list[str] = []
    console_errors: list[str] = []
    context.on("weberror", lambda err: errors.append(str(err.error)))
    context.on("console", lambda msg: console_errors.append(msg.text)
               if msg.type == "error" and "400" not in msg.text else None)
    try:
        page = context.new_page()
        page.goto(mock_url)
        page.wait_for_selector("body[data-ready]")
        page.get_by_role("button", name="修改「示範：查客戶訂單」").click()
        page.locator("[data-step-id='s2']").click()
        page.locator("summary", has_text="進階設定").click()
        page.get_by_label("等待逾時（秒）").fill("-5")
        page.get_by_role("button", name="儲存").click()
        node = page.locator("[data-step-id='s2']")
        expect(node).to_have_attribute("data-error", "")
        expect(node).to_contain_text("等待逾時要填大於 0 的數字")
    finally:
        context.close()
    assert not errors and not console_errors


def test_flow_editor_variable_rename_propagates_all_references(open_page, mock):
    page = open_page()
    page.get_by_role("button", name="修改「示範：查客戶訂單」").click()
    page.get_by_role("radio", name="變數 (1)").click()
    expect(page.get_by_role("region", name="變數設定")).to_be_visible()
    page.get_by_label("變數名稱").fill("客戶代碼")
    page.get_by_role("button", name="儲存").click()
    expect(page.get_by_text("已儲存")).to_be_visible()

    saved = mock.flows["demo-orders"]
    assert saved.variables[0].name == "客戶代碼"
    assert saved.steps[1].value.name == "客戶代碼"
    assert saved.steps[3].output.filename == "訂單_{客戶代碼}_{date}.xlsx"


def test_gemini_13_full_string_pattern_and_comma_number(open_page, mock, mock_url):
    page = open_page()
    page.get_by_role("button", name="建立新流程").click()
    wait_until(lambda: mock.session is not None and mock.session.waiting == "m2")
    mock.session.script.clear()
    mock.emit("message", {
        "id": "g13", "role": "relay", "kind": "form", "text": "請填入測試欄位",
        "fields": [
            {"name": "code", "label": "代碼", "type": "text", "pattern": r"\d{4}", "required": True, "hint": "4 位數"},
            {"name": "qty", "label": "數量", "type": "number", "required": True},
        ],
        "answered": False,
    })
    mock.session.waiting = "g13"

    # Gemini #13: 子字串 ab1234cd 不應通過 \d{4}，整串 1234 才通過；千分位 1,200 應視為數字
    page.get_by_label("代碼 *").fill("ab1234cd")
    page.get_by_label("數量 *").fill("abc")
    page.get_by_role("button", name="送出").click()
    expect(page.get_by_text("格式不對：4 位數")).to_be_visible()
    expect(page.get_by_text("請填數字")).to_be_visible()

    page.get_by_label("代碼 *").fill("1234")
    page.get_by_label("數量 *").fill("1,200")
    expect(page.get_by_text("請填數字")).to_have_count(0)
    page.get_by_role("button", name="送出").click()
    wait_until(lambda: mock.answers and mock.answers[-1]["message"] == "g13")
    assert mock.answers[-1]["values"] == {"code": "1234", "qty": "1,200"}


def test_gemini_14_15_item_picker_and_sap_boxed_screenshot(open_page, mock, mock_url):
    page = open_page()
    page.get_by_role("button", name="建立新流程").click()
    wait_until(lambda: mock.session is not None and mock.session.waiting == "m2")
    mock.session.script.clear()

    # 1. multi with payload.items + defaults（元素迴圈勾選）
    mock.emit("message", {
        "id": "m_pick", "role": "relay", "kind": "multi", "text": "要對哪幾個項目做？",
        "payload": {"items": [{"id": "i1", "label": "文件 A"}, {"id": "i2", "label": "文件 B"}],
                    "defaults": ["i1", "i2"]},
        "answered": False,
    })
    mock.session.waiting = "m_pick"
    expect(page.get_by_text("已選 2／2")).to_be_visible()
    page.get_by_text("文件 B").click()
    page.get_by_role("button", name="確定").click()
    wait_until(lambda: mock.answers and mock.answers[-1]["message"] == "m_pick")
    assert mock.answers[-1]["values"] == {"i1": True}

    # 2. SAP screenshot box confirmation（payload.screenshot + payload.box）
    mock.emit("message", {
        "id": "m_sap", "role": "relay", "kind": "choices", "text": "是這個欄位嗎？",
        "options": [{"id": "yes", "label": "對", "tone": "primary"}],
        "payload": {"screenshot": "/api/runs/x1/point-1.png", "box": [48, 30, 96, 60]},
        "answered": False,
    })
    mock.session.waiting = "m_sap"
    box = page.locator(".shot-thumb--boxed .shot-box")
    expect(box).to_be_visible()
    style = box.get_attribute("style") or ""
    assert "left: 10%" in style and "top: 10%" in style and "width: 20%" in style and "height: 20%" in style
    page.get_by_role("button", name="放大點選前的畫面").click()
    expect(page.get_by_role("dialog", name="點選前的畫面").locator(".shot-box")).to_be_visible()
    page.keyboard.press("Escape")

    # 3. Gemini #15: loop row 不顯示「重跑到這一步」
    mock.emit("steps", [
        {"id": "l1", "title": "對一排項目重複", "system": "web", "action": "loop", "mode": "auto", "status": "running", "depth": 0},
        {"id": "c1", "title": "下載 PDF", "system": "web", "action": "download", "mode": "auto", "status": "failed", "depth": 1},
    ])
    mock.emit("message", {
        "id": "m_err", "role": "relay", "kind": "error", "text": "找不到「下載」",
        "options": [{"id": "rerun_to", "label": "重跑到別的步驟"}],
        "answered": False,
    })
    mock.session.waiting = "m_err"
    page.get_by_role("tab", name="步驟").click()
    items = page.get_by_role("list", name="步驟").get_by_role("listitem")
    expect(items.nth(0).locator(".step__rerun")).to_have_count(0)
    expect(items.nth(1).locator(".step__rerun")).to_have_count(1)

    # 4. Gemini #14: done 卡片顯示每列執行結果
    page.get_by_role("tab", name="對話").click()
    mock.emit("message", {
        "id": "m_done", "role": "relay", "kind": "done", "text": "完成。",
        "payload": {
            "outputs": ["out.xlsx"],
            "rows": [
                {"row": 1, "status": "done"},
                {"row": 2, "status": "skipped"},
                {"row": 3, "status": "check_failed"},
            ],
        },
        "answered": False,
    })
    results = page.get_by_role("list", name="各列執行結果")
    expect(results).to_contain_text("第 1 筆")
    expect(results).to_contain_text("完成")
    expect(results).to_contain_text("略過")
    expect(results).to_contain_text("檢查沒過")


@pytest.mark.parametrize("width", [400, 720])
def test_browser_panel_and_picker(open_page, screens, width):
    page = open_page(width=width, height=900)

    def click(label):
        page.get_by_role("button", name=label, exact=True).click()

    click("變更")
    expect(page.get_by_text("開啟專用視窗", exact=True)).to_be_visible()
    screens(page, f"browser-dedicated-{width}")
    click("清除登入紀錄")
    expect(page.get_by_text("確認清除", exact=True)).to_be_visible()
    screens(page, f"browser-clear-{width}")
    click("取消")
    page.locator("#browser-mode").select_option("attached")
    expect(page.get_by_text("同意並連線", exact=True)).to_be_visible()
    screens(page, f"browser-attached-{width}")
    click("同意並連線")
    expect(page.locator("#browser-mode")).to_have_count(0)
    click("建立新流程")
    click("網頁")
    expect(page.get_by_text("貼上網址", exact=True)).to_be_visible()
    expect(page.get_by_text("示範查詢", exact=True)).to_be_visible()
    screens(page, f"browser-picker-{width}")

def test_choose_login_file_with_keyboard(open_page):
    page = open_page()
    page.get_by_role("button", name="變更", exact=True).click()
    page.get_by_role("button", name="其他… 帶入登入").click()
    button = page.get_by_role("button", name="選擇檔案")
    page.get_by_role("button", name="同意並從已開啟的瀏覽器選擇").press("Tab")
    expect(button).to_be_focused()
    assert button.evaluate("el => getComputedStyle(el).outlineStyle !== 'none'")
    with page.expect_file_chooser() as chooser:
        button.press("Enter")
    chooser.value.set_files([])
