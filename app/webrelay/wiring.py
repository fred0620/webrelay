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


def build_engine(store):
    from .drivers import make_driver
    from .engine import Engine
    from .outputs import make_output

    def drivers(system):
        return make_driver(system, output_dir=paths.OUTPUT)

    return Engine(store, drivers, make_output(), paths.RUNS, paths.OUTPUT, user=_user())


def wire(shell=None):
    """建立全部服務並交給 server。回傳 hub（外殼的事件要用）。"""
    from . import server
    from .hub import Hub

    store = build_store()
    engine = build_engine(store)
    hub = Hub(engine, shell)
    server.configure(store, engine, hub, model)
    return hub
