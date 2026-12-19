"""前端開發與畫面測試用的假伺服器（第 6 部分）。

    python scripts/dev_mock.py              # http://127.0.0.1:8766
    python scripts/dev_mock.py --port 9000 --delay 0.1

照 docs/contracts.md 第 6 節提供 API，回假資料：流程清單、元素字典（含一筆待審核更新）、執行前表單、
貼上解析（真的解析 TSV 並檢查格式）、session 與 SSE（重播 contracts/fixtures 的事件序列，回答會記錄並推進到下一則
等回答的訊息）、截圖（一張小 PNG）、外殼資訊（available=false）。頁面與 /web/ 直接用真正的 app/webrelay/web。
回應加上和 server.py 相同的 CSP，確保畫面在嚴格 CSP 下能跑。只綁 127.0.0.1。

只引用 contracts（含 fake 與 fixtures），不引用其他部分。畫面測試（tests/ui）在背景執行緒啟動 make_app()。
"""
from __future__ import annotations

import argparse
import copy
import json
import queue
import re
import struct
import sys
import threading
import time
import zlib
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "app") not in sys.path:
    sys.path.insert(0, str(ROOT / "app"))

from flask import Flask, Response, jsonify, request, send_from_directory  # noqa: E402

from webrelay.contracts.fake import demo_dictionary, demo_flow  # noqa: E402
from webrelay.contracts.model import Cues, Element, Flow, ITEM, PendingUpdate  # noqa: E402

WEB = ROOT / "app" / "webrelay" / "web"
FIXTURES = ROOT / "app" / "webrelay" / "contracts" / "fixtures"
# 和 app/webrelay/server.py 的 CSP 相同（tests/test_dev_mock.py 會比對）
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
NEEDS_ANSWER = {"choices", "multi", "text", "form", "point", "confirm", "error"}
PING_SECONDS = 5


# ---------- 假資料 ----------

def _now(days: int = 0, hour: int = 17, minute: int = 30) -> str:
    day = datetime.now() + timedelta(days=days)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat(timespec="seconds")


def _load_jsonl(name: str) -> list[dict]:
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def demo_flows() -> dict[str, Flow]:
    orders = Flow.from_dict(json.loads((FIXTURES / "flow.json").read_text(encoding="utf-8")))
    orders.updated_at, orders.updated_by = _now(-1, 15, 12), "王小明"
    sap = Flow.from_dict({
        "id": "sap-open-orders", "name": "SAP：未清訂單匯出", "system": "sap",
        "start": {"system": "sap", "connection": "PRD", "tcode": "VA05"},
        "variables": [{"name": "日期起", "label": "日期起", "type": "date", "default": "2026-12-01"},
                      {"name": "銷售組織", "label": "銷售組織", "type": "choice", "default": "TW01",
                       "options": ["TW01", "TW02", "HK01"]}],
        "sources": [{"name": "客戶清單", "kind": "paste"}],
        "steps": [
            {"id": "s1", "title": "進入 VA05", "action": "open", "safe_point": True},
            {"id": "s2", "title": "對每個客戶", "action": "loop", "over": "客戶清單", "steps": [
                {"id": "s3", "title": "輸入客戶", "action": "input", "element": "SAP客戶",
                 "value": {"kind": "column", "source": "客戶清單", "column": "客戶"}},
                {"id": "s4", "title": "按 F8 執行", "action": "key", "args": {"key": "F8"},
                 "check": {"rules": [{"kind": "count", "element": "SAP結果", "op": ">=", "value": "1", "label": "至少一筆"}]}},
                {"id": "s5", "title": "匯出 Excel", "action": "special", "element": "SAP結果", "args": {"name": "alv_export"}},
            ]},
            {"id": "s6", "title": "確認合計後存檔", "action": "manual", "mode": "manual", "text": "確認合計後按儲存",
             "saves_data": True},
        ],
        "updated_at": _now(-3, 10, 5), "updated_by": "陳怡君",
    })
    monthly = demo_flow()
    monthly.id, monthly.name = "monthly-report", "網頁：月報下載"
    monthly.updated_at, monthly.updated_by = _now(-8, 9, 40), "王小明"
    return {f.id: f for f in (orders, sap, monthly)}


def demo_elements() -> dict[str, Element]:
    data = json.loads((FIXTURES / "dictionary.json").read_text(encoding="utf-8"))
    elements = {name: Element.from_dict(item) for name, item in data.items()}
    elements["SAP客戶"] = Element.from_dict({"system": "sap", "kind": "field", "cues": {
        "id": "wnd[0]/usr/ctxtVBCOM-KUNNR", "label": "售達方", "type": "GuiCTextField"}, "context": {"tcode": "VA05"}})
    elements["SAP結果"] = Element.from_dict({"system": "sap", "kind": "table", "cues": {
        "id": "wnd[0]/usr/cntlGRID1/shellcont/shell", "type": "GuiShell"}, "context": {"tcode": "VA05"}})
    return elements


LAST_RUNS = {
    "demo-orders": {"status": "done", "ended_at": _now(0, 17, 30)},
    "sap-open-orders": {"status": "failed", "ended_at": _now(-1, 11, 8)},
}

V05_SAMPLE_YAML = """webrelay: 1
id: k3v9q2m7x4pd
description: 每週下載課程講義
system: web
start: {url: "https://example.com/course/101"}
items:
  from: page
  row: "table#files tbody tr"
  fields:
    名稱: {css: "td:nth-of-type(2) a"}
    日期: {css: "td:nth-of-type(3)", type: date}
    連結: {css: "td:nth-of-type(2) a", attr: href}
  more: {next: "a.next", max_pages: 50}
  key: [連結]
pick:
  mode: rules
  match: all
  where:
    - {field: 名稱, op: starts_with, value: A}
    - {field: 日期, op: within, value: 3 months}
  only_new: {retry_failed: true}
each:
  - open: {field: 連結, then: tab}
  - read:
      金額: {css: "#total", clean: [{after: "NT$"}, digits], type: number}
  - download: {css: "a.pdf", filename: "{原檔名}_{日期時間}", then: download}
output:
  table: {file: "課程檔案_{日期}.xlsx", columns: [名稱, 日期, 金額], template: null}
run: {trial: 3, stop_after_failures: 3, delay_ms: 0}
"""

V05_FLOWS = [
    {
        "id": "k3v9q2m7x4pd", "name": "課程檔案", "group": "", "kind": "collect", "system": "web",
        "steps": 3, "description": "每週下載 A 開頭且 3 個月內的課程講義",
        "broken": False, "error": None, "problems": [], "draft": False, "has_draft": True,
        "updated_at": _now(0, 16, 4), "updated_by": None,
        "last_run": {"status": "done", "ended_at": _now(0, 16, 4)},
    },
    {
        "id": "f8m2c4p9q1xw", "name": "各部門報表", "group": "財務", "kind": "collect", "system": "web",
        "steps": 2, "description": "每月彙整部門費用表與明細金額",
        "broken": False, "error": None, "problems": [], "draft": False,
        "updated_at": _now(-2, 14, 20), "updated_by": None,
        "last_run": {"status": "done", "ended_at": _now(-2, 14, 20)},
    },
    {
        "id": "d4r7t2n8b5yk", "name": "廠商清單（未完成）", "group": "財務", "kind": "collect", "system": "web",
        "steps": 1, "description": "尚未試做的草稿",
        "broken": False, "error": None, "problems": [], "draft": True,
        "updated_at": _now(0, 11, 15), "updated_by": None, "last_run": None,
    },
    {
        "id": "b1x9k3v7m2zq", "name": "公告附檔備份", "group": "行政", "kind": "collect", "system": "web",
        "steps": 0, "description": None,
        "broken": True, "error": "這個流程檔有問題",
        "problems": [
            {"path": "start.url", "line": 4, "message": "網址必須是 http:// 或 https:// 開頭"},
            {"path": "each[0].download.filename", "line": 12, "message": "不認得的變數 {未知欄}"},
        ],
        "draft": False, "updated_at": _now(-5, 9, 30), "updated_by": None, "last_run": None,
    },
]


def _png(width: int, height: int) -> bytes:
    """畫一張像瀏覽器畫面的小圖（工具列、側邊、幾列表格），當作出錯截圖。"""
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            if y < 28:
                color = (232, 232, 235)
            elif x < 120:
                color = (246, 245, 244)
            elif 150 <= x <= width - 30 and 60 <= y <= 84:
                color = (59, 130, 246) if x < 230 else (255, 255, 255)
            elif 150 <= x <= width - 30 and 100 <= y < height - 30 and (y - 100) % 24 < 1:
                color = (225, 225, 228)
            elif width - 120 <= x <= width - 40 and 34 <= y <= 52:
                color = (239, 68, 68)
            else:
                color = (255, 255, 255)
            row.extend(color)
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
            + chunk(b"IEND", b""))


SCREENSHOT = _png(480, 300)


# ---------- 推導與驗證（真正的版本在第 1 部分 model/；這裡只做 contracts-only 版本） ----------

def _value_text(value) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    text = {"fixed": value.value, "var": f"{{{value.name}}}", "column": f"{value.source}.{value.column}",
            "saved": value.name, "item": "目前項目文字"}.get(value.kind)
    return text, value.kind


def chart_of(flow: Flow) -> dict:
    nodes, edges = [], []

    def walk(steps, depth):
        for step in steps:
            badges = []
            if step.value and step.value.kind in ("var", "column", "item"):
                badges.append("var")
            if step.action == "loop":
                badges.append("loop")
            if step.check:
                badges.append("check")
            if step.safe_point:
                badges.append("safe")
            if step.saves_data:
                badges.append("saves")
            if step.mode == "manual":
                badges.append("manual")
            text, kind = _value_text(step.value)
            if step.action == "loop":
                text = step.item if step.loop == "elements" else step.over
            nodes.append({"id": step.id, "title": step.title, "system": step.system or flow.system,
                          "action": step.action, "mode": step.mode, "element": step.element, "value": text,
                          "value_kind": kind, "badges": badges, "depth": depth})
            if step.steps:
                walk(step.steps, depth + 1)
                edge = {"from": step.steps[-1].id, "to": step.steps[0].id, "kind": "loop"}
                if step.loop == "elements":
                    edge["label"] = f"對「{step.item or ''}」同一排每個項目重複"
                edges.append(edge)
    walk(flow.steps, 0)
    for a, b in zip(nodes, nodes[1:]):
        edges.append({"from": a["id"], "to": b["id"], "kind": "next"})
    return {"nodes": [{k: v for k, v in n.items() if v not in (None, [], "")} | {"depth": n["depth"]} for n in nodes],
            "edges": edges}


def _validate_mock_flow(flow_id: str, body, elements: dict[str, Element]) -> tuple[Flow | None, list[dict]]:
    try:
        flow = Flow.from_dict(body)
    except Exception:
        return None, [{"step": None, "message": "流程格式不正確"}]
    problems: list[dict] = []

    def add(msg: str, step: str | None = None) -> None:
        problems.append({"step": step, "message": msg})

    if flow.id != flow_id:
        add("流程代號不一致")
    if not (flow.name or "").strip():
        add("流程要有名稱")
    var_names: set[str] = set()
    for i, var in enumerate(flow.variables, 1):
        if not var.name or "{" in var.name or "}" in var.name:
            add(f"第 {i} 個變數的名稱不能空白，也不能有 {{ 或 }}")
            continue
        if var.name in var_names:
            add(f"變數「{var.name}」重複了")
        var_names.add(var.name)
        if var.type == "choice" and not var.options:
            add(f"變數「{var.name}」是下拉選單，要有選項")
        if var.pattern:
            try:
                re.compile(var.pattern)
            except re.error:
                add(f"變數「{var.name}」的格式（正規表示式）寫法不對")

    sources = {s.name: s.kind for s in flow.sources if s.name}
    seen_ids: set[str] = set()

    def check_steps(steps, loop_ctx=None):
        for s in steps:
            if not s.id:
                add("有步驟沒有代號")
            elif s.id in seen_ids:
                add(f"步驟代號 {s.id} 重複了", s.id)
            seen_ids.add(s.id)
            if s.element == ITEM and (loop_ctx is None or loop_ctx[0] != "elements"):
                add(f"步驟 {s.id}：「目前這一個項目」只能用在元素迴圈裡", s.id)
            elif s.element and s.element != ITEM and s.element not in elements:
                add(f"步驟 {s.id}：元素「{s.element}」不在元素字典裡", s.id)
            if s.action in ("input", "click", "read", "download", "copy_table") and not s.element:
                add(f"步驟 {s.id}：這個動作要指定元素", s.id)
            if s.action == "input" and s.value:
                if s.value.kind == "var" and (not s.value.name or s.value.name not in var_names):
                    add(f"步驟 {s.id}：變數不存在", s.id)
                elif s.value.kind == "item" and (loop_ctx is None or loop_ctx[0] != "elements"):
                    add(f"步驟 {s.id}：「項目的文字」只能用在元素迴圈裡", s.id)
            args = s.args or {}
            if args.get("timeout") is not None:
                v = args["timeout"]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                    add(f"步驟 {s.id}：等待逾時要填大於 0 的數字", s.id)
            if args.get("retries") is not None:
                v = args["retries"]
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    add(f"步驟 {s.id}：重試次數要填 0 以上的整數", s.id)
            if args.get("min_confidence") is not None:
                v = args["min_confidence"]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or v > 1:
                    add(f"步驟 {s.id}：最低信心要在 0 到 1 之間", s.id)
            if s.action == "loop":
                if loop_ctx is not None:
                    add(f"步驟 {s.id}：迴圈裡不能再放迴圈", s.id)
                if not s.steps:
                    add(f"步驟 {s.id}：迴圈裡沒有步驟", s.id)
                if s.loop == "elements":
                    if not s.item or s.item not in elements:
                        add(f"步驟 {s.id}：元素迴圈要指定代表項目", s.id)
                    check_steps(s.steps, ("elements", s.item or ""))
                else:
                    if not s.over or s.over not in sources:
                        add(f"步驟 {s.id}：迴圈要指定資料來源", s.id)
                    check_steps(s.steps, ("rows", s.over or ""))
            elif s.steps:
                add(f"步驟 {s.id}：只有迴圈可以包含步驟", s.id)

    check_steps(flow.steps)
    return flow, problems


def form_of(flow: Flow) -> dict:
    fields = []
    for var in flow.variables:
        hint = f"例如 {var.default}" if var.pattern and var.default else var.hint
        field = {"name": var.name, "label": var.label or var.name, "type": var.type, "value": var.default,
                 "options": var.options, "required": var.required, "pattern": var.pattern, "hint": hint}
        fields.append({k: v for k, v in field.items() if v not in (None, [])})
    columns = [v.name for v in flow.variables] if flow.system == "web" else ["客戶"]
    return {"fields": fields, "paste": {"source": "清單", "columns": columns}}


def parse_paste(flow: Flow, text: str) -> dict:
    lines = [line.rstrip("\r") for line in text.split("\n")]
    lines = [line for line in lines if line.strip()]
    if not lines:
        return {"columns": [], "rows": [], "errors": [{"row": 1, "message": "沒有貼上任何內容"}]}
    columns = [c.strip() for c in lines[0].split("\t")]
    variables = {v.name: v for v in flow.variables}
    rows, errors = [], []
    for number, line in enumerate(lines[1:], start=1):
        cells = line.split("\t")
        row = {col: (cells[i].strip() if i < len(cells) else "") for i, col in enumerate(columns)}
        rows.append(row)
        for col, value in row.items():
            var = variables.get(col)
            if not var:
                continue
            if not value and var.required:
                errors.append({"row": number, "column": col, "message": "這一格必填"})
            elif value and var.pattern and not re.fullmatch(var.pattern, value):
                example = f"，例如 {var.default}" if var.default else ""
                errors.append({"row": number, "column": col, "message": f"格式不對{example}"})
    if not rows:
        errors.append({"row": 1, "message": "只有標題列，沒有資料"})
    return {"columns": columns, "rows": rows, "errors": errors}


# ---------- session：照腳本重播事件 ----------

def build_script() -> list[dict]:
    events = _load_jsonl("events-build.jsonl")
    out = []
    for event in events:
        out.append(event)
        if event["event"] == "toast":  # 記下「客戶」之後，步驟多一步（讓步驟與流程圖看得到變化）
            out.append({"event": "steps", "data": [
                {"id": "s1", "title": "開啟查詢頁", "system": "web", "action": "open", "mode": "auto",
                 "status": "done", "depth": 0, "badges": ["safe"]},
                {"id": "s2", "title": "輸入客戶", "system": "web", "action": "input", "mode": "auto",
                 "status": "done", "depth": 0, "badges": ["var"]}]})
    return out


def run_script(flow: Flow, rows: int, mode: str) -> list[dict]:
    events = _load_jsonl("events-run.jsonl")
    state = dict(events[0]["data"], flow=flow.id, flow_name=flow.name, mode=mode, rows=rows)
    events[0] = {"event": "state", "data": state}
    steps = copy.deepcopy(events[1]["data"])

    def with_status(**status):
        return [dict(s, status=status.get(s["id"], s["status"])) for s in steps]
    failed = dict(state, status="failed", current="s5", view="sidebar")
    error = next(e["data"] for e in _load_jsonl("events-build.jsonl") if isinstance(e["data"], dict) and e["data"].get("kind") == "error")
    return events + [
        {"event": "_wait", "data": {}},   # 覆蓋模式停一下（Mock.run_pause 秒，或 release()）再出錯
        {"event": "steps", "data": with_status(s2="done", s3="done", s4="done", s5="failed")},
        {"event": "marks", "data": []},
        {"event": "state", "data": failed},
        {"event": "view", "data": {"view": "sidebar"}},
        {"event": "message", "data": dict(error, id="m3")},
        {"event": "steps", "data": with_status(s2="done", s3="done", s4="done", s5="done")},
        {"event": "message", "data": {"id": "m5", "role": "relay", "kind": "done",
                                      "text": f"完成，{rows} 列都跑完了，產出 2 個檔案。",
                                      "payload": {"outputs": ["訂單_C001_20261216.xlsx", "export.csv"],
                                                  "rows": [{"row": i + 1, "status": "done"} for i in range(rows)]},
                                      "answered": False, "at": _now()}},
        {"event": "state", "data": dict(state, status="done", current=None)},
        {"event": "end", "data": {}},
    ]


class Session:
    def __init__(self, kind: str, script: list[dict]):
        self.kind = kind
        self.script = script
        self.state: dict = {}
        self.messages: dict[str, dict] = {}
        self.steps: list = []
        self.marks: list = []
        self.waiting: str | None = None
        self.ended = False
        self.user_seq = 100

    def snapshot(self) -> dict:
        return {"state": self.state, "messages": list(self.messages.values()), "steps": self.steps, "marks": self.marks}


class Mock:
    """假伺服器的全部狀態。測試直接讀 answers、controls 等欄位檢查前端送了什麼。"""

    def __init__(self, delay: float = 0.35, point_delay: float = 1.5, run_pause: float = 3.0):  # noqa: D107
        self.lock = threading.RLock()
        self.run_pause = run_pause
        self.held = threading.Event()
        self.clients: list[queue.Queue] = []
        self.reset(delay, point_delay)

    def reset(self, delay: float | None = None, point_delay: float | None = None) -> None:
        with self.lock:
            if delay is not None:
                self.delay = delay
            if point_delay is not None:
                self.point_delay = point_delay
            self.browser_settings = {"browser": {"mode": "dedicated", "channel": "msedge"},
                                     "installed": ["msedge", "chrome"], "connected": False,
                                     "recent_hosts": [], "first": True}
            self.tabs = []
            self.flows = demo_flows()
            self.elements = demo_elements()
            old = self.elements["匯出"].cues
            self.pending = [PendingUpdate(id="u1", element="匯出", old=old,
                                          new=Cues(id="export-v2", label="匯出", role="button", text="匯出"),
                                          flow="demo-orders", step="s5", created_at=_now(0, 16, 2),
                                          created_by="王小明")]
            self.session: Session | None = None
            self.answers: list[dict] = []
            self.controls: list[dict] = []
            self.decisions: list[tuple[str, bool]] = []
            self.opened_output = 0
            self.shell = {"available": False, "platform": "browser", "view": "sidebar", "clickthrough": False,
                          "scale": 1, "screen": [0, 0, 1440, 900], "work_area": [0, 0, 1440, 860],
                          "sidebar": [1040, 0, 400, 860], "escape": "window"}
            self.generation = getattr(self, "generation", 0) + 1
            self.held = threading.Event()

    def release(self) -> None:
        """讓停在 _wait 的執行腳本繼續（測試用）。"""
        self.held.set()

    # 事件
    def emit(self, name: str, data) -> None:
        with self.lock:
            session = self.session
            if session is not None:
                if name == "state":
                    session.state = data
                elif name == "message":
                    session.messages[data["id"]] = data
                elif name == "steps":
                    session.steps = data
                elif name == "marks":
                    session.marks = data
                elif name == "end":
                    session.ended = True
            line = f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            for client in list(self.clients):
                client.put(line)

    def start(self, kind: str, script: list[dict], **extra) -> Session:
        with self.lock:
            self.session = Session(kind, script)
            self.session.__dict__.update(extra)   # rows、mode、flow：給測試檢查
        self._continue(self.session)
        return self.session

    def _continue(self, session: Session) -> None:
        threading.Thread(target=self._play, args=(session, self.generation), daemon=True).start()

    def _play(self, session: Session, generation: int) -> None:
        while True:
            time.sleep(self.delay)
            if session.script and session.script[0]["event"] == "_wait":
                session.script.pop(0)
                self.held.wait(timeout=self.run_pause)
            with self.lock:
                if self.session is not session or self.generation != generation or session.ended or not session.script:
                    return
                event = session.script.pop(0)
                data = event["data"]
                if event["event"] == "message" and data.get("at"):
                    data = dict(data, at=datetime.now().isoformat(timespec="seconds"))  # 假資料的時間換成現在
                if event["event"] == "state" and session.state.get("view") and data.get("status") != "failed":
                    data = dict(data, view=session.state["view"])  # 保留使用者切的外觀；出錯時腳本切回側邊欄
                self.emit(event["event"], data)
                if (event["event"] == "message" and data.get("role") == "relay"
                        and data.get("kind") in NEEDS_ANSWER and not data.get("answered")):
                    session.waiting = data["id"]
                    if data["kind"] != "error":  # 出錯時狀態保持 failed
                        self.emit("state", dict(session.state, status="waiting"))
                    if data["kind"] == "point":
                        threading.Timer(self.point_delay, self._auto_point, args=(session, data["id"])).start()
                    return

    def _auto_point(self, session: Session, message_id: str) -> None:
        """假裝使用者在目標畫面上點了一下。"""
        with self.lock:
            if self.session is session and session.waiting == message_id:
                self._accept(session, {"message": message_id}, "（在畫面上點了「客戶」欄位）")

    def answer(self, body: dict) -> tuple[dict, int]:
        with self.lock:
            session = self.session
            if session is None or session.ended:
                return {"error": "目前沒有進行中的工作"}, 409
            message = session.messages.get(body.get("message", ""))
            if message is None or session.waiting != message["id"]:
                return {"error": "這則訊息已經回答過了"}, 400
            self.answers.append(body)
            if body.get("text") == "!拒絕":   # 模擬引擎拒絕不合法的回答：只補一則說明，原訊息照樣等待
                session.user_seq += 1
                self.emit("message", {"id": f"r{session.user_seq}", "role": "relay", "kind": "say",
                                      "text": "請輸入內容。", "answered": False,
                                      "at": datetime.now().isoformat(timespec="seconds")})
                return {"ok": True}, 200
            self._accept(session, body, self._describe(session, message, body))
        return {"ok": True}, 200

    def _accept(self, session: Session, body: dict, text: str) -> None:
        message = session.messages[body["message"]]
        session.waiting = None
        upcoming = session.script[0] if session.script else None
        if not (upcoming and upcoming["event"] == "message" and upcoming["data"]["id"] == message["id"]):
            self.emit("message", dict(message, answered=True))
            session.user_seq += 1
            self.emit("message", {"id": f"u{session.user_seq}", "role": "user", "kind": "say", "text": text,
                                  "answered": False, "at": datetime.now().isoformat(timespec="seconds")})
        self.emit("state", dict(session.state, status="running"))
        self._continue(session)

    @staticmethod
    def _describe(session: Session, message: dict, body: dict) -> str:
        if body.get("option") == "rerun_to":
            step = (body.get("values") or {}).get("step")
            title = next((s["title"] for s in session.steps if s["id"] == step), "")
            return f"重跑到「{title}」"
        if body.get("option"):
            return next((o["label"] for o in message.get("options", []) if o["id"] == body["option"]), "好")
        if body.get("text"):
            return body["text"]
        values = body.get("values") or {}
        if message["kind"] == "multi":
            opts = message.get("options") or (message.get("payload") or {}).get("items") or []
            labels = [o["label"] for o in opts if values.get(o["id"])]
            return "、".join(labels) or "都不要"
        labels = {f["name"]: f.get("label", f["name"]) for f in message.get("fields", [])}
        return "，".join(f"{labels.get(k, k)}：{v}" for k, v in values.items())

    def control(self, body: dict) -> tuple[dict, int]:
        action = body.get("action")
        with self.lock:
            self.controls.append(body)
            if action == "width":
                return {"ok": True}, 200
            session = self.session
            if session is None or session.ended:
                return {"error": "目前沒有進行中的工作"}, 409
            if action == "stop":
                session.script.clear()
                session.waiting = None
                self.emit("marks", [])
                self.emit("state", dict(session.state, status="stopped"))
                self.emit("end", {})
                return {"ok": True}, 200
            if action == "view" and body.get("view") in ("sidebar", "overlay"):
                self.shell["view"] = body["view"]
                self.emit("state", dict(session.state, view=body["view"]))
                return {"ok": True}, 200
        return {"error": "不支援這個操作"}, 400


# ---------- Flask ----------

def make_app(mock: Mock | None = None) -> Flask:
    mock = mock or Mock()
    app = Flask(__name__, static_folder=None)
    app.config["MOCK"] = mock

    def error(message: str, code: int = 400):
        return jsonify({"error": message}), code

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if response.mimetype == "text/html":
            response.headers["Content-Security-Policy"] = CSP
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return send_from_directory(WEB, "index.html")

    @app.get("/web/<path:name>")
    def web_file(name):
        return send_from_directory(WEB, name)

    @app.route("/api/settings", methods=["GET", "PUT"])
    def settings():
        if request.method == "PUT":
            body = request.get_json()
            if "browser" in body:
                mock.browser_settings.update(browser=body["browser"], connected=False)
                mock.tabs = []
            if body.get("recent_hosts") == []:
                mock.browser_settings["recent_hosts"] = []
        return jsonify(mock.browser_settings)

    @app.get("/api/tabs")
    def tabs():
        return jsonify(mock.tabs)

    @app.post("/api/browser/connect")
    def connect():
        if mock.browser_settings["browser"]["mode"] == "attached" and not request.get_json().get("consent"):
            return error("請確認授權")
        mock.tabs = [{"id": "tab1", "title": "示範查詢", "host": "example.test"}]
        mock.browser_settings.update(connected=True, first=False)
        return jsonify(mock.browser_settings)

    @app.post("/api/browser/clear")
    def clear_browser():
        if mock.session and not mock.session.ended:
            return error("流程進行中", 409)
        if not request.get_json().get("confirm"):
            return error("請先確認")
        mock.tabs = []
        mock.browser_settings.update(connected=False, first=True, recent_hosts=[])
        return jsonify(mock.browser_settings)

    @app.post("/api/browser/cookies/inspect")
    def inspect_login():
        if (request.get_json(silent=True) or {}).get("cancel"):
            return jsonify(None)
        return jsonify(token="mock", hosts=[{"host": "example.test", "count": 2}])

    @app.post("/api/browser/cookies/import")
    def import_login():
        return jsonify(needs_login=[])

    @app.get("/api/flows")
    def flows():
        with mock.lock:
            items = [{"id": f.id, "name": f.name, "kind": "legacy", "system": f.system, "steps": _count(f.steps),
                      "updated_at": f.updated_at, "updated_by": f.updated_by, "last_run": LAST_RUNS.get(f.id)}
                     for f in mock.flows.values()]
            items.extend(copy.deepcopy(V05_FLOWS))
        return jsonify(items)

    @app.get("/api/flows2/<flow_id>")
    def flow2_get(flow_id):
        found = next((f for f in V05_FLOWS if f["id"] == flow_id), None)
        if not found:
            return error("找不到這個流程", 404)
        return jsonify({
            "id": found["id"], "name": found["name"], "group": found["group"],
            "yaml": V05_SAMPLE_YAML, "flow": None, "broken": found["broken"],
            "error": found.get("error"), "problems": found["problems"], "draft": found["draft"], "files": [],
        })

    @app.put("/api/flows2/<flow_id>")
    def flow2_put(flow_id):
        body = request.get_json(silent=True) or {}
        return jsonify({"id": flow_id, "name": body.get("name", "新流程"), "group": body.get("group", ""),
                        "yaml": body.get("yaml", V05_SAMPLE_YAML), "broken": False, "problems": [], "draft": False})

    @app.delete("/api/flows2/<flow_id>")
    def flow2_del(flow_id):
        return jsonify({"ok": True})

    @app.post("/api/flows/check")
    def flow_check():
        body = request.get_json(silent=True) or {}
        text = str(body.get("yaml", ""))
        if "webrelay: 1" not in text:
            return jsonify({"ok": False, "problems": [{"path": "webrelay", "line": 1, "message": "webrelay 版本必須是 1"}]})
        return jsonify({"ok": True, "problems": []})

    @app.post("/api/preview")
    def flow_preview():
        return jsonify({
            "ok": True,
            "items": [
                {"index": 0, "key": "https://example.com/doc/1", "status": "selected", "reason": None, "values": {"名稱": "A_數學講義_01"}, "flagged": {}},
            ],
            "duplicate_count": 1,
            "counts": {"total": 42, "selected": 8, "excluded": 31, "undecided": 3, "skipped_seen": 0, "duplicates": 1, "empty_keys": 0},
            "cleaning": [],
            "filenames": ["A_數學講義_20261219160405.pdf"],
        })

    @app.post("/api/flows2/<flow_id>/share")
    def flow2_share(flow_id):
        found = next((f for f in V05_FLOWS if f["id"] == flow_id), None)
        if not found:
            return error("找不到這個流程", 404)
        return jsonify({
            "id": found["id"], "name": found["name"], "group": found["group"],
            "files": ["flow.yaml"], "start_url": "https://example.com/course/101",
            "fixed_values": [{"label": "條件：名稱（starts_with）", "value": "A"}],
        })

    @app.get("/api/flows/<flow_id>")
    def flow(flow_id):
        found = mock.flows.get(flow_id)
        if not found:
            return error("找不到這個流程", 404)
        return jsonify({"flow": found.to_dict(), "form": form_of(found), "chart": chart_of(found)})

    @app.put("/api/flows/<flow_id>")
    def save_flow(flow_id):
        body = request.get_json(silent=True)
        with mock.lock:
            if flow_id not in mock.flows:
                return error("找不到這個流程", 404)
            updated, problems = _validate_mock_flow(flow_id, body, mock.elements)
            if problems or updated is None:
                return jsonify({"error": (problems[0]["message"] if problems else "流程內容有誤"),
                                "problems": problems}), 400
            updated.updated_at = datetime.now().isoformat(timespec="seconds")
            mock.flows[flow_id] = updated
            return jsonify({"flow": updated.to_dict(), "form": form_of(updated), "chart": chart_of(updated)})

    @app.delete("/api/flows/<flow_id>")
    def delete_flow(flow_id):
        with mock.lock:
            mock.flows.pop(flow_id, None)
        return jsonify({"ok": True})

    @app.post("/api/flows/<flow_id>/parse")
    def parse(flow_id):
        found = mock.flows.get(flow_id)
        if not found:
            return error("找不到這個流程", 404)
        body = request.get_json(silent=True) or {}
        return jsonify(parse_paste(found, str(body.get("text", ""))))

    @app.get("/api/dictionary")
    def dictionary():
        with mock.lock:
            usage: dict[str, set] = {}

            def walk(flow_id, steps):
                for step in steps:
                    if step.element:
                        usage.setdefault(step.element, set()).add(flow_id)
                    walk(flow_id, step.steps)
            for f in mock.flows.values():
                walk(f.id, f.steps)
            return jsonify({"elements": {k: v.to_dict() for k, v in mock.elements.items()},
                            "pending": [u.to_dict() for u in mock.pending if u.status == "pending"],
                            "usage": {k: sorted(v) for k, v in usage.items()}})

    @app.post("/api/dictionary/pending/<update_id>")
    def decide(update_id):
        body = request.get_json(silent=True) or {}
        with mock.lock:
            update = next((u for u in mock.pending if u.id == update_id), None)
            if update is None:
                return error("找不到這筆更新", 404)
            approve = bool(body.get("approve"))
            update.status = "approved" if approve else "rejected"
            if approve and update.element in mock.elements:
                mock.elements[update.element].cues = update.new
            mock.decisions.append((update_id, approve))
        return jsonify({"ok": True})

    @app.post("/api/session")
    def start_session():
        body = request.get_json(silent=True) or {}
        with mock.lock:
            if mock.session is not None and not mock.session.ended:
                return error("已經有進行中的工作", 409)
            if body.get("kind") == "run":
                found = mock.flows.get(body.get("flow", ""))
                rows = body.get("rows")
                if not found or not isinstance(rows, list) or not rows:
                    return error("請先填好表單")
                mode = body.get("mode", "auto")
                session = mock.start("run", run_script(found, len(rows), mode), rows=rows, mode=mode)
            elif body.get("kind") == "build":
                script = build_script()
                if mock.tabs:
                    for event in script:
                        message = event["data"]
                        if event["event"] == "message" and message["id"] == "m4":
                            choices = [{"id": t["id"], "label": t["title"], "hint": t["host"]} for t in mock.tabs]
                            message.update(kind="choices", text="要從哪個分頁開始？",
                                           options=choices + [{"id": "paste", "label": "貼上網址"}])
                session = mock.start("build", script, flow=body.get("flow"), step=body.get("step"))
            else:
                return error("請求內容格式不正確")
        return jsonify({"id": "r1" if session.kind == "run" else "x1"})

    @app.get("/api/session")
    def get_session():
        with mock.lock:
            session = mock.session
            return jsonify(session.snapshot() if session and not session.ended else None)

    @app.post("/api/session/answer")
    def answer():
        result, code = mock.answer(request.get_json(silent=True) or {})
        return jsonify(result), code

    @app.post("/api/session/control")
    def control():
        result, code = mock.control(request.get_json(silent=True) or {})
        return jsonify(result), code

    @app.get("/api/session/events")
    def events():
        client: queue.Queue = queue.Queue()
        with mock.lock:
            session = mock.session
            replay = []
            if session is not None and not session.ended:
                snap = session.snapshot()
                replay.append(("state", snap["state"]))
                replay.extend(("message", m) for m in snap["messages"])
                replay.append(("steps", snap["steps"]))
                replay.append(("marks", snap["marks"]))
            mock.clients.append(client)

        def stream():
            try:
                yield "retry: 1000\n\n"
                for name, data in replay:
                    yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                while True:
                    try:
                        yield client.get(timeout=PING_SECONDS)
                    except queue.Empty:
                        yield ": ping\n\n"
            finally:
                with mock.lock:
                    if client in mock.clients:
                        mock.clients.remove(client)

        return Response(stream(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/runs/<run_id>/<name>")
    def screenshot(run_id, name):
        if not re.fullmatch(r"[\w-]+\.png", name):
            return error("找不到這個頁面", 404)
        return Response(SCREENSHOT, mimetype="image/png")

    @app.post("/api/flows2/<flow_id>/output/open")
    def open_flow_output(flow_id):
        return jsonify({"ok": True, "id": flow_id})

    @app.post("/api/output/open")
    def open_output():
        with mock.lock:
            mock.opened_output += 1
        return jsonify({"ok": True})

    @app.get("/api/shell")
    def shell():
        with mock.lock:
            return jsonify(dict(mock.shell))

    @app.post("/api/bye")
    def bye():
        return jsonify({"ok": True})

    @app.get("/api/status")
    def status():
        return jsonify({"version": "dev-mock"})

    return app


def _count(steps) -> int:
    return sum(1 + _count(s.steps) for s in steps)


def main() -> int:
    parser = argparse.ArgumentParser(description="WebRelay 前端開發用的假伺服器")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--delay", type=float, default=0.35, help="事件之間的間隔秒數")
    args = parser.parse_args()
    app = make_app(Mock(delay=args.delay))
    print(f"\n  WebRelay 假伺服器：http://127.0.0.1:{args.port}\n"
          f"  浮動對話框：/?view=dialog　標記層：/?view=marks\n", flush=True)
    app.run(host="127.0.0.1", port=args.port, threaded=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
