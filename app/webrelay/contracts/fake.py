"""測試用的假驅動、記憶體倉庫、假 Excel 輸出。只給測試與前端開發用，正式路徑不能引用這個檔案。

假驅動模擬一個「查詢 → 結果表 → 下載」的小系統，和示範網站（第 3 部分）同一套畫面：

    query   欄位「客戶」（id=customer）、「日期起」（id=date_from）、按鈕「執行」（id=run）
    result  表格「結果」（id=result），按鈕「匯出」（id=export），按鈕「返回」（id=back）

改版模擬：rename("export", "export-v2") 之後，用舊 id 找不到，但用標籤「匯出」找得到（confidence < 1，附 drift）。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .driver import (Ambiguous, Box, Capabilities, Match, NotFound, ScannedElement, Table, Unsupported,
                     UserAction)
from .messages import Answer
from .model import Context, Cues, Element, Flow, ITEM, Output, PendingUpdate, RunRecord, Start
from .ports import ClearPlan


def _el(ref, kind, label, box, editable=False, **cues) -> ScannedElement:
    return ScannedElement(ref=ref, kind=kind, label=label, box=box, editable=editable,
                          cues=Cues(id=ref, label=label, **cues), value="" if editable else None)


def demo_screens() -> dict[str, list[ScannedElement]]:
    return {
        "query": [
            _el("customer", "field", "客戶", (120, 160, 220, 30), editable=True, role="textbox"),
            _el("date_from", "field", "日期起", (120, 200, 220, 30), editable=True, role="textbox"),
            _el("run", "button", "執行", (120, 250, 90, 30), role="button", text="執行"),
        ],
        "result": [
            _el("result", "table", "結果", (100, 150, 700, 400), role="table"),
            _el("export", "button", "匯出", (700, 110, 90, 30), role="button", text="匯出"),
            _el("back", "button", "返回", (100, 110, 90, 30), role="button", text="返回"),
        ],
    }


DEMO_TABLE = Table(columns=["訂單", "客戶", "金額"],
                   rows=[["1001", "C001", "1200"], ["1002", "C001", "800"], ["1003", "C001", "50"]],
                   total_rows=3)


@dataclass
class FakeDriver:
    """依畫面切換的假驅動。所有操作記在 calls，方便測試檢查。"""
    system: str = "web"
    screens: dict[str, list[ScannedElement]] = field(default_factory=demo_screens)
    screen: str = "closed"
    table: Table = field(default_factory=lambda: copy.deepcopy(DEMO_TABLE))
    user_queue: list[UserAction | None] = field(default_factory=list)
    calls: list[tuple] = field(default_factory=list)
    fail_on: dict[str, Exception] = field(default_factory=dict)  # 動作名稱或 ref → 要丟的例外
    window: Box = (0, 0, 1200, 900)
    history: list[str] = field(default_factory=list)   # back() 回到的畫面
    popup_openers: list[str] = field(default_factory=list)  # close_popup() 回到的原分頁畫面
    watching: bool | None = None
    visible_rows: int = 3          # table_slot：可見的列數
    table_offset: int = 0          # scroll_table 捲過的列數

    # 測試輔助
    def rename(self, old: str, new: str) -> None:
        """模擬改版：元素 id 變了，標籤沒變。"""
        for elements in self.screens.values():
            for el in elements:
                if el.ref == old:
                    el.ref = new
                    el.cues.id = new

    def push_user(self, ref: str | None, kind: str = "click", value: str | None = None,
                  *, intercepted: bool = False, before: str | None = None) -> None:
        """排一個使用者操作給 watch_user；ref=None 代表逾時。"""
        if ref is None:
            self.user_queue.append(None)
            return
        el = self._find_ref(ref, any_screen=True)
        self.user_queue.append(UserAction(kind=kind, element=copy.deepcopy(el), value=value,
                                          intercepted=intercepted, before=before))

    # Driver
    def capabilities(self) -> Capabilities:
        return Capabilities(system=self.system, specials=["fake_special"])

    def _log(self, *call):
        self.calls.append(call)
        name = call[0]
        for key in (name, *(str(c) for c in call[1:2])):
            if key in self.fail_on:
                raise self.fail_on.pop(key)

    def open(self, start: Start, timeout: float = 30) -> None:
        self._log("open", start.url or start.tcode)
        self.screen = "query"

    def reset(self, start: Start, timeout: float = 30) -> None:
        self._log("reset", start.url or start.tcode)
        self.screen = "query"
        for el in self.screens["query"]:
            if el.editable:
                el.value = ""

    def close(self) -> None:
        self.calls.append(("close",))
        self.screen = "closed"

    def wait_ready(self, timeout: float = 30) -> None:
        self._log("wait_ready")

    def scan(self, window: str | None = None) -> list[ScannedElement]:
        self._log("scan")
        return copy.deepcopy(self.screens.get(self.screen, []))

    def _find_ref(self, ref: str, any_screen: bool = False) -> ScannedElement:
        pools = self.screens.values() if any_screen else [self.screens.get(self.screen, [])]
        for elements in pools:
            for el in elements:
                if el.ref == ref:
                    return el
        raise NotFound("畫面上找不到這個元素")

    def locate(self, cues: Cues, context: Context | None = None, timeout: float = 10) -> Match:
        self._log("locate", cues.id or cues.label)
        elements = self.screens.get(self.screen, [])
        if cues.id:
            hits = [e for e in elements if e.cues.id == cues.id]
            if hits:
                return Match(element=copy.deepcopy(hits[0]), used="id")
        for attr, used in (("label", "label"), ("text", "text")):
            want = getattr(cues, attr)
            if not want:
                continue
            hits = [e for e in elements if getattr(e.cues, attr) == want]
            if len(hits) > 1:
                raise Ambiguous("找到不只一個", [copy.deepcopy(h) for h in hits])
            if hits:
                found = copy.deepcopy(hits[0])
                drift = found.cues if cues.id and cues.id != found.cues.id else None
                return Match(element=found, used=used, confidence=0.8, drift=drift)
        raise NotFound("依線索找不到元素")

    def highlight(self, ref: str, on: bool = True) -> None:
        self._log("highlight", ref, on)

    def input(self, ref: str, value: str) -> None:
        self._log("input", ref, value)
        self._find_ref(ref).value = value

    def click(self, ref: str) -> None:
        self._log("click", ref)
        self._find_ref(ref)
        if self.screen == "query" and ref == "run":
            self.screen = "result"
        elif self.screen == "result" and ref == "back":
            self.screen = "query"

    def key(self, name: str) -> None:
        self._log("key", name)
        if name in ("Enter", "F8") and self.screen == "query":
            self.screen = "result"

    def read(self, ref: str) -> str:
        self._log("read", ref)
        el = self._find_ref(ref)
        if el.kind == "table":
            return str(len(self.table.rows))
        return el.value or el.label

    def read_table(self, ref: str, columns: list[str] | None = None, max_rows: int = 100_000) -> Table:
        self._log("read_table", ref)
        self._find_ref(ref)
        if not columns:
            return copy.deepcopy(self.table)
        index = [self.table.columns.index(c) for c in columns]
        return Table(columns=list(columns), rows=[[r[i] for i in index] for r in self.table.rows],
                     total_rows=self.table.total_rows)

    def download(self, ref: str, folder: Path, filename: str, timeout: float = 120) -> Path:
        self._log("download", ref, filename)
        self._find_ref(ref)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / filename
        lines = [",".join(self.table.columns)] + [",".join(r) for r in self.table.rows]
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def watch_user(self, timeout: float = 300) -> UserAction | None:
        self._log("watch_user")
        return self.user_queue.pop(0) if self.user_queue else None

    def start_watch(self, intercept: bool = False) -> None:
        self.calls.append(("start_watch", intercept))
        self.watching = intercept

    def stop_watch(self) -> None:
        self.calls.append(("stop_watch",))
        self.watching = None

    def similar(self, ref: str) -> list[ScannedElement]:
        """同一個畫面上，kind 相同、ref 有相同字首（例如 pdf-1、pdf-2）的元素。"""
        self._log("similar", ref)
        el = self._find_ref(ref)
        stem = ref.rstrip("0123456789")
        return [copy.deepcopy(e) for e in self.screens.get(self.screen, [])
                if e.kind == el.kind and e.ref.rstrip("0123456789") == stem]

    def back(self) -> None:
        self._log("back")
        if self.history:
            self.screen = self.history.pop()

    def close_popup(self) -> bool:
        self._log("close_popup")
        if self.popup_openers:
            self.screen = self.popup_openers.pop()
            return True
        return False

    def page_signature(self) -> dict:
        return {"url": f"http://127.0.0.1/demo/{self.screen}", "title": self.screen}

    def table_slot(self, cues: Cues, row: int) -> ScannedElement | None:
        self._log("table_slot", cues.id, row)
        if row >= self.visible_rows:
            return None
        base = self._find_ref(cues.id) if cues.id else None
        if base is None:
            return None
        slot = copy.deepcopy(base)
        slot.ref = f"{base.ref}#{row + self.table_offset}"
        return slot

    def scroll_table(self, cues: Cues, rows: int) -> None:
        self._log("scroll_table", cues.id, rows)
        self.table_offset += rows

    def screen_box(self, ref: str) -> Box | None:
        try:
            return self._find_ref(ref).box
        except NotFound:
            return None

    def window_box(self) -> Box | None:
        return self.window

    def move_window(self, box: Box) -> None:
        self.calls.append(("move_window", box))
        self.window = box

    def screenshot(self, path: Path) -> Path:
        self.calls.append(("screenshot", path.name))
        path.parent.mkdir(parents=True, exist_ok=True)
        # 1x1 透明 PNG
        path.write_bytes(bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
            "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
        return path

    def special(self, name: str, **args: Any) -> Any:
        self._log("special", name)
        if name != "fake_special":
            raise Unsupported("這個驅動不支援這個動作")
        return {"ok": True, **args}


def demo_dictionary() -> dict[str, Element]:
    def el(ref, kind, label, **cues):
        return Element(system="web", kind=kind, cues=Cues(id=ref, label=label, **cues),
                       context=Context(url="http://127.0.0.1/demo/*"))
    return {
        "客戶": el("customer", "field", "客戶", role="textbox"),
        "日期起": el("date_from", "field", "日期起", role="textbox"),
        "執行": el("run", "button", "執行", role="button", text="執行"),
        "結果表": el("result", "table", "結果", role="table"),
        "匯出": el("export", "button", "匯出", role="button", text="匯出"),
    }


class MemoryStore:
    """FlowStore 的記憶體版本，給引擎測試用。"""

    def __init__(self, flows: list[Flow] | None = None, dictionary: dict[str, Element] | None = None):
        self.flows = {f.id: f for f in flows or []}
        self.elements = dict(dictionary if dictionary is not None else demo_dictionary())
        self.updates: list[PendingUpdate] = []
        self.records: list[RunRecord] = []

    def list_flows(self):
        return list(self.flows.values())

    def get_flow(self, flow_id):
        return copy.deepcopy(self.flows[flow_id])

    def save_flow(self, flow):
        flow.updated_at = datetime.now().isoformat(timespec="seconds")
        self.flows[flow.id] = copy.deepcopy(flow)
        return flow

    def delete_flow(self, flow_id):
        self.flows.pop(flow_id, None)

    def dictionary(self):
        return copy.deepcopy(self.elements)

    def save_element(self, name, element):
        self.elements[name] = copy.deepcopy(element)

    def pending(self):
        return [u for u in self.updates if u.status == "pending"]

    def propose(self, element, new, flow, step):
        old = self.elements[element].cues if element in self.elements else None
        update = PendingUpdate(id=f"u{len(self.updates) + 1}", element=element, old=old, new=new,
                               flow=flow, step=step, created_at=datetime.now().isoformat(timespec="seconds"))
        self.updates.append(update)
        return update

    def decide(self, update_id, approve):
        for u in self.updates:
            if u.id == update_id:
                u.status = "approved" if approve else "rejected"
                if approve and u.element in self.elements:
                    self.elements[u.element].cues = u.new
                return
        raise KeyError(update_id)

    def usage(self):
        out: dict[str, list[str]] = {}

        def walk(flow_id, steps):
            for s in steps:
                names = [s.element, s.item,
                         s.anchor.marker if s.anchor else None,
                         s.table.button if s.table else None]
                if s.check is not None:
                    names += [r.element for r in s.check.rules] + list(s.check.show)
                for name in names:
                    if name and name != ITEM:
                        out.setdefault(name, []).append(flow_id)
                walk(flow_id, s.steps)
        for f in self.flows.values():
            walk(f.id, f.steps)
        return {k: sorted(set(v)) for k, v in out.items()}

    def runs(self, flow_id=None, limit=20):
        rows = [r for r in self.records if flow_id in (None, r.flow)]
        return rows[-limit:][::-1]

    def save_run(self, record):
        self.records = [r for r in self.records if r.id != record.id] + [copy.deepcopy(record)]


class FakeOutput:
    """ExcelOutput 的假版本：寫 CSV 代替 xlsx，開著的活頁簿用 dict 模擬。"""

    def __init__(self):
        self.books: dict[str, dict[str, list[list[str]]]] = {"追蹤表.xlsx": {"Sheet1": [["訂單", "客戶", "金額"]]}}
        self.calls: list[tuple] = []

    def write_new(self, table, output: Output, folder: Path, variables: dict[str, str]) -> Path:
        name = (output.filename or "output.xlsx").replace("{date}", "20261216")
        for k, v in variables.items():
            name = name.replace("{" + k + "}", v)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text("\n".join(",".join(r) for r in [table.columns, *table.rows]), encoding="utf-8")
        self.calls.append(("write_new", path.name))
        return path

    def open_workbooks(self):
        return list(self.books)

    def plan_clear(self, output: Output) -> ClearPlan:
        sheet = self.books[output.workbook][output.sheet or "Sheet1"]
        return ClearPlan(workbook=output.workbook, sheet=output.sheet or "Sheet1",
                         range=f"A1:C{len(sheet)}" if sheet else None, rows=len(sheet))

    def write_open(self, table, output: Output) -> str:
        if output.workbook not in self.books:
            raise LookupError("找不到這個活頁簿")
        sheet = self.books[output.workbook].setdefault(output.sheet or "Sheet1", [])
        if output.write == "clear":
            sheet.clear()
        start = len(sheet) + 1
        if output.header and not sheet:
            sheet.append(list(table.columns))
        sheet.extend(list(r) for r in table.rows)
        self.calls.append(("write_open", output.workbook, output.write))
        return f"A{start}:C{len(sheet)}"


def demo_flow() -> Flow:
    """示範流程：查某客戶的訂單、檢查筆數、匯出。"""
    return Flow.from_dict({
        "id": "demo-orders", "name": "示範：查客戶訂單", "system": "web",
        "start": {"system": "web", "url": "http://127.0.0.1/demo/query"},
        "variables": [{"name": "客戶", "label": "客戶編號", "default": "C001", "pattern": "^C\\d{3}$"}],
        "steps": [
            {"id": "s1", "title": "開啟查詢頁", "action": "open", "safe_point": True},
            {"id": "s2", "title": "輸入客戶", "action": "input", "element": "客戶",
             "value": {"kind": "var", "name": "客戶"}},
            {"id": "s3", "title": "按執行", "action": "click", "element": "執行",
             "check": {"rules": [{"kind": "count", "element": "結果表", "op": ">=", "value": "1",
                                  "label": "至少一筆"}], "show": ["結果表"]}},
            {"id": "s4", "title": "複製結果到 Excel", "action": "copy_table", "element": "結果表",
             "output": {"kind": "new_file", "filename": "訂單_{客戶}_{date}.xlsx"}},
            {"id": "s5", "title": "匯出", "action": "download", "element": "匯出", "args": {"filename": "export.csv"}},
        ],
    })


def answer(message_id: str, option: str | None = None, **values) -> Answer:
    """測試輔助：快速組一個回答。text= 給 text 類訊息。"""
    text = values.pop("text", None)
    return Answer(message=message_id, option=option, text=text, values=values)


class FakeBatchDriver:
    """BatchDriver 的測試假實作（支援注入失敗、429/503、登入過期、0 列改版與 AJAX 延遲）。"""

    def __init__(self, rows: list[dict[str, str]] | None = None, *,
                 detail_values: dict[str, dict[str, str]] | None = None,
                 fail_keys: set[str] | None = None,
                 flaky_429: dict[str, int] | None = None,
                 login_on_call: int | None = None,
                 empty_once: bool = False):
        self.rows = list(rows or [])
        self.detail_values = dict(detail_values or {})
        self.fail_keys = set(fail_keys or set())
        self.flaky_429 = dict(flaky_429 or {})
        self.login_on_call = login_on_call
        self.empty_once = empty_once
        self.calls: list[tuple] = []
        self._login_calls = 0
        self._need_login = False
        self._fetch_counts: dict[str, int] = {}
        self._closed = False

    def open_url(self, url: str, timeout: float = 30) -> None:
        self.calls.append(("open_url", url))
        self._login_calls += 1
        if self.login_on_call is not None and self._login_calls == self.login_on_call:
            self._need_login = True

    def page_step(self, step, *, item=None, targets=None, note=None):
        self.calls.append(("page_step", step.kind, step.css, step.value))
        return step.then or "none"

    def collect_detail(self, spec, *, item=None, on_timeout=None):
        yield from self.collect(spec)

    def collect(self, spec):
        from .batch import CollectedBatch

        self.calls.append(("collect", spec.row))
        if self.empty_once:
            self.empty_once = False
            yield CollectedBatch(rows=[], page=1)
            return
        yield CollectedBatch(rows=list(self.rows), page=1)

    def infer_row(self, examples):
        from .batch import InferredList

        return InferredList(row="tr", fields={}, count=len(self.rows), sample_rows=self.rows[:3])

    def open_item(self, item, action, *, direct_url=None, timeout=30) -> str:
        self.calls.append(("open_item", item.key))
        self._login_calls += 1
        if self.login_on_call is not None and self._login_calls == self.login_on_call:
            self._need_login = True
        if item.key in self.fail_keys:
            raise RuntimeError("boom")
        return action.then if action.then in ("same", "tab") else "tab"

    def close_item(self, then: str) -> None:
        self.calls.append(("close_item", then))

    def read_fields(self, fields, *, on_detail=False, item=None, timeout=10) -> dict[str, str]:
        key = item.key if item else ""
        self.calls.append(("read_fields", key))
        if key in self.fail_keys:
            raise RuntimeError("read failed")
        if key in self.detail_values:
            return dict(self.detail_values[key])
        return {k: f"val-{key}" for k in fields}

    def download_item(self, action, folder: Path, filename: str, *, on_detail=False, item=None, timeout=120, attachment=None,
                      name_resolver=None) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        resolved = name_resolver("fake-doc.pdf") if name_resolver is not None else filename
        path = folder / (resolved if "." in resolved else f"{resolved}.pdf")
        path.write_bytes(b"%PDF-1.4 fake " + (item.key if item else "").encode())
        self.calls.append(("download_item", path.name))
        return path

    def fetch_url(self, url: str, dest: Path, *, timeout=60, expect_non_html=True):
        from .batch import FetchResult

        self.calls.append(("fetch_url", url))
        if any(fk in url for fk in self.fail_keys):
            return FetchResult(ok=False, status=500, error="HTTP 500")
        if url in self.flaky_429:
            seen = self._fetch_counts.get(url, 0) + 1
            self._fetch_counts[url] = seen
            if seen <= self.flaky_429[url]:
                return FetchResult(ok=False, status=429, retry_after=1.0, error="HTTP 429")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"%PDF-1.4 fake-bytes " + url.encode())
        return FetchResult(ok=True, status=200, content_type="application/pdf",
                           suggested_filename=Path(url).name or "doc.pdf", size=19, path=dest)

    def rank_items(self, yes, no=None, *, frame=None):
        return []

    def opened_address(self):
        return None

    def page_snapshot(self, frame=None):
        return {"text": '{"tree": {}}', "page": "https://example.com/list", "shape": "body"}

    def list_snapshot(self, spec):
        from .batch import ListSnapshot

        return ListSnapshot(keys=[r.get("id", "") for r in self.rows], text_hash=str(len(self.rows)))

    def wait_list_change(self, spec, previous, *, quiet_ms=300, timeout_s=5.0) -> bool:
        return self.list_snapshot(spec).keys != previous.keys

    def login_needed(self) -> bool:
        return self._need_login

    def wait_for_login(self, url=None, timeout=30) -> None:
        self._need_login = False
        self.calls.append(("wait_for_login", url))

    def close(self) -> None:
        self._closed = True

