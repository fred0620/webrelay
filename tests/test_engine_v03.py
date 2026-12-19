"""引擎 v0.3 測試：start_watch 攔截＋試做、SAP 截圖確認、元素迴圈（選項目／回起點）、
表格逐列（scroll／button／every／none）、進階設定 args、Gemini P0-4 重跑規則、「重新指定」入口。
"""
from __future__ import annotations

import copy
import time

from webrelay.contracts import fake
from webrelay.contracts.driver import Ambiguous, DriverError, NotFound, ScannedElement
from webrelay.contracts.messages import Answer
from webrelay.contracts.model import Cues, Element, Flow

from test_engine_support import Harness


def _el(ref, kind, label, box=(10, 10, 80, 24), editable=False, **cues) -> ScannedElement:
    return fake._el(ref, kind, label, box, editable=editable, **cues)


def _table_dict():
    d = fake.demo_dictionary()
    d["料號"] = Element(system="web", kind="field", cues=Cues(id="part-0", label="料號"))
    d["數量"] = Element(system="web", kind="field", cues=Cues(id="qty-0", label="數量"))
    d["新增一列"] = Element(system="web", kind="button", cues=Cues(id="add-row", label="新增一列"))
    return d


# ---------- 12.1 指元素攔截與 SAP 截圖確認 + Gemini P1-6 ----------

def test_point_and_manual_call_start_watch_and_stop_watch(tmp_path):
    h = Harness(tmp_path, dictionary={})
    h.build()
    h.reply("取個名字", text="監視測試")
    h.reply("哪個系統", option="web")
    h.reply("網址", text="http://127.0.0.1/demo/01-query.html")
    # point 模式應該呼叫 start_watch(intercept=True)，結束後 stop_watch()
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    msg = h.wait("請在畫面上點")
    assert ("start_watch", True) in h.driver.calls
    assert h.driver.watching is True
    h.driver.push_user("run", intercepted=True)
    h.wait("是「執行」", changed_from=msg.id)
    assert ("stop_watch",) in h.driver.calls
    assert h.driver.watching is None
    h.reply("是「執行」", option="yes")
    h.reply("取個名字", text="執行")
    # 網頁攔截點擊確認後會試做（工具自己點一次）
    h.wait("我做了一次")
    assert ("click", "run") in h.driver.calls
    h.reply("看起來對嗎", option="yes")
    # manual 錄製應該呼叫 start_watch(intercept=False)，完成後 stop_watch()
    h.reply("下一步", option="manual")
    rec_msg = h.wait("我做完了")
    assert ("start_watch", False) in h.driver.calls
    assert h.driver.watching is False
    h.session.answer(Answer(message=rec_msg.id, option="done"))
    h.reply("提醒", text="確認畫面")
    h.wait("下一步")
    assert h.driver.watching is None
    h.close()


def test_sap_before_screenshot_skips_retry_and_computes_relative_box(tmp_path):
    sap_driver = fake.FakeDriver(system="sap", window=(100, 50, 800, 600))
    sap_driver.screens["query"] = [
        _el("btnRUN", "button", "執行", box=(150, 300, 80, 24), role="button", text="執行"),
    ]
    h = Harness(tmp_path, dictionary={}, driver=sap_driver)
    h.build()
    h.reply("取個名字", text="SAP測試")
    h.reply("哪個系統", option="sap")
    h.reply("哪個 SAP 連線", option="current")
    h.reply("交易代碼", text="VA05")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    msg = h.wait("請在畫面上點")

    shot = tmp_path / "sap-before.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    h.driver.push_user("btnRUN", before=str(shot))
    confirm = h.wait("是「執行」", changed_from=msg.id)
    assert confirm.payload["screenshot"] == f"/api/runs/{h.session.id}/point-1.png"
    assert (h.runs / h.session.id / "point-1.png").is_file()
    # box 要減去 window_box() 的 (100, 50)
    assert confirm.payload["box"] == [50, 250, 80, 24]

    calls_before = list(h.driver.calls)
    h.session.answer(Answer(message=confirm.id, option="yes"))
    h.reply("取個名字", text="執行")
    h.wait("下一步")
    # SAP 確認後不再重試點（不呼叫 driver.click），且步驟已經算 done
    assert ("click", "btnRUN") not in h.driver.calls[len(calls_before):]
    assert any("不算" in t or "算做完了" in t for t in h.emit.texts())
    steps = {s["id"]: s["status"] for s in h.emit.of("steps")[-1]}
    assert steps["s2"] == "done"
    h.close()


# ---------- 12.2 建立階段：表格逐列問句、回起點失敗選項、重新指定 ----------

def test_build_rows_loop_offers_table_fill_and_repoint_single_step(tmp_path):
    class TableBuildDriver(fake.FakeDriver):
        def __init__(self):
            super().__init__()
            self.screens["query"].extend([
                _el("part-0", "field", "料號", (20, 200, 80, 20), editable=True),
                _el("qty-0", "field", "數量", (120, 200, 80, 20), editable=True),
            ])
            self.screens["query"] = [e for e in self.screens["query"]]
            self.visible_rows = 3

        def table_slot(self, cues, row):
            if cues.id in ("part-0", "qty-0") and 0 <= row < 3:
                el = copy.deepcopy(self._find_ref(cues.id, any_screen=True))
                el.ref = f"{cues.id}#{row}"
                return el
            return None

        def input(self, ref, value):
            self._log("input", ref, value)

    h = Harness(tmp_path, dictionary={}, driver=TableBuildDriver())
    h.build()
    h.reply("取個名字", text="表格建立")
    h.reply("哪個系統", option="web")
    h.reply("網址", text="http://127.0.0.1/demo/09-keyin.html")
    h.reply("下一步", option="loop_rows")
    h.reply("對什麼重複", option="paste")
    h.reply("清單取個名字", text="明細")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="input")
    msg = h.wait("請在畫面上點")
    h.driver.push_user("part-0")
    h.reply("是「料號」", changed_from=msg.id, option="yes")
    h.reply("取個名字", text="料號")
    h.reply("值從哪裡來", values={"kind": "清單的某一欄", "source": "明細", "column": "料號"})
    h.reply("每一列填到表格的下一列嗎", option="yes")
    h.reply("試做時「料號」要填什麼", text="A100")
    h.reply("看起來對嗎", option="yes")
    h.reply("下一步", option="end_loop")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"

    flow = next(f for f in h.store.flows.values() if f.name == "表格建立")
    inp = flow.steps[1].steps[0]
    assert inp.table is not None and inp.table.overflow == "scroll"

    # 「重新指定」單步入口：直接把 s3 指到 qty-0（數量）並存檔
    h2 = Harness(tmp_path, flows=[flow], dictionary=h.store.dictionary(), driver=h.driver)
    h2.session = h2.engine.start_build(h2.emit, flow.id, step_id="s3")
    pt = h2.wait("請在畫面上點")
    h2.driver.push_user("qty-0")
    h2.reply("是「數量」", changed_from=pt.id, option="yes")
    h2.reply("取個名字", text="數量")
    assert h2.end() == "done"
    assert h2.store.get_flow(flow.id).steps[1].steps[0].element == "數量"


def test_build_elements_loop_back_fail_asks_strategy(tmp_path):
    class StaysWrongPageDriver(fake.FakeDriver):
        def page_signature(self):
            return {"url": f"http://127.0.0.1/demo/{self.screen}", "title": self.screen}

        def back(self):
            self._log("back")
            # back 不會切回 query

    drv = StaysWrongPageDriver()
    drv.screens["query"].extend([
        _el("doc-1", "link", "文件1", (20, 300, 100, 20), role="link", text="文件1"),
        _el("doc-2", "link", "文件2", (20, 330, 100, 20), role="link", text="文件2"),
    ])
    h = Harness(tmp_path, dictionary={}, driver=drv)
    h.build()
    h.reply("取個名字", text="回起點測試")
    h.reply("哪個系統", option="web")
    h.reply("網址", text="http://127.0.0.1/demo/02-list.html")
    h.reply("下一步", option="loop_elements")
    p = h.wait("請在畫面上點其中一個項目")
    drv.push_user("doc-1")
    h.reply("找得對嗎", changed_from=p.id, option="yes")
    h.reply("取個名字", text="文件")
    h.reply("執行時要怎麼選", option="all")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    h.reply("請在畫面上點", option="use_item")
    drv.screen = "result"   # 模擬點了項目進內頁，回不去清單頁
    h.reply("沒做成", option="yes")
    h.reply("下一步", option="end_loop")
    h.reply("沒有回到起點頁", option="replay")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"
    flow = next(f for f in h.store.flows.values() if f.name == "回起點測試")
    assert flow.steps[1].back == "replay"


# ---------- 12.2 執行階段：元素迴圈（選項目／回起點／缺項／進度） ----------

class ElementsSiteDriver(fake.FakeDriver):
    """模擬 02-list（多個相同文字的按鈕）→ 02-detail（下載）→ back 回 02-list。"""

    def __init__(self, *, back_works=True, drop_second_on_rescan=False):
        super().__init__()
        self.back_works = back_works
        self.drop_second_on_rescan = drop_second_on_rescan
        self.rescan_count = 0
        self.items_spec = [("doc-1", "訂單彙總"), ("doc-2", "客戶清單"), ("doc-3", "異常報表")]
        self._build_list_screen()
        self.screens["detail"] = [
            _el("dl", "button", "下載", (50, 120, 80, 24), role="button", text="下載"),
        ]

    def _build_list_screen(self, items=None):
        items = items if items is not None else self.items_spec
        self.screens["list"] = [
            _el(ref, "link", label, (20, 100 + i * 30, 100, 24), role="link", text=label)
            for i, (ref, label) in enumerate(items)
        ]

    def open(self, start, timeout=30):
        self._log("open", start.url or start.tcode)
        self.screen = "list"

    def reset(self, start, timeout=30):
        self._log("reset", start.url or start.tcode)
        self.screen = "list"
        self.rescan_count = 0
        self._build_list_screen()

    def click(self, ref):
        self._log("click", ref)
        self._find_ref(ref)
        if self.screen == "list" and ref.startswith("doc-"):
            self.history.append("list")
            self.screen = "detail"

    def similar(self, ref):
        self.rescan_count += 1
        if self.drop_second_on_rescan and self.rescan_count >= 2:
            self._build_list_screen([("doc-1", "訂單彙總"), ("doc-3", "異常報表")])
        return super().similar(ref)

    def back(self):
        self._log("back")
        if self.back_works and self.history:
            self.screen = self.history.pop()


def _elements_flow(pick="ask", back="auto"):
    return Flow.from_dict({
        "id": "el-dl", "name": "下載PDF", "system": "web",
        "start": {"system": "web", "url": "http://127.0.0.1/demo/list"},
        "steps": [
            {"id": "s1", "title": "開清單", "action": "open", "safe_point": True},
            {"id": "s2", "title": "對項目重複", "action": "loop", "loop": "elements",
             "item": "項目連結", "pick": pick, "back": back,
             "anchor": {"url": "http://127.0.0.1:*/demo/list", "marker": "項目連結"},
             "steps": [
                 {"id": "s3", "title": "開內頁", "action": "click", "element": "@item"},
                 {"id": "s4", "title": "下載", "action": "download", "element": "下載",
                  "args": {"filename": "doc.csv"}},
             ]},
        ],
    })


def _el_dict():
    d = fake.demo_dictionary()
    d["項目連結"] = Element(system="web", kind="link", cues=Cues(label="訂單彙總", role="link", text="訂單彙總"))
    d["下載"] = Element(system="web", kind="button", cues=Cues(id="dl", label="下載"))
    return d


def test_run_elements_loop_pick_ask_back_and_missing_item(tmp_path):
    drv = ElementsSiteDriver(back_works=True, drop_second_on_rescan=True)
    h = Harness(tmp_path, flows=[_elements_flow(pick="ask", back="auto")], driver=drv, dictionary=_el_dict())
    h.run("el-dl")
    pick_msg = h.wait("請勾選", kind="multi")
    assert [it["label"] for it in pick_msg.payload["items"]] == ["訂單彙總", "客戶清單", "異常報表"]
    assert pick_msg.payload["defaults"] == ["i1", "i2", "i3"]
    # 勾選 i1 與 i2（i2 在回清單後會消失）
    h.session.answer(Answer(message=pick_msg.id, values={"i1": True, "i2": True}))
    assert h.end() == "done"
    assert ("click", "doc-1") in drv.calls and ("back",) in drv.calls
    assert ("click", "doc-2") not in drv.calls
    assert any("找不到「客戶清單」" in t for t in h.emit.texts())
    progress = [m for m in h.emit.messages() if m["kind"] == "progress"]
    assert any("第 1／2 個項目" in m["text"] for m in progress)
    done = [m for m in h.emit.messages() if m["kind"] == "done"][-1]
    assert done["payload"]["rows"] == [{"row": 1, "status": "done"}, {"row": 2, "status": "skipped"}]


def test_run_elements_loop_auto_back_falls_back_to_replay(tmp_path):
    drv = ElementsSiteDriver(back_works=False)
    h = Harness(tmp_path, flows=[_elements_flow(pick="all", back="auto")], driver=drv, dictionary=_el_dict())
    h.run("el-dl")
    assert h.end() == "done"
    # 第 2、3 個項目回不去時自動 reset 回起點並重跑迴圈前步驟
    assert [c[0] for c in drv.calls if c[0] in ("open", "back", "reset")] == [
        "open", "back", "reset", "back", "reset"
    ]
    assert [c[1] for c in drv.calls if c[0] == "click"] == ["doc-1", "doc-2", "doc-3"]


# ---------- 12.2 表格逐列（scroll 共用 offset / button / every / none） ----------

class GridDriver(fake.FakeDriver):
    def __init__(self, visible=2):
        super().__init__()
        self.screens["query"] = [
            _el("part-0", "field", "料號", editable=True),
            _el("qty-0", "field", "數量", editable=True),
            _el("add-row", "button", "新增一列"),
        ]
        self.visible_rows = visible
        self.table_rows = visible
        self.filled: list[tuple[str, str]] = []

    def table_slot(self, cues, row):
        self._log("table_slot", cues.id, row)
        if row < 0 or self.table_offset + row >= self.table_rows:
            return None
        if row >= self.visible_rows:
            return None
        base = self._find_ref(cues.id)
        slot = copy.deepcopy(base)
        slot.ref = f"{base.ref}#{self.table_offset + row}"
        return slot

    def scroll_table(self, cues, rows):
        self._log("scroll_table", cues.id, rows)
        self.table_offset += rows
        self.table_rows = max(self.table_rows, self.table_offset + self.visible_rows)

    def click(self, ref):
        self._log("click", ref)
        if ref == "add-row":
            self.visible_rows += 1
            self.table_rows += 1

    def input(self, ref, value):
        self._log("input", ref, value)
        self.filled.append((ref, value))


def _table_flow(overflow="scroll", every=0, button=None):
    tbl = {"start_row": 0, "overflow": overflow, "every": every}
    if button:
        tbl["button"] = button
    return Flow.from_dict({
        "id": "tbl-flow", "name": "填表", "system": "web",
        "sources": [{"name": "明細", "kind": "paste"}],
        "steps": [
            {"id": "s1", "title": "開頁", "action": "open", "safe_point": True},
            {"id": "s2", "title": "填明細", "action": "loop", "loop": "rows", "over": "明細", "steps": [
                {"id": "s3", "title": "填料號", "action": "input", "element": "料號",
                 "value": {"kind": "column", "source": "明細", "column": "料號"}, "table": tbl},
                {"id": "s4", "title": "填數量", "action": "input", "element": "數量",
                 "value": {"kind": "column", "source": "明細", "column": "數量"}, "table": tbl},
            ]},
        ],
    })


def test_run_table_fill_scroll_shares_offset_across_columns(tmp_path):
    drv = GridDriver(visible=2)
    h = Harness(tmp_path, flows=[_table_flow("scroll")], driver=drv, dictionary=_table_dict())
    h.run("tbl-flow", rows=[{"料號": "P1", "數量": "1"}, {"料號": "P2", "數量": "2"}, {"料號": "P3", "數量": "3"}])
    assert h.end() == "done"
    # P1/P2 在可見列 0/1，P3 捲動一次後兩欄都填第 2 列，不會捲動兩次
    assert [c for c in drv.calls if c[0] == "scroll_table"] == [("scroll_table", "part-0", 2)]
    assert drv.filled == [("part-0#0", "P1"), ("qty-0#0", "1"), ("part-0#1", "P2"), ("qty-0#1", "2"),
                          ("part-0#2", "P3"), ("qty-0#2", "3")]


def test_run_table_fill_button_every_and_none_pause(tmp_path):
    drv = GridDriver(visible=2)
    h = Harness(tmp_path, flows=[_table_flow("button", every=2, button="新增一列")],
                driver=drv, dictionary=_table_dict())
    h.run("tbl-flow", rows=[{"料號": "P1", "數量": "1"}, {"料號": "P2", "數量": "2"}, {"料號": "P3", "數量": "3"}])
    assert h.end() == "done"
    # 第 2 列（index=2）開始前兩欄共用同一次按鈕點擊，只按 1 次新增一列
    assert [c for c in drv.calls if c == ("click", "add-row")] == [("click", "add-row")]
    assert drv.filled[-2:] == [("part-0#2", "P3"), ("qty-0#2", "3")]

    # overflow="none" 時超出可見列停下來問人（人工加一列後點再試一次）
    drv2 = GridDriver(visible=1)
    h2 = Harness(tmp_path / "b", flows=[_table_flow("none")], driver=drv2, dictionary=_table_dict())
    h2.run("tbl-flow", rows=[{"料號": "P1", "數量": "1"}, {"料號": "P2", "數量": "2"}])
    msg = h2.wait("表格看得見的列都填完了")
    drv2.visible_rows += 1
    drv2.table_rows += 1
    h2.session.answer(Answer(message=msg.id, option="retry"))
    assert h2.end() == "done"
    assert drv2.filled == [("part-0#0", "P1"), ("qty-0#0", "1"), ("part-0#1", "P2"), ("qty-0#1", "2")]


# ---------- 12.3 Step.args 進階設定（retries, timeout, min_confidence, cues, wait_ready） ----------

def test_run_step_args_retries_confidence_cues_timeout_wait_ready(tmp_path):
    class FlakyDriver(fake.FakeDriver):
        def __init__(self):
            super().__init__()
            self.locate_timeouts = []
            self.seen_cues = []
            self.clicks_left_to_fail = 1

        def locate(self, cues, context=None, timeout=10):
            self.locate_timeouts.append(timeout)
            self.seen_cues.append(cues)
            m = super().locate(cues, context, timeout=timeout)
            if cues.label == "客戶" and m.confidence < 1:
                return m
            return m

        def click(self, ref):
            if ref == "run" and self.clicks_left_to_fail > 0:
                self.clicks_left_to_fail -= 1
                raise NotFound("暫時找不到")
            super().click(ref)

    drv = FlakyDriver()
    flow = Flow.from_dict({
        "id": "adv", "name": "進階", "system": "web",
        "steps": [
            {"id": "s1", "title": "開", "action": "open", "safe_point": True},
            {"id": "s2", "title": "按執行", "action": "click", "element": "執行",
             "args": {"timeout": 25, "retries": 1, "cues": ["id"], "wait_ready": True}},
        ],
    })
    h = Harness(tmp_path, flows=[flow], driver=drv)
    h.run("adv")
    assert h.end() == "done"
    assert 25.0 in drv.locate_timeouts
    assert drv.seen_cues[0].id == "run" and drv.seen_cues[0].label is None   # cues=["id"]
    assert ("wait_ready",) in drv.calls

    # min_confidence 未達標時改由修復處理
    flow2 = Flow.from_dict({
        "id": "conf", "name": "低信心", "system": "web",
        "steps": [
            {"id": "s1", "title": "開", "action": "open", "safe_point": True},
            {"id": "s2", "title": "點匯出", "action": "click", "element": "匯出",
             "args": {"min_confidence": 0.95}},
        ],
    })
    drv2 = fake.FakeDriver()
    drv2.rename("export", "export-v2")  # drift: 字典裡保留舊 id="export"，label="匯出" -> 信心度 0.8 < 0.95
    drv2.open = lambda s, timeout=30: setattr(drv2, "screen", "result")
    drv2.reset = lambda s, timeout=30: setattr(drv2, "screen", "result")
    h2 = Harness(tmp_path / "c", flows=[flow2], driver=drv2)
    h2.run("conf")
    err = h2.wait("找不到", kind="error")
    h2.session.answer(Answer(message=err.id, option="skip"))
    assert h2.end() == "done"


# ---------- P0-4 / spec 12.2 重跑規則 ----------

def test_rerun_p0_4_rows_loop_replays_only_pre_loop_and_current_row_and_keeps_pre_loop_saved(tmp_path):
    """第 2 列迴圈內出錯重跑：只重跑迴圈前步驟＋第 2 列的目標前步驟；第 1 列不再重做，保留迴圈前 saved 值。"""
    class RerunDriver(fake.FakeDriver):
        def __init__(self):
            super().__init__()
            self.screens["query"].append(_el("pre", "field", "前置標籤", editable=True))
            self.fail_second_row_submit = True

        def open(self, start, timeout=30):
            self._log("open", start.url or start.tcode)
            self.screen = "query"
            self._find_ref("pre").value = "PRE-VAL"

        def reset(self, start, timeout=30):
            self._log("reset", start.url or start.tcode)
            self.screen = "query"
            for el in self.screens["query"]:
                if el.editable:
                    el.value = ""
            self._find_ref("pre").value = "PRE-VAL"

        def click(self, ref):
            self._log("click", ref)
            if ref == "run":
                if self.fail_second_row_submit and self._find_ref("customer").value == "C002":
                    self.fail_second_row_submit = False
                    raise NotFound("第2列按不了")
                self.screen = "result"
            elif ref == "back":
                self.screen = "query"

    drv = RerunDriver()
    d = fake.demo_dictionary()
    d["前置"] = Element(system="web", kind="field", cues=Cues(id="pre", label="前置標籤"))
    d["返回"] = Element(system="web", kind="button", cues=Cues(id="back", label="返回"))
    flow = Flow.from_dict({
        "id": "p04-rows", "name": "P04資料迴圈", "system": "web",
        "sources": [{"name": "清單", "kind": "paste"}],
        "steps": [
            {"id": "s1", "title": "開", "action": "open", "safe_point": True},
            {"id": "s2", "title": "讀前置", "action": "read", "element": "前置", "into": "前置號"},
            {"id": "s3", "title": "資料迴圈", "action": "loop", "loop": "rows", "over": "清單", "steps": [
                {"id": "s4", "title": "填客戶", "action": "input", "element": "客戶",
                 "value": {"kind": "column", "source": "清單", "column": "客戶"}},
                {"id": "s5", "title": "讀臨時", "action": "read", "element": "日期起", "into": "輪內值"},
                {"id": "s6", "title": "點執行", "action": "click", "element": "執行"},
                {"id": "s7", "title": "回查詢", "action": "click", "element": "返回"},
                {"id": "s8", "title": "填入前置號", "action": "input", "element": "日期起",
                 "value": {"kind": "saved", "name": "前置號"}},
            ]},
        ],
    })
    h = Harness(tmp_path, flows=[flow], driver=drv, dictionary=d)
    h.run("p04-rows", rows=[{"客戶": "C001"}, {"客戶": "C002"}])
    err = h.wait("找不到", kind="error")
    assert err.step == "s6"
    # s3 (loop container id) 也要能在 rerun_to 使用並對應到第一步 s4 (Gemini #15)
    assert any(o.id == "rerun_to" for o in err.options)
    h.session.answer(Answer(message=err.id, option="rerun_to", values={"step": "s3"}))
    # 重開並重跑 s2 之後，只用逐步模式停在 s4（C002 的第 1 步），不能重跑 C001
    step_msg = h.wait("填客戶")
    assert all(m["answered"] for m in h.emit.messages() if m["id"] == err.id)
    # 確認 C001 只輸入過 1 次、C002 還沒重填（目前停在 s4 問做不做）
    c_inputs = [c[2] for c in drv.calls if c[0] == "input" and c[1] == "customer"]
    assert c_inputs == ["C001", "C002"]
    # 後續步驟狀態回到 pending
    states = {s["id"]: s["status"] for s in h.emit.of("steps")[-1]}
    assert states["s2"] == "done" and states["s7"] == "pending" and states["s8"] == "pending"
    h.session.answer(Answer(message=step_msg.id, option="do"))
    h.reply("讀臨時", option="do")
    h.reply("點執行", option="do")
    h.reply("回查詢", option="do")
    h.reply("填入前置號", option="do")
    # 確認迴圈前 read 的前置號依然保留
    assert ("input", "date_from", "PRE-VAL") in drv.calls
    assert h.end() == "done"
    assert [c[2] for c in drv.calls if c[0] == "input" and c[1] == "customer"] == ["C001", "C002", "C002"]


def test_rerun_p0_4_elements_loop_replays_only_current_item(tmp_path):
    """元素迴圈第 2 個項目出錯重跑：reset → 重跑迴圈前步驟 → 重新抓第 2 項 → 重跑第 2 項目標前步驟 → 第 1 項不再做。"""
    class RerunElDriver(ElementsSiteDriver):
        def __init__(self):
            super().__init__(back_works=True)
            self.fail_doc2_once = True

        def download(self, ref, folder, filename, timeout=120):
            if self.fail_doc2_once and ("click", "doc-2") in self.calls:
                self.fail_doc2_once = False
                raise NotFound("第2個下載失敗")
            return super().download(ref, folder, filename, timeout=timeout)

    drv = RerunElDriver()
    h = Harness(tmp_path, flows=[_elements_flow(pick="all", back="auto")], driver=drv, dictionary=_el_dict())
    h.run("el-dl")
    err = h.wait("找不到", kind="error")
    assert err.step == "s4"
    h.session.answer(Answer(message=err.id, option="rerun"))
    # reset 後自動重跑 s1（open）與 s3（點 doc-2），停在 s4 逐步模式問做不做
    msg = h.wait("下載")
    assert [c[1] for c in drv.calls if c[0] == "click"] == ["doc-1", "doc-2", "doc-2"]
    h.session.answer(Answer(message=msg.id, option="do"))
    # 重跑後維持逐步模式，第 3 個項目也一步步確認做完
    h.reply("開內頁", option="do")
    h.reply("下載", option="do")
    assert h.end() == "done"
    assert [c[1] for c in drv.calls if c[0] == "click"] == ["doc-1", "doc-2", "doc-2", "doc-3"]


def test_elements_loop_initial_and_between_items_repair_resume_and_replay_recoverable(tmp_path):
    """獨立驗收迴歸（Critical #1 & #2）：初始掃描失敗 RETRY 恢復 running、項目間回頁失敗 RETRY 恢復，且 replay 中途失敗進修復不當掉。"""
    class FlakyReplayDriver(ElementsSiteDriver):
        def __init__(self):
            self.pre_calls = 0
            self.fail_initial_scan = True
            self.fail_between = True
            self.fail_pre_on_replay = True
            self.fail_dl = True
            super().__init__(back_works=True)

        def _build_list_screen(self, items=None):
            super()._build_list_screen(items)
            self.screens["list"].append(_el("pre-btn", "button", "準備", (10, 10, 60, 24), role="button", text="準備"))

        def similar(self, ref):
            if self.fail_initial_scan:
                self.fail_initial_scan = False
                raise NotFound("清單還在載入")
            return super().similar(ref)

        def back(self):
            if self.fail_between:
                self.fail_between = False
                raise DriverError("上一頁失敗")
            super().back()

        def click(self, ref):
            if ref == "pre-btn":
                self.pre_calls += 1
                if self.pre_calls == 2 and self.fail_pre_on_replay:
                    self.fail_pre_on_replay = False
                    raise NotFound("重跑迴圈前步驟失敗")
            super().click(ref)

        def download(self, ref, folder, filename, timeout=120):
            if self.fail_dl and ("click", "doc-2") in self.calls:
                self.fail_dl = False
                raise NotFound("下載一時失敗")
            return super().download(ref, folder, filename, timeout=timeout)

    d = _el_dict()
    d["準備鈕"] = fake.Element(system="web", kind="button", cues=Cues(id="pre-btn", label="準備"))
    flow = Flow.from_dict({
        "id": "el-dl", "name": "下載PDF", "system": "web",
        "start": {"system": "web", "url": "http://127.0.0.1/demo/list"},
        "steps": [
            {"id": "s1", "title": "開清單", "action": "open", "safe_point": True},
            {"id": "s1b", "title": "點準備", "action": "click", "element": "準備鈕"},
            {"id": "s2", "title": "對項目重複", "action": "loop", "loop": "elements",
             "item": "項目連結", "pick": "all", "back": "back",
             "anchor": {"url": "http://127.0.0.1:*/demo/list", "marker": "項目連結"},
             "steps": [
                 {"id": "s3", "title": "開內頁", "action": "click", "element": "@item"},
                 {"id": "s4", "title": "下載", "action": "download", "element": "下載", "args": {"filename": "doc.csv"}},
             ]},
        ],
    })
    drv = FlakyReplayDriver()
    h = Harness(tmp_path, flows=[flow], driver=drv, dictionary=d)
    h.run("el-dl")

    # 1. 初始掃描失敗 → RETRY → 必須恢復 running（若仍 failed，後續狀態與修復流程會錯）
    err_init = h.wait("對項目重複", kind="error")
    assert h.session.state.status == "failed"
    h.session.answer(Answer(message=err_init.id, option="retry"))

    # 2. 第 1 項完成後，回清單前 back() 失敗 → 進入 repair → RETRY 後繼續執行第 2 項
    err_between = h.wait("上一頁失敗", kind="error", changed_from=err_init.id)
    h.session.answer(Answer(message=err_between.id, option="retry"))

    # 3. 第 2 項下載失敗 → RERUN_TO s3 → 重跑 s1b 時再度失敗（以前沒 catch 會當掉！）→ RETRY 後接續到 s3 逐步完成
    err_dl = h.wait("下載", kind="error", changed_from=err_between.id)
    h.session.answer(Answer(message=err_dl.id, option="rerun_to", values={"step": "s3"}))
    err_replay = h.wait("準備鈕", kind="error", changed_from=err_dl.id)
    assert any("重跑到別的步驟：第 4 步（開內頁）" in t for t in h.emit.texts())
    assert all("重跑到別的步驟：s3" not in t for t in h.emit.texts())
    h.session.answer(Answer(message=err_replay.id, option="retry"))
    h.reply("開內頁", option="do")
    h.reply("下載", option="do")
    h.reply("開內頁", option="do")
    h.reply("下載", option="do")
    assert h.end() == "done"


def test_item_element_never_exposes_raw_token_in_marks_or_error(tmp_path):
    """獨立驗收迴歸（Major #2）：@item 輸入標記與出錯文字都不得出現 @item 字串。"""
    class FailItemInputDriver(ElementsSiteDriver):
        def input(self, ref, value):
            raise NotFound("格子不能輸入")

    drv = FailItemInputDriver()
    flow = Flow.from_dict({
        "id": "el-in", "name": "輸入項目", "system": "web",
        "start": {"system": "web", "url": "http://127.0.0.1/demo/list"},
        "steps": [
            {"id": "s1", "title": "開清單", "action": "open", "safe_point": True},
            {"id": "s2", "title": "對項目重複", "action": "loop", "loop": "elements",
             "item": "項目連結", "pick": "all",
             "steps": [
                 {"id": "s3", "title": "填入目前項目", "action": "input", "element": "@item",
                  "value": {"kind": "item"}},
             ]},
        ],
    })
    h = Harness(tmp_path, flows=[flow], driver=drv, dictionary=_el_dict())
    h.run("el-in")
    err = h.wait(kind="error")
    marks_texts = [m["text"] for batch in h.emit.of("marks") for m in batch if m.get("text")]
    assert any("訂單彙總 ← 訂單彙總" in t for t in marks_texts), marks_texts
    assert all("@item" not in t for t in marks_texts), marks_texts
    assert "@item" not in err.text and "目前這一個項目" in err.text
    h.session.answer(Answer(message=err.id, option="stop"))
    assert h.end() == "stopped"


def test_elements_loop_uses_close_popup_and_closes_last_tab(tmp_path):
    """0.3.1 §2.4：_return_to_anchor 先試 close_popup()，命中錨點就不再呼叫 back/reset；最後一項結束後也會關掉殘留新分頁。"""
    class PopupListDriver(ElementsSiteDriver):
        def __init__(self):
            super().__init__()
            self.screen_at_close = None
            self.openers_at_close = None

        def click(self, ref):
            self._log("click", ref)
            self._find_ref(ref)
            if self.screen == "list" and ref.startswith("doc-"):
                self.popup_openers.append("list")
                self.screen = "detail"

        def close(self):
            self.screen_at_close = self.screen
            self.openers_at_close = list(self.popup_openers)
            super().close()

    drv = PopupListDriver()
    flow = Flow.from_dict({
        "id": "el-pop", "name": "新分頁下載", "system": "web",
        "start": {"system": "web", "url": "http://127.0.0.1/demo/list"},
        "steps": [
            {"id": "s1", "title": "開清單", "action": "open", "safe_point": True},
            {"id": "s2", "title": "對項目重複", "action": "loop", "loop": "elements",
             "item": "項目連結", "pick": "all",
             "anchor": {"url": "http://127.0.0.1/demo/list", "marker": "項目連結"},
             "steps": [
                 {"id": "s3", "title": "開內頁", "action": "click", "element": "@item"},
                 {"id": "s4", "title": "下載", "action": "download", "element": "下載",
                  "args": {"filename": "doc.csv"}},
             ]},
        ],
    })
    h = Harness(tmp_path, flows=[flow], driver=drv, dictionary=_el_dict())
    h.run("el-pop")
    assert h.end() == "done"
    assert ("back",) not in drv.calls
    assert not any(c[0] == "reset" for c in drv.calls)
    assert drv.calls.count(("close_popup",)) == 3
    assert drv.screen_at_close == "list" and drv.openers_at_close == []


def test_build_elements_loop_end_uses_close_popup(tmp_path):
    """0.3.1 §2.4：建立精靈結束元素迴圈時，先試 close_popup()；命中錨點就不再呼叫 back()。"""
    class PopupBuildDriver(fake.FakeDriver):
        def __init__(self):
            super().__init__()
            self.screens["query"].extend([
                _el("doc-1", "link", "文件1", (20, 300, 100, 20), role="link", text="文件1"),
                _el("doc-2", "link", "文件2", (20, 330, 100, 20), role="link", text="文件2"),
            ])

        def back(self):
            self._log("back")

    drv = PopupBuildDriver()
    h = Harness(tmp_path, dictionary={}, driver=drv)
    h.build()
    h.reply("取個名字", text="新分頁建立")
    h.reply("哪個系統", option="web")
    h.reply("網址", text="http://127.0.0.1/demo/02-list.html")
    h.reply("下一步", option="loop_elements")
    p = h.wait("請在畫面上點其中一個項目")
    drv.push_user("doc-1")
    h.reply("找得對嗎", changed_from=p.id, option="yes")
    h.reply("取個名字", text="文件")
    h.reply("執行時要怎麼選", option="all")
    h.reply("下一步", option="auto")
    h.reply("要我做什麼", option="click")
    h.reply("請在畫面上點", option="use_item")
    drv.popup_openers.append("query")
    drv.screen = "result"
    h.reply("沒做成", option="yes")
    h.reply("下一步", option="end_loop")
    h.reply("下一步", option="finish")
    h.reply("流程建好了", option="save")
    assert h.end() == "done"
    assert ("close_popup",) in drv.calls
    assert ("back",) not in drv.calls

