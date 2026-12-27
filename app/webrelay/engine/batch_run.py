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
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from .repeats import LIMIT as SAME_LIMIT, SUSPECT, Repeats, digest, file_digest
from ..contracts.batch import (
    BatchDriver, CollectedBatch, Condition, When, walk_actions,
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
from ..rules.clean import apply_clean, normalize_text
from .level_log import LevelLog, history_key
from ..rules.conditions import eval_condition, key_hash, build_key_text, evaluate_item, evaluate_pick, PickResult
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
    partial: int = 0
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
                    rec = _fresh_key(ItemResult.from_dict(json.loads(line)))
                    if not rec.levels:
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
OPTIONAL_WAIT = 5     # 有時候沒有的一步：等這麼久才算沒有
TRIGGERS = ("click", "key", "select", "fill")


def _query_targets(step, following):
    """只觀察下一次操作前會讀的區塊，不拿整頁變化當作查詢完成。"""
    if step.kind not in TRIGGERS:
        return None
    targets = {}
    frame = step.frame
    for action in following:
        if isinstance(action, When):
            css = action.condition.get("exists") or action.condition.get("not_exists")
            if css:
                guard = targets.setdefault(frame, QueryScope())
                guard.conditions.append(css)
                guard.optional_only = False
                guard.allow_empty = True
            for branch in (action.steps, action.otherwise):
                for name, scope in (_query_targets(step, branch) or {}).items():
                    dest = targets.setdefault(name, QueryScope())
                    dest.fields.extend(scope.fields)
                    dest.rows.extend(scope.rows)
                    dest.links.extend(scope.links)
                    dest.conditions.extend(scope.conditions)
                    dest.no_data.extend(scope.no_data)
                    dest.optional_only &= scope.optional_only
                    dest.allow_empty = True
            break
        if isinstance(action, PageStep) and action.optional and action.kind in TRIGGERS:
            continue
        if isinstance(action, OpenAction) or (isinstance(action, PageStep) and action.kind in (*TRIGGERS, "pause")):
            break
        if isinstance(action, PageStep) and action.kind == "wait":
            frame = action.frame or frame
            if action.no_data:
                targets.setdefault(frame, QueryScope()).no_data.append(action.no_data)
        elif isinstance(action, ReadAction):
            scope = targets.setdefault(frame, QueryScope())
            scope.optional_only = False
            scope.fields.extend(action.fields.values())
        elif isinstance(action, Level):
            if action.enter or action.items.from_kind != "page":
                break
            scope = targets.setdefault(action.items.frame or frame, QueryScope())
            scope.optional_only &= action.optional
            scope.allow_empty = bool(action.each) or action.optional
            scope.rows.append(action.items.row)
        elif isinstance(action, DownloadAction) and action.css:
            scope = targets.setdefault(frame, QueryScope())
            scope.optional_only &= action.optional
            if action.all:
                scope.links.append(action.css)
            else:
                scope.fields.append(FieldSpec(css=action.css, attr="href"))
    return targets if any(t.fields or t.rows or t.links or t.conditions for t in targets.values()) else None


def _fresh_key(record):
    """舊版的紀錄不分大小寫。辨認欄的原值都在，照現在的方式重算，才對得上網頁上的同一筆。"""
    if record.key and record.key_values and [normalize_text(v) for v in record.key_values] == [normalize_text(v) for v in record.key.split("\x1f")]:
        record.key = build_key_text(record.key_values)
    return record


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
            row = dict(entry.item.to_dict(), path=[entry.item.key], position=position, started_at=run_now.isoformat(),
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
            if "levels" in row or "threshold" in row:
                break
            if position != row["position"]:
                raise UserError("上次執行的計畫不完整")
            started = datetime.fromisoformat(row["started_at"])
            inputs = row.get("inputs", {})
            item = _fresh_key(Item.from_dict(row))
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
    pending = deque(summary.results)
    while pending:
        item_res = pending.popleft()
        for children in item_res.children.values():
            pending.extend(child for child in children if child.levels)
        if item_res.key and item_res.status in ("ok", "failed"):
            history_record(flow_id, history_key(item_res.levels, item_res.path or [item_res.key]), item_res.status)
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
        on_confirm_count: Callable[[int], str] | None = None,
        on_empty_list: Callable[[BatchFlow], Any] | None = None,
        on_flow_updated: Callable[[BatchFlow], None] | None = None,
        on_same_content: Callable[[str], bool] | None = None,
        on_snapshot: Callable[[dict[str, str], bool], Any] | None = None,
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
        self._on_confirm_count = on_confirm_count
        self._on_empty_list = on_empty_list
        self._on_flow_updated = on_flow_updated
        self._on_same_content = on_same_content
        self._on_snapshot = on_snapshot
        self.stop_event = stop_event or threading.Event()
        self._sleep = sleep_fn
        self._backoff = backoff
        self._today = today
        self._now = now

    def _emit_progress(self, summary: BatchRunSummary, current: int | None = None, *, path=None, force: bool = False) -> None:
        done = summary.ok + summary.failed + summary.partial + summary.skipped + summary.undecided
        self._throttler.send({
            "total": summary.total,
            "done": done,
            "ok": summary.ok,
            "failed": summary.failed,
            "partial": summary.partial,
            "skipped": summary.skipped,
            "undecided": summary.undecided,
            "current": current,
            **({"path": path or [],
                "total_label": f"至少 {self._discovered + self._journal.discovered} 筆"}
               if self._multi else {}),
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

    def _selection(self, flow, context=None):
        """僅在本次挑選展開條件中的回答，保留原始流程與正規表示式量詞。"""
        variables = context or self._inputs
        if not variables or not flow.pick.where:
            return flow

        def resolve(value):
            if isinstance(value, list):
                return [resolve(v) for v in value]
            if isinstance(value, str):
                for name, answer in variables.items():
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

        if step.optional and step.css and not self.driver.exists(step.css, item=row, frame=step.frame, timeout=OPTIONAL_WAIT):
            (note or self._warnings.append)(f"找不到「{step.css}」，已略過")
            return "none"
        if step.kind == "pause":
            if not self._on_pause or not self._on_pause(expand(step.message), item):
                raise _Paused(step.message)
            return "none"
        if step.value is not None:
            step = replace(step, value=expand(step.value))
        if step.chooses and step.text:
            step = replace(step, text=expand(step.text))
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
        if flow.enter and hasattr(self.driver, "entered"):
            self.driver.entered()
        return False

    def _snapshot(self, frame):
        """清單頁的結構交給外面存；存不成不影響執行。"""
        if not self._on_snapshot or not hasattr(self.driver, "page_snapshot"):
            return
        try:
            self._on_snapshot(self.driver.page_snapshot(frame), self._trial)
        except Exception as exc:  # noqa: BLE001
            log.warning("網頁紀錄沒有存成 type=%s", type(exc).__name__)

    def _fingerprint(self, res, flow, item, output_dir):
        """這一筆得到什麼：開啟的網址、讀到的值（含明細）、下載的檔案（含內層）。只留摘要。"""
        def tree(result):
            return [result.status, {k: v for k, v in result.raw_values.items() if result is not res or k not in item.raw},
                    result.prints.get("files"),
                    {k: [tree(r) for r in rows] for k, rows in result.children.items() if not k.startswith("download:")}]

        own = list(res.downloads.values())
        inner = []
        for name, rows in res.children.items():
            if name.startswith("download:"):
                own += [f for row in rows for f in row.files]
            else:
                inner += [row.prints["files"] for row in rows if row.prints.get("files")]
        mine = file_digest(output_dir / f for f in own)
        if mine or (inner and not own):
            res.prints["files"] = digest([mine, sorted(inner)])
        # 查詢表單各筆的網址本來就相同，不能當證據；只看從清單點開或逐筆組網址的
        if any(isinstance(a, OpenAction) for a in flow.each) or (flow.items.from_kind == "list" and flow.items.url):
            address = getattr(self.driver, "opened_address", lambda: None)()
            if address:
                res.prints["page"] = digest(address)
        shown = tree(res)
        res.prints["read"] = digest([shown[1], shown[3]])

    def _compare(self, repeats, result, level, *, record=None, fresh=True):
        """規則 20：寫備註；連續三筆一樣就問，沒有人說繼續時回傳停止原因。"""
        # 辨認欄常是網址；備註要讓人看得懂是哪一筆
        words = [str(v) for v in [*result.key_values, *result.values.values()] if v]
        name = next((v[:60] for v in words if not v.startswith(("http://", "https://"))), f"第 {result.index + 1} 筆")
        note = repeats.see(name, result.prints if result.status in ("ok", "partial") else {}, result, record)
        if fresh and note:
            result.notes.append(note)
        if repeats.suspicious and not fresh:
            self._repeat_ok.add(level)          # 停下來時會改成待重做，還留著就是上次說過繼續
        if level in self._repeat_ok:
            repeats.release()
        if not repeats.suspicious:
            return None
        message = f"連續 {SAME_LIMIT} 筆的內容都一樣（{note}）。步驟可能沒有跟著換到下一筆，請檢查後再繼續。"
        if any(getattr(r, "files", None) for r, _ in repeats.held):
            message += f"停下來的話，這幾筆的檔案會移到「{SUSPECT}」。"
        if self._on_same_content and self._on_same_content(message):
            self._repeat_ok.add(level)
            repeats.release()
            return None
        return message

    def _recorder(self, mark, key, status):
        """這一筆（含內層）要寫的歷史先收著，確認內容不可疑才放回佇列。"""
        mine = self._queue[mark:]
        del self._queue[mark:]
        if status in ("ok", "failed") and key:
            mine.append((key, status))
        return lambda: self._queue.extend(mine)

    def _write_history(self):
        queue, self._queue = self._queue, []
        if not self._trial and self._history_record:
            for key, status in queue:
                self._history_record(self._flow.id, key, status)

    def _redo(self, repeats, message, save, output_dir):
        """停下來時，內容可疑的這幾筆改成待重做，不寫歷史；續跑時整筆重來，不沿用檔案與內層清單。"""
        moved = {}

        def aside(name):
            # 內容可疑的檔案不能留在正確的檔名上；移到旁邊，不刪除
            if name not in moved:
                source = output_dir / name
                folder = (output_dir / SUSPECT / name).parent
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    target = unique_path(folder, source.name)
                    os.replace(source, target)
                    moved[name] = target.relative_to(output_dir).as_posix()
                except OSError:             # 使用者可能正開著這個檔案
                    self._warnings.append("有檔案內容可疑但移不開，請自行確認")
                    moved[name] = name
            return moved[name]

        def reset(result, recorded):
            if recorded and result.status == "ok":
                self._queue.append((history_key(result.levels, result.path or [result.key]), "failed"))
            result.status, result.reason = "pending", message
            result.files = [aside(f) for f in result.files]
            for rows in result.children.values():
                for row in rows:
                    reset(row, recorded and bool(row.levels))
                    if row.levels:
                        save(replace(row, downloads={}, children={}, prints={}))

        held, repeats.held = repeats.held, []
        for result, record in held:
            reset(result, record is None)       # 沿用上次結果的，歷史已經寫過，要蓋掉
            self._journal.forget(result.levels, result.path)
            save(replace(result, downloads={}, children={}, prints={}))
        return [result for result, _ in held]

    def _confirm(self, count):
        if not self._threshold or count <= self._threshold:
            return
        message = f"已經找到 {count} 筆，還會更多。要繼續嗎？"
        choices = ["全部做完", "停止"]
        if count < 2000:
            choices.insert(0, "繼續到 2000 筆")
        self._throttler.send({"count": count, "message": message, "choices": choices}, force=True)
        answer = self._on_confirm_count(count) if self._on_confirm_count else None
        if answer in ("all", "全部做完"):
            self._threshold = 0
        elif answer in ("2000", 2000, "繼續到 2000 筆") and count <= 2000:
            self._threshold = 2000
        else:
            raise _Paused(message)
        self._journal.confirm(self._threshold)

    def _pick_level(self, items, level, parent=None):
        selected = self._selection(level, parent.values if parent else None)
        only = level.pick.only_new
        branches = any(isinstance(a, Level) and a.each for a in walk_actions(level.each))
        if parent:
            # 上一層指定只抓新的，已完成的直屬子項目不用再開。
            only = only or self._only.get(tuple(parent.levels))
        levels = [*parent.levels, level.name] if parent else []
        self._only[tuple(levels)] = only
        history = {}
        if only:
            check = level.pick.only_new and only.check_children and branches
            for item in items:
                key = evaluate_item(item, level).item.key
                full = history_key(levels, [*parent.path, key] if parent else [key])
                status = self._history.get(key_hash(full))
                if status and not (check and status == "ok"):
                    history[key_hash(key)] = status
            selected = replace(selected, pick=replace(selected.pick, only_new=only))
        return evaluate_pick(items, selected, history=history, today=self._today)

    def _inner(self, level, parent, row, seq, output_dir):
        scope = self.driver.enter_scope() if level.enter and hasattr(self.driver, "enter_scope") else nullcontext([])
        with scope as moves:
            self._collect_inner(level, parent, row, seq, output_dir, moves)

    def _collect_inner(self, level, parent, row, seq, output_dir, moves):
        levels = [*parent.levels, level.name]
        plan = self._journal.restore(levels, parent.path, level)
        self._only[tuple(levels)] = level.pick.only_new or self._only.get(tuple(parent.levels))
        empty = False
        for index, step in enumerate(level.enter):
            targets = _query_targets(step, [*level.enter[index + 1:], replace(level, enter=[])])
            outcome = self._step(step, parent.values, row or Item(index=-1), row=row, seq=seq,
                                 targets=targets, note=parent.notes.append)
            if outcome == "no_data":
                empty = True
                break
            if outcome in ("same", "tab"):
                moves.append(outcome)
                row = None
        if empty:
            context = nullcontext((self.driver, []))
        elif level.items.from_kind == "list":
            context = nullcontext((self.driver, [CollectedBatch(level.items.values)]))
        elif hasattr(self.driver, "inner_list"):
            context = self.driver.inner_list(level.items, item=row)
        else:
            context = nullcontext((self.driver, self.driver.collect_detail(level.items, item=row)))
        with context as (driver, batches):
            items = []
            for batch in batches:
                if batch.limit_reached:
                    self._warnings.append(batch.limit_reached)
                for raw in batch.rows:
                    items.append(Item(index=len(items), raw=dict(raw), page=batch.page, page_url=batch.page_url))
            if plan is None:
                plan = self._pick_level(items, level, parent)
                if self._trial and self._flow.run.trial_inner:
                    plan.selected = plan.selected[:self._flow.run.trial_inner]
                self._journal.append(levels, parent.path, plan)
                self._new_plans.add((tuple(levels), tuple(parent.path)))
            else:
                _refresh_locations(plan, items, level, report_new=False)
            self._confirm(self._discovered + self._journal.discovered)
            if plan.duplicate_count:
                parent.notes.append(f"{level.name} 重複 {plan.duplicate_count} 筆")
            if not (plan.selected or plan.undecided or plan.skipped_seen):
                parent.notes.append(f"{level.name} 0 筆")
                if level.empty == "fail":
                    raise UserError(parent.notes[-1])
                return
            outer = self.driver
            self.driver = driver
            try:
                self._execute_plan(level, levels, plan, parent, output_dir)
            finally:
                self.driver = outer

    def _execute_plan(self, level, levels, plan, parent, output_dir):
        results = parent.children[level.name] = []
        failures = 0
        repeats = Repeats()
        total = len(plan.selected)
        attempted = False
        try:
            for pos, entry in enumerate([*plan.selected, *plan.undecided, *plan.skipped_seen], 1):
                if self.stop_event.is_set():
                    raise _Paused("已停止")
                item = entry.item
                path = [*parent.path, item.key]
                old = self._journal.load(levels, path)
                executed = False
                values = {**parent.values, **entry.cleaned, level.name + ".序號": pos}
                if entry.status != "selected":
                    result = ItemResult(index=item.index, key=item.key, key_values=item.key_values, values=values,
                                        status="undecided" if entry.status == "undecided" else "skipped",
                                        path=path, levels=levels, reason=entry.reason)
                    self._journal.save(result)
                elif old and (old.status == "ok" or (not self._retry and old.status in ("failed", "partial"))):
                    result = self._journal.hydrate(old)
                elif self._retry and old is None and (tuple(levels), tuple(parent.path)) not in self._new_plans:
                    continue
                else:
                    if attempted and self._flow.run.delay_ms:
                        if _interruptible_sleep(self._flow.run.delay_ms / 1000, self.stop_event, self._sleep):
                            raise _Paused("已停止")
                    attempted = executed = True
                    self._throttler.send({"path": path, "level": level.name, "current": pos, "total": total,
                                          "done": pos - 1, "total_label": f"至少 {self._discovered + self._journal.discovered} 筆"})
                    mark = len(self._queue)
                    result = self._run_one_item(level, item, values, entry.flagged, seq=pos,
                                                output_dir=output_dir, flow_name=self._flow_name,
                                                run_now=self._started, prior=old, path=path, levels=levels)
                    if result.status not in ("ok", "partial", "failed"):
                        raise _Paused("已停止")
                    record = self._recorder(mark, history_key(levels, path), result.status)
                    message = self._compare(repeats, result, level.name, record=record)
                    self._journal.save(result)
                if not executed:
                    message = self._compare(repeats, result, level.name, fresh=False)
                results.append(result)
                parent.files.extend(result.files)
                if message:
                    self._redo(repeats, message, self._journal.save, output_dir)
                    raise _Paused(message)
                failures = failures + 1 if executed and result.status == "failed" else 0
                if failures >= self._flow.run.stop_after_failures:
                    raise _Paused(f"{level.name} 連續 {failures} 筆失敗，已停止")
                if getattr(self.driver, "lost_position", False):
                    raise _Rebuild(tuple(path))
        finally:
            repeats.release()
        incomplete = sum(r.status not in ("ok", "skipped") for r in results)
        if incomplete:
            parent.status = "partial"
            parent.notes.append(f"{level.name} 部分完成（{len(results) - incomplete}/{len(results)}）")
            parent.reason = "；".join(n for n in parent.notes if "部分完成" in n)

    def _matches(self, condition, result, row):
        if "field" not in condition:
            css = condition.get("exists") or condition.get("not_exists")
            check = getattr(self.driver, "condition_exists", self.driver.exists)
            return check(css, item=row) == ("exists" in condition)
        name = condition["field"]
        spec = self._types.get(name, FieldSpec())
        if name not in result.values or name in result.flagged:
            raise UserError(f"無法判斷條件「{name}」")
        answer = eval_condition(Condition.from_dict(condition), result.values[name],
                                field_type=spec.type, date_format=spec.format, today=self._today)
        if answer is None:
            raise UserError(f"無法判斷條件「{name}」")
        return answer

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
        if hasattr(self.driver, "rewind"):
            self.driver.rewind = (lambda: self._prepare(flow)) if flow.enter and flow.items.from_kind == "page" else None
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
                for number, batch in enumerate(self.driver.collect(flow.items)):
                    if not number:
                        self._snapshot(flow.items.frame)
                    if batch.limit_reached:
                        self._warnings.append(batch.limit_reached)
                    for raw in batch.rows:
                        idx = len(items)
                        keys = [str(raw.get(k, "")) for k in (flow.items.key or raw)]
                        items.append(Item(idx, dict(raw), build_key_text(keys), keys,
                                          page_url=batch.page_url, page=batch.page, row_ref=idx))
                if flow.items.more:                        # 只要第一頁是使用者選的，不用每次提醒
                    self._warnings.extend(getattr(self.driver, "list_notes", []))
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
        path=None, levels=None,
    ) -> ItemResult:
        res = ItemResult(
            index=item.index,
            key=item.key,
            key_values=list(item.key_values),
            status="running", path=path or [item.key], levels=levels or [],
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

            pending = deque(flow.each)
            while pending:
                action = pending.popleft()
                step_number += 1
                if self.stop_event.is_set():
                    res.status = "skipped"
                    res.reason = "已停止"
                    return res
                row = None if on_detail else item
                if isinstance(action, When):
                    matched = self._matches(action.condition, res, row)
                    branch = action.steps if matched else action.otherwise
                    if not matched and branch:
                        condition = action.condition
                        if "exists" in condition:
                            reason = f"沒有「{condition['exists']}」"
                        elif "not_exists" in condition:
                            reason = f"有「{condition['not_exists']}」"
                        else:
                            reason = f"「{condition['field']}」不符合條件"
                        res.notes.append(reason + "，照另一種做")
                    pending.extendleft(reversed(branch))
                    continue
                if getattr(action, "optional", False) and not isinstance(action, PageStep):
                    css = action.items.row if isinstance(action, Level) else action.css
                    frame = action.items.frame if isinstance(action, Level) else None
                    if getattr(action, "find", None):
                        if not self.driver.has_target(action.find, item=item, on_detail=on_detail):
                            res.notes.append("沒有示範的那個按鈕，已略過")
                            continue
                    elif css and not self.driver.exists(css, item=row, frame=frame, timeout=2):
                        res.notes.append(f"找不到「{css}」，已略過")
                        continue
                    if not css and getattr(action, "field", None) and not res.values.get(action.field):
                        res.notes.append(f"找不到「{action.field}」，已略過")
                        continue
                if isinstance(action, PageStep):
                    targets = _query_targets(action, pending)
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
                elif isinstance(action, Level) and action.each:
                    self._inner(action, res, row, seq, output_dir)
                    obtained = True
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
                    targets = _query_targets(PageStep("click"), pending)
                    if not self._multi and targets and not any(t.conditions for t in targets.values()):
                        targets = None
                    if targets and hasattr(self.driver, "open_query"):
                        opened_mode = self.driver.open_query(item, action, targets, res.notes.append, direct_url)
                    else:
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
                    folder = output_dir
                    if action.folder:
                        for part in action.folder.split("/"):
                            expanded = expand_template(part, res.values, now=run_now, seq=seq, flow_name=flow_name)
                            if expanded.strip() == ".." or Path(expanded).is_absolute():
                                raise UserError("資料夾不能超出輸出位置")
                            folder = folder / clean_filename(expanded)
                            if not folder.resolve().is_relative_to(output_dir.resolve()):
                                raise UserError("資料夾不能超出輸出位置")
                        folder.mkdir(parents=True, exist_ok=True)
                    dl_url = ""
                    if action.field:
                        dl_url = str(res.values.get(action.field) or item.raw.get(action.field) or "")
                    if dl_url.startswith(("http://", "https://")):
                        fetch_res, saved_path, err = _download_with_retry(
                            self.driver,
                            dl_url,
                            folder,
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
                            res.downloads[step_number] = saved_path.relative_to(output_dir).as_posix()
                            res.files.append(res.downloads[step_number])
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
                        action, folder, fallback_name, on_detail=on_detail, item=item,
                        name_resolver=_resolve_name, **({"attachment": attachment} if attachment else {}),
                    )
                    if not saved.is_file() or saved.stat().st_size <= 0:
                        saved.unlink(missing_ok=True)
                        raise UserError("下載的檔案是空的")
                    res.downloads[step_number] = saved.relative_to(output_dir).as_posix()
                    res.files.append(res.downloads[step_number])
            self._fingerprint(res, flow, item, output_dir)
            if not obtained and not res.files and any(isinstance(a, ReadAction) for a in flow.each):
                first_read = next(i for i, step in enumerate(flow.each) if isinstance(step, ReadAction))
                if not self._learn_no_data(flow, item, row, first_read):
                    raise UserError("這一頁找不到任何要抓的內容")
                res.flagged.clear()
                res.notes.append("查無資料")
            if res.status != "partial":
                res.status = "ok"
            return res
        except _Rebuild:
            raise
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
        self._repeat_ok = set()
        self._queue = []
        if hasattr(self.driver, "set_stop_event"):
            self.driver.set_stop_event(self.stop_event)
        self._flow = flow
        self._retry = bool(rerun_failed_from)
        self._new_plans = set()
        self._only = {(): flow.pick.only_new}
        self._history = {}
        self._types = dict(flow.items.fields)
        self._multi = False
        for action in walk_actions(flow.each, nested=True):
            if isinstance(action, Level):
                self._types.update(action.items.fields)
                self._multi |= bool(action.each)
            elif isinstance(action, ReadAction):
                self._types.update(action.fields)
        plan_path = run_folder / "plan.jsonl"
        previous = {}
        try:
            if self._history_load and (flow.pick.only_new or self._multi):
                self._history = self._history_load(flow.id)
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
                    if self._multi and source.is_file():
                        shutil.copyfile(source, items_path)
            else:
                if flow.pick.mode == "ask":
                    raise UserError("尚未勾選項目，請先選擇要執行的項目")
                self._inputs = self._questions(flow, inputs)
                items, flow = self._collect_items(flow, input_rows)
                pick_res = self._pick_level(items, flow)
                if trial and flow.run.trial > 0:
                    pick_res.selected = pick_res.selected[:flow.run.trial]
                if not self.stop_event.is_set():
                    _write_plan(plan_path, pick_res, run_now, self._inputs)
            self._journal = LevelLog(plan_path, items_path, resume or rerun_failed_from)
            self._threshold = self._journal.threshold
            if self._threshold is None:
                self._threshold = flow.run.confirm_above
            self._discovered = len(pick_res.selected)
            self._confirm(self._discovered + self._journal.discovered)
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
        if pick_res.duplicate_count:
            summary.warnings.append(f"有 {pick_res.duplicate_count} 筆和前面的辨認欄相同，只做了第一筆")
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
                r.path = [r.key]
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
                r.path = [r.key]
                _append_jsonl(items_path, r)

        if not self._multi or not selected:
            self._emit_progress(summary, force=True)

        consecutive_failures = 0
        repeats = Repeats()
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
            if prior and prior.status in ("ok", "skipped", "failed", "partial"):
                if not rerun_failed_from or prior.status not in ("failed", "partial"):
                    prior.index = idx
                    self._compare(repeats, prior, "", fresh=False)
                    if self._multi:
                        self._journal.hydrate(prior)
                    summary.results.append(prior)
                    if rerun_failed_from and not self._multi and Path(rerun_failed_from) != items_path:
                        _append_jsonl(items_path, prior)
                    if prior.status == "ok":
                        summary.ok += 1
                        table_rows.append(dict(prior.values))
                    elif prior.status == "partial":
                        summary.partial += 1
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

            if self._multi:
                self._emit_progress(summary, current=idx, path=[entry.item.key])
            reuse = bool(form and attempted and (flow.run.between_items == "stay" or test_stay))
            try:
                if form and attempted and not reuse:
                    self._prepare(flow)
                attempted = True
                values = {**entry.cleaned, **self._inputs}

                def execute():
                    return self._run_one_item(flow, entry.item, values, entry.flagged, seq=seq, prior=prior,
                                              output_dir=output_dir, flow_name=flow_name, run_now=run_now)

                rebuilt = set()
                while True:
                    try:
                        item_res = execute()
                        break
                    except _Rebuild as lost:
                        if lost.args in rebuilt:
                            raise UserError("無法回到原來的清單")
                        rebuilt.add(lost.args)
                        live, _ = self._collect_items(flow, input_rows)
                        _refresh_locations(pick_res, live, flow, report_new=False)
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
                    if self._multi:
                        self._journal.save(item_res)
                    else:
                        _append_jsonl(items_path, item_res)
                summary.status = "stopped"
                summary.stop_reason = "已停止"
                break

            message = self._compare(repeats, item_res, "",
                                    record=self._recorder(0, item_res.key, item_res.status))
            self._write_history()
            if self._multi:
                self._journal.save(item_res)
            else:
                _append_jsonl(items_path, item_res)
            summary.results.append(item_res)
            self._throttler.send_items([item_res])
            if on_item_done is not None:
                on_item_done(item_res)

            if item_res.status == "ok":
                summary.ok += 1
                consecutive_failures = 0
                table_rows.append(dict(item_res.values))
            elif item_res.status == "partial":
                summary.partial += 1
                consecutive_failures = 0
            elif item_res.status == "failed":
                summary.failed += 1
                consecutive_failures += 1
            else:
                summary.skipped += 1

            if not self._multi:
                self._emit_progress(summary, current=idx)

            if message:
                save = self._journal.save if self._multi else lambda result: _append_jsonl(items_path, result)
                again = [r.status for r, _ in repeats.held]
                redo = self._redo(repeats, message, save, output_dir)
                summary.ok -= again.count("ok")
                summary.partial -= again.count("partial")
                if again.count("ok"):
                    del table_rows[-again.count("ok"):]
                self._throttler.send_items(redo)
                summary.status, summary.stop_reason = "stopped", message
                break
            if consecutive_failures >= limit_fail:
                summary.status = "failed"
                summary.stop_reason = f"連續 {consecutive_failures} 筆失敗，已停止。可能是登入過期或網站暫時無法使用。"
                break

        repeats.release()
        self._write_history()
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
        if self._table_writer is not None and flow.output and (flow.output.table or flow.output.tables):
            extra = {}
            if self._inputs:
                extra["inputs"] = self._inputs
            if flow.output.tables:
                def rows(results, source):
                    for result in results:
                        for name, children in result.children.items():
                            if name == source:
                                for child in children:
                                    if child.status == "ok":
                                        yield {**result.values, **child.values}
                            yield from rows(children, source)
                extra["details"] = {sheet.source: list(rows(summary.results, sheet.source))
                                    for sheet in flow.output.tables}
            path, warns = self._table_writer(table_rows, flow, output_dir, flow_name=flow_name, **extra,
                                             flow_dir=flow_dir, now=run_now)
            summary.output_files.append(path)
            summary.warnings.extend(warns)
        if flow.items.from_kind == "list" and not flow.items.url:
            same = [r for r in summary.results if "內容沒有變" in r.notes]
            if same:                                       # 網站可能沒有這一筆，畫面還留著別筆的
                names = "、".join(" ".join(r.key_values) for r in same[:5]) + ("…" if len(same) > 5 else "")
                summary.warnings.append(f"有 {len(same)} 筆查詢後內容沒有變（{names}），可能是別筆的資料，請核對")
        if self._result_writer is not None:
            res_path = self._result_writer(summary.results, flow.items.key, output_dir)
            summary.output_files.append(res_path)
        return summary


class _Rebuild(Exception):
    pass


class _Paused(Exception):
    pass


class _LoginRequired(Exception):
    pass
