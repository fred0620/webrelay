"""v0.5.0 驅動無關的批次執行器（docs/specs/0.5.0.md §5）。

模組邊界：只依賴 `contracts/`、`rules/`、`filenames` 與標準函式庫。
絕對不能 import `playwright`、`drivers`、`openpyxl`、`flask`、`webview` 或 `win32com`；
0.6.0（網頁填寫）與 0.7.0（SAP）直接沿用這個執行器。
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from ..contracts.batch import (
    BatchDriver,
    BatchFlow,
    DownloadAction,
    FetchResult,
    InferredList,
    Item,
    ItemResult,
    OpenAction,
    ReadAction,
)
from ..contracts.errors import UserError
from ..filenames import clean_filename, unique_path, with_suffix_from
from ..logs import log
from ..rules.clean import apply_clean
from ..rules.conditions import build_key_text, evaluate_pick
from ..rules.variables import expand_filename, expand_url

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


def _is_login_error(exc: Exception) -> bool:
    return "login" in type(exc).__name__.lower() or "登入" in str(exc)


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
        on_login_needed: Callable[[Item], bool] | None = None,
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
        self._on_login_needed = on_login_needed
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

    def _collect_items(self, flow: BatchFlow, input_rows: list[dict[str, str]] | None) -> tuple[list[Item], BatchFlow]:
        if flow.items.from_kind == "list":
            rows = input_rows or []
            items: list[Item] = []
            for idx, r in enumerate(rows):
                k_vals = [str(r.get(k, "")) for k in flow.items.key]
                items.append(Item(index=idx, raw={str(k): str(v) for k, v in r.items()},
                                  key=build_key_text(k_vals), key_values=k_vals))
            return items, flow

        start_url = flow.start.url if flow.start else None
        if start_url:
            self.driver.open_url(start_url)

        while True:
            if self.stop_event.is_set():
                return [], flow
            if self.driver.login_needed():
                if self._on_login_needed is None or not self._on_login_needed(Item(index=-1)):
                    raise UserError("需要登入才能讀取清單")
                self.driver.wait_for_login(start_url)
                continue
            collected_rows: list[dict[str, str]] = []
            for batch in self.driver.collect(flow.items):
                collected_rows.extend(batch.rows)
            if collected_rows:
                items = []
                for idx, r in enumerate(collected_rows):
                    k_vals = [str(r.get(k, "")) for k in flow.items.key]
                    items.append(Item(
                        index=idx,
                        raw=dict(r),
                        key=build_key_text(k_vals),
                        key_values=k_vals,
                        row_ref=idx,
                    ))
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
        flow: BatchFlow,
        item: Item,
        cleaned: dict[str, Any],
        flagged: dict[str, str],
        *,
        seq: int,
        output_dir: Path,
        flow_name: str,
        run_now: datetime,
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
        on_detail = False
        opened_mode = "none"
        try:
            # from: list 時先開網址樣板
            if flow.items.from_kind == "list" and flow.items.url:
                url = expand_url(flow.items.url, cleaned, now=run_now, seq=seq, flow_name=flow_name)
                self.driver.open_url(url)
                on_detail = True
                if self.driver.login_needed():
                    raise _LoginRequired()

            for action in flow.each:
                if self.stop_event.is_set():
                    res.status = "skipped"
                    res.reason = "已停止"
                    return res
                if isinstance(action, OpenAction):
                    direct_url = None
                    if action.field and cleaned.get(action.field):
                        cand = str(cleaned[action.field])
                        if cand.startswith(("http://", "https://")):
                            direct_url = cand
                    opened_mode = self.driver.open_item(item, action, direct_url=direct_url)
                    on_detail = True
                    if self.driver.login_needed():
                        raise _LoginRequired()
                elif isinstance(action, ReadAction):
                    raw_read = self.driver.read_fields(action.fields, on_detail=on_detail, item=item)
                    if self.driver.login_needed():
                        raise _LoginRequired()
                    for fname, fspec in action.fields.items():
                        raw_val = raw_read.get(fname, "")
                        res.raw_values[fname] = raw_val
                        val, is_flagged, raw_orig = apply_clean(
                            raw_val, fspec.clean, fspec.type, fspec.format, field_name=fname
                        )
                        res.values[fname] = val
                        if is_flagged and raw_orig is not None:
                            res.flagged[fname] = raw_orig
                elif isinstance(action, DownloadAction):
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
                        if not action.css:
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
                        name_resolver=_resolve_name,
                    )
                    if not saved.is_file() or saved.stat().st_size <= 0:
                        saved.unlink(missing_ok=True)
                        raise UserError("下載的檔案是空的")
                    res.files.append(saved.name)
            res.status = "ok"
            return res
        except _LoginRequired:
            raise
        except Exception as exc:  # noqa: BLE001
            if _is_login_error(exc):
                raise _LoginRequired() from None
            res.status = "failed"
            res.reason = str(exc) if isinstance(exc, UserError) else "處理這一筆時發生錯誤"
            return res
        finally:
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

        previous: dict[int, ItemResult] = {}
        if resume and items_path.is_file():
            previous = _load_jsonl(items_path)
        failed_only_indices: set[int] | None = None
        if rerun_failed_from is not None and Path(rerun_failed_from).is_file():
            prev_map = _load_jsonl(Path(rerun_failed_from))
            failed_only_indices = {idx for idx, r in prev_map.items() if r.status == "failed"}
            previous = {idx: r for idx, r in prev_map.items() if r.status != "failed"}

        summary = BatchRunSummary(run_id=run_id)
        try:
            items, flow = self._collect_items(flow, input_rows)
        except UserError as exc:
            summary.status = "failed"
            summary.stop_reason = str(exc)
            return summary

        if self.stop_event.is_set():
            summary.status = "stopped"
            summary.stop_reason = "已停止"
            return summary

        history = self._history_load(flow.id) if (self._history_load and flow.pick.only_new) else {}
        pick_res = evaluate_pick(items, flow, history=history, today=self._today)
        summary.duplicate_count = pick_res.duplicate_count

        selected = list(pick_res.selected)
        if trial and flow.run.trial > 0:
            selected = selected[:flow.run.trial]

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
            if not resume or entry.item.index not in previous:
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
            if not resume or entry.item.index not in previous:
                _append_jsonl(items_path, r)

        self._emit_progress(summary, force=True)

        consecutive_failures = 0
        limit_fail = max(1, flow.run.stop_after_failures or 3)
        table_rows: list[dict[str, Any]] = []
        seq = 0

        for entry in selected:
            idx = entry.item.index
            if self.stop_event.is_set():
                summary.status = "stopped"
                summary.stop_reason = "使用者要求停止"
                break

            # 只重跑失敗的（A4）
            if failed_only_indices is not None and idx not in failed_only_indices:
                prev_r = previous.get(idx)
                if prev_r is not None:
                    summary.results.append(prev_r)
                    _append_jsonl(items_path, prev_r)
                    if prev_r.status == "ok":
                        summary.ok += 1
                        table_rows.append(dict(prev_r.values))
                    elif prev_r.status == "skipped":
                        summary.skipped += 1
                    elif prev_r.status == "undecided":
                        summary.undecided += 1
                else:
                    skipped_new = ItemResult(
                        index=idx,
                        key=entry.item.key,
                        key_values=list(entry.item.key_values),
                        status="skipped",
                        reason="只重跑上次失敗的項目",
                        raw_values=dict(entry.item.raw),
                        values=dict(entry.cleaned),
                    )
                    summary.skipped += 1
                    summary.results.append(skipped_new)
                    _append_jsonl(items_path, skipped_new)
                continue

            # 繼續上次（A13）：已完成（ok / skipped / failed）的不重做
            if resume and idx in previous and previous[idx].status in ("ok", "skipped", "failed"):
                prev_r = previous[idx]
                summary.results.append(prev_r)
                if prev_r.status == "ok":
                    summary.ok += 1
                    table_rows.append(dict(prev_r.values))
                elif prev_r.status == "failed":
                    summary.failed += 1
                else:
                    summary.skipped += 1
                continue

            seq += 1
            if seq > 1 and flow.run.delay_ms > 0:
                if _interruptible_sleep(flow.run.delay_ms / 1000.0, self.stop_event, self._sleep):
                    summary.status = "stopped"
                    summary.stop_reason = "使用者要求停止"
                    break

            # 執行單筆；遇登入過期時暫停並重試**同一筆**（不算失敗，A7）
            while True:
                try:
                    item_res = self._run_one_item(
                        flow,
                        entry.item,
                        entry.cleaned,
                        entry.flagged,
                        seq=seq,
                        output_dir=output_dir,
                        flow_name=flow_name,
                        run_now=run_now,
                    )
                    break
                except _LoginRequired:
                    if self._on_login_needed is None or not self._on_login_needed(entry.item):
                        summary.status = "stopped"
                        summary.stop_reason = "登入已過期，已暫停等待重新登入"
                        self._emit_progress(summary, current=idx, force=True)
                        return self._finalize(summary, flow, table_rows, output_dir, flow_name, flow_dir, run_now)
                    self.driver.wait_for_login(flow.start.url if flow.start else None)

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
            path, warns = self._table_writer(table_rows, flow, output_dir, flow_name=flow_name,
                                             flow_dir=flow_dir, now=run_now)
            summary.output_files.append(path)
            summary.warnings.extend(warns)
        if self._result_writer is not None:
            res_path = self._result_writer(summary.results, flow.items.key, output_dir)
            summary.output_files.append(res_path)
        return summary


class _LoginRequired(Exception):
    pass
