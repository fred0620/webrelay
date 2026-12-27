"""網頁驅動：用 Playwright（同步 API）操作電腦上已有的 Edge 或 Chrome，實作 contracts.driver.Driver。

- BrowserHost 管理專用視窗；open／reset 先開新分頁再關掉工具建立的舊分頁。
- 登入資料由專用設定檔保存，錄製只安裝在工具操作的分頁。
- 掃描與操作頁面用 _web_scan.js（經 evaluate 傳入，不是頁面 inline script，不受網站 CSP 影響）。
  掃描時在元素上設 data-webrelay-ref；ref 在同一個驅動裡不會重複使用，頁面換了就找不到，丟 NotFound。
- 座標換算（螢幕實體像素）、線索比對、按鍵名稱、檔名去重在 _web_logic.py（純函式）。

執行緒限制：Playwright 同步 API 綁定建立它的執行緒。這個驅動第一次開瀏覽器之後，所有方法都必須從
同一個執行緒呼叫（引擎用一個工作執行緒保證這件事），從別的執行緒呼叫會丟 DriverError。
會等待的方法（locate、watch_user、download）用 page.wait_for_timeout 小段輪詢，讓 Playwright 在等待
期間照常處理事件（錄製的回報、下載、新分頁），不用 time.sleep。

錯誤一律轉成 contracts.driver 的例外，訊息是給人看的白話，不含輸入值、網址或檔名；
日誌只記動作名稱、數量與錯誤種類。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import functools
from contextlib import nullcontext
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from .browser import BrowserHost

from ..contracts.batch import GROUP_FIELD, ItemSet
from ..contracts.driver import (
    Ambiguous,
    Box,
    Capabilities,
    DriverError,
    DriverTimeout,
    Match,
    NotFound,
    ScannedElement,
    Table,
    Unsupported,
    UserAction,
)
from ..contracts.model import Context, Cues, Start
from . import _web_logic as logic

log = logging.getLogger("webrelay").getChild("web")

_HERE = Path(__file__).resolve().parent
SCAN_JS = (_HERE / "_web_scan.js").read_text(encoding="utf-8").strip().rstrip(";")
RECORD_JS = (_HERE / "_web_record.js").read_text(encoding="utf-8")
# 對單一元素執行 _web_scan.js 的某個模式（Playwright 的 handle.evaluate 會把元素當第一個參數傳入）
ELEMENT_JS = f"(element, arg) => ({SCAN_JS})(Object.assign({{}}, arg, {{ element }}))"
DESCRIBE_JS = f"(element) => ({SCAN_JS})({{ mode: 'describe', target: element }})"
HIGHLIGHT_JS = """([ref, on]) => {
  const el = document.querySelector(`[data-webrelay-ref="${ref}"]`);
  if (!el) return false;
  const KEY = "data-webrelay-outline";
  if (on) {
    el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
    if (!el.hasAttribute(KEY)) el.setAttribute(KEY, `${el.style.outline}|${el.style.outlineOffset}`);
    el.style.outline = "3px solid #3b82f6";
    el.style.outlineOffset = "2px";
  } else if (el.hasAttribute(KEY)) {
    const [outline, offset] = el.getAttribute(KEY).split("|");
    el.style.outline = outline || "";
    el.style.outlineOffset = offset || "";
    el.removeAttribute(KEY);
  }
  return true;
}"""
RECT_JS = """(ref) => {
  const el = document.querySelector(`[data-webrelay-ref="${ref}"]`);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  const s = getComputedStyle(el);
  const vis = r.width > 0 && r.height > 0
    && (!el.checkVisibility || el.checkVisibility({ visibilityProperty: true }))
    && s.visibility !== "hidden" && s.display !== "none";
  return {
    rect: [r.x, r.y, r.width, r.height],
    visible: vis,
    metrics: {
      screenX: window.screenX, screenY: window.screenY,
      outerWidth: window.outerWidth, outerHeight: window.outerHeight,
      innerWidth: window.innerWidth, innerHeight: window.innerHeight,
      dpr: window.devicePixelRatio || 1,
    },
  };
}"""
CLICK_POINT_JS = """async (ref) => {
  const el = document.querySelector(`[data-webrelay-ref="${ref}"]`);
  if (!el) return null;
  if (el.matches(":disabled") || el.getAttribute("aria-disabled") === "true") return { fallback: true };
  if (document.visibilityState !== "visible") return { fallback: true };
  el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
  const pickRect = () => {
    const rects = el.getClientRects();
    for (let i = 0; i < rects.length; i++) {
      const r = rects[i];
      if (r.width >= 2 && r.height >= 2) return r;
    }
    const br = el.getBoundingClientRect();
    return (br.width > 0 && br.height > 0) ? br : null;
  };
  const sameRect = (a, b) => a && b
    && Math.abs(a.left - b.left) <= 0.5
    && Math.abs(a.top - b.top) <= 0.5
    && Math.abs(a.width - b.width) <= 0.5
    && Math.abs(a.height - b.height) <= 0.5;
  const nextFrame = () => new Promise((resolve) => {
    let done = false;
    const t = setTimeout(() => { if (!done) { done = true; resolve(false); } }, 200);
    requestAnimationFrame(() => { if (!done) { done = true; clearTimeout(t); resolve(true); } });
  });
  if (!(await nextFrame()) || !el.isConnected) return { fallback: true };
  const r1 = pickRect();
  const b1 = el.getBoundingClientRect();
  if (!r1) return { fallback: true };
  if (!(await nextFrame()) || !el.isConnected) return { fallback: true };
  const r2 = pickRect();
  const b2 = el.getBoundingClientRect();
  if (!r2 || !sameRect(r1, r2) || !sameRect(b1, b2)) return { fallback: true };
  const x = r2.left + r2.width / 2;
  const y = r2.top + r2.height / 2;
  if (x < 0 || y < 0 || x >= window.innerWidth || y >= window.innerHeight) return { fallback: true };
  const hit = document.elementFromPoint(x, y);
  if (!hit || (hit !== el && !el.contains(hit))) return { fallback: true };
  return { x, y, href: el.closest("a[href]")?.href };
}"""
MUT_INSTALL_JS = """([debounceMs, maxWaitMs]) => {
  const key = "__webrelayMut";
  const deb = Math.max(0, Number(debounceMs ?? 250));
  const maxW = Math.max(deb, Number(maxWaitMs ?? 500));
  let st = window[key];
  if (st) {
    st.debounceMs = deb;
    st.maxWaitMs = maxW;
    return { seq: st.seq, installed: false };
  }
  st = { observer: null, seq: 0, timer: null, maxTimer: null, waiter: null, debounceMs: deb, maxWaitMs: maxW };
  const fire = () => {
    clearTimeout(st.timer);
    clearTimeout(st.maxTimer);
    st.timer = null;
    st.maxTimer = null;
    st.seq += 1;
    if (st.waiter) {
      const w = st.waiter;
      st.waiter = null;
      clearTimeout(w.timer);
      w.resolve({ status: "mutated", seq: st.seq });
    }
  };
  const root = document.documentElement || document;
  if (root && typeof MutationObserver !== "undefined") {
    st.observer = new MutationObserver((records) => {
      let relevant = false;
      for (const r of records) {
        if (r.type === "attributes" && r.attributeName && r.attributeName.startsWith("data-webrelay-")) continue;
        relevant = true;
        break;
      }
      if (!relevant) return;
      clearTimeout(st.timer);
      st.timer = setTimeout(fire, st.debounceMs);
      if (!st.maxTimer) {
        st.maxTimer = setTimeout(fire, Math.max(st.debounceMs, st.maxWaitMs));
      }
    });
    st.observer.observe(root, { childList: true, subtree: true, attributes: true, characterData: true });
  }
  window[key] = st;
  return { seq: st.seq, installed: true };
}"""
MUT_WAIT_JS = """([since, waitMs, debounceMs, maxWaitMs]) => {
  const st = window.__webrelayMut;
  if (!st) return { status: "missing", seq: 0 };
  if (debounceMs !== undefined) st.debounceMs = Math.max(0, Number(debounceMs));
  if (maxWaitMs !== undefined) st.maxWaitMs = Math.max(st.debounceMs, Number(maxWaitMs));
  if (st.seq > since) return { status: "mutated", seq: st.seq };
  const ms = Math.max(10, Number(waitMs ?? 300));
  if (st.waiter) {
    const old = st.waiter;
    st.waiter = null;
    clearTimeout(old.timer);
    old.resolve({ status: "tick", seq: st.seq });
  }
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      if (st.waiter && st.waiter.resolve === resolve) st.waiter = null;
      resolve({ status: "tick", seq: st.seq });
    }, ms);
    st.waiter = { resolve, timer };
  });
}"""
MUT_STOP_JS = """() => {
  const st = window.__webrelayMut;
  if (st) {
    if (st.observer) st.observer.disconnect();
    clearTimeout(st.timer);
    clearTimeout(st.maxTimer);
    if (st.waiter) {
      clearTimeout(st.waiter.timer);
      st.waiter.resolve({ status: "stopped", seq: st.seq });
    }
    delete window.__webrelayMut;
  }
  return true;
}"""
RECORD_SCRIPT = f"(() => {{\nconst __webrelayScan = {SCAN_JS};\n{RECORD_JS}\n}})();"
REPORT_BINDING = "__webrelayReport"

_REF = re.compile(r"w\d{1,9}")
_TOKEN = re.compile(r"[a-z0-9]{1,16}")
POLL_MS = 200
MAX_EVENTS = 200
LOCATE_DEBOUNCE_MS = 250
LOCATE_MAX_WAIT_MS = 500
LOCATE_TICK_MS = 300
FULL_SCAN_MIN_INTERVAL = 0.25
FULL_SCAN_COST_MULTIPLIER = 10.0


def _closed(exc: Exception) -> bool:
    text = str(exc)
    return "has been closed" in text or "Target closed" in text or "Browser closed" in text


def _guarded(message: str):
    """把 Playwright 的例外轉成驅動例外；檢查是不是在同一個執行緒呼叫。"""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(self: WebDriver, *args, **kwargs):
            self._check_thread()
            try:
                return fn(self, *args, **kwargs)
            except DriverError:
                raise
            except PlaywrightTimeout:
                log.info("網頁驅動逾時 action=%s", fn.__name__)
                raise DriverTimeout(f"{message}：等太久沒有回應") from None
            except PlaywrightError as exc:
                if _closed(exc):
                    log.info("瀏覽器已關閉 action=%s", fn.__name__)
                    raise DriverError("瀏覽器已經關閉，請重新開始") from None
                log.warning("網頁驅動錯誤 action=%s", fn.__name__)
                raise DriverError(message) from None
        return inner
    return wrap


@dataclass(frozen=True)
class Outcome:
    kind: str
    download: Any = None


class WebDriver:
    """網頁驅動。

    output_dir：download 的 folder 是相對路徑時的基準（預設 workspace/output）。
    headless：測試用；正式使用開有畫面的瀏覽器。
    browser：瀏覽器執行檔路徑；或（測試用）一個已經開好的 Playwright Browser，驅動共用它、不負責關閉。
    """

    system = "web"

    def __init__(self, output_dir: Path | None = None, headless: bool = False, browser: Any = None,
                 host: BrowserHost | None = None):
        if output_dir is None:
            from .. import paths
            output_dir = paths.OUTPUT
        self.output_dir = Path(output_dir)
        self.headless = headless
        self._owns_host = host is None
        self._host = host or BrowserHost(headless=headless, browser=browser)
        self._context: Any = None
        self._page: Any = None
        self._thread: int | None = None
        self._next_ref = 1
        self._ref_frames: dict[str, str] = {}   # ref → 所在 iframe 的選擇器
        self._events: list[tuple[Any, dict]] = []
        self._watching = False
        self._intercept = self._exact = self._steps = False
        self._record_installed = set()
        self._item_set: dict | None = None
        self.items_left: dict[str, int] = {}      # 沒列進清單的個數：讀不到組別、分不出要按哪一個、目前看不見
        self._popup_openers: dict[Any, tuple[Any, int]] = {}
        self._click_opener: Any = None
        self._confirmed_hosts = {}
        self._confirmed_password_pages = set()
        self._pinned = None
        self._click_seq: int = 0
        self._click_time: float = 0.0
        self._click_href = None
        self._last_locate_full_scans: int = 0

    # ---------- 內部：瀏覽器與頁面 ----------

    def _check_thread(self) -> None:
        if self._thread is not None and self._thread != threading.get_ident():
            raise DriverError("網頁驅動只能在同一個工作執行緒使用")

    def _release_page(self) -> None:
        self.stop_watch()
        if self._context is not None:
            self._context.remove_listener("page", self._on_page)
        for page in self._record_installed:
            if not page.is_closed():
                self._host.recorders[page] = None
        self._host.tabs.clear()
        self._host.selected = None
        self._context = self._page = None
        self._ref_frames.clear()
        self._events.clear()
        self._watching = self._intercept = self._exact = self._steps = False
        self._record_installed = set()
        self._item_set: dict | None = None
        self.items_left = {}
        self._popup_openers.clear()
        self._click_opener = None
        self._click_seq = 0
        self._click_time = 0.0

    def _new_page(self) -> None:
        self._release_page()
        self._thread = threading.get_ident()
        self._page = self._host.fresh_page()
        self._context = self._page.context
        self._context.on("page", self._on_page)

    def _on_page(self, page: Any) -> None:
        try:
            owner = page.opener()
        except PlaywrightError:
            return
        # noopener 沒有來源分頁，必須同時符合剛才的連結與點擊時間。
        linked = (owner is None and self._click_opener is not None
                  and self._click_href and page.url == self._click_href
                  and time.monotonic() - self._click_time <= 10)
        if self._host.mode == "attached":
            group = (self._click_opener, self._click_seq)
            if (owner is None or self._click_opener is None or self._click_opener.is_closed()
                    or time.monotonic() - self._click_time > 10
                    or (owner is not self._click_opener and self._popup_openers.get(owner) != group)):
                return
        if not linked and owner not in self._host.pages and not (owner and owner == self._host.selected):
            return
        self._host.track(page)
        if self._watching:
            self._install_record(page)

        def _on_close(_=None, p=page):
            self._popup_openers.pop(p, None)
            if self._click_opener is p:
                self._click_opener = None

        page.on("close", _on_close)
        if not self._watching and self._click_opener is not None and not self._click_opener.is_closed():
            group = (self._click_opener, self._click_seq)
            if linked or owner is self._click_opener or self._popup_openers.get(owner) == group:
                self._popup_openers[page] = group
        self._page = page   # 網站開了新分頁時，之後的操作跟著新分頁

    def _on_report(self, source: dict, payload: Any) -> bool | None:
        if isinstance(payload, dict) and payload.get("kind") == "hello":
            return self._watching and self._steps
        if not self._watching or not isinstance(payload, dict) or len(self._events) >= MAX_EVENTS:
            return
        self._events.append((source.get("frame"), payload))

    @property
    def page(self) -> Any:
        if self._pinned is not None:
            return self._pinned
        if self._context is None:
            raise DriverError("瀏覽器還沒開啟，請先開啟起點網頁")
        if self._page is None or self._page.is_closed():
            pages = [p for p in self._context.pages if p in self._host.pages and not p.is_closed()]
            if not pages:
                raise DriverError("瀏覽器視窗已經關閉，請重新開始")
            self._page = pages[-1]
        return self._page

    def step_finished(self):
        self._initial = False

    def _password_visible(self):
        return any(frame.locator('input[type="password"]:visible').count() for frame in self.page.frames)

    def _start_key(self):
        url = urlsplit(self._start_url)
        return url.hostname, url.path or "/"

    @_guarded("無法確認登入狀態")
    def login_needed(self, start, *, missing_target=False):
        host = urlsplit(self._start_url).hostname
        actual = urlsplit(self.page.url).hostname
        if self._initial and host and actual not in (host, self._confirmed_hosts.get(host)):
            return True
        if not missing_target and self._start_key() in self._confirmed_password_pages:
            return False
        return self._password_visible()

    @_guarded("無法重新開啟起點網頁")
    def resume_login(self, start):
        if self.page.url != self._start_url:
            self.page.goto(self._start_url, wait_until="domcontentloaded")
        if self._password_visible():
            self._confirmed_password_pages.add(self._start_key())
        else:
            self._confirmed_password_pages.discard(self._start_key())
        self._confirmed_hosts[urlsplit(self._start_url).hostname] = urlsplit(self.page.url).hostname

    def _goto(self, start: Start, timeout: float) -> None:
        url = (start.url or "").strip()
        if not url:
            raise DriverError("起點沒有網址")
        if urlsplit(url).scheme.lower() not in ("http", "https"):
            raise DriverError("只能開啟 http 或 https 網址")
        try:
            self.page.goto(url, wait_until="load", timeout=max(1.0, timeout) * 1000)
        except PlaywrightTimeout:
            raise DriverTimeout("網頁載入逾時，請確認網路連線") from None
        except PlaywrightError as exc:
            if _closed(exc):
                raise DriverError("瀏覽器已經關閉，請重新開始") from None
            raise DriverError("打不開這個網址，請確認網址與網路連線") from None

    def _metrics(self) -> logic.Metrics:
        return logic.Metrics.from_js(self.page.evaluate(SCAN_JS, {"mode": "metrics"}))

    def _frame(self, selector: str | None) -> tuple[Any, tuple[float, float]]:
        """回傳 (frame, 這個 frame 內容區在主頁面裡的位移)。"""
        if not selector:
            return self.page.main_frame, (0.0, 0.0)
        try:
            handle = self.page.query_selector(selector)
        except PlaywrightError:
            handle = None
        frame = handle.content_frame() if handle else None
        if frame is None:
            raise NotFound("找不到指定的內嵌框架")
        box = handle.bounding_box() or {"x": 0.0, "y": 0.0}
        return frame, (float(box["x"]), float(box["y"]))

    def _frame_selector(self, frame: Any) -> str | None:
        """錄製回報來自 iframe 時，找出這個 iframe 的選擇器。"""
        if frame is None or frame.parent_frame is None:
            return None
        try:
            info = frame.frame_element().evaluate(DESCRIBE_JS)
            return info["item"]["css"] if info else None
        except PlaywrightError:
            return None

    def _to_element(self, item: dict, metrics: logic.Metrics, offset: tuple[float, float],
                    frame_sel: str | None, url: str) -> ScannedElement:
        x, y, w, h = (float(v) for v in item.get("rect") or (0, 0, 0, 0))
        rect = (x + offset[0], y + offset[1], w, h)
        box = logic.to_screen_box(rect, metrics) if item.get("visible") and logic.in_viewport(rect, metrics) else None
        label = item.get("label") or ""
        cues = Cues(id=item.get("id") or item.get("testid") or None, label=label or None,
                    type=item.get("tag") or None, role=item.get("role") or None,
                    text=item.get("text") or None, css=item.get("css") or None)
        value = item.get("value")
        ref = item.get("ref") or ""
        if ref and frame_sel:
            self._ref_frames[ref] = frame_sel
        return ScannedElement(
            ref=ref,
            kind=logic.kind_of(item.get("tag", ""), item.get("type", ""), item.get("role", ""),
                               bool(item.get("contenteditable"))),
            cues=cues, context=Context(url=url or None, frame=frame_sel), label=label or item.get("text") or "",
            box=box, enabled=bool(item.get("enabled", True)), editable=bool(item.get("editable")),
            value=None if value is None else str(value))

    def _scan(self, frame_sel: str | None, css: str | None = None, near: str | None = None,
              elem_id: str | None = None):
        """掃描一次。回傳 (元素, 比對用候選, 相對位置標籤的位置)。"""
        frame, offset = self._frame(frame_sel)
        result = frame.evaluate(SCAN_JS, {"mode": "scan", "next": self._next_ref, "css": css,
                                          "near": near, "id": elem_id, "asJson": True})
        if isinstance(result, str):
            result = json.loads(result)
        self._next_ref = max(self._next_ref, int(result["next"]))
        metrics = logic.Metrics.from_js(result["metrics"]) if not frame_sel else self._metrics()
        url = logic.strip_url(frame.url)
        elements, candidates = [], []
        for item in result["items"]:
            el = self._to_element(item, metrics, offset, frame_sel, url)
            elements.append(el)
            x, y, w, h = (float(v) for v in item["rect"])
            candidates.append(logic.Candidate(
                ref=el.ref, id=item.get("id", ""), testid=item.get("testid", ""), label=item.get("label", ""),
                role=item.get("role", ""), tag=item.get("tag", ""), text=item.get("text", ""),
                rect=(x, y, w, h), css_hit=bool(item.get("cssHit"))))
        anchors = [tuple(float(v) for v in a) for a in result.get("anchors") or []]
        return elements, candidates, anchors

    def _frame_for_ref(self, ref: str) -> tuple[Any, str | None]:
        """驗證 ref 並取得所在 frame，不呼叫 query_selector（避免 Playwright InjectedScript 開銷）。"""
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise NotFound("這個元素代號已經失效，請重新找元素")
        frame_sel = self._ref_frames.get(ref)
        frame = self._frame(frame_sel)[0]
        return frame, frame_sel

    def _handle(self, ref: str) -> Any:
        """ref → 頁面上的元素。ref 失效（頁面換了）丟 NotFound，讓上層重新 locate。"""
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise NotFound("這個元素代號已經失效，請重新找元素")
        frame_sel = self._ref_frames.get(ref)
        try:
            frame = self._frame(frame_sel)[0]
            handle = frame.query_selector(f'[data-webrelay-ref="{ref}"]')
        except PlaywrightError as exc:
            if _closed(exc):
                raise
            handle = None
        if handle is None:
            raise NotFound("畫面上找不到這個元素，畫面可能已經換了")
        return handle

    def _element_call(self, ref: str, mode: str, **arg: Any) -> Any:
        return self._handle(ref).evaluate(ELEMENT_JS, {"mode": mode, **arg})

    # ---------- Driver ----------

    def capabilities(self) -> Capabilities:
        return Capabilities(system="web", record=True, screen_boxes=True, specials=[], notes=[
            "框的位置依瀏覽器所在螢幕的縮放比例換算；多螢幕且各螢幕縮放比例不同時，框可能會偏。",
            "網頁縮放不是 100% 時（Ctrl＋滾輪），框可能會偏。",
            "內嵌框架（iframe）裡的元素，位置以框架的外框估算。",
        ])

    def list_tabs(self):
        return self._host.list_tabs()

    def select_tab(self, key):
        page = self._host.select(key)
        self._thread = threading.get_ident()
        self._page, self._context = page, page.context
        self._context.on("page", self._on_page)
        self._initial = True
        self._start_url = page.url
        self._host.remember(page.url)
        return page.url

    @_guarded("打不開起點網頁")
    def open(self, start: Start, timeout: float = 30, *, navigation_guard=nullcontext) -> None:
        self._click_opener = None
        self._new_page()
        self._initial = True
        self._start_url = start.url
        with navigation_guard(self.page):
            self._goto(start, timeout)
        self._host.remember(start.url)
        log.info("網頁已開啟")

    @_guarded("無法回到起點網頁")
    def reset(self, start: Start, timeout: float = 30) -> None:
        self._click_opener = None
        self._new_page()
        self._initial = True
        self._start_url = start.url
        self._goto(start, timeout)
        log.info("網頁已重開")

    def close(self) -> None:
        """結束錄製，常駐視窗由引擎在工具退出時關閉。"""
        try:
            self._release_page()
        finally:
            if self._owns_host:
                self._host.close()

    @_guarded("等待網頁時發生錯誤")
    def wait_ready(self, timeout: float = 30) -> None:
        """等 domcontentloaded 與 DOM 無增刪節點 300 ms（上限 2 秒）；達到上限視為就緒。"""
        deadline = time.monotonic() + max(0.0, timeout)
        for _ in range(4):
            page = self.page
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                page.wait_for_load_state("domcontentloaded", timeout=max(0.1, remaining) * 1000)
            except PlaywrightTimeout:
                log.info("等待網頁逾時，視為就緒")
                return
            remaining = deadline - time.monotonic()
            cap_ms = min(2000, int(max(0.0, remaining) * 1000))
            if cap_ms <= 0:
                return
            try:
                page.evaluate(SCAN_JS, {"mode": "wait_quiet", "quietMs": 300, "capMs": cap_ms})
            except PlaywrightTimeout:
                log.info("等待網頁逾時，視為就緒")
                return
            except PlaywrightError as exc:
                if _closed(exc):
                    raise
                continue
            if self._page is not page and self._page is not None and not self._page.is_closed():
                continue
            return

    @_guarded("掃描畫面時發生錯誤")
    def scan(self, window: str | None = None) -> list[ScannedElement]:
        """列出畫面上看得見的可操作元素。window 給 iframe 的選擇器時掃那個框架。"""
        try:
            elements = self._scan(window)[0]
        except PlaywrightError as exc:
            if _closed(exc):
                raise
            self.page.wait_for_timeout(300)   # 正好在換頁，等一下再掃一次
            elements = self._scan(window)[0]
        log.info("掃描完成 count=%d", len(elements))
        return elements

    def _make_match(self, cues: Cues, element: ScannedElement, used: str) -> Match:
        drift = None
        if used != "id" and cues.id:
            new = element.cues
            drift = Cues(id=new.id, label=new.label, type=new.type, role=new.role, text=new.text,
                         css=new.css, near=cues.near)
        log.info("locate used=%s", used)
        return Match(element=element, used=used, confidence=logic.CONFIDENCE[used], drift=drift)

    def _fast_locate(self, frame_sel: str | None, cues: Cues) -> tuple[Match | None, bool]:
        want_id = logic.strip_id(cues.id) or None
        want_css = (cues.css or "").strip() or None
        has_scan_cues = bool(cues.label or cues.text or cues.role or cues.type or (cues.near and cues.near.label))
        if not want_id and not want_css:
            return None, has_scan_cues
        frame, offset = self._frame(frame_sel)
        res = frame.evaluate(SCAN_JS, {
            "mode": "fast_locate",
            "id": want_id,
            "css": want_css,
            "wantLabel": cues.label or "",
            "wantText": cues.text or "",
            "next": self._next_ref,
        })
        self._next_ref = max(self._next_ref, int(res["next"]))
        metrics_raw = res.get("metrics")
        id_hit = res.get("idHit")
        if id_hit and logic.verify_hit(cues, id_hit.get("label", ""), id_hit.get("text", "")):
            metrics = self._metrics() if frame_sel else logic.Metrics.from_js(metrics_raw or {})
            url = logic.strip_url(frame.url)
            el = self._to_element(id_hit, metrics, offset, frame_sel, url)
            return self._make_match(cues, el, "id"), False
        css_hit = res.get("cssHit")
        if css_hit and not res.get("cssSameAsId") and logic.verify_hit(cues, css_hit.get("label", ""), css_hit.get("text", "")):
            role_ok = not cues.role or cues.role.lower() == str(css_hit.get("role") or "").lower()
            type_ok = not cues.type or cues.type.lower() == str(css_hit.get("tag") or "").lower()
            if role_ok and type_ok:
                metrics = self._metrics() if frame_sel else logic.Metrics.from_js(metrics_raw or {})
                url = logic.strip_url(frame.url)
                el = self._to_element(css_hit, metrics, offset, frame_sel, url)
                x, y, w, h = (float(v) for v in css_hit["rect"])
                cand = logic.Candidate(
                    ref=el.ref, id=css_hit.get("id", ""), testid=css_hit.get("testid", ""),
                    label=css_hit.get("label", ""), role=css_hit.get("role", ""), tag=css_hit.get("tag", ""),
                    text=css_hit.get("text", ""), rect=(x, y, w, h), css_hit=True)
                matched = logic.match_cues(cues, [cand])
                used = matched[0] if matched else "css"
                return self._make_match(cues, el, used), False
        needs_full = (
            has_scan_cues or bool(id_hit) or bool(css_hit)
            or (int(res.get("idCount", 0)) > 1) or (int(res.get("cssCount", 0)) > 1)
        )
        return None, needs_full

    def _full_locate(self, frame_sel: str | None, cues: Cues) -> Match | None:
        near = cues.near.label if cues.near and cues.near.label else None
        elements, candidates, anchors = self._scan(frame_sel, css=cues.css, near=near,
                                                   elem_id=logic.strip_id(cues.id) or None)
        found = logic.match_cues(cues, candidates, anchors)
        if not found:
            return None
        used, hits = found
        by_ref = {e.ref: e for e in elements}
        if len(hits) > 1:
            log.info("locate 分不出來 used=%s candidates=%d", used, len(hits))
            raise Ambiguous("畫面上有不只一個符合的元素，請指給我看是哪一個",
                            [by_ref[h.ref] for h in hits])
        return self._make_match(cues, by_ref[hits[0].ref], used)

    @_guarded("找元素時發生錯誤")
    def locate(self, cues: Cues, context: Context | None = None, timeout: float = 10) -> Match:
        deadline_all = time.monotonic() + max(0, timeout)
        group = None
        seen_popups = set()
        include_opener = False
        while True:
            if group is None:
                current = self.page
                group = self._popup_openers.get(current)
                candidates = [current]
            # 尋找途中，較新的點擊才開的分頁到了（例如在彈窗裡按按鈕，晚一點又開一頁），改找那一組。
            newer = max(self._popup_openers.values(), key=lambda g: g[1], default=None)
            if group and newer and newer[1] > group[1]:
                group, seen_popups, include_opener = newer, set(), False
            if group:
                # 關閉事件會移除分頁紀錄，保留本次點擊的群組，避免改找無關分頁。
                candidates = [t for t, g in self._popup_openers.items() if g == group and not t.is_closed()]
                if self._page in candidates:
                    candidates.remove(self._page)
                    candidates.insert(0, self._page)
                if seen_popups.difference(candidates):
                    include_opener = True
                seen_popups.update(candidates)
                if include_opener and not group[0].is_closed():
                    candidates.append(group[0])
                if not candidates:
                    raise DriverError("瀏覽器已經關閉，請重新開始")
            for candidate in candidates:
                if candidate.is_closed():
                    continue
                self._pinned = self._page = candidate
                remaining = max(0, deadline_all - time.monotonic())
                try:
                    hit = self._locate_page(cues, context, remaining if len(candidates) == 1 else min(.12, remaining))
                except NotFound:
                    continue
                except PlaywrightError as exc:
                    if not group or not _closed(exc):
                        raise
                    include_opener = True
                    break
                finally:
                    self._pinned = None
                self._page = candidate
                for tab in list(self._popup_openers):
                    if tab != candidate and not tab.is_closed() and self._popup_openers.get(tab) == group and group:
                        tab.close()
                return hit
            if time.monotonic() >= deadline_all:
                raise NotFound("依線索找不到這個元素，畫面可能改版了")

    def _locate_page(self, cues, context, timeout):
        frame_sel = context.frame if context else None
        self._last_locate_full_scans = 0
        full_scans = 0
        next_full_at = 0.0
        dirty_for_full = False
        observed: dict[int, Any] = {}
        seqs: dict[int, int] = {}

        def _obs_frame() -> Any:
            if frame_sel:
                try:
                    return self._frame(frame_sel)[0]
                except (NotFound, PlaywrightError):
                    pass
            return self.page.main_frame

        def _ensure_observer(frame: Any) -> tuple[int, bool]:
            fid = id(frame)
            if fid not in observed:
                res = frame.evaluate(MUT_INSTALL_JS, [LOCATE_DEBOUNCE_MS, LOCATE_MAX_WAIT_MS])
                observed[fid] = frame
                seqs[fid] = int((res or {}).get("seq", 0))
                return fid, True
            return fid, False

        def _stop_observers() -> None:
            for frame in list(observed.values()):
                try:
                    frame.evaluate(MUT_STOP_JS)
                except PlaywrightError:
                    pass
            observed.clear()
            seqs.clear()

        def _attempt(allow_full: bool) -> Match | None:
            nonlocal full_scans, next_full_at, dirty_for_full
            try:
                match, needs_full = self._fast_locate(frame_sel, cues)
                if match is not None:
                    return match
                if not needs_full:
                    dirty_for_full = False
                if allow_full and needs_full:
                    full_scans += 1
                    self._last_locate_full_scans = full_scans
                    t0 = time.monotonic()
                    try:
                        return self._full_locate(frame_sel, cues)
                    finally:
                        dt = time.monotonic() - t0
                        next_full_at = time.monotonic() + max(FULL_SCAN_MIN_INTERVAL, dt * FULL_SCAN_COST_MULTIPLIER)
                        dirty_for_full = False
            except NotFound:
                return None     # iframe 還沒出現
            except PlaywrightError as exc:
                if _closed(exc):
                    raise
                return None     # 頁面正在換頁，等一下再試
            return None

        try:
            if timeout > 0:
                try:
                    _ensure_observer(_obs_frame())
                except PlaywrightError as exc:
                    if _closed(exc):
                        raise
            hit = _attempt(allow_full=True)
            if hit is not None:
                return hit
            deadline = time.monotonic() + max(0.0, timeout)
            waited = False
            active_page = self.page
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if waited:
                        hit = _attempt(allow_full=True)
                        if hit is not None:
                            return hit
                    log.info("locate 找不到")
                    raise NotFound("依線索找不到這個元素，畫面可能改版了")
                waited = True
                if self._page is not active_page:
                    # 新分頁到達，交回外層重新列舉同一點擊的候選。
                    raise NotFound("分頁已變更")
                try:
                    obs_frame = _obs_frame()
                    fid, installed = _ensure_observer(obs_frame)
                    if installed:
                        dirty_for_full = True
                        hit = _attempt(allow_full=(time.monotonic() >= next_full_at))
                        if hit is not None:
                            return hit
                    now = time.monotonic()
                    rem = deadline - now
                    if rem <= 0:
                        continue
                    wait_ms = min(LOCATE_TICK_MS, max(10, int(rem * 1000)))
                    if dirty_for_full and next_full_at > now:
                        wait_ms = min(wait_ms, max(10, int((next_full_at - now) * 1000)))
                    res = obs_frame.evaluate(MUT_WAIT_JS, [seqs[fid], wait_ms, LOCATE_DEBOUNCE_MS, LOCATE_MAX_WAIT_MS])
                    if res and res.get("status") == "missing":
                        observed.pop(fid, None)
                        seqs.pop(fid, None)
                        _ensure_observer(obs_frame)
                        dirty_for_full = True
                        hit = _attempt(allow_full=(time.monotonic() >= next_full_at))
                        if hit is not None:
                            return hit
                        continue
                except PlaywrightError as exc:
                    if _closed(exc):
                        raise
                    _stop_observers()
                    try:
                        self.page.wait_for_load_state(
                            "domcontentloaded", timeout=min(2.0, max(0.1, deadline - time.monotonic())) * 1000)
                    except (PlaywrightTimeout, PlaywrightError) as inner:
                        if isinstance(inner, PlaywrightError) and not isinstance(inner, PlaywrightTimeout) and _closed(inner):
                            raise
                    dirty_for_full = True
                    try:
                        _ensure_observer(_obs_frame())
                    except PlaywrightError as inner:
                        if _closed(inner):
                            raise
                    hit = _attempt(allow_full=(time.monotonic() >= next_full_at))
                    if hit is not None:
                        return hit
                    continue
                if res and res.get("status") == "mutated":
                    seqs[fid] = int(res.get("seq", seqs[fid]))
                    dirty_for_full = True
                hit = _attempt(allow_full=(dirty_for_full and time.monotonic() >= next_full_at))
                if hit is not None:
                    return hit
        finally:
            _stop_observers()

    @_guarded("無法標示元素")
    def highlight(self, ref: str, on: bool = True) -> None:
        frame, _ = self._frame_for_ref(ref)
        if not frame.evaluate(HIGHLIGHT_JS, [ref, bool(on)]):
            raise NotFound("畫面上找不到這個元素，畫面可能已經換了")

    @_guarded("無法輸入")
    def input(self, ref: str, value: str) -> None:
        self._click_opener = None
        handle = self._handle(ref)
        info = handle.evaluate(ELEMENT_JS, {"mode": "options"})
        value = "" if value is None else str(value)
        if info["tag"] == "select":
            options = info["options"]
            if any(o["label"] == value for o in options):
                handle.select_option(label=value, timeout=5000)
            elif any(o["value"] == value for o in options):
                handle.select_option(value=value, timeout=5000)
            else:
                raise DriverError("下拉選單裡沒有這個選項")
        elif info["type"] in ("checkbox", "radio"):
            handle.set_checked(value.strip().lower() in ("true", "1", "on", "yes", "y", "是", "v"), timeout=5000)
        else:
            handle.fill(value, timeout=10000)
        log.info("輸入完成 length=%d", len(value))

    def _click_ref(self, ref: str) -> None:
        frame, frame_sel = self._frame_for_ref(ref)
        if frame_sel is None:
            pt = frame.evaluate(CLICK_POINT_JS, ref)
            if pt is None:
                raise NotFound("畫面上找不到這個元素，畫面可能已經換了")
            if not pt.get("fallback"):
                self._click_href = pt.get("href")
                self.page.mouse.click(float(pt["x"]), float(pt["y"]))
                return
        handle = self._handle(ref)
        self._click_href = handle.evaluate("el => el.closest('a[href]')?.href")
        handle.click(timeout=10000)

    @_guarded("無法點擊")
    def act(self, ref: str, expect=None, *, timeout=None, check_stop=None) -> Outcome:
        source = self.page
        events = []

        def navigation(frame):
            if frame == source.main_frame:
                events.append(Outcome("same"))

        def download(item):
            events.append(Outcome("download", item))

        def opened(tab):
            if tab in self._popup_openers:
                tab.on("download", download)
                children.append(tab)

        children = []
        source.on("framenavigated", navigation)
        source.on("download", download)
        self._context.on("page", opened)
        try:
            self.click(ref)
            if timeout is None:
                timeout = 2 if expect else .24
            deadline = time.monotonic() + timeout
            while True:
                if check_stop:
                    check_stop()
                tabs = [t for t in children if not t.is_closed() and t.url not in ("", "about:blank")]
                if tabs:
                    same = [t for t in tabs if urlsplit(t.url).hostname == urlsplit(source.url).hostname]
                    self._page = (same or tabs)[-1]
                    if not any(e.kind == "tab" for e in events):
                        events.append(Outcome("tab"))
                for outcome in events:
                    if outcome.kind == "tab" and not tabs:
                        continue
                    if not expect or expect == outcome.kind:
                        return outcome
                if time.monotonic() >= deadline:
                    return Outcome("none")
                self.page.wait_for_timeout(40)
        finally:
            self._context.remove_listener("page", opened)
            source.remove_listener("framenavigated", navigation)
            source.remove_listener("download", download)
            for tab in children:
                tab.remove_listener("download", download)

    @_guarded("無法點擊")
    def click(self, ref: str) -> None:
        self._click_href = None
        self._click_seq += 1
        self._click_opener = self.page
        self._click_time = time.monotonic()
        try:
            self._click_ref(ref)
        except Exception:
            self._click_opener = None
            raise

    @_guarded("無法按鍵")
    def key(self, name: str) -> None:
        self._click_opener = None
        self.page.keyboard.press(logic.playwright_key(name))

    @_guarded("無法讀取")
    def read(self, ref: str) -> str:
        return str(self._element_call(ref, "read") or "")

    @_guarded("無法讀取表格")
    def read_table(self, ref: str, columns: list[str] | None = None, max_rows: int = 100_000) -> Table:
        data = self._element_call(ref, "table", maxRows=max(0, int(max_rows)))
        cols: list[str] = list(data["columns"])
        width = max([len(cols), *(len(r) for r in data["rows"])], default=0)
        cols += [f"欄{i + 1}" for i in range(len(cols), width)]
        rows = [list(r) + [""] * (width - len(r)) for r in data["rows"]]
        total = data.get("total")
        if columns:
            keys = [logic.normalize(c) for c in cols]
            index = []
            for want in columns:
                key = logic.normalize(want)
                if key not in keys:
                    raise DriverError("表格裡找不到指定的欄位")
                index.append(keys.index(key))
            cols = list(columns)
            rows = [[r[i] for i in index] for r in rows]
        log.info("讀取表格 rows=%d columns=%d", len(rows), len(cols))
        return Table(columns=cols, rows=rows, total_rows=int(total) if total is not None else None)

    @_guarded("下載時發生錯誤")
    def download(self, ref: str, folder: Path, filename: str, timeout: float = 120) -> Path:
        self._click_opener = None
        self._frame_for_ref(ref)
        folder = Path(folder)
        if not folder.is_absolute():
            folder = self.output_dir / folder
        folder.mkdir(parents=True, exist_ok=True)
        name = logic.safe_filename(filename)
        if self._host.mode == "attached":
            return self._host.downloads.attached(self.page, lambda: self._click_ref(ref), folder, name, timeout)
        try:
            with self._host.downloads.expected(self.page), self.page.expect_download(timeout=max(1.0, timeout) * 1000) as info:
                self._click_ref(ref)
        except PlaywrightTimeout:
            raise DriverTimeout("等不到下載開始，請確認按的是下載按鈕") from None
        target = self._host.downloads.save(info.value, folder, name)
        log.info("下載完成 bytes=%d", target.stat().st_size)
        return target

    def _install_record(self, page):
        if page not in self._record_installed:
            registry = self._host.recorders
            if page not in registry:
                def report(source, payload):
                    callback = registry.get(page)
                    return callback(source, payload) if callback else None
                page.expose_binding(REPORT_BINDING, report)
                page.add_init_script(script=RECORD_SCRIPT)
                page.on("close", lambda _: registry.pop(page, None))
            registry[page] = self._on_report
            self._record_installed.add(page)

    def _ensure_record(self) -> None:
        pages = [self._host.selected] if self._host.selected else list(self._host.pages)
        if self._page is not None and self._page not in pages:
            pages.append(self._page)                       # 工具從選定的分頁打開的那一頁，現在請使用者點的就是它
        for page in pages:
            if page.is_closed():
                continue
            self._install_record(page)
            for frame in page.frames:
                try:
                    frame.evaluate(RECORD_SCRIPT)
                except PlaywrightError:
                    pass   # 框架正在換頁

    def list_location(self):
        return self.page, self.page.url

    def record_list(self, ref=None, wide=False):
        self._record_list = (ref, wide, self._set_arg()) if ref else None

    def _set_watch_state(self, watching: bool, intercept: bool) -> None:
        """在目前分頁的每個框架更新錄製與攔截狀態。"""
        if self._context is None:
            return
        for page in list(self._record_installed):
            for frame in page.frames:
                try:
                    recording = getattr(self, "_record_list", None) if watching else None
                    if recording and frame != self._frame_for_ref(recording[0])[0]:
                        recording = None
                    frame.evaluate(
                        "([w, i, r, e, s]) => { window.__webrelayWatching = w; window.__webrelayIntercept = i; window.__webrelayExact = e;"
                        " window.__webrelayList = r; window.__webrelaySteps = s; }",
                        [bool(watching), bool(intercept), recording, bool(watching) and self._exact, bool(watching) and self._steps],
                    )
                except PlaywrightError:
                    pass   # 框架正在換頁

    @_guarded("無法開始錄製")
    def start_watch(self, intercept: bool = False, exact: bool = False, steps: bool = False) -> None:
        """開始持續錄製：事件累積到 stop_watch（Gemini #6：不再每次清掉）。intercept=True 時攔下點擊。
        exact=True 回報點到的那個元素本身（清單的一格、要抓的字），不往上找可以操作的。
        steps=True 記成可以重做的步驟（next_step 取），點擊不攔。"""
        self._exact, self._steps = bool(exact), bool(steps)
        self._click_opener = None
        self._events.clear()
        self._intercept = bool(intercept)
        self._watching = True
        self._ensure_record()
        self._set_watch_state(True, self._intercept)
        log.info("開始錄製 intercept=%s", self._intercept)

    def stop_watch(self) -> None:
        """結束錄製，清空佇列。重複呼叫不會出錯。"""
        was = self._watching
        self._watching = False
        self._events.clear()
        had_intercept = self._intercept
        self._intercept = self._exact = self._steps = False
        if self._record_installed and (was or had_intercept):
            try:
                self._check_thread()
                self._set_watch_state(False, False)
            except Exception:  # noqa: BLE001 瀏覽器已關也沒關係
                pass
        if was:
            log.info("結束錄製")

    @_guarded("錄製操作時發生錯誤")
    def watch_user(self, timeout: float = 300) -> UserAction | None:
        """等使用者在瀏覽器上點一下、改一個欄位或按特殊鍵。逾時回 None（不寫日誌）。
        在 start_watch 之後：從持續累積的佇列取下一個；沒有 start_watch 時自己開始、取一個、結束。"""
        own = not self._watching
        if own:
            self.start_watch(False)
        try:
            found = self._next_event(timeout)
        finally:
            if own:
                self.stop_watch()
        if found is None:
            return None
        action = self._to_action(*found)
        log.info("錄到操作 kind=%s intercepted=%s", action.kind, action.intercepted)
        return action

    def _next_event(self, timeout: float):
        deadline = time.monotonic() + max(0.0, timeout)
        while not self._events:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._host.downloads.flush()
            self._set_watch_state(True, self._intercept)   # 換頁後新頁面也要開著
            self.page.wait_for_timeout(min(POLL_MS, max(10, remaining * 1000)))
        return self._events.pop(0)

    @_guarded("錄製操作時發生錯誤")
    def next_step(self, timeout: float = 0) -> tuple[UserAction, dict] | None:
        """start_watch(steps=True) 之後：下一個可以重做的步驟，以及網頁那邊補充的事（_web_record.js 的 step）。"""
        found = self._next_event(timeout)
        if found is None:
            return None
        frame, payload = found
        extra = payload.get("step") if isinstance(payload.get("step"), dict) else {}
        action = self._to_action(frame, payload)
        if "value" in extra:
            action.value = str(extra["value"])[:10000]
        log.info("錄到步驟 kind=%s", action.kind)
        return action, extra

    def flush_steps(self) -> None:
        """使用者說做完了：還沒離開的欄位也要記下來。"""
        for page in list(self._record_installed):
            for frame in [] if page.is_closed() else page.frames:
                try:
                    frame.evaluate("() => window.__webrelayFlush && window.__webrelayFlush()")
                except PlaywrightError:
                    pass   # 框架正在換頁
        self.page.wait_for_timeout(50)

    # ---------- 元素迴圈、回上一頁、表格逐列 ----------

    # ---------- 由候選組合決定的清單（0.5.0 §2.1）----------
    def item_choices(self, wanted: list[str], unwanted: list[str] | None = None) -> list[ItemSet]:
        """點到的元素可能是哪幾種組合，最可能的在前面。數量是畫面上真的按得到的個數。"""
        from .web_collect import rank_items_in      # 用到才載入

        frame, selector = self._frame_for_ref(wanted[0])
        if any(self._ref_frames.get(ref) != selector for ref in [*wanted, *(unwanted or [])]):
            raise DriverError("這幾個在不同的框架裡，不能算同一份清單")

        def css(refs):
            return [f'[data-webrelay-ref="{ref}"]' for ref in refs or []]
        try:
            found = rank_items_in(frame, css(wanted), css(unwanted), selector)[:8]
            shown = frame.evaluate(SCAN_JS, {"mode": "setSummary", "ref": wanted[0], "also": wanted[1:],
                                             "sets": [self._set_of(frame, option.saved())[0] for option in found]})
        except PlaywrightError as exc:
            raise DriverError("找同一種的項目時發生錯誤") from exc
        out: dict[str, ItemSet] = {}
        # 分不出按鈕寫的是動作還是名稱時有兩種，都列出來，不預選
        seen_all = [(replace(option, mixed=option.mixed or len(ways) > 1), seen) for option, ways in zip(found, shown) for seen in ways]
        unsure = any(len(ways) > 1 for ways in shown)
        many = [x for x in seen_all if x[1]["count"] > 1]
        # 只有示範的這一個（別列寫的都是別的動作）：照實列出來。不能改用整排的做法，那會連別的按鈕一起按
        for option, seen in (many if many and not unsure else many + [x for x in seen_all if x[1]["count"] == 1 and x[1]["missing"]]):
            if seen["same"] in out:             # 寫法不同但按到的是同一批，只列一次
                out[seen["same"]].probability += option.probability
                continue
            option.act, option.count, option.unclear, option.sample = seen["act"], seen["count"], seen["missing"], seen["sample"]
            out[seen["same"]] = option
        return sorted(out.values(), key=lambda s: -s.probability)

    @staticmethod
    def _set_of(frame, saved):
        from .web_collect import rows_in_set

        picked, unclear, total = rows_in_set(frame, saved)
        spec = {"row": saved["items"]["row"], "act": saved.get("act"), "rows": [at for at, _ in picked]}
        return spec, dict(picked), unclear, total

    def _set_arg(self, every=False):
        """給掃描腳本的清單。every：不篩選，用在已經知道是哪一筆的時候。"""
        if self._item_set is None:
            return None
        if every:
            return {"row": self._item_set["items"]["row"], "act": self._item_set.get("act")}
        return self._set_of(self._frame(self._item_set["items"].get("frame"))[0], self._item_set)[0]

    @_guarded("找清單時發生錯誤")
    def items_in_set(self, saved: dict, timeout: float = 0) -> list[ScannedElement]:
        """照存好的組合列出項目，並記住它：接下來認「這一筆」時都以它為準。最多等 timeout 秒，等清單出現且不再變。"""
        from .web_collect import inject_collect

        self._item_set = saved
        deadline = time.monotonic() + timeout
        before = None
        while True:
            try:
                frame = self._frame(saved["items"].get("frame"))[0]
                inject_collect(frame)
                total = frame.evaluate(SCAN_JS, {"mode": "setRows", "set": {"row": saved["items"]["row"]}})   # 只數列數，很快
                late = time.monotonic() >= deadline
                if total and (not timeout or total == before or late):
                    spec, values, no_group, _ = self._set_of(frame, saved)
                    elements, data = self._set_elements(frame, saved, spec, values)
                    # 藏起來的空白範本也讀不到組名、沒有文字，那不用提
                    grouped = bool(saved["items"].get("group"))
                    folded = [v for v in (values[at] for at in data["hidden"])
                              if any(v.values()) and (not grouped or v.get(GROUP_FIELD))]
                    shown = frame.evaluate(SCAN_JS, {"mode": "setCount", "set": {**spec, "rows": no_group}}) if no_group else None
                    self.items_left = {"group": shown["count"] if shown else 0, "missing": len(data["missing"]), "hidden": len(folded)}
                    return elements
            except (NotFound, PlaywrightError):       # iframe 還沒出現，或正在換頁
                total = 0
                if time.monotonic() >= deadline:
                    raise
            if not total and time.monotonic() >= deadline:
                raise NotFound("找不到清單，網頁可能改版了")
            before = total
            self.page.wait_for_timeout(100)

    def _set_elements(self, frame, saved, spec, values, clicked=None):
        data = frame.evaluate(SCAN_JS, {"mode": "similar", "set": spec, "next": self._next_ref, "clicked": clicked,
                                         "asJson": True})        # 幾千列時，轉成 JSON 再傳快很多
        data = json.loads(data) if data else None
        if not data:
            return [], None
        elements = self._items_to_elements(saved["items"].get("frame"), data, by_frame=True)
        shown = [k for k, v in saved["items"]["fields"].items() if v.get("attr") not in ("href", "src")]
        rows = [[" ".join(values[item["at"]].get(k, "").split())[:80] for k in shown] for item in data["items"]]
        width = min((len(item.get("row") or []) for item in data["items"]), default=0)
        # 表格先看欄位（合併儲存格的欄位也補得到）；清單先看一段一段的文字，不然會連按鈕的字一起唸出來
        table = ((spec or {}).get("act") or {}).get("col") is not None
        rows = [[*row, *words] if table else [*words, *row]
                for row, words in zip(rows, ((item.get("row") or [])[:width] for item in data["items"]))]
        keys = [str(item.get("key") or "") for item in data["items"]]
        groups = [values[item["at"]].get(GROUP_FIELD, "") for item in data["items"]]
        labels = logic.item_labels(keys, rows)
        named = [f"{g} {k}" for g, k in zip(groups, keys)]
        if all(groups) and labels != keys and all(keys) and len(set(named)) == len(named):
            labels = named                           # 不同組裡有同名的項目
        for el, label, item in zip(elements, labels, data["items"]):
            el.label = label
            el.fields = {k: " ".join(values[item["at"]].get(k, "").split()) for k in [*shown, GROUP_FIELD]
                         if k in values[item["at"]]}
        log.info("照組合找到項目 count=%d", len(elements))
        return elements, data

    def _items_to_elements(self, ref: str | None, data: dict, *, by_frame: bool = False) -> list[ScannedElement]:
        """by_frame 時第一個參數直接是框架選擇器。"""
        frame_sel = ref if by_frame else self._ref_frames.get(ref)
        offset = self._frame(frame_sel)[1] if frame_sel else (0.0, 0.0)
        metrics = self._metrics() if frame_sel else logic.Metrics.from_js(data["metrics"])
        url = logic.strip_url(self._frame(frame_sel)[0].url)
        self._next_ref = max(self._next_ref, int(data.get("next") or self._next_ref))
        return [self._to_element(item, metrics, offset, frame_sel, url) for item in data["items"]]

    @_guarded("找同一排的東西時發生錯誤")
    def similar(self, ref: str) -> list[ScannedElement]:
        """同一個表格同一欄、同一個清單同層、相同路徑樣式的元素（含 ref 自己），依畫面順序。
        label 是辨認用的文字：項目自己的文字；同一排有重複的文字時，改用所在列第一個每列都不同的欄。"""
        return self._similar(ref)

    def similar_page(self, ref: str) -> list[ScannedElement]:
        """項目分成好幾組（例如每一週一個清單）時，整頁同一種的項目。沒有別組就回空清單。"""
        return self._similar(ref, wide=True)

    @_guarded("找不到清單")
    def list_anchor(self, element):
        frame, _ = self._frame_for_ref(element.ref)
        selector = frame.evaluate(SCAN_JS, {"mode": "listAnchor", "ref": element.ref})
        if not selector:
            raise NotFound("清單已換頁")
        return replace(element, cues=Cues(css=selector), label="清單項目")

    @_guarded("無法辨認明細頁元素")
    def detail_path(self, ref, strip=()):
        """明細頁上要按的東西。strip 是這一筆專屬的文字（項目名稱），不會存進流程。"""
        frame, selector = self._frame_for_ref(ref)
        path = frame.evaluate(SCAN_JS, {"mode": "detailPath", "ref": ref, "strip": list(strip)})
        if not path:
            raise NotFound("找不到明細頁元素")
        return {**path, "frame": selector}

    def resolve_item(self, ref, path, strip=(), timeout=0):
        return self.resolve_items(ref, path, strip, timeout)[0]

    @_guarded("找不到項目裡的按鈕")
    def resolve_items(self, ref, path, strip=(), timeout=0):
        """這一筆的同一個按鈕（選「全部下載」時是好幾個）。ref 是 None 時在明細頁找，最多等 timeout 秒，等內容出現且不再變。"""
        deadline = time.monotonic() + timeout
        previous = None
        while True:
            data, selector = None, path.get("frame") if ref is None else None
            try:
                if ref is None:
                    frame = self._frame(selector)[0]
                else:
                    frame, selector = self._frame_for_ref(ref)
                data = frame.evaluate(SCAN_JS, {"mode": "resolveItem", "ref": ref, "next": self._next_ref,
                                                "path": path, "strip": list(strip), "detail": ref is None,
                                                "set": self._set_arg(every=True) if ref else None})
            except (NotFound, PlaywrightError):
                if time.monotonic() >= deadline:      # iframe 可能還沒出現，或正在換頁
                    raise
            if data and data.get("items"):
                elements = self._items_to_elements(selector, data, by_frame=True)
                key = [item.get("ref") for item in data["items"]]
                if not timeout or key == previous:
                    return elements
                previous = key
            else:
                previous = None
                if time.monotonic() >= deadline:
                    count = (data or {}).get("count", 0)
                    if count:
                        raise NotFound(f"這裡有 {count} 個一樣的，分不出要哪一個")
                    raise NotFound("這一筆裡沒有示範的元素")
            self.page.wait_for_timeout(100)

    @_guarded("無法辨認這一筆")
    def item_target(self, ref, clicked, wide=False):
        frame, selector = self._frame_for_ref(ref)
        if selector != self._ref_frames.get(clicked):
            return None
        if self._item_set is not None:
            spec, values, _, _ = self._set_of(frame, self._item_set)
            elements, data = self._set_elements(frame, self._item_set, spec, values, clicked)
            return (elements[data["index"]], data["path"]) if data else None
        data = frame.evaluate(SCAN_JS, {"mode": "similar", "ref": ref, "clicked": clicked,
                                        "next": self._next_ref, "wide": wide})
        if not data:
            return None
        i = data["index"]
        items = data["items"]
        item = self._items_to_elements(ref, {**data, "items": [items[i]]})[0]
        item.label = logic.item_labels([x["key"] for x in items], [x["row"] for x in items])[i]
        item.fields = dict(zip(data["columns"] or [], data["fields"]))
        return item, data["path"]

    def items_with_fields(self, ref):
        return self._similar(ref, fields=True)

    def _similar(self, ref: str, wide: bool = False, fields: bool = False) -> list[ScannedElement]:
        self._item_set = None
        frame, _ = self._frame_for_ref(ref)
        data = frame.evaluate(SCAN_JS, {"mode": "similar", "ref": ref, "next": self._next_ref, "asJson": True,
                                        "wide": wide, "fields": fields})
        if isinstance(data, str):
            data = json.loads(data)
        if data is None and wide:
            return []
        if data is None:
            raise NotFound("畫面上找不到這個元素，畫面可能已經換了")
        elements = self._items_to_elements(ref, data)
        keys = [str(item.get("key") or "") for item in data["items"]]
        rows = [item.get("row") or [] for item in data["items"]]
        labels = logic.item_labels(keys, rows)
        for el, label, row in zip(elements, labels, rows):
            el.label = label
            if fields:
                el.fields = dict(zip(data["columns"], row))
        log.info("找到同一排 count=%d", len(elements))
        return elements

    @_guarded("無法回上一頁")
    def back(self) -> None:
        self._click_opener = None
        response = self.page.go_back(wait_until="domcontentloaded", timeout=30000)
        if response is None and self.page.url in ("about:blank", ""):
            raise DriverError("沒有上一頁可以回去")
        self.wait_ready(10)

    @_guarded("無法關閉新分頁")
    def close_popup(self) -> bool:
        """若目前分頁是工具點擊開出來的新分頁且原分頁仍開著，一併關掉同一次點擊開啟的所有新分頁並切回原分頁。"""
        self._click_opener = None
        if self._context is None:
            return False
        page = self._page
        if page is None or page.is_closed():
            open_pages = [p for p in self._context.pages if p in self._host.pages and not p.is_closed()]
            if not open_pages:
                return False
            page = open_pages[-1]
        group = self._popup_openers.get(page)
        if group is None:
            return False
        opener = group[0]
        if opener is None or opener.is_closed():
            self._popup_openers.pop(page, None)
            return False
        targets = [p for p, g in list(self._popup_openers.items()) if g == group]
        if page not in targets:
            targets.append(page)
        closed_count = 0
        for tab in reversed(targets):
            self._popup_openers.pop(tab, None)
            if tab.is_closed():
                continue
            try:
                tab.close()
            except PlaywrightError:
                log.warning("關閉新分頁失敗")
            if not tab.is_closed():
                self._popup_openers[tab] = group
            else:
                closed_count += 1
        if not page.is_closed():
            return False
        self._page = opener
        try:
            opener.bring_to_front()
        except PlaywrightError:
            pass
        log.info("已關閉新分頁並切回原分頁 count=%d", closed_count)
        return True

    @_guarded("無法讀取頁面資訊")
    def page_signature(self) -> dict:
        return {"url": logic.strip_url(self.page.url), "title": self.page.title()}

    def _locate_any(self, cues: Cues, timeout: float = 10) -> ScannedElement:
        """找一個符合的元素（表格多列常共用相同 label，改版後分不出第幾列時取第一列即可）。"""
        try:
            return self.locate(cues, timeout=timeout).element
        except Ambiguous as exc:
            if exc.candidates:
                return exc.candidates[0]
            raise

    @_guarded("找表格的格子時發生錯誤")
    def table_slot(self, cues: Cues, row: int) -> ScannedElement | None:
        base = self._locate_any(cues, timeout=10)
        data = self._element_call(base.ref, "slot", row=int(row), next=self._next_ref)
        if data.get("error"):
            raise DriverError("這個元素不在表格裡，不能逐列填")
        if not data.get("item"):
            return None
        return self._items_to_elements(base.ref, {**data, "items": [data["item"]]})[0]

    @_guarded("無法捲動表格")
    def scroll_table(self, cues: Cues, rows: int) -> None:
        self._click_opener = None
        base = self._locate_any(cues, timeout=10)
        self._element_call(base.ref, "scroll", rows=int(rows))
        self.page.wait_for_timeout(100)

    def _to_action(self, frame: Any, payload: dict) -> UserAction:
        kind = payload.get("kind") if payload.get("kind") in ("click", "input", "key") else "click"
        frame_sel = self._frame_selector(frame)
        element = None
        token = payload.get("token")
        if frame is not None and isinstance(token, str) and _TOKEN.fullmatch(token):
            try:
                picked = frame.evaluate(SCAN_JS, {"mode": "pick", "token": token, "next": self._next_ref})
            except PlaywrightError:
                picked = None   # 點了之後換頁了
            if picked:
                self._next_ref = max(self._next_ref, int(picked["next"]))
                offset = self._frame(frame_sel)[1] if frame_sel else (0.0, 0.0)
                metrics = self._metrics() if frame_sel else logic.Metrics.from_js(picked["metrics"])
                element = self._to_element(picked["item"], metrics, offset, frame_sel,
                                           logic.strip_url(frame.url))
        if element is None and isinstance(payload.get("item"), dict):
            item = dict(payload["item"], ref="")   # 元素已經不在畫面上：只留線索，不給 ref
            metrics = logic.Metrics.from_js(payload.get("metrics") or {})
            url = logic.strip_url(str(payload.get("url") or (frame.url if frame is not None else "")))
            element = self._to_element(item, metrics, (0.0, 0.0), frame_sel, url)
            if frame_sel:
                element.box = None
        if element and payload.get("relative"):
            element.recorded_item = payload["relative"]
        value = payload.get("value")
        return UserAction(kind=kind, element=element, value=None if value is None else str(value)[:10000],
                          intercepted=bool(payload.get("intercepted")))

    @_guarded("無法取得元素位置")
    def screen_box(self, ref: str) -> Box | None:
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            return None
        frame_sel = self._ref_frames.get(ref)
        try:
            frame, offset = self._frame(frame_sel)
        except NotFound:
            return None
        try:
            data = frame.evaluate(RECT_JS, ref)
        except PlaywrightError as exc:
            if _closed(exc):
                raise
            return None
        if data is None:
            return None
        x, y, w, h = (float(v) for v in data["rect"])
        rect = (x + offset[0], y + offset[1], w, h)
        metrics = self._metrics() if frame_sel else logic.Metrics.from_js(data["metrics"])
        if not data["visible"] or not logic.in_viewport(rect, metrics):
            return None
        return logic.to_screen_box(rect, metrics)

    @_guarded("無法取得視窗位置")
    def window_box(self) -> Box | None:
        return logic.window_box_from(self._metrics())

    def move_window(self, box: Box) -> None:
        if self._host.mode == "attached":
            return
        try:
            self._check_thread()
            page = self.page
            dpr = self._metrics().dpr
            session = self._context.new_cdp_session(page)
            try:
                window_id = session.send("Browser.getWindowForTarget")["windowId"]
                session.send("Browser.setWindowBounds", {"windowId": window_id, "bounds": {"windowState": "normal"}})
                session.send("Browser.setWindowBounds",
                             {"windowId": window_id, "bounds": logic.to_window_bounds(box, dpr)})
            finally:
                session.detach()
        except Exception:  # noqa: BLE001 搬不動不影響流程
            log.info("無法移動瀏覽器視窗")

    @_guarded("無法擷取畫面")
    def screenshot(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path))
        return path

    def special(self, name: str, **args: Any) -> Any:
        raise Unsupported("網頁驅動不支援這個動作")
