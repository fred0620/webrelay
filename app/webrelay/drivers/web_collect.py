"""v0.5.0 網頁批次收集驅動（docs/specs/0.5.0.md §2）。

實作 contracts.batch.BatchDriver：
- 單次 evaluate 收集最多 500 筆（_web_collect.js）。
- 同網域與跨網域 iframe：記錄 frame 選擇器，直接在目標 frame 內執行腳本。
- 支援 open shadow root；偵測到 closed shadow root 時回傳明確中文訊息。
- 至少 80% 非空樣本可解析時，自動推論 date / number 型別（`00123` 保留為 text）。
- 換頁（more.next）與捲動／虛擬清單（more.scroll）去重收集。
- 單筆明細共用同一個工具分頁（支援 same / tab / none）。
- 直接帶瀏覽器 Cookie 請求下載並偵測 HTML 錯誤頁；attached 模式可退回點擊下載。
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import unquote, urlsplit

from ..contracts.batch import (
    CollectedBatch,
    DownloadAction,
    FieldSpec,
    FetchResult,
    InferredList,
    Item,
    ItemsSpec,
    ListSnapshot, Condition, GROUP_FIELD, GroupSpec, ItemSet, Level, PickSpec,
    OpenAction, QueryScope,
)
from ..contracts.driver import DriverError, NotFound, PageLoadError, QueryTimeout
from ..filenames import clean_filename, unique_path, with_suffix_from
from ..logs import log
from ..rules.clean import parse_typed_number
from ..rules.conditions import build_key_text, evaluate_pick
from ..rules.dates import parse_date
from ..rules.headings import plain
from ..rules.steps import needs_query_confirmation
from .web import SCAN_JS, PlaywrightError

COLLECT_JS = (Path(__file__).with_name("_web_collect.js")).read_text(encoding="utf-8")
SNAPSHOT_JS = (Path(__file__).with_name("_web_snapshot.js")).read_text(encoding="utf-8")
SNAPSHOT_BYTES = 2 * 1024 * 1024
ITEMS_JS = (Path(__file__).with_name("_web_items.js")).read_text(encoding="utf-8")
BATCH_LIMIT = 500
CLUES = """e => [e.innerText, e.value, e.getAttribute('aria-label'), e.title, e.getAttribute('alt'), ...Array.from(e.labels || [], label => label.innerText),
    ...Array.from(e.querySelectorAll('[alt], [title], [aria-label], svg title'), x => x.getAttribute('alt') || x.getAttribute('title') || x.getAttribute('aria-label') || x.textContent)]"""
# 在欄位裡按 Enter 會送出的那個按鈕
SUBMITS = f"e => {{ const b = e.form && [...e.form.elements].find(x => ['submit', 'image'].includes(x.type)); return b ? ({CLUES})(b) : []; }}"
FIELD_NOW = """e => { const o = e.selectedOptions && e.selectedOptions[0];
    return { value: e.value ?? "", label: o ? (o.label || o.text).trim() : "", state: (e.control || e).checked ? "on" : "off" }; }"""


def _same_value(now: str, wanted: str) -> bool:
    """網站只是換個寫法：1000 → 1,000、2026/1/5 → 2026-01-05、50 → 0050。1 和 12 不一樣。"""
    def parts(text):
        return [str(int(p)) if p.isdecimal() else p.casefold() for p in re.findall(r"\d+|[^\W\d_]+", str(text))]
    return re.sub(r"\W", "", str(now)).casefold() == re.sub(r"\W", "", str(wanted)).casefold() or bool(parts(wanted)) and parts(now) == parts(wanted)


PAGE_TIMEOUT = 30.0
_LEADING_ZERO_CODE = re.compile(r"^0\d+$")
_CONTENT_DISP_RE = re.compile(r"filename\*=(?:UTF-8''|utf-8'')([^;]+)|filename=\"?([^\";]+)\"?", re.IGNORECASE)


STEADY = 0.5             # 列幾秒沒有再變，才算這一頁到齊
LATE_ROWS = 3.0          # 按了下一頁，舊的都在只是多幾列：等這麼久還沒換頁，才當成接在後面的清單
STEP_WAIT = 10.0         # 前一步可能還在載入：等這麼久，要操作的東西才算不見
SETTLE = 5.0             # 一步做完後，等它引起的網路要求，最多這麼久（一直連線的網站不會停）
SHORT_PAGE = 5.0         # 還有下一頁，這一頁卻比別頁少：等這麼久，讓它補齊
LAST_PAGE = 2.0          # 「下一頁」不見或不能按，持續幾秒才算最後一頁
SCROLL_WAIT = 4.0        # 捲到底之後，幾秒沒有再多才算沒有了
LOADING = re.compile(r"(資料|更多)?(正在)?(載入|讀取|加載|加载|查詢)中?.{0,3}|請稍[候後].{0,3}|loading.{0,4}|please wait.{0,3}", re.I)
BLANK = re.compile(r"[.…·\-—_\s]*")


def _guess_field_type(values: list[str]) -> str:
    non_empty = [v.strip() for v in values if v and v.strip()]
    if not non_empty:
        return "text"
    # 開頭為 0 的代碼（例如 00123）一律保留為 text
    if any(_LEADING_ZERO_CODE.match(v) for v in non_empty):
        return "text"
    date_hits = sum(1 for v in non_empty if parse_date(v) is not None)
    if date_hits / len(non_empty) >= 0.8:
        return "date"
    num_hits = sum(1 for v in non_empty if parse_typed_number(v, integer=False) is not None)
    if num_hits / len(non_empty) >= 0.8:
        return "number"
    return "text"


def _parse_suggested_filename(content_disposition: str, url: str, content_type: str) -> str | None:
    if content_disposition:
        m = _CONTENT_DISP_RE.search(content_disposition)
        if m:
            raw = unquote(m.group(1) or m.group(2) or "").strip()
            if raw:
                return clean_filename(raw)
    tail = unquote(Path(urlsplit(url).path).name)
    if tail and "." in tail:
        return clean_filename(tail)
    ext = mimetypes.guess_extension((content_type or "").split(";", 1)[0].strip()) or ""
    if tail:
        return clean_filename(tail + ext)
    return None


def _parse_retry_after(header_val: str | None) -> float | None:
    if not header_val:
        return None
    try:
        secs = float(header_val.strip())
        return min(300.0, max(0.0, secs))
    except ValueError:
        return None


def _looks_like_html(head_bytes: bytes, content_type: str) -> bool:
    ct = (content_type or "").lower()
    if "text/html" in ct or "application/xhtml" in ct:
        return True
    prefix = head_bytes.lstrip()[:64].lower()
    return prefix.startswith((b"<!doctype html", b"<html"))


def _eval_json(scope: Any, expr: str, arg: Any = None) -> dict[str, Any]:
    raw = scope.evaluate(expr, arg) if arg is not None else scope.evaluate(expr)
    if isinstance(raw, str):
        return json.loads(raw)
    return raw if isinstance(raw, dict) else {}


WHOLE_ROW = "整列文字"
_COLLECT_BATCH = "([sel, fields, off, lim]) => window.__webrelayCollect.collectBatch(sel, fields, off, lim)"


def _typed_fields(raw_fields, rows, *, grouped=False):
    """推論欄位型別，並建議辨認欄：連結優先，其次是不重複值最多的欄；分組而會重複時加上組別。"""
    fields: dict[str, FieldSpec] = {}
    for name, spec in raw_fields.items():
        attr = spec.get("attr")
        values = [str(r.get(name, "")) for r in rows]
        kind = "text" if attr in ("href", "src") else _guess_field_type(values)
        fields[name] = FieldSpec(css=str(spec.get("css", "")), attr=attr, type=kind)
    if not fields:
        return fields, []

    def distinct(names):
        return len({tuple(r.get(n, "") for n in names) for r in rows if any(r.get(n, "") for n in names)})
    # 連結最穩定；href="#" 這種每一列都一樣的分不出來。一欄不夠再加一欄，最後才用整列的文字。
    singles = sorted(fields, key=lambda k: fields[k].attr != "href")
    groups = [GROUP_FIELD] if grouped else []
    tries = [[k] for k in singles] + [[*groups, k] for k in singles if groups] + \
        [[a, b] for a in singles for b in singles if a != b] + [[*groups, *singles]]
    if WHOLE_ROW in (rows[0] if rows else {}):
        tries += [[WHOLE_ROW], [*groups, WHOLE_ROW]]
    best, most = tries[0], -1
    for key in tries:
        found = distinct(key)
        if found > most:
            best, most = key, found
        if found == len(rows):
            break
    if WHOLE_ROW in best:
        fields[WHOLE_ROW] = FieldSpec(css="")
    key = best
    return fields, key


def inject_collect(scope: Any) -> None:
    if not scope.evaluate("() => Boolean(window.__webrelayCollect)"):
        scope.evaluate(COLLECT_JS)


def rank_items_in(scope: Any, yes: list[str], no: list[str] | None, frame: str | None) -> list[ItemSet]:
    """在這個框架裡排序。一步一步的流程（web.py）也用這一份。"""
    inject_collect(scope)
    if not scope.evaluate("() => Boolean(window.__webrelayItems)"):
        scope.evaluate(ITEMS_JS)
    data = _eval_json(scope, "([yes, no]) => window.__webrelayItems.rank(yes, no)", [list(yes), list(no or [])])
    if data.get("error"):
        raise DriverError("找不到剛剛點選的元素，請再點一次")
    out, collected = [], {}
    for raw in data["sets"]:
        group = GroupSpec.from_dict(raw["group"]) if raw["group"] else None
        spec = ItemsSpec(row=raw["row"], group=group,
                         fields={k: FieldSpec(css=v["css"], attr=v.get("attr")) for k, v in raw["fields"].items()})
        reads = {**spec.reads(), WHOLE_ROW: {"css": ""}}
        seen = json.dumps([spec.row, reads], sort_keys=True)
        if seen not in collected:
            collected[seen] = _eval_json(scope, _COLLECT_BATCH, [spec.row, reads, 0, 1_000_000]).get("rows") or []
        rows = collected[seen]
        fields, key = _typed_fields(raw["fields"], rows, grouped=group is not None)
        option = ItemSet(
            row=spec.row, fields=fields, count=0, where=[Condition.from_dict(c) for c in raw["where"]],
            group=group, group_name=raw["groupName"], reach=raw["reach"], kind=raw["kind"], value=raw["value"],
            unit=raw["unit"], mixed=raw["mixed"], frame=frame, key=key, sample=raw["sample"], probability=raw["probability"])
        # 說出來的數量要等於之後真的會處理的，所以用同一套挑選規則算
        level = Level(name="", items=option.items(), pick=option.pick())
        option.count = len(evaluate_pick([Item(i, r) for i, r in enumerate(rows)], level).selected)
        option.unclear = max(0, raw["count"] - option.count)
        if option.count >= 2 or option.unclear:
            out.append(option)
    total = sum(option.probability for option in out)
    for option in out:
        option.probability /= total
    return out


def rows_in_set(scope: Any, saved: dict[str, Any]) -> tuple[list[tuple[int, dict[str, str]]], list[int], int]:
    """照存好的組合讀清單：（第幾列, 欄位值）、讀不到組別的是第幾列、篩選前的列數。"""
    inject_collect(scope)
    spec = replace(ItemsSpec.from_dict(saved["items"]), key=[])      # 不去重：畫面上每一個都是一筆
    rows = _eval_json(scope, _COLLECT_BATCH, [spec.row, spec.reads(), 0, 1_000_000]).get("rows") or []
    where = [Condition.from_dict(c) for c in saved.get("where") or []]
    if not where:
        return list(enumerate(rows)), [], len(rows)
    level = Level(name="", items=spec, pick=PickSpec(mode="rules", where=where))
    picked = evaluate_pick([Item(i, r) for i, r in enumerate(rows)], level)
    return [(e.item.index, e.item.raw) for e in picked.selected], [e.item.index for e in picked.undecided], len(rows)


class WebCollectDriver:
    """包住現有 WebDriver 的批次收集驅動，不改動既有 0.3 行為。"""

    _group_of: dict = {}

    def __init__(self, web_driver: Any, *, attached_prefer_click: bool = True):
        self._window: list[tuple[tuple[str, ...], str]] = []
        self._web = web_driver
        self._stop = None
        self._attached_prefer_click = attached_prefer_click
        self._detail_page: Any = None
        self._step_tabs = []
        self._settled = set()
        self._result_frame = None
        self._item_url = None
        self._return_url = None
        self._list_page: Any = None
        self._last_frame_sel: str | None = None
        self._last_row_sel: str | None = None
        self._sizes: dict[int, int] = {}                   # 每一頁讀到幾筆
        self._known_short: dict[int, int] = {}             # 等過了，真的就這麼少的頁
        self.rewind: Callable[[], Any] | None = None       # 清單要先操作才看得到：重新打開並再做一次。由引擎給
        self._made_here = False                            # 清單是在同一頁操作出來的，網頁一重新載入就不見
        self._pending: dict[Any, float] = {}               # 還沒回來的網路要求
        self._tracked: set = set()
        self._endless: set[str] = set()                    # 一直不結束的連線
        self._filled: list[dict] = []                     # 這一頁填過的欄位，按查詢之前再看一次還在不在
        self._ended = False                                # 讀到最後一頁了，不是中途停下
        self.list_notes: list[str] = []                    # 讀到的筆數對不上時，要跟使用者說的話

    def set_stop_event(self, event):
        self._stop = event

    def _check_stop(self):
        if self._stop and self._stop.is_set():
            raise DriverError("已停止")

    @contextmanager
    def _cancel_on_stop(self, obj, method):
        # 同步 Playwright 的阻塞呼叫仍會驅動原事件迴圈。取消也必須在同一迴圈，
        # 不能從停止按鈕所在的執行緒呼叫 Playwright。
        if self._stop is None:
            yield
            return

        async def watch():
            while not self._stop.is_set():
                await asyncio.sleep(.05)
            if method == "stop_loading":
                await obj._impl_obj.send(method="Page.stopLoading", params={}, timeout=500)
            elif method == "dispose":
                await obj._impl_obj.dispose(reason="已停止")
            else:
                await obj._impl_obj.cancel()

        self._check_stop()
        watcher = obj._loop.create_task(watch())
        try:
            yield
        finally:
            watcher.cancel()
            if watcher.done() and not watcher.cancelled():
                watcher.result()

    @contextmanager
    def _navigation(self, page):
        if self._stop is None:
            yield
            return
        self._check_stop()
        session = page.context.new_cdp_session(page)
        try:
            with self._cancel_on_stop(session, "stop_loading"):
                yield
        finally:
            session.detach()
        self._check_stop()

    def _goto(self, page, url, timeout):
        with self._navigation(page):
            page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)

    @property
    def page(self) -> Any:
        return self._web.page

    def _active_page(self, on_detail: bool = False) -> Any:
        if on_detail and self._detail_page is not None and not self._detail_page.is_closed():
            return self._detail_page
        return self._web.page

    def _inject(self, scope: Any) -> None:
        inject_collect(scope)

    @staticmethod
    def _reloaded(scope) -> bool:
        """按了下一頁之後，已經是重新載入好的網頁（不是還停在舊的）。"""
        try:
            return scope.evaluate("!window.__webrelayBeforeNext && document.readyState === 'complete'")
        except Exception:  # noqa: BLE001 正在換頁
            return False

    def _row_identity(self, scope, item):
        spec = self._spec
        key = self._row_key(item.raw, spec)
        if not key and not item.raw and item.row_ref is not None:
            # 舊呼叫者只傳收集時的參照，先轉回快照的辨認欄。
            if 0 <= item.row_ref < len(self._keys):
                key = self._keys[item.row_ref]
        if not key or key not in self._locations:
            raise DriverError("清單上找不到這一筆")
        page_no, url, scroll = self._locations[key]
        reads = spec.reads()
        fields = {k: reads[k] for k in (spec.key or reads)}

        def again():
            """重新打開清單頁、再查一次。各頁的位置留著。"""
            nonlocal scope
            saved = self.position()
            self.rewind()
            self.reposition(saved)
            scope = self._target_frame(self._list_page, self._last_frame_sel)
            self._wait_loaded(scope, spec)

        def turn():
            n = 2
            while n <= page_no and (moved := self._advance(scope, spec, n)):
                n += moved != "same"

        paged = bool(spec.more and spec.more.next)
        # 回到清單時網頁重新載入過，看到的是還沒查詢的樣子。同名的列可能是別年的，不能拿來用
        fresh = self.rewind and self._made_here and not self._touched(self._list_page)
        if fresh:
            again()
            if paged:
                turn()

        def find():
            for batch in self._collect_page_batches(scope, spec, page_no):
                for row in batch.rows:
                    if self._row_key(row, spec) == key:
                        return [spec.row, fields, {k: row[k] for k in fields}]
            return None

        identity = find()
        if identity:
            return identity
        if scroll is not None:
            scope.evaluate("([sel,y]) => window.__webrelayCollect.findScrollContainer(sel).scrollTop = y",
                           [spec.row, scroll])
            self._list_page.wait_for_timeout(120)
            identity = find() or self._scroll_to(scope, spec, find)
            if identity:
                return identity
        elif spec.more and spec.more.next:
            if url and url != self._first_url and scope.url != url:
                with self._navigation(self._list_page):
                    scope.goto(url, wait_until="domcontentloaded")
                identity = find()
                if identity:
                    return identity
            if self.rewind and self._made_here:
                again()
            else:
                with self._navigation(self._list_page):
                    scope.goto(self._first_url, wait_until="domcontentloaded")
                self._wait_loaded(scope, spec)
            turn()
        until = time.monotonic() + (LATE_ROWS if spec.more and spec.more.next else 0)
        while not (identity := find()):                    # 這一頁可能分好幾批才到齊
            if time.monotonic() >= until:
                if not self.rewind or fresh:
                    raise DriverError("清單上找不到這一筆")
                fresh = True                               # 查詢結果頁不能直接用網址重開：從頭查一次再找
                again()
                if paged:
                    turn()
                until = time.monotonic() + LATE_ROWS
            self._check_stop()
            self._list_page.wait_for_timeout(120)
        return identity

    def _scroll_to(self, scope, spec, find):
        """往下捲才載入的清單重新打開後，從頭一段一段捲，直到看到這一筆。"""
        _eval_json(scope, "sel => window.__webrelayCollect.scrollEnd(sel, true)", spec.row)
        quiet = time.monotonic()
        height = None
        while time.monotonic() - quiet < SCROLL_WAIT:
            self._check_stop()
            step = _eval_json(scope, "sel => window.__webrelayCollect.scrollStep(sel)", spec.row)
            self._list_page.wait_for_timeout(120)
            identity = find()
            if identity:
                return identity
            if step.get("moved") or step.get("scrollHeight") != height:
                quiet, height = time.monotonic(), step.get("scrollHeight")
        return None

    def _locate_in_row(self, scope: Any, css: str, item: Item | None):
        if not self._last_row_sel or item is None:
            return scope.locator(css).first if css else scope.locator("body").first, None
        identity = self._row_identity(scope, item)
        token = f"wr-{uuid.uuid4().hex[:12]}"
        ok = scope.evaluate(
            "args => window.__webrelayCollect.markRowTarget(...args)", [identity, css or "", token])
        if not ok:
            raise DriverError("找不到這一筆對應的網頁元素")
        return scope.locator(f'[data-webrelay-target="{token}"]').first, token

    def _mark_target(self, scope, find: dict[str, Any], item: Item | None, *, on_detail: bool, timeout: float = 10):
        """照 find 找示範的那個按鈕。文字、標籤、圖示都要一樣；找不到就說找不到，不改按同位置的。回傳 (元素, 標記, 可直接打開的網址)。"""
        deadline = time.monotonic() + timeout
        token = f"wr-{uuid.uuid4().hex[:12]}"
        strip = [item.raw.get(name, "") for name in find.get("strip", [])] if item else []
        before, again = None, 0
        self._inject(scope)
        while True:
            self._check_stop()
            row = None
            if not on_detail:
                _, row = self._locate_in_row(scope, "", item)
            try:
                found = scope.evaluate(SCAN_JS, {"mode": "targetMark", "find": find, "strip": strip, "token": token, "in": row})
            finally:
                self._clear_mark(scope, row)
            if found["count"] == 1 and (not on_detail or before == found or timeout == 0):      # 明細頁要連兩次一樣，內容才算到齊
                return scope.locator(f'[data-webrelay-target="{token}"]').first, token, found["url"] if find.get("direct") else ""
            before = found
            again += 1                                     # 清單上沒有：可能剛好在重畫，再看兩次
            if time.monotonic() >= deadline or (not on_detail and (found["count"] > 1 or again > 2)):
                self._clear_mark(scope, token)
                raise DriverError(f"這一筆有 {found['count']} 個一樣的，分不出要哪一個" if found["count"] > 1 else "這一筆裡沒有示範的那個按鈕")
            scope.wait_for_timeout(100 if on_detail else 250)

    def has_target(self, find: dict[str, Any], *, item: Item | None, on_detail: bool, timeout: float = 2) -> bool:
        scope = self._target_frame(self._active_page(on_detail), self._result_frame if on_detail else self._last_frame_sel)
        try:
            token = self._mark_target(scope, find, item, on_detail=on_detail, timeout=timeout)[1]
        except DriverError:
            self._check_stop()
            return False
        self._clear_mark(scope, token)
        return True

    def _click(self, scope, find, timeout: float, **how) -> str | None:
        """找到元素再按，回傳標記。清單還在載入時會重畫，剛標記的就不見了：重新找，不要一直等舊的。

        只有 Playwright 說還沒按下去時才重來，不會按兩次。"""
        deadline, missed = time.monotonic() + timeout, 0
        while True:
            self._check_stop()
            left = deadline - time.monotonic()
            try:
                el, tok = find()
            except DriverError:
                missed += 1
                if missed > 2 or left <= 3:
                    raise
                self._list_page.wait_for_timeout(300)
                continue
            try:
                el.click(timeout=max(500, min(3, left) * 1000), **how)
                return tok
            except Exception as exc:
                self._clear_mark(scope, tok)
                if "performing click" in str(exc) or left <= 3:
                    raise

    def _clear_mark(self, scope: Any, token: str | None) -> None:
        if not token:
            return
        try:
            scope.evaluate("tok => window.__webrelayCollect.clearRowTarget(tok)", token)
        except Exception:  # noqa: BLE001 頁面可能已導航
            pass

    def _target_frame(self, page: Any, frame_sel: str | None, *, probe=False) -> Any:
        if not frame_sel:
            return page.main_frame

        def find(frame):
            try:
                handle = frame.query_selector(frame_sel)
                return handle.content_frame() if handle is not None else None
            except Exception:  # noqa: BLE001 框架正在載入，或選擇器其實是框架名稱
                return None

        # iframe 可能在另一個 iframe 裡。先不等待地找一遍，點選前或更新中可能還沒建立。
        for f in page.frames:
            inner = find(f)
            if inner is not None:
                return inner
        if not probe:
            try:
                page.locator(frame_sel).first.wait_for(state="attached", timeout=5000)
                inner = find(page.main_frame)
                if inner is not None:
                    return inner
            except Exception:  # noqa: BLE001
                pass
        # 退回以 URL 或 name 比對（支援跨網域 iframe）
        for f in page.frames:
            if f != page.main_frame and (frame_sel in (f.name or "") or frame_sel in (f.url or "")):
                return f
        if probe:
            return None
        raise DriverError("找不到清單所在的內嵌框架（iframe）")

    def open_url(self, url: str, timeout: float = 30) -> None:
        from ..contracts.model import Start

        self.close_step_tabs()
        self.close_item("tab")
        self._settled.clear()
        self._filled = []
        self._item_url = url
        self._result_frame = None
        self._last_row_sel = None
        if self._list_page is not None and not self._list_page.is_closed():
            # 含片段的同文件導航只改錨點，舊查詢結果仍存在。
            same_document = "#" in url and self._list_page.url.partition("#")[0] == url.partition("#")[0]
            self._track(self._list_page)
            self._web._page = self._list_page              # 不是使用者剛才按出來的那個分頁
            self._goto(self._list_page, url, timeout)
            if same_document:
                with self._navigation(self._list_page):
                    self._list_page.reload(wait_until="domcontentloaded", timeout=timeout * 1000)
            self._web.wait_ready(timeout)
            return
        self._web.open(Start(system="web", url=url), timeout=timeout, navigation_guard=self._navigation)
        self._list_page = self._web.page
        self._track(self._list_page)

    @contextmanager
    def enter_scope(self):
        """內層 enter 可能先換頁再收集。離開該層後，父項目的後續步驟仍在原頁。"""
        depth = self.tab_depth()
        page = self._active_page(True)
        previous = self._detail_page, self._result_frame, self._return_url, self._item_url
        original_url = page.url
        moves = []
        try:
            yield moves
        finally:
            self.close_step_tabs(depth)
            self._detail_page, self._result_frame, self._return_url, self._item_url = previous
            self._web._page = page
            for mode in moves:
                if mode == "tab":
                    break
                if mode == "same":
                    page.go_back(wait_until="domcontentloaded", timeout=10000)
            if "same" in moves and page.url != original_url:
                self._goto(page, original_url, 10)

    @contextmanager
    def inner_list(self, spec, *, item=None, on_timeout=None):
        """每層有自己的列索引、分頁與返回位置。父列的標記保留到子項目全部完成。"""
        child = WebCollectDriver(self._web, attached_prefer_click=self._attached_prefer_click)
        child.set_stop_event(self._stop)
        page = child._list_page = self._active_page(True)
        if not item and not spec.frame and self._result_frame:
            spec = replace(spec, frame=self._result_frame)
        scope = self._target_frame(page, spec.frame or (self._last_frame_sel if item else None))
        token = None
        previous = self._web.page
        try:
            if item is not None and self._last_row_sel:
                _, token = self._locate_in_row(scope, "", item)
                spec = replace(spec, row=f'[data-webrelay-target="{token}"] :is({spec.row})',
                               frame=spec.frame or self._last_frame_sel)
            self._web._page = page
            yield child, child.collect(spec, on_timeout=on_timeout)
        finally:
            child.close_step_tabs()
            self._web._page = previous
            self._clear_mark(scope, token)

    def collect_detail(self, spec, *, item=None, on_timeout=None):
        with self.inner_list(spec, item=item, on_timeout=on_timeout) as (_, batches):
            yield from batches

    def exists(self, css, *, item=None, frame=None, timeout=0):
        page = self._active_page(True)
        deadline = time.monotonic() + timeout
        while True:
            self._check_stop()
            scope = self._target_frame(page, frame or (self._last_frame_sel if item else self._result_frame),
                                       probe=True)
            token = None
            if scope:
                try:
                    root = scope
                    if item is not None and self._last_row_sel:
                        root, token = self._locate_in_row(scope, "", item)
                    if root.locator(css).first.is_visible():
                        return True
                except Exception as exc:
                    raise DriverError(f"無法判斷「{css}」是否存在") from exc
                finally:
                    self._clear_mark(scope, token)
            if time.monotonic() >= deadline:
                return False
            page.wait_for_timeout(60)

    def condition_exists(self, css, *, item=None):
        page = self._active_page(True)
        if self.exists(css, item=item):
            return True
        if (page, css, id(item)) in self._settled:
            return False
        # 未經查詢步驟（例如從起點直接讀取），缺少元素也要先等靜止。
        frame = self._last_frame_sel if item else self._result_frame
        identity = self._row_identity(self._target_frame(page, frame), item) if item and self._last_row_sel else None
        targets = {frame: QueryScope(conditions=[css], optional_only=False, allow_empty=True)}
        self._observe_query(page, targets, identity, None, lambda: "none", frame=frame)
        return self.exists(css, item=item)

    def _step_target(self, step, page, scope, selector):
        """要操作的元素。前一步可能還在載入，所以找不到、還不能按時會等一下；等不到才算不見。"""
        from ..contracts.model import Cues, Context

        name = step.text or step.label or step.css
        deadline, hovered = time.monotonic() + STEP_WAIT, 0.0
        while True:
            self._check_stop()
            problem = f"「{name}」找不到唯一可見的元素"
            try:
                loc = scope.locator(selector)
                count = loc.count()
                if step.kind == "click" and count == 1 and not loc.is_visible() and time.monotonic() - hovered > 2:
                    hovered = time.monotonic()
                    ancestor = loc.locator("xpath=..")
                    while ancestor.count() and not ancestor.is_visible():
                        ancestor = ancestor.locator("xpath=..")
                    if ancestor.count():
                        ancestor.hover(timeout=1500)
                css = selector
                right = count == 1 and loc.is_visible() and not step.chooses and self._says(scope, loc, step)
                if not right and step.kind == "click" and step.like and step.text and selector == step.css:
                    token = self._same_text(scope, step)
                    if token:
                        css = f'[data-webrelay-like="{token}"]'
                        loc = scope.locator(css)
                        count = right = loc.count()
                if count == 1 and loc.is_visible():
                    if loc.evaluate("el => el.type === 'password'"):
                        raise DriverError("不能操作密碼欄位")
                    if step.kind in ("click", "fill", "select") and not loc.is_enabled():
                        problem = f"「{name}」還不能用"
                    else:
                        problem = f"「{name}」的選擇器與文字不符"
                        self._web._page = page
                        if not right:
                            raise NotFound(problem)
                        hit = self._web.locate(Cues(css=css, text=None if css != selector else step.text, label=None if css != selector else step.label), Context(frame=step.frame), timeout=0)
                        # 0.4 定位器可以用其他線索修復；批次操作必須是同一元素。
                        if loc.get_attribute("data-webrelay-ref") == hit.element.ref:
                            return loc, hit.element.ref
            except NotFound:
                pass
            except PlaywrightError:                        # 正在換頁
                if page.is_closed():
                    raise
            if time.monotonic() >= deadline:
                raise DriverError(problem)
            page.wait_for_timeout(100)

    @staticmethod
    def _says(scope, loc, step) -> bool:
        """選擇器找到的元素，寫的字和示範時一樣嗎。選單多了一項之後，同一個位置會是別的選項。"""
        token = uuid.uuid4().hex[:10]
        loc.evaluate("(e, token) => e.setAttribute('data-webrelay-says', token)", token)
        seen = scope.evaluate(SCAN_JS, {"mode": "says", "token": token})
        if not seen:
            return False

        def words(text):
            return " ".join(str(text or "").split())
        if step.kind == "click" and step.text:
            return words(step.text) in {words(seen["text"]), words(seen["value"]), words(seen["label"]), words(seen["all"])}
        if step.kind != "wait" and step.label and seen["label"]:
            return words(step.label) in {words(seen["label"]), words(seen["text"]), words(seen["all"])}
        return True

    @staticmethod
    def _same_text(scope, step) -> str | None:
        """選擇器失效（選單項目的 id 每次不同）：同一種元素、寫著同樣的字、看得見，而且只有一個。"""
        token = uuid.uuid4().hex[:10]
        found = scope.evaluate("""([like, text, token, part]) => {
            const words = (el) => (el.innerText || el.value || "").replace(/\\s+/g, " ").trim();
            // 建議清單：寫的字裡有打的代碼就是它（2330 不能算到 23301）
            const inside = (all) => { for (let at = all.indexOf(text); at >= 0; at = all.indexOf(text, at + 1)) {
                if (!/[A-Za-z0-9]/.test((all[at - 1] || "") + (all[at + text.length] || ""))) return true; } return false; };
            const all = [...document.querySelectorAll(like)].filter((el) => el.checkVisibility({ visibilityProperty: true }) && (part ? inside(words(el)) : words(el) === text));
            const leaf = all.filter((el) => !all.some((other) => other !== el && el.contains(other)));
            if (leaf.length === 1) leaf[0].setAttribute("data-webrelay-like", token);
            return leaf.length;
        }""", [step.like, " ".join(step.text.split()), token, step.chooses])
        return token if found == 1 else None

    def wait_quiet(self, quiet: float = 1.0) -> None:
        """還不知道要讀什麼的時候（建立時）：等網頁一段時間沒有再變。"""
        page = self._active_page(True)
        before, since, end = None, time.monotonic(), time.monotonic() + PAGE_TIMEOUT
        while time.monotonic() < end:
            self._check_stop()
            now = []
            for frame in page.frames:
                try:
                    now.append(frame.evaluate("() => [document.readyState, document.body ? document.body.innerText : '', document.querySelectorAll('[aria-busy=true]').length].join('|')"))
                except PlaywrightError:
                    now.append(None)
            if now != before or any(n is None or not n.startswith("complete") or not n.endswith("|0") for n in now):
                before, since = now, time.monotonic()
            elif time.monotonic() - since >= quiet:
                return
            page.wait_for_timeout(100)

    def _settling(self, page, trigger):
        """做一步，等它引起的網路要求結束。下一步才不會填在馬上要被換掉的欄位裡。"""
        opened = set()

        def begin(request):
            if request.resource_type in ("xhr", "fetch", "document"):
                opened.add(request)

        hooks = (("request", begin), ("requestfinished", opened.discard), ("requestfailed", opened.discard))
        for name, hook in hooks:
            page.context.on(name, hook)
        try:
            outcome = trigger()
            still, end = time.monotonic(), time.monotonic() + SETTLE
            while time.monotonic() < end and time.monotonic() - still < .2:
                self._check_stop()
                self._active_page(True).wait_for_timeout(50)
                if opened:
                    still = time.monotonic()
            return outcome
        finally:
            for name, hook in hooks:
                page.context.remove_listener(name, hook)

    def _keep_filled(self, page) -> None:
        """按查詢之前：先前填的還在不在。選了類別之後，網站可能晚一點才把年度換回預設。"""
        for again in (True, False):
            for entry in self._filled:
                step, scope, selector = entry["step"], entry["scope"], entry["css"]
                if entry["page"] is not page or page.is_closed():
                    continue
                try:
                    now = scope.locator(selector).evaluate(FIELD_NOW, timeout=500)
                except PlaywrightError:                    # 已經不在這一頁了
                    continue
                now = now["state"] if step.state else now["label"] if step.kind == "select" and entry["by"] == "label" else now["value"]
                if now == entry["value"] or (step.kind == "fill" and _same_value(now, entry["value"])):
                    continue
                name = step.label or step.text or step.css
                if not again:
                    raise DriverError(f"「{name}」填好之後，又被網頁改掉了")
                if entry["chosen"]:                        # 選好的建議被清掉了，再打一次也選不到
                    raise DriverError(f"「{name}」選好之後，又被網頁改掉了")
                self._settling(page, lambda s=step, c=scope, q=selector: self._put(s, c.locator(q), page))

    def _remember(self, step, scope, selector, page, by=None) -> None:
        """記住填了什麼。同一組單選換了別的，前一個就不算。"""
        def still(entry):
            if entry["css"] == selector and entry["scope"] is scope:
                return False
            if not (step.state and entry["step"].state):
                return True
            try:
                return scope.locator(entry["css"]).evaluate(FIELD_NOW, timeout=500)["state"] == entry["value"]
            except PlaywrightError:
                return False
        self._filled = [e for e in self._filled if still(e)]
        self._filled.append({"step": step, "scope": scope, "css": selector, "page": page, "by": by, "chosen": False, "value": step.state or step.value})

    def _put(self, step, loc, page) -> str | None:
        """填一格。回傳下拉選單是用名稱還是值對到的。"""
        if step.state:
            if loc.evaluate(FIELD_NOW)["state"] != step.state:
                loc.click(timeout=3000)
            return None
        if step.kind == "fill":
            loc.fill(step.value, timeout=3000)
            if loc.input_value() != step.value and re.sub(r"\W", "", loc.input_value()).casefold() != re.sub(r"\W", "", step.value).casefold():
                raise DriverError(f"「{step.label or step.css}」填不進「{step.value}」")
            return None
        end = time.monotonic() + STEP_WAIT
        while True:                                        # 選項可能要等上一格選好才載入
            by = loc.evaluate("""(e, v) => { const all = Array.from(e.options); return all.some(o => (o.label || o.text).trim() === v) ? "label"
                : all.some(o => o.value === v) ? "value" : null; }""", step.value)
            if by:
                break
            if time.monotonic() >= end:
                raise DriverError(f"「{step.label or step.css}」裡沒有「{step.value}」這個選項")
            self._check_stop()
            page.wait_for_timeout(100)
        index = loc.evaluate("(e, [v, by]) => Array.from(e.options).findIndex(o => (by === 'label' ? (o.label || o.text).trim() : o.value) === v)", [step.value, by])
        loc.select_option(index=index, timeout=3000)
        return by

    def _track(self, page) -> None:
        """記住網頁現在有哪些要求還沒回來。"""
        context = page.context
        if context in self._tracked:
            return
        self._tracked.add(context)
        self._pending = {}

        def begin(request):
            if request.resource_type in ("xhr", "fetch"):
                self._pending[request] = time.monotonic()

        def end(request):
            self._pending.pop(request, None)

        for name, hook in (("request", begin), ("requestfinished", end), ("requestfailed", end)):
            context.on(name, hook)

    def _own_loading(self, page) -> None:
        """網頁自己還在載入預設內容時先不要操作，不然晚到的預設內容會被當成查詢結果。一直不結束的連線等過一次就不再等。"""
        def waiting():
            out = []
            for request in list(self._pending):
                try:
                    if request.frame.page is page and request.url.partition("?")[0] not in self._endless:
                        out.append(request)
                except PlaywrightError:                    # 那一頁已經換掉了
                    self._pending.pop(request, None)
            return out

        end = time.monotonic() + STEP_WAIT
        while found := waiting():
            self._check_stop()
            if time.monotonic() >= end:
                self._endless.update(r.url.partition("?")[0] for r in found)
                return
            page.wait_for_timeout(80)

    def page_step(self, step, *, item=None, targets=None, note=None):
        """targets 是後面要讀的區塊。有給就等這次操作的查詢結果出現，再回傳。"""
        self._settled.clear()
        page = self._active_page(True)
        self._track(page)
        if step.kind != "wait":
            self._own_loading(page)
        if not targets:
            return self._page_step(step, item=item) if step.kind == "wait" else self._settling(page, lambda: self._page_step(step, item=item))
        identity = None
        if item is not None and self._last_row_sel:
            # 在清單的一列裡操作：只看同一筆，別列的變化不算。
            frame = step.frame or self._last_frame_sel
            identity = self._row_identity(self._target_frame(page, frame), item)
            targets = {name or frame: scope for name, scope in targets.items()}

        return self._observe_query(page, targets, identity, note, lambda: self._page_step(step, item=item),
                                   frame=step.frame, page_scope=step.then == "same", item=item)

    def open_query(self, item, action, targets, note, direct_url=None):
        return self._observe_query(
            self._active_page(True), targets, None, note,
            lambda: self.open_item(item, action, direct_url=direct_url), page_scope=True,
        )

    def _observe_query(self, page, targets, identity, note, trigger, *, frame=None, page_scope=False, item=None):
        # 同頁切換到明細後，目標已不在原本那一列。換文件則不可沿用舊文件的快照。
        if page_scope:
            identity = None
        before = self._query_snapshot(page, targets, identity)
        page.evaluate("window.__webrelaySameDocument = true")
        requests = {"open": set(), "seen": False, "ended": 0.0}
        context = page.context
        existing = set(context.pages) - {page}

        def begin(request):
            if request.resource_type not in ("xhr", "fetch", "document"):
                return
            try:
                if request.frame.page in existing:
                    return
            except Exception:
                # 新分頁的第一個 document 要求送出時還沒有 frame。
                if request.resource_type != "document":
                    return
            requests["open"].add(request)
            requests["seen"] = True

        def end(request):
            if request in requests["open"]:
                requests["open"].discard(request)
                requests["ended"] = time.monotonic()

        hooks = (("request", begin), ("requestfinished", end), ("requestfailed", end))
        for name, hook in hooks:
            context.on(name, hook)
        try:
            outcome = trigger()
            if outcome == "tab" or (outcome == "same" and not self._same_document(page)):
                page = self._active_page(True)
                before = ({}, set(), False)
                identity = None
            elif identity is None:
                self._result_frame = frame
            total = sum(len(t.fields) + len(t.rows) + len(t.links) + len(t.conditions) for t in targets.values())
            def snapshot():
                return self._query_snapshot(page, targets, identity)
            waited = self._wait_for_query(page, snapshot, total, before, requests,
                                          allow_empty=all(t.allow_empty for t in targets.values()),
                                          optional_only=all(t.optional_only for t in targets.values()))
            self._settled = {(page, css, id(item if identity else None))
                             for scope in targets.values() for css in scope.conditions}
            if waited == "no_data":
                return waited
            if waited and note:
                note(waited)
            return outcome
        finally:
            for name, hook in hooks:
                context.remove_listener(name, hook)

    @staticmethod
    def _same_document(page):
        """網址改變不代表換頁；只用 pushState 的網站仍留著舊內容。"""
        try:
            return page.evaluate("window.__webrelaySameDocument === true")
        except Exception:  # noqa: BLE001 正在換頁
            return False

    def _page_step(self, step, *, item=None):
        page = self._active_page(True)
        if step.kind == "wait" and not item and not step.frame and self._result_frame:
            step = replace(step, frame=self._result_frame)
        scope = self._target_frame(page, step.frame or (self._last_frame_sel if item else None))
        token = None
        try:
            self._check_stop()
            selector = step.css
            if item is not None and self._last_row_sel:
                _, token = self._locate_in_row(scope, "", item)
                selector = f'[data-webrelay-target="{token}"] :is({step.css})'
                step = replace(step, frame=step.frame or self._last_frame_sel)
            if step.kind == "wait":
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    self._check_stop()
                    if step.no_data and scope.locator(step.no_data).first.is_visible():
                        return "no_data"
                    if scope.locator(selector).first.is_visible():
                        self._step_target(step, page, scope, selector)
                        self._result_frame = step.frame
                        return "none"
                    page.wait_for_timeout(80)
                raise DriverError(f"等待「{step.css}」逾時")
            loc, ref = self._step_target(step, page, scope, selector)
            page.evaluate("window.__webrelayTouched = true")
            if step.kind in ("click", "key") and item is None:
                self._keep_filled(page)
            if step.kind == "click" and step.state:
                self._remember(step, scope, selector, page)
                if loc.evaluate(FIELD_NOW)["state"] == step.state:
                    return "none"
            if step.kind == "click":
                clues = loc.evaluate(CLUES)
                if not step.query and needs_query_confirmation(
                    *clues, step.text, step.label, step.title, selector=step.css
                ):
                    raise DriverError("這個按鈕可能改動資料，尚未確認只是查詢")
                self._return_item = item
                previous_url = page.url
                outcome = self._web.act(
                    ref, expect=step.then if step.then in ("same", "tab") else None,
                    timeout=30 if step.then == "tab" else None, check_stop=self._check_stop,
                )
                if step.state and outcome.kind == "none" and loc.evaluate(FIELD_NOW)["state"] != step.state:
                    raise DriverError(f"「{step.label or step.text or step.css}」按了沒有反應")
                if step.chooses and outcome.kind == "none" and self._filled:
                    page.wait_for_timeout(300)             # 選了之後，欄位換成它帶出來的字：之後照這個核對
                    last = next((e for e in reversed(self._filled) if e["step"].kind == "fill" and e["page"] is page), None)
                    if last:
                        try:
                            last.update(value=last["scope"].locator(last["css"]).evaluate(FIELD_NOW, timeout=500)["value"], chosen=True)
                        except PlaywrightError:
                            self._filled.remove(last)
                self._result_frame = None
                if outcome.kind == "tab":
                    child = self._web.page
                    self._step_tabs.append((page, child))
                    self._detail_page = child
                    child.wait_for_load_state("domcontentloaded", timeout=30000)
                elif step.then == "tab":
                    raise DriverError("沒有開啟預期的明細分頁")
                elif outcome.kind == "same" or step.then == "same":
                    self._return_url = previous_url
                    self._detail_page = page
                    page.wait_for_load_state("domcontentloaded", timeout=30000)
                self._item_url = self._active_page(True).url
                return "same" if step.then == "same" and outcome.kind == "none" else outcome.kind
            if step.kind in ("fill", "select"):
                by = self._put(step, loc, page)
                if item is None:
                    self._remember(step, scope, selector, page, by)
            elif step.kind == "key":
                if step.value == "Enter" and not step.query and needs_query_confirmation(step.submits, *loc.evaluate(SUBMITS)):
                    raise DriverError("按 Enter 可能改動資料，尚未確認只是查詢")
                loc.press(step.value, timeout=3000)
            return "none"
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"無法操作「{step.label or step.text or step.css}」") from exc
        finally:
            self._clear_mark(scope, token)

    def close_step_tabs(self, depth=0):
        while len(self._step_tabs) > depth:
            parent, child = self._step_tabs.pop()
            if self._list_page is child:
                self._list_page = parent
            if not child.is_closed():
                child.close()
            self._web._page = parent
            self._detail_page = parent if parent is not self._list_page else None

    def tab_depth(self):
        return len(self._step_tabs)

    def infer_row(self, examples: list[str], *, frame: str | None = None) -> InferredList:
        page = self._active_page(False)
        scope = self._target_frame(page, frame)
        self._inject(scope)
        if len(examples) > 1:
            # 兩個範例可能在不同的組；只看共同的上層會把「組」當成項目。
            whole = next((x for x in self.rank_items(examples, frame=frame) if (x.reach, x.kind) == ("page", "all")), None)
            if whole is not None:
                sample = _eval_json(scope, _COLLECT_BATCH, [whole.row, whole.items().reads(), 0, 20])
                return InferredList(row=whole.row, fields=whole.fields, frame=frame, count=whole.count,
                                    sample_rows=list(sample.get("rows") or []), key_suggestion=whole.key,
                                    group=whole.group)
        data = _eval_json(scope, "sels => window.__webrelayCollect.inferRow(sels)", examples)
        if data.get("closedShadow"):
            raise DriverError("這個元件在封閉的 Shadow DOM 裡面，目前無法自動讀取")
        if data.get("error"):
            raise DriverError("找不到剛剛點選的元素，請再點一次")
        sample_rows: list[dict[str, str]] = list(data.get("sampleRows") or [])
        fields, key_sug = _typed_fields(data.get("fields") or {}, sample_rows)
        return InferredList(
            row=str(data.get("row", "")),
            fields=fields,
            frame=frame,
            count=int(data.get("count", 0)),
            sample_rows=sample_rows,
            key_suggestion=key_sug,
        )

    def rank_items(self, yes: list[str], no: list[str] | None = None, *, frame: str | None = None) -> list[ItemSet]:
        """§2.1：點選的項目可能是哪幾種組合，最可能的在前面。計分在 _web_items.js。"""
        return rank_items_in(self._target_frame(self._active_page(False), frame), yes, no, frame)

    # ---------- 建立流程時用（engine/collect.py） ----------

    def adopt(self) -> None:
        """從使用者已經開著的分頁開始：把它當成清單頁。"""
        self._list_page = self._web.page
        self._detail_page = None

    def entered(self) -> None:
        """先做的操作做完了：清單可能在它打開的分頁裡。"""
        page = self._web.page
        if self._step_tabs and page is self._step_tabs[-1][1]:
            self._list_page = page
        if self._detail_page is self._list_page:
            self._detail_page = None
        self._made_here = self._touched(page)

    @staticmethod
    def _touched(page) -> bool:
        """這一頁載入之後，有沒有在上面操作過。"""
        try:
            return page.evaluate("window.__webrelayTouched === true")
        except PlaywrightError:                            # 正在換頁
            return False

    def on_list(self) -> None:
        """使用者接下來要點的是清單頁。"""
        if self._list_page is not None and not self._list_page.is_closed():
            self._web._page = self._list_page

    def on_detail(self) -> None:
        """使用者接下來要點的是打開的那一頁。"""
        if self._detail_page is not None and not self._detail_page.is_closed():
            self._web._page = self._detail_page

    def find_like(self, ref: str, row: str | None, strips: list[list[str]]) -> dict[str, Any] | None:
        """要按的東西怎麼認（open／download 的 find）。choices 是有好幾個一樣時可以怎麼分。

        row 是清單列的選擇器，strips 是每一列專屬的字；在打開的那一頁時 row 是 None，只有一份。"""
        frame, _ = self._web._frame_for_ref(ref)
        self._inject(frame)
        return frame.evaluate(SCAN_JS, {"mode": "targetPath", "ref": ref, "row": row, "strip": strips[0] if strips else [], "strips": strips})

    def survey(self, field: FieldSpec) -> dict[str, Any]:
        """打開的這一頁上，同名的值各在哪一列、哪個小標題底下（places），以及周圍固定的字（frame）。"""
        scope = self._target_frame(self._active_page(True), self._result_frame)
        self._inject(scope)
        return _eval_json(scope, "spec => window.__webrelayCollect.surveyValue(spec, document)", {"css": field.css, "label": field.label, "tag": field.tag})

    def places_like(self, find: dict[str, Any], item: Item) -> list[dict[str, str]]:
        """打開的這一頁上，和示範同一種的按鈕各在哪裡。"""
        scope = self._target_frame(self._active_page(True), self._result_frame)
        self._inject(scope)
        return scope.evaluate(SCAN_JS, {"mode": "targetPlaces", "want": find["want"], "strip": [item.raw.get(k, "") for k in find.get("strip", [])]})

    def list_url(self) -> str | None:
        """清單頁現在的網址；分頁關掉了就是 None。"""
        page = self._list_page
        return None if page is None or page.is_closed() else page.url

    def whereabouts(self) -> tuple[Any, str]:
        """使用者現在在哪個分頁、哪個網址（錄製時看上一步有沒有換頁）。"""
        return self._web.page, self._web.page.url

    def close_tabs(self, tabs: list) -> None:
        for page in tabs:
            if page is not self._list_page and not page.is_closed():
                page.close()

    def title(self) -> str:
        return self._web.page.title()[:120]

    def next_control(self, spec: ItemsSpec, ref: str | None = None) -> dict[str, Any] | None:
        """清單的「下一頁」怎麼認：{next, text}。ref 是使用者指的；沒有就找常見的寫法，找不到回 None。"""
        scope = self._target_frame(self.page, spec.frame)
        if ref:
            scope, _ = self._web._frame_for_ref(ref)
        self._inject(scope)
        found = _eval_json(scope, "args => window.__webrelayCollect.findNextControl(args)", [spec.row or "", ref])
        if found.get("problem"):
            raise DriverError(found["problem"])
        return found if found.get("next") else None

    def grows(self, spec: ItemsSpec) -> bool:
        """往下捲會不會再多出幾筆。看完捲回最上面。"""
        scope = self._target_frame(self.page, spec.frame)
        before = {self._row_key(r, spec) for r in self.rows_now(spec)}
        if not _eval_json(scope, "sel => window.__webrelayCollect.scrollEnd(sel)", spec.row or "").get("can"):
            return False
        more, deadline = False, time.monotonic() + 3
        while not more and time.monotonic() < deadline:
            self._check_stop()
            self._list_page.wait_for_timeout(120)
            more = bool({self._row_key(r, spec) for r in self.rows_now(spec)} - before)
        _eval_json(scope, "sel => window.__webrelayCollect.scrollEnd(sel, true)", spec.row or "")
        self._list_page.wait_for_timeout(120)
        return more

    def rows_now(self, spec: ItemsSpec) -> list[dict[str, str]]:
        """網頁上現在看得到的列，照順序。"""
        return [row for batch in self._collect_page_batches(self._target_frame(self.page, spec.frame), spec, 1, everything=True) for row in batch.rows]

    def show_row(self, item: Item) -> None:
        """清單有好幾頁：翻到這一筆所在的那一頁。"""
        self._row_identity(self._target_frame(self._active_page(False), self._last_frame_sel), item)

    def position(self) -> dict[str, Any]:
        """剛收集好的清單：每一筆在哪一頁。執行別的流程之後用 reposition 放回來，不用整份重讀。"""
        return {k: getattr(self, k) for k in ("_spec", "_keys", "_locations", "_first_url", "_last_row_sel", "_last_frame_sel", "_sizes", "_known_short")}

    def reposition(self, saved: dict[str, Any]) -> None:
        for name, value in saved.items():
            setattr(self, name, value)

    def choices(self, wanted: list[str], unwanted: list[str] | None = None) -> list[ItemSet]:
        """點到的元素（ref）可能是哪幾種清單，最可能的在前面。"""
        frame, selector = self._web._frame_for_ref(wanted[0])
        if any(self._web._ref_frames.get(ref) != selector for ref in [*wanted, *(unwanted or [])]):
            raise DriverError("這幾個在不同的框架裡，不能算同一份清單")
        css = [[f'[data-webrelay-ref="{ref}"]' for ref in refs] for refs in (wanted, unwanted or [])]
        return rank_items_in(frame, *css, selector)

    def describe(self, ref: str, spec: ItemsSpec | None = None, *, work: bool = False, own: list[str] | None = None) -> dict[str, Any] | None:
        """使用者點的元素怎麼記。給 spec 時找它在清單的哪一列、列裡的路徑；沒在列裡時 row 是 None、css 從整頁算。"""
        frame, _ = self._web._frame_for_ref(ref)
        self._inject(frame)
        fields = {k: {"css": v.css, "attr": v.attr} for k, v in spec.fields.items()} if spec else {}
        return _eval_json(frame, "args => window.__webrelayCollect.describeTarget(args)", [ref, spec.row if spec else None, fields, work, own or []])

    def _collect_page_batches(self, scope: Any, spec: ItemsSpec, page_no: int, *, everything=False) -> Iterator[CollectedBatch]:
        """網頁上現在的列。「載入中…」那種列不是資料，不算進來（everything 時照網頁的順序全部給）。"""
        self._inject(scope)
        self._waiting_row = False
        fields_payload = spec.reads()
        offset = 0
        while True:
            data = _eval_json(
                scope,
                "([sel, fields, off, lim]) => window.__webrelayCollect.collectBatch(sel, fields, off, lim)",
                [spec.row or "", fields_payload, offset, BATCH_LIMIT],
            )
            rows = list(data.get("rows") or [])
            if not offset:
                self._carry_groups(rows, spec, int(data.get("unheaded", 0)))
            total = int(data.get("total", 0))
            if not rows and offset == 0:
                yield CollectedBatch(rows=[], page=page_no, page_url=data.get("pageUrl"), title=data.get("title"))
                return
            if not rows:
                return
            waiting = set(data.get("waiting") or [])
            real = [r for n, r in enumerate(rows) if n not in waiting and not LOADING.fullmatch(self._key_words(r, spec))]
            self._waiting_row |= len(real) < len(rows)
            yield CollectedBatch(rows=rows if everything else real, page=page_no, page_url=data.get("pageUrl"), title=data.get("title"))
            offset += len(rows)
            if offset >= total:
                return

    def _carry_groups(self, rows: list[dict[str, str]], spec: ItemsSpec, blank: int) -> None:
        """虛擬清單往下捲後，組名那一列已不在網頁裡。用和上一個畫面重疊的那幾列，接續原來的組名。

        `blank` 是開頭有幾列在網頁上找不到標題；有標題但沒有字的是另一組，不能沿用前一組。
        只比對連續的位置，不靠單一連結或名稱認：同一份文件可能列在兩組裡。接不上就留白，之後列為無法判斷。
        """
        if spec.group is None or not spec.group.before or not (spec.more and spec.more.scroll):
            return
        now = [tuple(v for k, v in row.items() if k != GROUP_FIELD) for row in rows]
        if blank:
            old = self._window
            for size in range(min(len(old), len(now)), 1, -1):      # 至少重疊兩列才算接得上
                if [x for x, _ in old[-size:]] == now[:size]:
                    # 標題都在後面，所以開頭這幾列是同一組
                    names = {group for _, group in old[-size:][:blank]}
                    if len(names) == 1:
                        for row in rows[:blank]:
                            row[GROUP_FIELD] = next(iter(names))
                    break
        self._window = [(x, row[GROUP_FIELD]) for x, row in zip(now, rows)]

    def _row_key(self, row: dict[str, str], spec: ItemsSpec) -> str:
        if spec.key:
            return build_key_text([row.get(k, "") for k in spec.key])
        return build_key_text(list(row.values()))

    def collect(self, spec: ItemsSpec, *, on_timeout=None) -> Iterator[CollectedBatch]:
        self.lost_position = False
        self._late: list[dict[str, str]] = []
        self._spec = spec
        self._keys = []
        self._locations = {}
        self._window = []
        scope = self._target_frame(self.page, spec.frame)
        self._first_url = scope.url
        self._sizes = {}
        self._known_short = {}
        self._ended = False
        self.list_notes = []
        for batch in self._collect_batches(spec, on_timeout=on_timeout):
            scroll = None
            if spec.more and spec.more.scroll:
                scroll = scope.evaluate("sel => window.__webrelayCollect.findScrollContainer(sel).scrollTop", spec.row)
            for row in batch.rows:
                key = self._row_key(row, spec)
                self._keys.append(key)
                self._locations.setdefault(key, (batch.page, batch.page_url, scroll))
            yield batch
        if self._ended or not spec.more:
            self.list_notes = self._check_amount(self._target_frame(self._list_page, spec.frame), spec)

    def _check_amount(self, scope, spec) -> list[str]:
        """讀完之後和網頁自己寫的總數、別頁的筆數核對。對不上就說出來，不能靜靜當成全部。"""
        got = len(self._keys)
        try:
            total = _eval_json(scope, "sel => window.__webrelayCollect.listTotal(sel)", spec.row or "")
        except Exception:  # noqa: BLE001 核對不到總數不影響讀到的資料
            total = None
        if total:
            return [f"網頁寫共 {total} 筆，只讀到 {got} 筆。請核對有沒有漏。"] if total > got else []
        most = max(self._sizes.values(), default=0)
        few = [str(n) for n, size in self._sizes.items() if size < most and n != max(self._sizes)]
        return [f"第 {'、'.join(few[:5])}{' 頁等' if len(few) > 5 else ' 頁'}的筆數比別頁少，可能沒有載入完。請核對有沒有漏。"] if few else []

    def _collect_batches(self, spec: ItemsSpec, *, on_timeout=None) -> Iterator[CollectedBatch]:
        page = self._active_page(False)
        self._list_page = page
        self._last_frame_sel = spec.frame
        self._last_row_sel = spec.row
        scope = self._target_frame(page, spec.frame)
        self._inject(scope)
        more = spec.more

        if more is None:
            yield from self._collect_page_batches(scope, spec, page_no=1)
            return

        if more.scroll:
            max_items = more.max_items or float("inf")
            seen_keys: set[str] = set()
            total_emitted = 0
            stagnant = 0
            moved_without_new = 0
            fields_payload = spec.reads()
            while total_emitted < max_items:
                new_rows: list[dict[str, str]] = []
                last_url = None
                last_title = None
                for batch in self._collect_page_batches(scope, spec, page_no=1):
                    last_url = batch.page_url
                    last_title = batch.title
                    for r in batch.rows:
                        rk = self._row_key(r, spec)
                        if rk and rk in seen_keys:
                            continue
                        if rk:
                            seen_keys.add(rk)
                        new_rows.append(r)
                        if total_emitted + len(new_rows) >= max_items:
                            break
                    if total_emitted + len(new_rows) >= max_items:
                        break
                if new_rows:
                    total_emitted += len(new_rows)
                    stagnant = 0
                    moved_without_new = 0
                    yield CollectedBatch(
                        rows=new_rows,
                        page=1,
                        page_url=last_url,
                        title=last_title,
                        limit_reached=f"已達 {max_items} 筆上限" if total_emitted >= max_items else None,
                    )
                    if total_emitted >= max_items:
                        return
                # 捲動清單本身的可捲動容器，最多等 3 秒看有沒有新 key 出現（掃描所有批次，超過 500 列也能偵測）
                scroll_info = _eval_json(scope, "sel => window.__webrelayCollect.scrollStep(sel)", spec.row or "")
                still_scrolling = bool(scroll_info.get("moved") and not scroll_info.get("atBottom"))
                deadline = time.monotonic() + (0.15 if still_scrolling else SCROLL_WAIT)
                got_more = False
                while time.monotonic() < deadline:
                    self._check_stop()
                    page.wait_for_timeout(120)
                    self._inject(scope)
                    off = 0
                    while True:
                        probe = _eval_json(
                            scope,
                            "([sel, fields, off, lim]) => window.__webrelayCollect.collectBatch(sel, fields, off, lim)",
                            [spec.row or "", fields_payload, off, BATCH_LIMIT],
                        )
                        probe_rows = probe.get("rows") or []
                        if not off:
                            self._carry_groups(probe_rows, spec, int(probe.get("unheaded", 0)))
                        probe_total = int(probe.get("total", 0))
                        for r in probe_rows:
                            rk = self._row_key(r, spec)
                            if rk and rk not in seen_keys:
                                got_more = True
                                break
                        if got_more or not probe_rows:
                            break
                        off += len(probe_rows)
                        if off >= probe_total:
                            break
                    if got_more:
                        break
                if got_more:
                    stagnant = 0
                    moved_without_new = 0
                elif still_scrolling and moved_without_new < 200:
                    moved_without_new += 1
                    continue
                else:
                    stagnant += 1
                    if stagnant >= (1 if not scroll_info.get("moved") else 2):      # 到底了，也等過了
                        self._ended = True
                        return
            return

        # more.next 分頁模式
        max_pages = more.max_pages
        seen_pages = set()
        shown: list[str] = []
        moved: bool | str = True
        grown = False
        page_no = 1
        self._wait_loaded(scope, spec)
        while True:
            batches = list(self._collect_page_batches(scope, spec, page_no=page_no))
            now = [row for batch in batches for row in batch.rows]
            signature = tuple(tuple(row.items()) for row in now)
            if signature in seen_pages:
                self._ended = True
                return
            seen_pages.add(signature)
            keys = [self._row_key(row, spec) for row in now]
            if moved == "same":                            # 同一頁又多出來的：只留還沒給過的，不管插在哪裡
                left = Counter(shown)
                fresh = []
                for key in keys:
                    fresh.append(left[key] <= 0)
                    left[key] -= 1
            elif shown and not Counter(shown) - Counter(keys):       # 「載入更多」是接在後面：前面那些都還在，只給多出來的
                left, fresh, grown = Counter(shown), [], True
                for key in keys:
                    fresh.append(left[key] <= 0)
                    left[key] -= 1
            else:
                fresh = [True] * len(keys)
            if not grown:                                  # 接在後面的清單沒有「每頁幾筆」
                self._sizes[page_no] = len(keys)
            else:
                self._sizes = {}
            shown, marks = keys, iter(fresh)
            for batch in batches:
                batch.rows = [row for row in batch.rows if next(marks)]
            if page_no == max_pages and batches:
                batches[-1].limit_reached = f"已達 {max_pages} 頁上限"
            yield from batches
            if page_no == max_pages:
                return
            moved = self._advance(scope, spec, page_no + 1, on_timeout=on_timeout)
            if not moved:
                self._ended = moved is False
                return
            if self._late:                                 # 按下一頁之後，原來那一頁才冒出來的
                yield CollectedBatch(rows=self._late, page=page_no, page_url=batches[-1].page_url, title=batches[-1].title)
                self._sizes[page_no] = self._sizes.get(page_no, 0) + len(self._late)
            page_no += moved != "same"

    @staticmethod
    def _key_words(row, spec) -> str:
        return "".join(str(row.get(k, "")) for k in (spec.key or row)).strip()

    def _loading(self, rows, spec) -> bool:
        """還有「載入中…」的列，或整頁都是空白的列：資料還沒到。"""
        return self._waiting_row or bool(rows) and all(BLANK.fullmatch(self._key_words(r, spec)) for r in rows)

    def _wait_loaded(self, scope, spec) -> None:
        deadline = time.monotonic() + PAGE_TIMEOUT
        while time.monotonic() < deadline and self._loading([r for b in self._collect_page_batches(scope, spec, 1) for r in b.rows], spec):
            self._check_stop()
            self._list_page.wait_for_timeout(100)

    def _seems_short(self, spec, page_no: int, size: int) -> bool:
        """這一頁比別頁少。每頁筆數本來就不一定的網站，等過兩次都沒有補就不再等。"""
        usual = max([spec.more.size or 0, *self._sizes.values()])
        return size < usual and len(self._known_short) < 2 and self._known_short.get(page_no) != size

    def _press_next(self, scope, spec, keys, before, page_no) -> str:
        """按下一頁。按之前這一頁要到齊：列又多了就回傳 "more"，先收那幾筆。

        找不到或不能按，要持續一陣子才算最後一頁：很多網站的按鈕比資料晚出現。"""
        since = time.monotonic()
        short = self._seems_short(spec, page_no, len(before))
        while True:
            self._check_stop()
            done, status, waited = False, "", time.monotonic() - since
            try:
                # 先記下列的樣子再讀：讀完到按下去之間有任何改變，網頁裡會擋下來
                stamp = _eval_json(scope, "sel => window.__webrelayCollect.rowsStamp(sel)", spec.row)
                if keys() != before:
                    return "more"
                patient = waited < PAGE_TIMEOUT / 3        # 一直說自己在忙、或每一刻都在變的網頁，等夠久就按
                if not (self._waiting_row and patient):
                    status = _eval_json(scope, "args => window.__webrelayCollect.clickNextControl(...args)",
                                        [spec.more.next, spec.more.text, spec.row, stamp if patient else None, short and waited < SHORT_PAGE]).get("status")
                if status == "clicked":
                    if short:
                        self._known_short[page_no] = len(before)
                    return "clicked"
                done = scope.evaluate("document.readyState === 'complete'") and status in ("missing", "disabled")
            except Exception:  # noqa: BLE001 網頁正在換
                self._check_stop()
            if waited >= (LAST_PAGE if done else PAGE_TIMEOUT):
                return "end"
            self._list_page.wait_for_timeout(120)

    def _advance(self, scope, spec, page_no, *, on_timeout=None):
        """翻到下一頁。False 是沒有了，None 是等不到、使用者說先這樣；"same" 是還在這一頁，但又多出幾筆。

        按下去之後原來那一頁才冒出來的列放在 _late，不能跟著換頁不見。"""
        self._late = []
        page = self._list_page
        asking: set[Any] = set()                           # 按下去之後，網頁還在跟伺服器要的資料

        def asked(request: Any) -> None:
            if request.resource_type in ("xhr", "fetch"):
                asking.add(request)

        def answered(request: Any) -> None:
            asking.discard(request)

        page.on("request", asked)
        for name in ("requestfinished", "requestfailed"):
            page.on(name, answered)
        try:
            return self._turn(scope, spec, page_no, asking, on_timeout)
        finally:
            page.remove_listener("request", asked)
            for name in ("requestfinished", "requestfailed"):
                page.remove_listener(name, answered)

    def _turn(self, scope, spec, page_no, asking, on_timeout):
        def rows():
            return [r for batch in self._collect_page_batches(scope, spec, page_no) for r in batch.rows]

        def keys():
            return [self._row_key(r, spec) for r in rows()]

        before = rows()
        old = [self._row_key(r, spec) for r in before]
        pressed = self._press_next(scope, spec, keys, old, page_no - 1)
        if pressed != "clicked":
            return "same" if pressed == "more" else False
        appends = bool(re.search(r"更多|more", spec.more.text or spec.more.next or "", re.I))
        deadline = time.monotonic() + PAGE_TIMEOUT
        last = same = None
        while True:
            if time.monotonic() >= deadline:
                reason = f"第 {page_no} 頁沒有載入完成"
                choice = on_timeout(reason) if on_timeout else None
                if choice == "partial":
                    return None
                if choice != "retry":
                    raise PageLoadError(reason)
                # 換頁請求可能仍在進行，再等一次，避免重按而跳頁。
                deadline = time.monotonic() + PAGE_TIMEOUT
            self._check_stop()
            self._list_page.wait_for_timeout(75)
            try:
                current = rows()
            except Exception:  # 換頁期間，不能把舊的穩定時間算進來
                last = None
                continue
            now = [self._row_key(r, spec) for r in current]
            if current and now == old and self._reloaded(scope):      # 最後一頁的「下一頁」連回自己
                same = same or time.monotonic()
                if time.monotonic() - same >= 1:
                    return False
            if not current or current == before or self._loading(current, spec):
                last = None
                continue
            extra = Counter(now) - Counter(old)
            added = not appends and bool(extra) and not Counter(old) - Counter(now)      # 舊的都在，只是多了幾列
            if current != last:
                last, since = current, time.monotonic()
                if added:
                    self._late = [r for r, k in zip(current, now, strict=True) if k in extra]
            elif time.monotonic() - since >= (LATE_ROWS if added else STEADY) and (not asking or time.monotonic() - since >= PAGE_TIMEOUT / 6):
                if added or appends:                       # 真的是接在後面的清單：由呼叫的人留下多出來的
                    self._late = []
                return True

    def open_item(self, item: Item, action: OpenAction, *, direct_url: str | None = None,
                  timeout: float = 30) -> str:
        self._result_frame = None
        list_page = self._list_page or self._web.page
        target_url = direct_url or (item.raw.get(action.field, "") if action.field else "")
        self._return_item = item
        self._return_url = list_page.url
        found = None
        if action.find and not target_url:
            scope = self._target_frame(list_page, self._last_frame_sel)
            found = self._mark_target(scope, action.find, item, on_detail=False)
            target_url = found[2]
            if target_url:
                self._clear_mark(scope, found[1])
        self._item_url = target_url or None
        if target_url and target_url.startswith(("http://", "https://")):
            if action.then in ("same", "none"):
                try:
                    self._goto(list_page, target_url, timeout)
                except Exception:
                    self._leave_failed_page(list_page)     # 不回到清單的話，後面每一筆都會找不到
                    raise
                self._web.wait_ready(timeout)
                self._detail_page = list_page
                return action.then
            if self._detail_page is None or self._detail_page.is_closed():
                self._detail_page = list_page.context.new_page()
                if getattr(self._web, "_host", None) is not None:
                    self._web._host.track(self._detail_page)
            self._goto(self._detail_page, target_url, timeout)
            try:
                self._detail_page.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
            except Exception:  # noqa: BLE001
                pass
            return "tab"

        if action.css is not None:
            scope = self._target_frame(list_page, self._last_frame_sel)
            before_url = list_page.url
            opened_tabs: list[Any] = []

            def _on_page(new_page: Any) -> None:
                opened_tabs.append(new_page)

            def target():
                nonlocal found
                ready, found = found, None
                return ready[:2] if ready else self._mark_target(scope, action.find, item, on_detail=False)[:2] if action.find \
                    else self._locate_in_row(scope, action.css, item)

            tok = None
            list_page.context.on("page", _on_page)
            try:
                tok = self._click(scope, target, timeout)
                deadline = time.monotonic() + 1.5
                while not opened_tabs and time.monotonic() < deadline:
                    if list_page.url != before_url:
                        break
                    list_page.wait_for_timeout(50)
            except DriverError:
                raise                                      # 已經說明是哪裡找不到
            except Exception as exc:
                raise DriverError("無法點開這一筆的明細頁") from exc
            finally:
                list_page.context.remove_listener("page", _on_page)
                self._clear_mark(scope, tok)
            if opened_tabs:
                tab = opened_tabs[0]
                if getattr(self._web, "_host", None) is not None:
                    self._web._host.track(tab)
                self._detail_page = tab
                try:
                    tab.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
                except Exception:  # noqa: BLE001
                    pass
                return "tab"
            self._web.wait_ready(timeout)
            self._detail_page = list_page
            if self._last_frame_sel and list_page.url == before_url:
                self._result_frame = self._last_frame_sel  # 清單在 iframe 裡，打開的內容也在同一個 iframe
            return "none" if action.then == "none" else "same"
        return "none"

    def _leave_failed_page(self, page: Any) -> None:
        """網址打不開時，分頁會停在瀏覽器的錯誤頁（晚一點才換過去）。回到清單。"""
        try:
            for _ in range(10):
                self._check_stop()
                if not page.url.startswith("http"):
                    break
                page.wait_for_timeout(100)
            self.close_item("same")
        except Exception as exc:  # noqa: BLE001
            self._check_stop()
            log.info("打不開之後回不到清單 err=%s", type(exc).__name__)

    def opened_address(self) -> str | None:
        page = self._detail_page or self._web.page       # 用網址樣板逐筆開啟時沒有明細分頁
        if page is None or page.is_closed() or page.url == self._return_url or not page.url.startswith("http"):
            return None
        return page.url

    def page_snapshot(self, frame: str | None = None) -> dict[str, str]:
        """§2.2：清單頁的結構，不含輸入值、密碼欄、隱藏欄位與網址參數。"""
        scope = self._target_frame(self._active_page(False), frame)
        self._inject(scope)
        if not scope.evaluate("() => Boolean(window.__webrelaySnapshot)"):
            scope.evaluate(SNAPSHOT_JS)
        return scope.evaluate("size => window.__webrelaySnapshot(size)", SNAPSHOT_BYTES)

    def close_item(self, then: str) -> None:
        if then == "tab":
            if self._detail_page is not None and self._detail_page is not self._list_page:
                try:
                    if not self._detail_page.is_closed():
                        self._detail_page.close()
                except Exception:  # noqa: BLE001
                    pass
            self._detail_page = None
        elif then == "same":
            if self._list_page is not None and not self._list_page.is_closed():
                try:
                    self._list_page.go_back(wait_until="domcontentloaded", timeout=10000)
                    if self._return_url and self._list_page.url != self._return_url:
                        self._goto(self._list_page, self._return_url, 10)
                except Exception:  # noqa: BLE001
                    pass
            self._detail_page = None
            if self._last_row_sel:
                try:
                    scope = self._target_frame(self._list_page, self._last_frame_sel, probe=True)
                    # 靜態外框或預設列也可能符合 row。等網站解除更新標記，按鍵檢查回來的位置。
                    if scope:
                        deadline = time.monotonic() + PAGE_TIMEOUT
                        while scope.locator('[aria-busy="true"]').count() and time.monotonic() < deadline:
                            self._check_stop()
                            if not scope.locator(self._last_row_sel).evaluate_all(
                                    """rows => rows.some(el => el.closest('[aria-busy="true"]'))"""):
                                break
                            self._list_page.wait_for_timeout(80)
                        self._row_identity(scope, self._return_item)
                    self.lost_position = not scope
                except Exception:
                    self.lost_position = True

    def _query_snapshot(self, page, targets, identity=None):
        """分開記錄各區塊的內容、查無資料標記與更新狀態。"""
        blocks, empty, busy = {}, set(), False
        for frame, target in targets.items():
            self._check_stop()
            scope = self._target_frame(page, frame, probe=True)
            if scope is None:
                continue
            try:
                self._inject(scope)
                data = scope.evaluate("args => window.__webrelayCollect.querySnapshot(...args)", [{
                    "fields": [[f.css, f.attr] for f in target.fields], "rows": target.rows,
                    "links": target.links, "noData": target.no_data, "conditions": target.conditions,
                }, identity])
            except Exception as exc:
                if scope.is_detached() or "Execution context was destroyed" in str(exc):
                    continue
                raise
            busy = busy or data["busy"]
            if data["empty"]:
                empty.add(frame)
            for name, entries in data["blocks"].items():
                blocks[frame, name] = entries
        return blocks, empty, busy

    def _wait_for_query(self, page, snapshot, total, before, requests, *, allow_empty=False, optional_only=False):
        """等這次查詢的結果，回傳要寫進備註的話、"no_data" 或 None。

        無法證明網頁已經查完，所以看三件事：操作後的網路要求都結束、內容不再變、
        沒有留著查詢前的元素。還留著時多等一下；等完仍在就照讀，但一定寫備註。
        """
        old, old_empty, _ = before
        started = changed_at = time.monotonic()
        previous = None
        while True:
            current = snapshot()
            now = time.monotonic()
            if current != previous:
                previous, changed_at = current, now
            blocks, empty, busy = current
            expired = now - started >= PAGE_TIMEOUT
            idle = not requests["open"]
            quiet = now - max(started, changed_at, requests["ended"])
            kept = [entry in old.get(name, ()) for name, entries in blocks.items() for entry in entries]
            unchanged = bool(kept) and all(kept)
            if empty - old_empty and (expired or (idle and quiet >= .5)):
                return "no_data"
            # 網站明確表示結果還在更新時，不能因網路閒置或其他欄位已換新而提前讀取。
            # busy 解除也是一次快照變更，靜止時間會從解除時重算。
            if busy and not expired:
                page.wait_for_timeout(80)
                continue
            if blocks:
                # 單純等待條件出現時，看到它即可成立。先前已有的目標仍需比對。
                if idle and not old and all(name.startswith("when") for _, name in blocks) and len(blocks) == total:
                    return None
                if unchanged:
                    need = 5
                elif any(kept) or len(blocks) < total:
                    need = 2 if requests["seen"] else 5
                else:
                    need = 1 if old else .5
                    # 背景一直連線的網站不會閒置。全部換新又很久沒再變，就不等了。
                    idle = idle or quiet >= 10
                if expired or (idle and quiet >= need):
                    if unchanged:
                        return "內容沒有變"
                    if any(kept):
                        return "有些內容和查詢前一樣"
                    return "等待逾時，網頁仍在更新" if busy else None
            elif empty and (expired or (idle and quiet >= 5)):
                return "no_data"
            # 沒有可讀的選用目標時，讓步驟本身做至多兩秒的可見性檢查。
            if optional_only and not blocks and not busy and idle:
                return None
            if allow_empty and not blocks and not busy and idle and quiet >= (2 if requests["seen"] else 5):
                return None
            if expired:
                raise QueryTimeout("等待查詢結果逾時")
            page.wait_for_timeout(80)

    def read_fields(self, fields: dict[str, FieldSpec], *, on_detail: bool = False,
                    item: Item | None = None, timeout: float = 10) -> dict[str, str]:
        page = self._active_page(on_detail)
        scope = self._target_frame(page, self._result_frame if on_detail else self._last_frame_sel)
        self._inject(scope)
        if item is not None:                               # 標題裡這一筆自己的名稱：存的是 {欄位}
            def fill(text: str | None) -> str | None:
                return text and re.sub(r"\{([^{}]+)\}", lambda m: plain(" ".join(item.raw[m[1]].split())) if item.raw.get(m[1]) else m[0], text)
            fields = {k: replace(v, line=fill(v.line), section=fill(v.section), title=fill(v.title)) for k, v in fields.items()}
        payload = {k: {"css": v.css, "attr": v.attr, "label": v.label, "tag": v.tag, "line": v.line, "section": v.section, "title": v.title, "frame": v.frame, "shape": v.shape} for k, v in fields.items()}
        identity = None
        if not on_detail and self._last_row_sel and item is not None:
            identity = self._row_identity(scope, item)
        data = _eval_json(scope, "args => window.__webrelayCollect.readFields(...args)", [payload, identity])
        if data is None:
            raise DriverError("清單上找不到這一筆")
        return {k: str(v) for k, v in data.items()}

    def download_item(self, action: DownloadAction, folder: Path, filename: str, *,
                      on_detail: bool = False, item: Item | None = None, timeout: float = 120,
                      attachment: tuple[Item | None, int] | None = None,
                      name_resolver: Callable[[str | None], str] | None = None) -> Path:
        page = self._active_page(on_detail)
        scope = self._target_frame(page, self._result_frame if on_detail else self._last_frame_sel)
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        tok: str | None = None
        try:
            with self._web._host.downloads.expected(page), page.expect_download(timeout=max(1.0, timeout) * 1000) as info:
                if action.css is not None:
                    if attachment is not None:
                        parent, index = attachment
                        root = scope
                        if parent is not None:
                            scope = self._target_frame(page, self._last_frame_sel)
                            root, tok = self._locate_in_row(scope, "", parent)
                        link = root.locator(action.css).nth(index)
                        if item.raw.get("href") and link.evaluate("a => a.href") != item.raw["href"]:
                            raise DriverError("附件連結已改變")
                        link.click(timeout=timeout * 1000, no_wait_after=True)
                    elif action.find:
                        tok = self._click(scope, lambda: self._mark_target(scope, action.find, item, on_detail=on_detail)[:2], timeout, no_wait_after=True)
                    elif on_detail:
                        (scope.locator(action.css).first if action.css else scope.locator("body").first).click(timeout=timeout * 1000, no_wait_after=True)
                    else:
                        tok = self._click(scope, lambda: self._locate_in_row(scope, action.css, item), timeout, no_wait_after=True)
                elif action.field and item is not None:
                    url = item.raw.get(action.field, "")
                    if url:
                        self._goto(page, url, timeout)
                else:
                    raise DriverError("找不到下載按鈕")
                while not info.is_done():
                    if self._stop and self._stop.is_set():
                        session = page.context.new_cdp_session(page)
                        session.send("Page.stopLoading")
                        session.detach()
                        raise DriverError("已停止")
                    page.wait_for_timeout(50)
        finally:
            self._clear_mark(scope, tok)
        dl = info.value
        with self._cancel_on_stop(dl, "cancel"):
            if dl.failure():
                raise DriverError("下載沒有完成")
        suggested = dl.suggested_filename
        tmp_path = folder / f".tmp-dl-{uuid.uuid4().hex[:8]}"
        try:
            dl.save_as(tmp_path)
            self._check_stop()
            if not tmp_path.is_file() or tmp_path.stat().st_size <= 0:
                raise DriverError("下載的檔案是空的")
            head = tmp_path.read_bytes()[:128]
            expect_non_html = not (suggested or "").lower().endswith((".html", ".htm"))
            if expect_non_html and _looks_like_html(head, ""):
                raise DriverError("下載到網頁而不是檔案")
            if name_resolver is not None:
                resolved = clean_filename(name_resolver(suggested))
            else:
                resolved = with_suffix_from(clean_filename(filename or "download"), suggested)
            target = unique_path(folder, resolved)
            os.replace(tmp_path, target)
            return target
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def fetch_url(self, url: str, dest: Path, *, timeout: float = 60,
                  expect_non_html: bool = True) -> FetchResult:
        host = getattr(self._web, "_host", None)
        if self._attached_prefer_click and host is not None and getattr(host, "mode", None) == "attached":
            return FetchResult(ok=False, error="attached_mode_click_preferred")
        page = self._active_page(False)
        request = page.context.request
        isolated = self._stop is not None and getattr(host, "_pw", None) is not None
        if isolated:
            # 停止時只取消該筆下載，不銷毀共用瀏覽器的請求環境。
            request = host._pw.request.new_context(
                user_agent=page.evaluate("navigator.userAgent"),
                storage_state={"cookies": page.context.cookies(), "origins": []})
        try:
            with self._cancel_on_stop(request, "dispose"):
                resp = request.get(url, timeout=max(1.0, timeout) * 1000)
                status = int(resp.status)
                headers = {k.lower(): v for k, v in resp.headers.items()}
                body = resp.body()
        except Exception:
            return FetchResult(ok=False, error="無法直接下載檔案")
        finally:
            if isolated:
                request.dispose()
        self._check_stop()
        ct = headers.get("content-type", "")
        retry_after = _parse_retry_after(headers.get("retry-after"))
        if status in (429, 503):
            return FetchResult(ok=False, status=status, content_type=ct, retry_after=retry_after, error=f"HTTP {status}")
        if status >= 400:
            return FetchResult(ok=False, status=status, content_type=ct, error=f"HTTP {status}")
        is_html = _looks_like_html(body[:128], ct)
        if expect_non_html and is_html:
            return FetchResult(ok=False, status=status, content_type=ct, is_html=True, size=len(body), error="下載到網頁而不是檔案")
        if len(body) == 0:
            return FetchResult(ok=False, status=status, content_type=ct, size=0, error="下載的檔案是空的")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        suggested = _parse_suggested_filename(headers.get("content-disposition", ""), url, ct)
        return FetchResult(
            ok=True,
            status=status,
            content_type=ct,
            retry_after=retry_after,
            suggested_filename=suggested,
            size=len(body),
            is_html=is_html,
            path=dest,
        )

    def list_snapshot(self, spec: ItemsSpec) -> ListSnapshot:
        page = self._active_page(False)
        scope = self._target_frame(page, spec.frame)
        self._inject(scope)
        key_spec = None
        if spec.key and spec.key[0] in spec.fields:
            f = spec.fields[spec.key[0]]
            key_spec = {"css": f.css, "attr": f.attr}
        data = _eval_json(
            scope,
            "([sel, ks]) => window.__webrelayCollect.listFingerprint(sel, ks)",
            [spec.row or "", key_spec],
        )
        return ListSnapshot(keys=list(data.get("keys") or []), text_hash=str(data.get("textHash", "")))

    def wait_list_change(self, spec: ItemsSpec, previous: ListSnapshot, *,
                         quiet_ms: int = 300, timeout_s: float = 5.0) -> bool:
        """等清單內容變得與 previous 不同，再維持 quiet_ms 毫秒不變（A16b）。逾時回 False。"""
        deadline = time.monotonic() + timeout_s
        changed = False
        last_sig: tuple[tuple[str, ...], str] | None = None
        stable_since = 0.0
        prev_sig = (tuple(previous.keys), previous.text_hash)
        page = self._active_page(False)

        while time.monotonic() < deadline:
            cur = self.list_snapshot(spec)
            sig = (tuple(cur.keys), cur.text_hash)
            now = time.monotonic()
            if not changed:
                if sig != prev_sig:
                    changed = True
                    last_sig = sig
                    stable_since = now
            else:
                if sig != last_sig:
                    last_sig = sig
                    stable_since = now
                elif (now - stable_since) * 1000 >= quiet_ms:
                    return True
            page.wait_for_timeout(60)
        return changed

    def login_target(self):
        return self._item_url or self._active_page(True).url

    def login_checkpoint(self):
        url = urlsplit(self._active_page(True).url)
        return url.hostname, url.path

    def login_needed(self) -> bool:
        try:
            return any(f.locator('input[type="password"]:visible').count() for f in self._active_page(True).frames)
        except Exception:  # noqa: BLE001
            return False

    def wait_for_login(self, url: str | None = None, timeout: float = 30) -> None:
        page = self._active_page(True)
        page.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
        if url and page.url != url:
            self._goto(page, url, timeout)
        if self._detail_page is None:
            self._web.wait_ready(timeout)

    def close(self) -> None:
        self.close_step_tabs()
        self.close_item("tab")
        self._web.close()
