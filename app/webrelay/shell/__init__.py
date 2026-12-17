"""第 5 部分：桌面外殼。只管視窗（大小、位置、置頂、透明、穿透、Esc），不知道流程與對話。

    make_shell()  能開桌面視窗就回 DesktopShell（pywebview），否則回 BrowserShell（用預設瀏覽器開）。

判斷能不能開桌面視窗：
- 環境變數 WEBRELAY_SHELL=browser 強制用瀏覽器。
- import webview 成功。
- Windows：有 pythonnet，且裝了 WebView2 Runtime（查登錄，與 pywebview 判斷 edgechromium 的機碼相同）。
- macOS：有 pyobjc（pywebview 在 macOS 的相依套件）。
- Linux：有 GTK（gi）或 Qt 的 Python 套件，而且有圖形畫面（DISPLAY 或 WAYLAND_DISPLAY）。
任何一步失敗或判斷時出錯都退回瀏覽器，不會讓工具當掉；日誌只記原因代號。
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from typing import Mapping

from ..contracts.ports import Shell
from ..logs import log
from . import _win
from .browser import BrowserShell
from .desktop import DesktopShell

__all__ = ["make_shell", "desktop_unavailable_reason", "BrowserShell", "DesktopShell"]

QT_MODULES = ("qtpy", "PyQt6", "PyQt5", "PySide6", "PySide2")


def _import_webview():
    return importlib.import_module("webview")


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def desktop_unavailable_reason(platform: str | None = None,
                               environ: Mapping[str, str] | None = None) -> str | None:
    """開不了桌面視窗的原因代號；可以開時回 None。"""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    if environ.get("WEBRELAY_SHELL", "").strip().lower() == "browser":
        return "env_browser"
    try:
        _import_webview()
    except Exception:
        return "no_webview"
    if platform == "win32":
        if not _has_module("clr"):
            return "no_pythonnet"
        if not _win.webview2_version():
            return "no_webview2"
        return None
    if platform == "darwin":
        return None if _has_module("AppKit") else "no_cocoa"
    if not (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY")):
        return "no_display"
    if _has_module("gi") or any(_has_module(name) for name in QT_MODULES):
        return None
    return "no_gui_backend"


def make_shell(prefer: bool = True, platform: str | None = None,
               environ: Mapping[str, str] | None = None) -> Shell:
    """prefer=False 時直接用瀏覽器。"""
    if not prefer:
        reason: str | None = "not_preferred"
    else:
        try:
            reason = desktop_unavailable_reason(platform, environ)
        except Exception:
            reason = "check_failed"
    if reason is None:
        log.info("外殼：使用桌面視窗 code=desktop")
        return DesktopShell(platform=platform)
    log.info("外殼：退回瀏覽器 code=%s", reason)
    return BrowserShell(reason)
