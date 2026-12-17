"""SAP 驅動最底層：唯一直接碰 COM（pywin32）的地方。

這裡只做三件事：
1. attach()：接上執行中的 SAP GUI，取得腳本引擎（GuiApplication）。
2. translate()：把 COM 錯誤轉成給人看的白話說明（SAP 沒開、腳本功能被關、SAP 被關掉…）。
3. move_window()：用 Windows 視窗代號（GuiFrameWindow.Handle）搬動 SAP 視窗，做不到就略過。

win32com／pythoncom／win32gui 都在函式裡才 import，所以這個檔案在 Linux／macOS 也能被載入與測試。
上層（sap.py）只透過 COM 物件的屬性與方法運作，測試時可以換成假的物件樹。
"""
from __future__ import annotations

import logging
import sys
from typing import Any

from ..contracts.driver import DriverError

log = logging.getLogger("webrelay.drivers.sap")

# 常見的 COM 錯誤代碼（HRESULT，pywintypes.com_error.args[0]）
MK_E_SYNTAX = -2147221020          # GetObject("SAPGUI") 找不到：SAP GUI（SAP Logon）沒有開
MK_E_UNAVAILABLE = -2147221021
RPC_E_DISCONNECTED = -2147417848   # SAP GUI 已經被關掉，手上的物件失效
RPC_S_SERVER_UNAVAILABLE = -2147023174
RPC_E_CALL_REJECTED = -2147418111  # SAP GUI 忙碌中（例如有對話框開著），拒絕呼叫

MSG_NOT_WINDOWS = "SAP 驅動只能在 Windows 電腦上使用（要操作的是 SAP GUI for Windows）。"
MSG_NO_PYWIN32 = "這台電腦缺少 pywin32 套件，無法連到 SAP GUI。請重新執行 run.bat 讓它補裝；還是不行請找工具負責人。"
MSG_NO_SAPGUI = "找不到執行中的 SAP GUI。請先打開 SAP Logon 並登入系統，再試一次。"
MSG_LOCAL_SCRIPTING_OFF = (
    "SAP GUI 的腳本功能沒有開啟。請在 SAP GUI 選項 → 協助工具與腳本 → 腳本，勾選「啟用腳本」；"
    "如果選項是灰色不能勾，代表被公司的電腦設定關掉了，請找 IT 服務台開啟。")
MSG_SERVER_SCRIPTING_OFF = (
    "這個 SAP 系統（伺服器端）沒有開放腳本功能（系統參數 sapgui/user_scripting）。"
    "請找 SAP Basis／系統管理員為這個系統開啟，或改用其他已開啟的系統。")
MSG_DISCONNECTED = "SAP GUI 已經被關掉或連線中斷。請重新打開 SAP 並登入，再試一次。"
MSG_BUSY = "SAP GUI 正在忙（可能有對話框或訊息視窗開著），暫時不能操作。請先處理 SAP 畫面上的視窗再試一次。"


def _hresult(exc: BaseException) -> int | None:
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    hr = getattr(exc, "hresult", None)
    return hr if isinstance(hr, int) else None


def _text(exc: BaseException) -> str:
    """把 com_error 的各段文字（含 excepinfo 裡的說明）串起來，只用來判斷錯誤種類，不寫進訊息或日誌。"""
    parts: list[str] = []
    for arg in getattr(exc, "args", ()):
        if isinstance(arg, str):
            parts.append(arg)
        elif isinstance(arg, tuple):
            parts.extend(a for a in arg if isinstance(a, str))
    if not parts:
        parts.append(str(exc))
    return " ".join(parts).lower()


def is_scripting_disabled(exc: BaseException) -> bool:
    text = _text(exc)
    return "scripting" in text and any(w in text for w in ("disabled", "not enabled", "deaktiviert", "nicht aktiviert"))


def translate(exc: BaseException, where: str = "") -> DriverError:
    """把任意例外轉成 DriverError（白話）。已經是 DriverError 的原樣回傳。日誌只記錯誤代碼與種類。"""
    if isinstance(exc, DriverError):
        return exc
    hr = _hresult(exc)
    log.info("sap com error at=%s type=%s hresult=%s", where or "-", type(exc).__name__, hr)
    if is_scripting_disabled(exc):
        text = _text(exc)
        if any(w in text for w in ("application server", "by the server", "server side", "server-side")):
            return DriverError(MSG_SERVER_SCRIPTING_OFF)
        return DriverError(MSG_LOCAL_SCRIPTING_OFF)
    if hr in (MK_E_SYNTAX, MK_E_UNAVAILABLE):
        return DriverError(MSG_NO_SAPGUI)
    if hr in (RPC_E_DISCONNECTED, RPC_S_SERVER_UNAVAILABLE):
        return DriverError(MSG_DISCONNECTED)
    if hr == RPC_E_CALL_REJECTED:
        return DriverError(MSG_BUSY)
    code = f"（錯誤代碼 0x{hr & 0xFFFFFFFF:08X}）" if isinstance(hr, int) else ""
    return DriverError(f"SAP GUI 回報錯誤{code}。請確認 SAP 畫面沒有卡住或跳出訊息，再試一次。")


def attach() -> Any:
    """接上執行中的 SAP GUI，回傳 GuiApplication（腳本引擎）。做不到就丟 DriverError（白話）。"""
    if sys.platform != "win32":
        raise DriverError(MSG_NOT_WINDOWS)
    try:
        import win32com.client  # noqa: PLC0415  只在 Windows、真的要連 SAP 時才載入
    except ImportError as exc:
        raise DriverError(MSG_NO_PYWIN32) from exc
    try:
        import pythoncom  # noqa: PLC0415
        pythoncom.CoInitialize()  # 每個執行緒要先初始化 COM；重複呼叫沒關係
    except ImportError:
        pass
    except Exception:  # noqa: BLE001  已初始化等情況不影響後續
        pass
    try:
        sapgui = win32com.client.GetObject("SAPGUI")
    except Exception as exc:  # noqa: BLE001
        err = translate(exc, "GetObject")
        if str(err).startswith("SAP GUI 回報錯誤"):
            err = DriverError(MSG_NO_SAPGUI)
        raise err from exc
    if sapgui is None:
        raise DriverError(MSG_NO_SAPGUI)
    try:
        engine = sapgui.GetScriptingEngine
    except Exception as exc:  # noqa: BLE001
        # 本機 SAP GUI 選項關掉腳本時，就是在這一步失敗
        err = translate(exc, "GetScriptingEngine")
        if str(err).startswith("SAP GUI 回報錯誤"):
            err = DriverError(MSG_LOCAL_SCRIPTING_OFF)
        raise err from exc
    if engine is None:
        raise DriverError(MSG_LOCAL_SCRIPTING_OFF)
    log.info("sap attached")
    return engine


def move_window(handle: int, box: tuple[int, int, int, int]) -> bool:
    """用 Windows API 搬動視窗。不是 Windows、沒有 pywin32 或失敗時回 False，不丟錯。"""
    if sys.platform != "win32" or not handle:
        return False
    try:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
    except ImportError:
        return False
    try:
        x, y, w, h = (int(v) for v in box)
        win32gui.ShowWindow(int(handle), win32con.SW_RESTORE)   # 最大化時先還原，否則搬不動
        win32gui.MoveWindow(int(handle), x, y, w, h, True)
        return True
    except Exception:  # noqa: BLE001
        log.info("sap move_window failed")
        return False
