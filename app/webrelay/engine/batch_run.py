"""v0.5.0 驅動無關的批次執行器（docs/specs/0.5.0.md §5）。

模組邊界：只依賴 `contracts/`、`rules/`、`filenames` 與標準函式庫。
絕對不能 import `playwright`、`drivers`、`openpyxl`、`flask`、`webview` 或 `win32com`；
0.6.0（網頁填寫）與 0.7.0（SAP）直接沿用這個執行器。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from ..contracts.batch import (
    BatchDriver,
    BatchFlow,
    DownloadAction,
    FetchResult,
    FieldSpec,
    InferredList,
    Item,
    ItemResult,
    ItemsSpec,
    Level,
    OpenAction,
    PageStep,
    QueryScope,
    ReadAction,
)
from ..contracts.errors import UserError
from ..contracts.driver import DriverError, PageLoadError, QueryTimeout
from ..filenames import clean_filename, unique_path, with_suffix_from
from ..logs import log
from ..rules.clean import apply_clean
from ..rules.conditions import build_key_text, evaluate_item, evaluate_pick, PickResult
from ..rules.variables import expand_filename, expand_url, expand_template
from ..rules.steps import checked_host

DEFAULT_BACKOFF = (5.0, 15.0, 45.0)
MAX_RETRY_AFTER = 300.0
PROGRESS_MIN_INTERVAL = 0.2   # 每秒最多 5 次 progress 事件


@dataclass
class BatchRunSummary:
    run_id: str
    status: str = "done"      # done | stopped | failed
    stop_reason: str | None = None
    total: int = 0
    ok: int = 0
    failed: int = 0
    skipped: int = 0
    undecided: int = 0
    duplicate_count: int = 0
    results: list[ItemResult] = field(default_factory=list)
    output_files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")  # noqa: DTZ005


def _cleanup_tmp_files(folder: Path) -> None:
    if not folder.is_dir():
        return
    for p in folder.iterdir():
        if p.is_file() and p.name.startswith(".tmp-"):
            try:
                p.unlink()
            except OSError:
                pass


def _append_jsonl(path: Path, item_result: ItemResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(item_result.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _load_jsonl(path: Path) -> dict[int, ItemResult]:
    out: dict[int, ItemResult] = {}
    if not path.is_file():
        return out
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = ItemResult.from_dict(json.loads(line))
                    out[rec.index] = rec
                except (ValueError, TypeError):
                    continue
    except OSError:
        return {}
    return out


class _ProgressThrottler:
    """每秒最多送出 5 次 progress SSE 事件；結束時強制送最後一次。"""

    def __init__(self, emit: Callable[[str, Any], None] | None, min_interval: float = PROGRESS_MIN_INTERVAL):
        self._emit = emit
        self._min_interval = min_interval
        self._last = 0.0

    def send(self, payload: dict[str, Any], *, force: bool = False) -> None:
        if self._emit is None:
            return
        now = time.monotonic()
        if force or now - self._last >= self._min_interval:
            self._last = now
            self._emit("progress", payload)

    def send_items(self, items: list[ItemResult]) -> None:
        if self._emit is None or not items:
            return
        self._emit("items", [r.to_dict() for r in items])


def _interruptible_sleep(seconds: float, stop_event: threading.Event | None,
                         sleep_fn: Callable[[float], None]) -> bool:
    """可被 Stop 在 <= 0.1 秒內中斷的等待。回傳 True 代表被要求停止。"""
    if seconds <= 0:
        return bool(stop_event and stop_event.is_set())
    if sleep_fn is not time.sleep:
        if stop_event and stop_event.is_set():
            return True
        sleep_fn(seconds)
        return bool(stop_event and stop_event.is_set())
    remaining = seconds
    while remaining > 0:
        if stop_event and stop_event.is_set():
            return True
        chunk = min(0.05, remaining)
        sleep_fn(chunk)
        remaining -= chunk
    return bool(stop_event and stop_event.is_set())


# 可能讓網頁送出查詢的操作。Enter、改選單或填欄位也會觸發，不是只有點按鈕。
TRIGGERS = ("click", "key", "select", "fill")


def _query_targets(step, following):
    """只觀察下一次操作前會讀的區塊，不拿整頁變化當作查詢完成。"""
    if step.kind not in TRIGGERS or step.then == "tab":
        return None
    targets = {}
    frame = step.frame
    for action in following:
        if isinstance(action, OpenAction) or (isinstance(action, PageStep) and action.kind in (*TRIGGERS, "pause")):
            break
        if isinstance(action, PageStep) and action.kind == "wait":
            frame = action.frame or frame
            if action.no_data:
                targets.setdefault(frame, QueryScope()).no_data.append(action.no_data)
        elif isinstance(action, ReadAction):
            targets.setdefault(frame, QueryScope()).fields.extend(action.fields.values())
        elif isinstance(action, Level):
            scope = targets.setdefault(action.items.frame or frame, QueryScope())
            scope.rows.append(action.items.row)
        elif isinstance(action, DownloadAction) and action.css:
            scope = targets.setdefault(frame, QueryScope())
            if action.all:
                scope.links.append(action.css)
            else:
                scope.fields.append(FieldSpec(css=action.css, attr="href"))
    return targets if any(t.fields or t.rows or t.links for t in targets.values()) else None


def _identity(item):
    # 未設定辨認欄的舊清單才使用原計畫中的位置。
    return item.key or ("position", item.index)


def _refresh_locations(pick, live, flow, *, report_new):
    current = {}
    for row in live:
        entry = evaluate_item(row, flow)
        current.setdefault(_identity(entry.item), entry)
    planned = [*pick.selected, *pick.skipped_seen, *pick.undecided]
    for entry in planned:
        match = current.pop(_identity(entry.item), None)
        if match:
            entry.item.page = match.item.page
            entry.item.page_url = match.item.page_url
            entry.item.row_ref = match.item.row_ref
    # 維持原有的重跑結果報告，但不把新列加入計畫。
    if report_new:
        offset = max((e.item.index for e in planned), default=-1) + 1
        for index, entry in enumerate(current.values(), offset):
            entry.item.index = index
            entry.status = "skipped_seen"
            entry.reason = "不在上次執行計畫內"
            pick.skipped_seen.append(entry)


def _write_plan(path, pick, run_now, inputs):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        for position, entry in enumerate([*pick.selected, *pick.undecided, *pick.skipped_seen], 1):
            row = dict(entry.item.to_dict(), position=position, started_at=run_now.isoformat(),
                       inputs=inputs, status=entry.status, reason=entry.reason)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def _restore_plan(path, flow):
    pick = PickResult()
    started = None
    inputs = {}
    with path.open(encoding="utf-8") as stream:
        for position, line in enumerate(stream, 1):
            row = json.loads(line)
            if position != row["position"]:
                raise UserError("上次執行的計畫不完整")
            started = datetime.fromisoformat(row["started_at"])
            inputs = row.get("inputs", {})
            item = Item.from_dict(row)
            entry = evaluate_item(item, flow)
            entry.item = item
            entry.status, entry.reason = row["status"], row["reason"]
            {"selected": pick.selected, "undecided": pick.undecided,
             "skipped_seen": pick.skipped_seen}[entry.status].append(entry)
    return pick, started, inputs


def _download_with_retry(
    driver: BatchDriver,
    url: str,
    dest_folder: Path,
    final_name_tmpl: str,
    cleaned_values: dict[str, Any],
    *,
    seq: int,
    flow_name: str,
    now: datetime,
    stop_event: threading.Event | None,
    sleep_fn: Callable[[float], None],
    backoff: tuple[float, ...],
) -> tuple[FetchResult | None, Path | None, str | None]:
    """帶 HTTP 429／503 退避重試與原子暫存寫入的直接下載。"""
    attempts = len(backoff) + 1
    last_error = "無法直接下載檔案"
    for attempt in range(attempts):
        if stop_event and stop_event.is_set():
            return None, None, "已停止"
        tmp_path = dest_folder / f".tmp-{seq}-{attempt}-{os.getpid()}"
        res = driver.fetch_url(url, tmp_path, expect_non_html=True)
        if res.ok and res.path is not None and res.path.is_file():
            if res.size <= 0 or res.path.stat().st_size <= 0:
                try:
                    res.path.unlink()
                except OSError:
                    pass
                return res, None, "下載的檔案是空的"
            final_name = expand_filename(
                final_name_tmpl or "{原檔名}",
                cleaned_values,
                now=now,
                seq=seq,
                flow_name=flow_name,
                orig_filename=res.suggested_filename or Path(urlsplit(url).path).name,
            )
            final_name = with_suffix_from(clean_filename(final_name), res.suggested_filename)
            target = unique_path(dest_folder, final_name)
            os.replace(res.path, target)
            return res, target, None
        # 清掉可能留下的暫存檔
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        last_error = res.error or "無法直接下載檔案"
        if res.status in (429, 503) and attempt < len(backoff):
            wait = min(MAX_RETRY_AFTER, res.retry_after) if res.retry_after is not None else backoff[attempt]
            if _interruptible_sleep(wait, stop_event, sleep_fn):
                return res, None, "已停止"
            continue
        return res, None, last_error
    return None, None, last_error


def run_search_and_wait(driver: BatchDriver, spec, trigger_fn: Callable[[], None], *,
                        quiet_ms: int = 300, timeout_s: float = 5.0) -> list[str]:
    """不換頁搜尋後等待清單變化並穩定（A16b）。逾時回傳備註 `['內容沒有變']`，不視為失敗。"""
    before = driver.list_snapshot(spec)
    trigger_fn()
    changed = driver.wait_list_change(spec, before, quiet_ms=quiet_ms, timeout_s=timeout_s)
    return [] if changed else ["內容沒有變"]


def commit_trial_history(flow_id: str, summary: BatchRunSummary,
                         history_record: Callable[[str, str, str], None]) -> int:
    """使用者在試做後選擇「存起來」時，才把試做完成的 ok／failed 寫進本機歷史（§5.2）。"""
    count = 0
    for item_res in summary.results:
        if item_res.key and item_res.status in ("ok", "failed"):
            history_record(flow_id, item_res.key, item_res.status)
            count += 1
    return count


class BatchRunner:
    """執行 v0.5.0 批次抓資料流程（不含任何網頁專屬細節）。"""

    def __init__(
        self,
        driver: BatchDriver,
        *,
        emit: Callable[[str, Any], None] | None = None,
        history_load: Callable[[str], dict[str, str]] | None = None,
        history_record: Callable[[str, str, str], None] | None = None,
        table_writer: Callable[..., tuple[Path, list[str]]] | None = None,
        result_writer: Callable[..., Path] | None = None,
        on_input: Callable[[str, str | None], str | None] | None = None,
        on_pause: Callable[[str, Item], bool] | None = None,
        on_no_data: Callable[[Item], PageStep | None] | None = None,
        on_enter_error: Callable[[int, PageStep, str], str | PageStep] | None = None,
        confirm_repoint: Callable[[PageStep, PageStep], bool] | None = None,
        on_login_needed: Callable[[Item], bool] | None = None,
        on_page_timeout: Callable[[str, int], str] | None = None,
        on_empty_list: Callable[[BatchFlow], Any] | None = None,
        on_flow_updated: Callable[[BatchFlow], None] | None = None,
        stop_event: threading.Event | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        backoff: tuple[float, ...] = DEFAULT_BACKOFF,
        today: date | None = None,
        now: datetime | None = None,
    ):
        self.driver = driver
        self._throttler = _ProgressThrottler(emit)
        self._history_load = history_load
        self._history_record = history_record
        self._table_writer = table_writer
        self._result_writer = result_writer
        self._on_input = on_input
        self._on_pause = on_pause
        self._on_no_data = on_no_data
        self._on_enter_error = on_enter_error
        self._confirm_repoint = confirm_repoint
        self._on_login_needed = on_login_needed
        self._on_page_timeout = on_page_timeout
        self._on_empty_list = on_empty_list
        self._on_flow_updated = on_flow_updated
        self.stop_event = stop_event or threading.Event()
        self._sleep = sleep_fn
        self._backoff = backoff
        self._today = today
        self._now = now

    def _emit_progress(self, summary: BatchRunSummary, current: int | None = None, *, force: bool = False) -> None:
        done = summary.ok + summary.failed + summary.skipped + summary.undecided
        self._throttler.send({
            "total": summary.total,
            "done": done,
            "ok": summary.ok,
            "failed": summary.failed,
            "skipped": summary.skipped,
            "undecided": summary.undecided,
            "current": current,
        }, force=force)

    def _login(self, item, *, missing=False):
        if not self.driver.login_needed():
            return False
        checkpoint = getattr(self.driver, "login_checkpoint", lambda: "page")()
        if item.index >= 0 and isinstance(checkpoint, tuple):
            checkpoint = ("detail", checkpoint[0])  # 每筆路徑可不同，缺值時仍獨立檢查
        if (item.index, checkpoint, missing) in self._accepted:
            return False
        if checkpoint in self._confirmed and not missing:
            return False
        target = getattr(self.driver, "login_target", lambda: None)()
        if not self._on_login_needed or not self._on_login_needed(item):
            raise _LoginRequired()
        self._accepted.add((item.index, checkpoint, missing))
        self.driver.wait_for_login(target)
        if self.driver.login_needed():
            self._confirmed.add(checkpoint)
        return True

    def _selection(self, flow):
        """僅在本次挑選展開條件中的回答，保留原始流程與正規表示式量詞。"""
        if not self._inputs or not flow.pick.where:
            return flow

        def resolve(value):
            if isinstance(value, list):
                return [resolve(v) for v in value]
            if isinstance(value, str):
                for name, answer in self._inputs.items():
                    value = value.replace("{" + name + "}", str(answer))
            return value

        conditions = [replace(c, value=resolve(c.value)) for c in flow.pick.where]
        return replace(flow, pick=replace(flow.pick, where=conditions))

    def _questions(self, flow, supplied):
        values = dict(supplied or {})
        for name, question in flow.inputs.items():
            if name in values:
                continue
            default = question.get("default")
            answer = self._on_input(question["label"], default) if self._on_input else default
            if answer is None:
                raise UserError(f"請填寫「{question['label']}」")
            values[name] = str(answer)
        return values

    def _step(self, step, values, item, *, row=None, seq=None, targets=None, note=None):
        def expand(text):
            return expand_template(text, values, seq=seq, now=self._started, flow_name=self._flow_name)

        if step.kind == "pause":
            if not self._on_pause or not self._on_pause(expand(step.message), item):
                raise _Paused(step.message)
            return "none"
        if step.value is not None:
            step = replace(step, value=expand(step.value))
        options = {"targets": targets, "note": note} if targets else {}
        try:
            return self.driver.page_step(step, item=row, **options)
        except DriverError:
            if not self._login(item, missing=True):
                raise
            return self.driver.page_step(step, item=row, **options)

    def _learn_no_data(self, flow, item, row, index):
        """試跑中讓使用者指出空結果與正常結果，保留在原來的步驟位置。"""
        if not self._trial or not self._on_no_data or not isinstance(flow, BatchFlow):
            return False
        step = self._on_no_data(item)
        if not step or step.kind != "wait" or not step.no_data or not step.css:
            return False
        if self.driver.page_step(step, item=row) != "no_data":
            return False
        if isinstance(flow.each[index], PageStep) and flow.each[index].kind == "wait":
            flow.each[index] = step
        else:
            flow.each.insert(index, step)
        if self._on_flow_updated:
            self._on_flow_updated(flow)
        return True

    def _prepare(self, flow):
        """回傳 True 表示前置操作查出來是查無資料。頁面可能還留著舊清單，不可以收集。"""
        if not flow.start:
            return False
        self.driver.open_url(expand_url(flow.start.url, self._inputs, now=self._started, flow_name=self._flow_name))
        start = Item(index=-1)
        self._login(start)
        listed = [Level(name="清單", items=flow.items)] if flow.items.from_kind == "page" and flow.items.row else []
        for index, step in enumerate(flow.enter):
            while True:
                if self.stop_event.is_set():
                    raise _Paused("已停止")
                try:
                    # 清單由前置操作查出來時，也要等到這次的清單才開始收集。
                    following = [*flow.enter[index + 1:], *listed]
                    if self._step(step, self._inputs, start, targets=_query_targets(step, following),
                                  note=lambda text: self._warnings.append(f"前置操作後，清單{text}")) == "no_data":
                        return True
                    break
                except QueryTimeout:
                    break   # 清單是空的：交給收集步驟回報找到 0 筆
                except DriverError as exc:
                    reason = f"前置操作第 {index + 1} 步：{exc}"
                    if not self._on_enter_error:
                        raise UserError(reason) from exc
                    decision = self._on_enter_error(index, step, reason)
                    if decision == "retry":
                        continue
                    if isinstance(decision, PageStep) and decision.kind == step.kind and self._confirm_repoint:
                        if self._confirm_repoint(step, decision):
                            flow.enter[index] = step = decision
                            if self._on_flow_updated:
                                self._on_flow_updated(flow)
                            continue
                    raise _Paused(reason) from exc
        return False

    def _children(self, level, parent, row, prior, *, seq, output_dir, flow_name, run_now, files=False):
        """明細表與整批附件共用同一層的收集、清理、遞迴執行及結果樹。"""
        name = level.name
        previous = {_identity(r): r for r in prior.children.get(name, [])} if prior else {}
        results = parent.children[name] = []
        items = []
        occurrences = {}

        def on_timeout(reason):
            choice = self._on_page_timeout(reason, len(items))
            if choice == "partial":
                self._warnings.append(f"{name}：{reason}，只做已經找到的 {len(items)} 筆")
            return choice

        options = {"on_timeout": on_timeout} if self._on_page_timeout else {}
        for batch in self.driver.collect_detail(level.items, item=row, **options):
            if batch.limit_reached:
                self._warnings.append(batch.limit_reached)
            for raw in batch.rows:
                idx = len(items)
                keys = [raw[k] for k in level.items.key] if level.items.key else []
                if files:
                    href = raw["href"]
                    occurrences[href] = occurrences.get(href, 0) + 1
                    keys = [href, str(occurrences[href])]
                items.append(Item(idx, raw, build_key_text(keys), keys, batch.page_url, idx, batch.page))
        failures = 0
        for pos, entry in enumerate(evaluate_pick(items, level).selected, 1):
            if self.stop_event.is_set():
                raise _Paused("已停止")
            child = entry.item
            old = previous.get(_identity(child))
            if files and old and old.status == "ok":
                result = old
            else:
                context = {**parent.values, **entry.cleaned}
                if files:
                    context["檔序"] = pos
                result = self._run_one_item(level, child, context, entry.flagged, seq=seq if files else pos,
                                            output_dir=output_dir, flow_name=flow_name, run_now=run_now,
                                            prior=old, attachment=(row, child.index) if files else None)
            results.append(result)
            parent.files.extend(result.files)
            if self.stop_event.is_set():
                raise _Paused("已停止")
            if result.status == "failed":
                failures += 1
        if failures:
            raise UserError(f"{len(results)} 份檔案中有 {failures} 份下載失敗")
        return len(results)

    def _collect_items(self, flow: BatchFlow, input_rows: list[dict[str, str]] | None) -> tuple[list[Item], BatchFlow]:
        no_data = self._prepare(flow)
        if flow.items.from_kind == "list":
            rows = input_rows or []
            items: list[Item] = []
            for idx, r in enumerate(rows):
                k_vals = [str(r.get(k, "")) for k in flow.items.key]
                items.append(Item(index=idx, raw={str(k): str(v) for k, v in r.items()},
                                  key=build_key_text(k_vals), key_values=k_vals))
            return items, flow

        while True:
            if self.stop_event.is_set():
                return [], flow
            if no_data:
                self._warnings.append("查無資料")
                return [], flow
            self._login(Item(index=-1))
            items = []
            try:
                for batch in self.driver.collect(flow.items):
                    if batch.limit_reached:
                        self._warnings.append(batch.limit_reached)
                    for raw in batch.rows:
                        idx = len(items)
                        keys = [str(raw.get(k, "")) for k in (flow.items.key or raw)]
                        items.append(Item(idx, dict(raw), build_key_text(keys), keys,
                                          page_url=batch.page_url, page=batch.page, row_ref=idx))
            except PageLoadError as exc:
                choice = self._on_page_timeout(str(exc), len(items)) if self._on_page_timeout else None
                if choice == "retry":
                    no_data = self._prepare(flow)
                    continue
                if choice != "partial":
                    raise
                self._warnings.append(f"{exc}，只做已經找到的 {len(items)} 筆")
            if items:
                return items, flow
            # 0 筆：詢問「找不到清單，網頁可能改版了」（A8）
            if self._on_empty_list is None:
                return [], flow
            decision = self._on_empty_list(flow)
            if decision == "retry":
                continue
            if isinstance(decision, tuple) and decision[0] == "repoint" and isinstance(decision[1], InferredList):
                inferred: InferredList = decision[1]
                flow.items.row = inferred.row
                if inferred.frame is not None:
                    flow.items.frame = inferred.frame
                if self._on_flow_updated is not None:
                    self._on_flow_updated(flow)
                continue
            return [], flow

    def _run_one_item(
        self,
        flow: Level,
        item: Item,
        cleaned: dict[str, Any],
        flagged: dict[str, str],
        *,
        seq: int,
        output_dir: Path,
        flow_name: str,
        run_now: datetime,
        prior: ItemResult | None = None,
        attachment: tuple[Item | None, int] | None = None,
    ) -> ItemResult:
        res = ItemResult(
            index=item.index,
            key=item.key,
            key_values=list(item.key_values),
            status="running",
            values=dict(cleaned),
            raw_values=dict(item.raw),
            flagged=dict(flagged),
            started_at=_now_iso(),
        )
        depth = getattr(self.driver, "tab_depth", lambda: 0)()
        on_detail = attachment is not None or flow.items.from_kind == "list"
        step_number = 0
        obtained = False
        opened_mode = "none"
        try:
            # from: list 時先開網址樣板
            if flow.items.from_kind == "list" and flow.items.url:
                template = flow.items.url
                if template.startswith("{") and template.endswith("}"):
                    url = str(cleaned.get(template[1:-1], ""))
                    if checked_host(url) not in {host.lower() for host in flow.items.hosts}:
                        raise UserError("這一筆的網址不在已確認的網站內")
                else:
                    url = expand_url(template, cleaned, now=run_now, seq=seq, flow_name=flow_name)
                self.driver.open_url(url)
                on_detail = True
                self._login(item)

            for step_number, action in enumerate(flow.each, 1):
                if self.stop_event.is_set():
                    res.status = "skipped"
                    res.reason = "已停止"
                    return res
                row = None if on_detail else item
                if isinstance(action, PageStep):
                    targets = _query_targets(action, flow.each[step_number:])
                    try:
                        outcome = self._step(action, res.values, item, row=row, seq=seq, targets=targets,
                                             note=res.notes.append)
                    except DriverError as exc:
                        # 觸發查詢的那一步逾時，要學的標記在它後面的 wait。
                        after = isinstance(exc, QueryTimeout)
                        if not (after or action.kind == "wait") or not self._learn_no_data(
                                flow, item, row, step_number if after else step_number - 1):
                            raise
                        outcome = "no_data"
                    if outcome == "no_data":
                        res.notes.append("查無資料")
                        res.status = "ok"
                        return res
                    if outcome in ("same", "tab"):
                        if outcome == "same" and not on_detail:
                            opened_mode = "same"
                        on_detail = True
                        self._login(item)
                elif isinstance(action, Level):
                    count = self._children(action, res, row, prior, seq=seq, output_dir=output_dir,
                                           flow_name=flow_name, run_now=run_now)
                    if count:
                        obtained = True
                    else:
                        res.flagged[action.name] = "明細 0 筆"
                elif isinstance(action, DownloadAction) and action.all:
                    files = Level(name=f"download:{step_number}",
                                  items=ItemsSpec(row=action.css, fields={"href": FieldSpec(attr="href")}),
                                  each=[replace(action, all=False, field="href")])
                    count = self._children(files, res, row, prior, seq=seq, output_dir=output_dir,
                                           flow_name=flow_name, run_now=run_now, files=True)
                    if not count and action.empty != "ok":
                        raise UserError("找不到要下載的檔案")
                elif isinstance(action, OpenAction):
                    direct_url = None
                    if action.field and cleaned.get(action.field):
                        cand = str(cleaned[action.field])
                        if cand.startswith(("http://", "https://")):
                            direct_url = cand
                    opened_mode = self.driver.open_item(item, action, direct_url=direct_url)
                    on_detail = True
                    self._login(item)
                elif isinstance(action, ReadAction):
                    raw_read = self.driver.read_fields(action.fields, on_detail=on_detail, item=item)
                    if not raw_read and self._login(item, missing=True):
                        raw_read = self.driver.read_fields(action.fields, on_detail=on_detail, item=item)
                    for fname, fspec in action.fields.items():
                        if fname not in raw_read:
                            res.flagged[fname] = "找不到"
                            res.values[fname] = ""
                            continue
                        obtained = True
                        raw_val = raw_read[fname]
                        res.raw_values[fname] = raw_val
                        if not raw_val:
                            res.values[fname] = ""
                            continue
                        val, is_flagged, raw_orig = apply_clean(
                            raw_val, fspec.clean, fspec.type, fspec.format, field_name=fname
                        )
                        res.values[fname] = val
                        if is_flagged and raw_orig is not None:
                            res.flagged[fname] = raw_orig
                elif isinstance(action, DownloadAction):
                    if prior and step_number in prior.downloads:
                        saved = prior.downloads[step_number]
                        res.downloads[step_number] = saved
                        res.files.append(saved)
                        continue
                    dl_url = ""
                    if action.field:
                        dl_url = str(res.values.get(action.field) or item.raw.get(action.field) or "")
                    if dl_url.startswith(("http://", "https://")):
                        fetch_res, saved_path, err = _download_with_retry(
                            self.driver,
                            dl_url,
                            output_dir,
                            action.filename or "{原檔名}",
                            res.values,
                            seq=seq,
                            flow_name=flow_name,
                            now=run_now,
                            stop_event=self.stop_event,
                            sleep_fn=self._sleep,
                            backoff=self._backoff,
                        )
                        if saved_path is not None:
                            res.downloads[step_number] = saved_path.name
                            res.files.append(saved_path.name)
                            continue
                        if err == "已停止":
                            res.status = "skipped"
                            res.reason = "已停止"
                            return res
                        if fetch_res is not None and fetch_res.status in (429, 503):
                            raise UserError(f"網站要求稍後再試（{err}）")
                        # HTML 登入頁 → 交給登入暫停流程
                        if fetch_res is not None and fetch_res.is_html and self.driver.login_needed():
                            raise _LoginRequired()
                        # attached 模式退回點擊下載；有 css 也退回點擊下載
                        if not action.css or (attachment and err != "attached_mode_click_preferred"
                                              and not (fetch_res and fetch_res.is_html)):
                            raise UserError(err or "下載失敗")
                    tmpl = action.filename or "{原檔名}"
                    fallback_name = expand_filename(
                        tmpl,
                        res.values,
                        now=run_now,
                        seq=seq,
                        flow_name=flow_name,
                        orig_filename="download",
                    )

                    def _resolve_name(suggested: str | None, _tmpl: str = tmpl, _vals: dict[str, Any] = dict(res.values)) -> str:
                        expanded = expand_filename(
                            _tmpl,
                            _vals,
                            now=run_now,
                            seq=seq,
                            flow_name=flow_name,
                            orig_filename=suggested or "download",
                        )
                        return with_suffix_from(clean_filename(expanded), suggested)

                    saved = self.driver.download_item(
                        action, output_dir, fallback_name, on_detail=on_detail, item=item,
                        name_resolver=_resolve_name, **({"attachment": attachment} if attachment else {}),
                    )
                    if not saved.is_file() or saved.stat().st_size <= 0:
                        saved.unlink(missing_ok=True)
                        raise UserError("下載的檔案是空的")
                    res.downloads[step_number] = saved.name
                    res.files.append(saved.name)
            if not obtained and not res.files and any(isinstance(a, ReadAction) for a in flow.each):
                first_read = next(i for i, step in enumerate(flow.each) if isinstance(step, ReadAction))
                if not self._learn_no_data(flow, item, row, first_read):
                    raise UserError("這一頁找不到任何要抓的內容")
                res.flagged.clear()
                res.notes.append("查無資料")
            res.status = "ok"
            return res
        except _Paused:
            if self.stop_event.is_set():
                return res
            raise
        except _LoginRequired:
            raise
        except Exception as exc:  # noqa: BLE001
            res.status = "failed"
            if isinstance(exc, (UserError, DriverError)):
                reason = str(exc)
            elif not step_number:
                reason = "無法開啟這一筆的網址"
            elif isinstance(action, DownloadAction):
                reason = "下載檔案時發生錯誤"
            elif isinstance(action, (ReadAction, Level)):
                reason = "讀取網頁資料時發生錯誤"
            else:
                reason = "操作網頁時發生錯誤"
            res.reason = reason
            if step_number:
                res.notes.append(f"第 {step_number} 步：{reason}")
                if isinstance(action, PageStep) or not isinstance(exc, (DriverError, UserError)):
                    res.reason = res.notes[-1]
            return res
        finally:
            if hasattr(self.driver, "close_step_tabs"):
                self.driver.close_step_tabs(depth)
            if on_detail and opened_mode in ("same", "tab"):
                try:
                    self.driver.close_item(opened_mode)
                except Exception:  # noqa: BLE001
                    pass
            res.ended_at = _now_iso()

    def run(
        self,
        flow: BatchFlow,
        *,
        run_id: str,
        runs_dir: Path,
        output_dir: Path,
        flow_name: str = "",
        flow_dir: Path | None = None,
        input_rows: list[dict[str, str]] | None = None,
        inputs: dict[str, str] | None = None,
        trial: bool = False,
        resume: bool = False,
        rerun_failed_from: Path | None = None,
        on_item_done: Callable[[ItemResult], None] | None = None,
    ) -> BatchRunSummary:
        """執行批次流程。`trial=True` 時只跑前 `flow.run.trial` 筆，不寫歷史。"""
        runs_dir = Path(runs_dir)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        run_folder = runs_dir / run_id
        run_folder.mkdir(parents=True, exist_ok=True)
        items_path = run_folder / "items.jsonl"
        run_now = self._now or datetime.now()  # noqa: DTZ005

        _cleanup_tmp_files(output_dir)

        summary = BatchRunSummary(run_id=run_id)
        self._warnings = summary.warnings
        self._trial = trial
        self._started = run_now
        self._flow_name = flow_name
        self._confirmed = set()
        self._accepted = set()
        if hasattr(self.driver, "set_stop_event"):
            self.driver.set_stop_event(self.stop_event)
        plan_path = run_folder / "plan.jsonl"
        previous = {}
        try:
            if resume or rerun_failed_from:
                source = Path(rerun_failed_from) if rerun_failed_from else items_path
                plan = source.with_name("plan.jsonl")
                if not plan.is_file():
                    raise UserError("找不到上次的執行計畫，請重新執行")
                pick_res, started, self._inputs = _restore_plan(plan, flow)
                self._started = run_now = started or run_now
                previous = {_identity(r): r for r in _load_jsonl(source).values()}
                if flow.items.from_kind == "list":
                    self._prepare(flow)
                else:
                    live, flow = self._collect_items(flow, input_rows)
                    _refresh_locations(pick_res, live, flow, report_new=bool(rerun_failed_from))
                if plan != plan_path:
                    tmp = plan_path.with_suffix(".tmp")
                    shutil.copyfile(plan, tmp)
                    tmp.replace(plan_path)
            else:
                if flow.pick.mode == "ask":
                    raise UserError("尚未勾選項目，請先選擇要執行的項目")
                self._inputs = self._questions(flow, inputs)
                items, flow = self._collect_items(flow, input_rows)
                history = self._history_load(flow.id) if (self._history_load and flow.pick.only_new) else {}
                pick_res = evaluate_pick(items, self._selection(flow), history=history, today=self._today)
                if trial and flow.run.trial > 0:
                    pick_res.selected = pick_res.selected[:flow.run.trial]
                if not self.stop_event.is_set():
                    _write_plan(plan_path, pick_res, run_now, self._inputs)
        except Exception as exc:
            if isinstance(exc, _Paused):
                summary.status, summary.stop_reason = "stopped", str(exc)
            elif isinstance(exc, _LoginRequired) or self.stop_event.is_set():
                summary.status = "stopped"
                summary.stop_reason = "已停止" if self.stop_event.is_set() else "需要登入才能讀取清單"
            else:
                summary.status = "failed"
                summary.stop_reason = str(exc) if isinstance(exc, (UserError, DriverError)) else "收集清單時發生錯誤"
            (run_folder / "status.json").write_text(json.dumps(
                {"status": summary.status, "reason": summary.stop_reason}, ensure_ascii=False), encoding="utf-8")
            return summary

        if self.stop_event.is_set():
            summary.status = "stopped"
            summary.stop_reason = "已停止"
            return summary

        summary.duplicate_count = pick_res.duplicate_count
        selected = pick_res.selected
        summary.total = len(selected) + len(pick_res.undecided) + len(pick_res.skipped_seen)
        # 先記錄無法判斷與已略過的列（不默默消失）
        for entry in pick_res.undecided:
            r = ItemResult(
                index=entry.item.index,
                key=entry.item.key,
                key_values=list(entry.item.key_values),
                status="undecided",
                reason=entry.reason,
                raw_values=dict(entry.item.raw),
                values=dict(entry.cleaned),
                flagged=dict(entry.flagged),
            )
            summary.undecided += 1
            summary.results.append(r)
            if not resume or _identity(entry.item) not in previous:
                _append_jsonl(items_path, r)
        for entry in pick_res.skipped_seen:
            r = ItemResult(
                index=entry.item.index,
                key=entry.item.key,
                key_values=list(entry.item.key_values),
                status="skipped",
                reason=entry.reason,
                raw_values=dict(entry.item.raw),
                values=dict(entry.cleaned),
            )
            summary.skipped += 1
            summary.results.append(r)
            if not resume or _identity(entry.item) not in previous:
                _append_jsonl(items_path, r)

        self._emit_progress(summary, force=True)

        consecutive_failures = 0
        limit_fail = max(1, flow.run.stop_after_failures or 3)
        table_rows: list[dict[str, Any]] = []
        attempted = False
        form = flow.items.from_kind == "list" and not flow.items.url and flow.start
        # 同頁結果或無 wait 時，無法由「目前看得到」推斷屬於本筆。
        # 只有先開啟獨立結果分頁，才試著沿用原表單。
        first_action = next((a for a in flow.each if not isinstance(a, PageStep)
                             or a.kind in ("click", "wait")), None)
        separate_tab = isinstance(first_action, PageStep) and first_action.kind == "click" and first_action.then == "tab"
        if form and not separate_tab and flow.run.between_items == "stay":
            flow.run.between_items = "reload"
            if self._on_flow_updated:
                self._on_flow_updated(flow)
        test_stay = trial and separate_tab

        for seq, entry in enumerate(selected, 1):
            idx = entry.item.index
            if self.stop_event.is_set():
                summary.status = "stopped"
                summary.stop_reason = "使用者要求停止"
                break

            prior = previous.get(_identity(entry.item))
            if rerun_failed_from and prior is None:
                prior = ItemResult(index=idx, key=entry.item.key, key_values=entry.item.key_values,
                                   status="skipped", reason="只重跑上次失敗的項目")
            if prior and prior.status in ("ok", "skipped", "failed"):
                if not rerun_failed_from or prior.status != "failed":
                    prior.index = idx
                    summary.results.append(prior)
                    if rerun_failed_from and Path(rerun_failed_from) != items_path:
                        _append_jsonl(items_path, prior)
                    if prior.status == "ok":
                        summary.ok += 1
                        table_rows.append(dict(prior.values))
                    elif prior.status == "failed":
                        summary.failed += 1
                    else:
                        summary.skipped += 1
                    continue

            if attempted and flow.run.delay_ms > 0:
                if _interruptible_sleep(flow.run.delay_ms / 1000.0, self.stop_event, self._sleep):
                    summary.status = "stopped"
                    summary.stop_reason = "使用者要求停止"
                    break

            reuse = bool(form and attempted and (flow.run.between_items == "stay" or test_stay))
            try:
                if form and attempted and not reuse:
                    self._prepare(flow)
                attempted = True
                values = {**entry.cleaned, **self._inputs}

                def execute():
                    return self._run_one_item(flow, entry.item, values, entry.flagged, seq=seq, prior=prior,
                                              output_dir=output_dir, flow_name=flow_name, run_now=run_now)

                item_res = execute()
                if reuse and item_res.status == "failed" and not self.stop_event.is_set():
                    prior = item_res
                    self._prepare(flow)
                    item_res = execute()
                    if flow.run.between_items != "reload":
                        flow.run.between_items = "reload"
                        if self._on_flow_updated:
                            self._on_flow_updated(flow)
                    test_stay = False
                    reuse = False
                if trial and reuse and item_res.status == "ok" and flow.run.between_items != "stay":
                    flow.run.between_items = "stay"
                    if self._on_flow_updated:
                        self._on_flow_updated(flow)
            except (_Paused, DriverError, UserError) as exc:
                summary.status = "stopped" if isinstance(exc, _Paused) else "failed"
                summary.stop_reason = str(exc)
                break
            except _LoginRequired:
                summary.status = "stopped"
                summary.stop_reason = "登入已過期，已暫停等待重新登入"
                break
            if self.stop_event.is_set() and item_res.status != "ok":
                # 未完成項目不計入完成數。續跑會按辨認欄還原這棵結果樹，
                # 並按附件網址與出現次序沿用已下載的子項目。
                if item_res.files:
                    item_res.status = "running"
                    _append_jsonl(items_path, item_res)
                summary.status = "stopped"
                summary.stop_reason = "已停止"
                break

            _append_jsonl(items_path, item_res)
            summary.results.append(item_res)
            self._throttler.send_items([item_res])
            if on_item_done is not None:
                on_item_done(item_res)

            if item_res.status == "ok":
                summary.ok += 1
                consecutive_failures = 0
                table_rows.append(dict(item_res.values))
                if not trial and self._history_record and item_res.key:
                    self._history_record(flow.id, item_res.key, "ok")
            elif item_res.status == "failed":
                summary.failed += 1
                consecutive_failures += 1
                if not trial and self._history_record and item_res.key:
                    self._history_record(flow.id, item_res.key, "failed")
            else:
                summary.skipped += 1

            self._emit_progress(summary, current=idx)

            if consecutive_failures >= limit_fail:
                summary.status = "failed"
                summary.stop_reason = f"連續 {consecutive_failures} 筆失敗，已停止。可能是登入過期或網站暫時無法使用。"
                break

        log.info("批次執行結束 run=%s status=%s ok=%d failed=%d skipped=%d undecided=%d",
                 run_id, summary.status, summary.ok, summary.failed, summary.skipped, summary.undecided)
        self._emit_progress(summary, force=True)
        return self._finalize(summary, flow, table_rows, output_dir, flow_name, flow_dir, run_now)

    def _finalize(
        self,
        summary: BatchRunSummary,
        flow: BatchFlow,
        table_rows: list[dict[str, Any]],
        output_dir: Path,
        flow_name: str,
        flow_dir: Path | None,
        run_now: datetime,
    ) -> BatchRunSummary:
        if self._table_writer is not None and flow.output is not None and flow.output.table is not None:
            extra = {}
            if self._inputs:
                extra["inputs"] = self._inputs
            if flow.output.tables:
                extra["details"] = {
                    sheet.source: [{**r.values, **child.values} for r in summary.results if r.status == "ok"
                                   for child in r.children.get(sheet.source, [])]
                    for sheet in flow.output.tables
                }
            path, warns = self._table_writer(table_rows, flow, output_dir, flow_name=flow_name, **extra,
                                             flow_dir=flow_dir, now=run_now)
            summary.output_files.append(path)
            summary.warnings.extend(warns)
        if self._result_writer is not None:
            res_path = self._result_writer(summary.results, flow.items.key, output_dir)
            summary.output_files.append(res_path)
        return summary


class _Paused(Exception):
    pass


class _LoginRequired(Exception):
    pass
