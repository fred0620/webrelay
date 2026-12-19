"""速度測試：在這台電腦上用內建測試場量 WebRelay 的速度、CPU 與記憶體。

    run.bat bench            印出結果表
    run.bat bench --json     另外寫一份 workspace/logs/bench.json（只有數字、版本與作業系統）

約 1 分鐘。瀏覽器在背景執行，不會跳出視窗；流程與下載檔都放在暫存資料夾，結束就刪除，不碰使用者的資料。
上限來自 docs/specs/README.md 第 5 節與 docs/specs/0.3.1.md 第 4 節。
"""
from __future__ import annotations

import json
import logging
import platform
import statistics
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import psutil

from . import __version__, paths
from .contracts.driver import DriverError, NotFound
from .contracts.errors import UserError
from .contracts.model import Cues, Start
from .drivers import make_driver
from .logs import log

FLOW_TIMEOUT = 120      # 一個流程最多等幾秒，超過算失敗
IDLE_SECONDS = 8
MISSING_SECONDS = 10
FLOW_ID = "demo-pdf-list"
FLOW_FAILED = "示範流程沒有跑完，量不到速度。請先用工具執行一次「示範：下載一排 PDF」，確認能正常完成。"
GROUPS = ("Python", "Playwright", "瀏覽器")


@dataclass
class Result:
    key: str            # JSON 用的代號
    label: str
    value: float
    unit: str
    limit: float | None = None

    @property
    def ok(self) -> bool:
        return self.limit is None or self.value <= self.limit


# ---------- CPU 與記憶體 ----------

def group_of(name: str) -> str:
    """子程序歸類：Playwright 的控制程式是 node，其他都是瀏覽器。"""
    return "Playwright" if name.lower().startswith("node") else "瀏覽器"


def _processes() -> dict[str, list[psutil.Process]]:
    me = psutil.Process()
    groups: dict[str, list[psutil.Process]] = {g: [] for g in GROUPS}
    groups["Python"].append(me)
    for child in me.children(recursive=True):
        try:
            groups[group_of(child.name())].append(child)
        except psutil.Error:
            continue
    return groups


def _cpu_seconds(processes: list[psutil.Process]) -> dict[int, float]:
    out = {}
    for p in processes:
        try:
            times = p.cpu_times()
            out[p.pid] = times.user + times.system
        except psutil.Error:
            continue
    return out


def measure_cpu(work: Callable[[], Any]) -> dict[str, float]:
    """work 執行期間各類程序用掉的 CPU，以一個核心的百分比表示。"""
    before = {g: _cpu_seconds(ps) for g, ps in _processes().items()}
    started = time.monotonic()
    work()
    elapsed = max(0.001, time.monotonic() - started)
    out = {}
    for group, processes in _processes().items():
        # 中途新開的程序從 0 算起；中途結束的算不到
        used = sum(s - before[group].get(pid, 0.0) for pid, s in _cpu_seconds(processes).items())
        out[group] = max(0.0, used) / elapsed * 100
    return out


def memory_mb() -> dict[str, float]:
    out = {}
    for group, processes in _processes().items():
        total = 0
        for p in processes:
            try:
                total += p.memory_info().rss
            except psutil.Error:
                continue
        out[group] = total / 1024 / 1024
    return out


# ---------- 跑流程 ----------

class _Watched:
    """包住驅動，記下第一次開啟（含啟動瀏覽器）花多久，以及關閉前有幾個瀏覽器環境與分頁。"""

    def __init__(self, driver: Any, seen: dict):
        self._driver = driver
        self._seen = seen

    def __getattr__(self, name: str) -> Any:
        return getattr(self._driver, name)

    def open(self, start: Start, timeout: float = 30) -> None:
        started = time.monotonic()
        try:
            self._driver.open(start, timeout)
        finally:
            self._seen.setdefault("open", time.monotonic() - started)

    def close(self) -> None:
        try:
            contexts = self._driver.page.context.browser.contexts
            self._seen["tabs"] = sum(len(c.pages) for c in contexts)
        except DriverError:     # 沒開成功，close 照做就好
            pass
        self._driver.close()


def _no_events(_event: str, _data: Any) -> None:
    """引擎的事件出口；這裡沒有畫面。"""


def run_flow(base: str, page: str, folder: Path, browser: str | None = None) -> tuple[float, int]:
    """跑示範的「下載一排 PDF」（換成指定的清單頁、全部下載）。回傳（不含開瀏覽器的秒數, 最後留下的分頁數）。"""
    from . import model
    from .contracts.model import Element, Flow
    from .engine import Engine
    from .outputs import make_output

    folder.mkdir(parents=True)
    output = folder / "output"
    output.mkdir()
    store = model.FileStore(folder / "flows", folder / "dictionary.json", folder / "pending.json", folder / "runs")
    examples = paths.EXAMPLES / "workspace"
    for name, data in json.loads((examples / "dictionary.json").read_text(encoding="utf-8")).items():
        store.save_element(name, Element.from_dict(data))
    raw = json.loads((examples / "flows" / f"{FLOW_ID}.json").read_text(encoding="utf-8"))
    loop = next(s for s in raw["steps"] if s["action"] == "loop")
    raw["start"]["url"] = loop["anchor"]["url"] = f"{base}/demo/{page}"
    loop["pick"] = "all"
    store.save_flow(Flow.from_dict(raw))

    seen: dict[str, Any] = {}

    def drivers(system: str) -> _Watched:
        return _Watched(make_driver(system, output_dir=output, headless=True, browser=browser), seen)

    engine = Engine(store, drivers, make_output(), folder / "runs", output)
    started = time.monotonic()
    try:
        session = engine.start_run(_no_events, FLOW_ID, [{}], "auto")
        while not session.ended:
            # 出錯時引擎會停下來等人回答，這裡沒有人，直接結束
            if session.state.status == "failed" or time.monotonic() - started > FLOW_TIMEOUT:
                session.stop()
                session.wait_until_ended(30)
                raise UserError(FLOW_FAILED)
            time.sleep(0.02)
    finally:
        engine.shutdown()
    total = time.monotonic() - started
    files = len(list(output.rglob("*.pdf")))
    if session.state.status != "done" or files != 5:
        raise UserError(FLOW_FAILED)
    return total - seen.get("open", 0.0), seen.get("tabs", 0)


# ---------- 各項測試 ----------

def _median_ms(work: Callable[[], Any], times: int) -> float:
    took = []
    for _ in range(times):
        started = time.perf_counter()
        work()
        took.append((time.perf_counter() - started) * 1000)
    return statistics.median(took)


def measure_flows(base: str, folder: Path, browser: str | None) -> list[Result]:
    normal, _ = run_flow(base, "02-list.html", folder / "normal", browser)
    polling, _ = run_flow(base, "11-polling.html", folder / "polling", browser)
    newtab, tabs = run_flow(base, "13-newtab-list.html", folder / "newtab", browser)
    return [
        Result("flow_normal_s", "下載 5 份文件，一般網頁", normal, "秒", 5),
        Result("flow_polling_s", "下載 5 份文件，一直在背景更新的網頁", polling, "秒", 10),
        Result("flow_newtab_s", "下載 5 份文件，明細開在新分頁", newtab, "秒"),
        Result("newtab_tabs_left", "　做完後留下的分頁", tabs, "個", 1),
    ]


def measure_driver(base: str, folder: Path, browser: str | None) -> tuple[list[Result], dict[str, dict[str, float]]]:
    driver = make_driver("web", output_dir=folder, headless=True, browser=browser)
    try:
        started = time.monotonic()
        driver.open(Start(system="web", url=f"{base}/demo/02-list.html"))
        launch = time.monotonic() - started
        plain = _median_ms(lambda: driver.open(Start(system="web", url=f"{base}/demo/02-list.html")), 3)
        polling = _median_ms(lambda: driver.open(Start(system="web", url=f"{base}/demo/11-polling.html")), 3)

        driver.open(Start(system="web", url=f"{base}/demo/12-long.html"))
        locate = _median_ms(lambda: driver.locate(Cues(id="target-btn", label="匯出清單")), 9)
        row = driver.locate(Cues(id="item-0003", label="項目 0003")).element.ref
        similar = _median_ms(lambda: driver.similar(row), 3)

        from .contracts.batch import ItemsSpec
        from .drivers.web_collect import WebCollectDriver

        collector = WebCollectDriver(driver)
        inferred = collector.infer_row(["#item-0003"])
        collect_spec = ItemsSpec(from_kind="page", row=inferred.row, fields=inferred.fields)

        def collect_all() -> int:
            return sum(len(b.rows) for b in collector.collect(collect_spec))

        collect_2000 = _median_ms(collect_all, 3)

        button = driver.locate(Cues(id="target-btn", label="匯出清單")).element.ref
        quiet_click = _median_ms(lambda: driver.act(button), 3)
        driver.start_watch(True)

        def wait_for_user() -> None:
            deadline = time.monotonic() + IDLE_SECONDS
            while time.monotonic() < deadline:
                driver.watch_user(0.2)
        idle_cpu = measure_cpu(wait_for_user)
        driver.stop_watch()

        def look_for_nothing() -> None:
            try:
                driver.locate(Cues(id="webrelay-bench-missing", label="沒有這個元素"), timeout=MISSING_SECONDS)
            except NotFound:
                pass
        missing_cpu = measure_cpu(look_for_nothing)
        memory = memory_mb()
    finally:
        driver.close()
    results = [
        Result("launch_s", "開啟瀏覽器與第一個網頁", launch, "秒"),
        Result("open_polling_ms", "開啟一直在背景更新的網頁", polling, "毫秒", 3000),
        Result("polling_extra_ms", "　比一般網頁多等", max(0.0, polling - plain), "毫秒", 500),
        Result("locate_ms", "在 2,000 列的網頁找到一個按鈕", locate, "毫秒", 50),
        Result("quiet_click_ms", "點不換頁的按鈕", quiet_click, "毫秒", 500),
        Result("similar_ms", "在 2,000 列的網頁找出同一排的項目", similar, "毫秒", 300),
        Result("collect_2000_ms", "在 2,000 列的網頁一次收集全部欄位", collect_2000, "毫秒", 300),
        Result("idle_cpu_pct", "等你點選時的 CPU（Python＋Playwright）",
               idle_cpu["Python"] + idle_cpu["Playwright"], "%", 3),
        Result("missing_cpu_pct", "找不到元素時的 CPU（瀏覽器）", missing_cpu["瀏覽器"], "%", 15),
        Result("memory_mb", "記憶體（Python＋Playwright）", memory["Python"] + memory["Playwright"], "MB", 250),
    ]
    usage = {g: {"idle_cpu_pct": idle_cpu[g], "missing_cpu_pct": missing_cpu[g], "memory_mb": memory[g]}
             for g in GROUPS}
    return results, usage


# ---------- 輸出 ----------

def _number(result: Result, value: float) -> str:
    text = f"{value:.1f}" if result.unit in ("秒", "%") else f"{value:.0f}"
    return f"{text} {result.unit}"


def format_report(results: list[Result], usage: dict[str, dict[str, float]]) -> str:
    """每項一行，數字在前、說明在後：中文字寬在各種主控台不一定對得齊，這樣才看得清楚。"""
    lines = [f"WebRelay {__version__} 速度測試，{platform.system()} {platform.release()}", ""]
    for r in results:
        state = "    " if r.limit is None else ("OK  " if r.ok else "超過")
        limit = "" if r.limit is None else f"（上限 {_number(r, r.limit).replace('.0 ', ' ')}）"
        lines.append(f"  {state} {_number(r, r.value):>10}  {r.label}{limit}")
    lines += ["", "各程式的用量（CPU 100% = 用滿一個核心；瀏覽器的記憶體含重複計算的共用部分）"]
    for group, u in usage.items():
        lines.append(f"  {group}：等待時 CPU {u['idle_cpu_pct']:.1f}%，找不到元素時 CPU {u['missing_cpu_pct']:.1f}%，"
                     f"記憶體 {u['memory_mb']:.0f} MB")
    over = [r for r in results if not r.ok]
    lines += ["", "全部在上限內。" if not over else f"有 {len(over)} 項超過上限。請把這整段結果傳給負責人。"]
    return "\n".join(lines)


def to_json(results: list[Result], usage: dict[str, dict[str, float]]) -> dict:
    return {"version": __version__, "system": platform.system(), "release": platform.release(),
            "cpu_count": psutil.cpu_count(), "results": [{**asdict(r), "value": round(r.value, 1), "ok": r.ok} for r in results],
            "processes": {g: {k: round(v, 1) for k, v in u.items()} for g, u in usage.items()}}


def run(write_json: bool = False, browser: str | None = None) -> int:
    """跑完整的速度測試並印出結果。全部在上限內回傳 0，否則 1。"""
    from werkzeug.serving import make_server

    from . import server

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    if not log.handlers:
        log.addHandler(logging.NullHandler())   # 不寫進使用者的 app.log，也不印到主控台
    print("速度測試開始，約 1 分鐘。測試時請先不要操作電腦，數字才準。", flush=True)
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        with tempfile.TemporaryDirectory(prefix="webrelay-bench-", ignore_cleanup_errors=True) as temp:
            folder = Path(temp)
            results, usage = measure_driver(base, folder, browser)
            results = measure_flows(base, folder, browser) + results
    except (UserError, DriverError) as exc:
        print(f"速度測試沒有完成：{exc}")
        return 1
    finally:
        httpd.shutdown()
    print("\n" + format_report(results, usage))
    if write_json:
        paths.prepare()     # 還沒啟動過時，起始資料也要一起建立
        (paths.LOGS / "bench.json").write_text(
            json.dumps(to_json(results, usage), ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n也寫了一份到 workspace/logs/bench.json。")
    return 0 if all(r.ok for r in results) else 1
