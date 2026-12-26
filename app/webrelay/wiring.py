"""把各部分接起來：流程倉庫、驅動、Excel 輸出、引擎、外殼、Hub。

server.py 只認得 configure() 給它的物件；這裡決定用哪些真正的實作。
測試可以不經過這裡，直接把假物件交給 server.configure()。
"""
from __future__ import annotations

import getpass

from . import model, paths
from .logs import log


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 拿不到使用者名稱不影響功能
        return ""


def build_store():
    store = model.FileStore(paths.FLOWS, paths.DICTIONARY, paths.PENDING, paths.RUNS)
    try:
        store.prune_runs(keep=50)
    except OSError:
        log.warning("清理舊的執行紀錄失敗")
    return store


class PlacedDriver:
    """包住真正的驅動，補上兩件只有整合層知道的事（都在 session 的工作執行緒上執行）：

    - 起點網址是「/demo/query」這種相對路徑時，補上本機服務目前的網址（埠可能不是 8765）。
    - 開啟或重開之後，把目標視窗（瀏覽器、SAP）排到側邊欄左邊的工作區（spec 3.1）。
    其他方法原封不動轉給真正的驅動。
    """

    def __init__(self, driver, base_url: str = "", shell=None):
        self._driver = driver
        self._base = base_url.rstrip("/")
        self._shell = shell

    def __getattr__(self, name):
        return getattr(self._driver, name)

    def _start(self, start):
        if start.url and start.url.startswith("/") and self._base:
            from .contracts.model import Start
            return Start.from_dict({**start.to_dict(), "url": self._base + start.url})
        return start

    def _arrange(self) -> None:
        if self._shell is None or not getattr(self._shell, "available", False):
            return
        try:
            from .shell.geometry import Rect, target_rect
            info = self._shell.info()
            work = Rect(*info["work_area"])
            sidebar = Rect(*info["sidebar"]) if info.get("sidebar") else None
            box = target_rect(work, sidebar)
            if box.w > 0 and box.h > 0:
                self._driver.move_window((box.x, box.y, box.w, box.h))
        except Exception:  # noqa: BLE001 排不好視窗不影響流程
            log.warning("排列目標視窗失敗")

    def open(self, start, timeout: float = 30) -> None:
        self._driver.open(self._start(start), timeout)
        self._arrange()

    def reset(self, start, timeout: float = 30) -> None:
        self._driver.reset(self._start(start), timeout)
        self._arrange()


def make_collector(driver):
    """0.5.0 的收集驅動要直接用網頁驅動，先拆掉計時與排視窗的外包。"""
    from .drivers.web_collect import WebCollectDriver

    while "_driver" in vars(driver):
        driver = vars(driver)["_driver"]
    return WebCollectDriver(driver)


def build_engine(store, base_url: str = "", shell=None, folders=None, history=None):
    from .drivers import make_driver
    from .drivers.browser import BrowserHost
    from .engine import Engine
    from .outputs import make_output
    from .outputs.batch import write_batch_table, write_result_workbook

    host = BrowserHost().load(paths.SETTINGS)

    def drivers(system):
        options = {"host": host} if system == "web" else {}
        driver = make_driver(system, output_dir=paths.OUTPUT, **options)
        return PlacedDriver(driver, base_url, shell)

    def read_rows(source):
        return model.read_excel_rows(paths.WORKSPACE, source.path, source.sheet, source.header_row or 1)

    return Engine(store, drivers, make_output(), paths.RUNS, paths.OUTPUT, user=_user(), read_rows=read_rows, host=host,
                  collector=make_collector, folders=folders, history=history, table_writer=write_batch_table, result_writer=write_result_workbook)


def build_folders():
    from .model.folders import FlowFolderStore, HistoryStore

    folders = FlowFolderStore(paths.FLOWS, paths.STATE, paths.TRASH, paths.SETTINGS, paths.OUTPUT)
    history = HistoryStore(paths.STATE)
    return folders, history


def wire(shell=None, base_url: str = ""):
    """建立全部服務並交給 server。回傳 hub（外殼的事件要用）。"""
    from . import server
    from .hub import Hub

    store = build_store()
    folders, history = build_folders()
    engine = build_engine(store, base_url, shell, folders, history)
    hub = Hub(engine, shell)
    server.configure(store, engine, hub, model, folders=folders, history=history)
    return hub
