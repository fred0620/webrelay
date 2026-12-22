"""網頁驅動不需要瀏覽器的部分：座標換算、線索比對打分、按鍵名稱、檔名去重、找瀏覽器的順序、驅動工廠。"""
from __future__ import annotations

import sys

import pytest
from webrelay.contracts.driver import DriverError, NotFound, Unsupported
from webrelay.contracts.model import Cues, Near
from webrelay.drivers import _web_logic as logic
from webrelay.drivers import make_driver
from webrelay.drivers.web import WebDriver


def metrics(**kw):
    base = dict(screenX=100, screenY=50, outerWidth=1216, outerHeight=900, innerWidth=1200, innerHeight=800, dpr=1)
    base.update(kw)
    return logic.Metrics.from_js(base)


# ---------- 座標 ----------

def test_screen_box_adds_window_position_border_and_toolbar():
    m = metrics()
    # 邊框 (1216-1200)/2=8；工具列 900-800-8=92
    assert logic.chrome_offsets(m) == (8, 92)
    assert logic.to_screen_box((10, 20, 200, 30), m) == (118, 162, 200, 30)


def test_screen_box_scales_by_device_pixel_ratio():
    m = metrics(dpr=1.5)
    assert logic.to_screen_box((10, 20, 200, 30), m) == (177, 243, 300, 45)


def test_screen_box_on_monitor_left_of_primary_is_negative():
    m = metrics(screenX=-1920, screenY=0, outerWidth=1200, innerWidth=1200, outerHeight=880, innerHeight=800)
    assert logic.to_screen_box((0, 0, 10, 10), m) == (-1920, 80, 10, 10)


def test_window_box_and_bounds_round_trip():
    m = metrics(dpr=1.25)
    assert logic.window_box_from(m) == (125, 62, 1520, 1125)
    bounds = logic.to_window_bounds((0, 0, 1000, 800), 1.25)
    assert bounds == {"left": 0, "top": 0, "width": 800, "height": 640}
    assert logic.to_window_bounds((10, 10, 50, 50), 0)["width"] == 200   # 太小時給最小值，dpr 異常時當 1


def test_in_viewport():
    m = metrics()
    assert logic.in_viewport((10, 10, 50, 20), m)
    assert not logic.in_viewport((10, 900, 50, 20), m)    # 捲到下面看不到
    assert not logic.in_viewport((10, 10, 0, 0), m)
    assert logic.in_viewport((-20, 10, 50, 20), m)        # 一部分看得到


def test_metrics_tolerates_bad_values():
    m = logic.Metrics.from_js({"screenX": "x", "dpr": 0})
    assert m.screen_x == 0 and m.dpr == 1.0


# ---------- 線索比對 ----------

def cand(ref, **kw):
    return logic.Candidate(ref=ref, **kw)


ITEMS = [
    cand("w1", id="customer", label="客戶", role="textbox", tag="input", rect=(100, 10, 200, 30)),
    cand("w2", id="date_from", label="日期起", role="textbox", tag="input", rect=(100, 50, 200, 30)),
    cand("w3", id="run", label="執行", role="button", tag="button", text="執行", rect=(100, 90, 60, 30)),
    cand("w4", testid="export-btn", label="匯出", role="button", tag="button", text="匯出", rect=(300, 90, 60, 30)),
]


def test_match_by_id_and_testid_and_hash_prefix():
    assert logic.match_cues(Cues(id="customer"), ITEMS) == ("id", [ITEMS[0]])
    assert logic.match_cues(Cues(id="#run"), ITEMS) == ("id", [ITEMS[2]])
    assert logic.match_cues(Cues(id="export-btn"), ITEMS) == ("id", [ITEMS[3]])


def test_match_falls_back_to_label_ignoring_colon_and_spaces():
    used, hits = logic.match_cues(Cues(id="gone", label=" 日期起： "), ITEMS)
    assert used == "label" and hits == [ITEMS[1]]


def test_match_role_and_text_then_role_alone():
    assert logic.match_cues(Cues(role="button", text="執行"), ITEMS) == ("text", [ITEMS[2]])
    used, hits = logic.match_cues(Cues(role="button"), ITEMS)
    assert used == "role" and len(hits) == 2          # 兩個按鈕同分：呼叫端丟 Ambiguous


def test_same_label_tie_is_broken_by_other_cues():
    items = [cand("a", label="匯出", role="button", tag="button"), cand("b", label="匯出", role="link", tag="a")]
    assert logic.match_cues(Cues(label="匯出", role="link"), items) == ("label", [items[1]])
    assert len(logic.match_cues(Cues(label="匯出"), items)[1]) == 2


def test_css_and_near_and_nothing():
    items = [cand("a", css_hit=True), cand("b")]
    assert logic.match_cues(Cues(css=".x"), items) == ("css", [items[0]])
    near = Cues(near=Near(label="日期起", side="right"))
    assert logic.match_cues(near, ITEMS, anchors=[(20, 52, 60, 20)]) == ("near", [ITEMS[1]])
    assert logic.match_cues(Cues(id="nope", label="沒有"), ITEMS) is None


def test_verify_hit_combinations():
    assert logic.verify_hit(Cues(id="x", label="匯出", text="匯出"), "匯出", "匯出")
    assert logic.verify_hit(Cues(id="x", label="匯出", text="匯出"), " 匯出： ", "Export")
    assert logic.verify_hit(Cues(id="x", label="匯出", text="匯出"), "Export", "匯出*")
    assert not logic.verify_hit(Cues(id="x", label="匯出", text="匯出"), "刪除", "刪除")
    assert logic.verify_hit(Cues(id="x", label="客戶"), "客戶：", "")
    assert not logic.verify_hit(Cues(id="x", label="客戶"), "金額", "")
    assert logic.verify_hit(Cues(id="x", text="確認"), "", "確認")
    assert not logic.verify_hit(Cues(id="x", text="確認"), "", "取消")
    assert logic.verify_hit(Cues(id="x"), "任何", "內容")


def test_match_cues_rejects_stolen_id_and_css():
    moved = [
        cand("w1", id="export", label="刪除", role="button", tag="button", text="刪除", css_hit=True),
        cand("w2", id="export-new", label="匯出", role="button", tag="button", text="匯出"),
    ]
    cues = Cues(id="export", label="匯出", text="匯出", css="#export")
    assert logic.match_cues(cues, moved) == ("label", [moved[1]])
    gone = [cand("w1", id="export", label="刪除", role="button", tag="button", text="刪除", css_hit=True)]
    assert logic.match_cues(cues, gone) is None


def test_match_cues_fallback_accept_rules():
    # 純文字／儲存格（非按鈕、連結、輸入欄位）：tag 相同就接受；tag 不同則拒絕
    p_changed = [cand("p1", id="amt", tag="p", text="222", css_hit=True)]
    assert logic.match_cues(Cues(id="amt", type="p", text="111", css="#amt"), p_changed) == ("id", p_changed)
    assert logic.match_cues(Cues(css=".amt", type="p", text="111"), p_changed) == ("css", p_changed)
    assert logic.match_cues(Cues(id="amt", type="div", text="111", css="#amt"), p_changed) is None

    td_changed = [cand("td1", id="cell", tag="td", text="999", css_hit=True)]
    assert logic.match_cues(Cues(id="cell", type="td", text="100"), td_changed) == ("id", td_changed)
    assert logic.match_cues(Cues(id="cell", type="span", text="100"), td_changed) is None

    # 按鈕／連結：tag 與 role 相同，且去掉數字後文字相同才接受
    btn_count = [cand("b1", id="inbox", label="待審核 (222)", role="button", tag="button", text="待審核 (222)")]
    assert logic.match_cues(
        Cues(id="inbox", label="待審核 (111)", role="button", type="button", text="待審核 (111)"), btn_count
    ) == ("id", btn_count)
    btn_comma = [cand("b2", id="inbox", label="待審核 (56)", role="button", tag="button", text="待審核 (56)")]
    assert logic.match_cues(
        Cues(id="inbox", label="待審核 (1,234)", role="button", type="button", text="待審核 (1,234)"), btn_comma
    ) == ("id", btn_comma)
    # 純數字按鈕去掉數字後為空，不可接受
    btn_num = [cand("b3", id="cnt", label="222", role="button", tag="button", text="222")]
    assert logic.match_cues(
        Cues(id="cnt", label="111", role="button", type="button", text="111"), btn_num
    ) is None
    # 按鈕變連結（tag/role 不同）不可接受
    link_item = [cand("a1", id="inbox", label="待審核 (222)", role="link", tag="a", text="待審核 (222)")]
    assert logic.match_cues(
        Cues(id="inbox", label="待審核 (111)", role="button", type="button", text="待審核 (111)"), link_item
    ) is None
    # 被搶走的按鈕（刪除 vs 匯出）仍拒絕
    stolen = [cand("b4", id="export", label="刪除", role="button", tag="button", text="刪除", css_hit=True)]
    assert logic.match_cues(
        Cues(id="export", label="匯出", role="button", type="button", text="匯出", css="#export"), stolen
    ) is None

    # 輸入欄位：label 不同就不接受
    field_diff = [cand("f1", id="customer", label="金額", role="textbox", tag="input", css_hit=True)]
    assert logic.match_cues(
        Cues(id="customer", label="客戶", role="textbox", type="input", css="#customer"), field_diff
    ) is None

    # 圖示／aria-label 按鈕（沒有 text）：被搶走仍拒絕，數字變動則在最後一層接受
    icon_stolen = [cand("i1", id="icon", label="刪除", role="button", tag="button", css_hit=True)]
    assert logic.match_cues(
        Cues(id="icon", label="匯出", role="button", type="button", css="#icon"), icon_stolen
    ) is None
    icon_count = [cand("i2", id="icon", label="待審核 (222)", role="button", tag="button", css_hit=True)]
    assert logic.match_cues(
        Cues(id="icon", label="待審核 (111)", role="button", type="button", css="#icon"), icon_count
    ) == ("id", icon_count)

    # 若真正按鈕搬家了，label 層要優先於核對沒過的 fallback id
    moved_count = [
        cand("w1", id="inbox", label="待審核 (222)", role="button", tag="button", text="待審核 (222)"),
        cand("w2", id="inbox-new", label="待審核 (111)", role="button", tag="button", text="待審核 (111)"),
    ]
    assert logic.match_cues(
        Cues(id="inbox", label="待審核 (111)", role="button", type="button", text="待審核 (111)"), moved_count
    ) == ("label", [moved_count[1]])


def test_pick_near_sides():
    anchor = [(20, 52, 60, 20)]
    assert [c.ref for c in logic.pick_near(anchor, "right", ITEMS)] == ["w2"]
    assert [c.ref for c in logic.pick_near([(100, 0, 10, 5)], "below", ITEMS)] == ["w1"]
    assert logic.pick_near(anchor, "left", ITEMS) == []
    assert [c.ref for c in logic.pick_near([(100, 125, 10, 5)], "above", ITEMS)] == ["w3"]


def test_kind_of():
    assert logic.kind_of("input", "text", "textbox") == "field"
    assert logic.kind_of("input", "submit", "button") == "button"
    assert logic.kind_of("a", "", "link") == "link"
    assert logic.kind_of("table", "", "table") == "table"
    assert logic.kind_of("div", "", "tab") == "tab"
    assert logic.kind_of("div", "", "menuitem") == "menu"
    assert logic.kind_of("div", "", "", editable=True) == "field"
    assert logic.kind_of("div") == "other"


# ---------- 按鍵、檔名、網址 ----------

@pytest.mark.parametrize("name, key", [
    ("Enter", "Enter"), ("esc", "Escape"), ("F8", "F8"), ("f12", "F12"), ("Ctrl+S", "Control+s"),
    ("ctrl + shift + a", "Control+Shift+a"), ("Tab", "Tab"), ("a", "a"), ("Up", "ArrowUp"),
])
def test_playwright_key(name, key):
    assert logic.playwright_key(name) == key


@pytest.mark.parametrize("name", ["", "F13", "Hyper+S", "Ctrl+", "Banana"])
def test_playwright_key_rejects_unknown(name):
    with pytest.raises(DriverError):
        logic.playwright_key(name)


def test_unique_path_does_not_overwrite(tmp_path):
    assert logic.unique_path(tmp_path, "a.csv") == tmp_path / "a.csv"
    (tmp_path / "a.csv").write_text("1")
    assert logic.unique_path(tmp_path, "a.csv") == tmp_path / "a (2).csv"
    (tmp_path / "a (2).csv").write_text("2")
    assert logic.unique_path(tmp_path, "a.csv") == tmp_path / "a (3).csv"


def test_safe_filename_strips_path_and_bad_characters():
    # 斜線不再截斷檔名（Gemini #11），換成「_」，結果一定只是一個檔名
    assert logic.safe_filename("..\\..\\evil/報表:1.csv") == "_.._evil_報表_1.csv"
    assert logic.safe_filename("訂單_2026/12/17.csv") == "訂單_2026_12_17.csv"
    assert logic.safe_filename("con.csv") == "_con.csv"
    assert logic.safe_filename("  ") == "download"
    assert logic.safe_filename(None) == "download"


def test_strip_url_drops_query_and_fragment():
    assert logic.strip_url("http://127.0.0.1:8765/demo/result?customer=C001#x") == "http://127.0.0.1:8765/demo/result"


# ---------- 開瀏覽器 ----------

def test_launch_attempts_order():
    attempts = logic.launch_attempts("/opt/edge", {"WEBRELAY_BROWSER": "/opt/chrome"})
    assert attempts == [{"executable_path": "/opt/edge"}, {"executable_path": "/opt/chrome"},
                        {"channel": "chrome"}, {"channel": "msedge"}]
    assert logic.launch_attempts(None, {}) == [{"channel": "chrome"}, {"channel": "msedge"}]


def test_launch_first_uses_first_that_works_and_reports_none_found():
    tried = []

    def launch(**kw):
        tried.append(kw)
        if kw.get("channel") != "msedge":
            raise RuntimeError("沒有")
        return "browser"

    attempts = logic.launch_attempts(None, {})
    assert logic.launch_first(launch, attempts, headless=True) == "browser"
    assert tried[0] == {"channel": "chrome", "headless": True}
    with pytest.raises(DriverError, match="找不到 Edge 或 Chrome"):
        logic.launch_first(lambda **kw: (_ for _ in ()).throw(RuntimeError()), attempts)


# ---------- 驅動工廠與不用瀏覽器的行為 ----------

def test_make_driver_web_and_unknown():
    driver = make_driver("web", headless=True)
    assert isinstance(driver, WebDriver) and driver.system == "web" and driver.headless
    with pytest.raises(DriverError):
        make_driver("mainframe")


def test_make_driver_sap_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "webrelay.drivers.sap", None)   # import 會失敗
    with pytest.raises(DriverError, match="不能使用 SAP"):
        make_driver("sap")


def test_driver_before_open_and_capabilities(tmp_path):
    driver = WebDriver(output_dir=tmp_path, headless=True)
    caps = driver.capabilities()
    assert caps.system == "web" and caps.record and caps.screen_boxes and caps.specials == [] and caps.notes
    with pytest.raises(Unsupported):
        driver.special("alv_export")
    with pytest.raises(DriverError, match="還沒開啟"):
        driver.scan()
    with pytest.raises(NotFound):
        driver._handle("../evil")
    driver.move_window((0, 0, 800, 600))   # 沒開也不丟錯
    driver.close()
    driver.close()                         # 重複呼叫不出錯
