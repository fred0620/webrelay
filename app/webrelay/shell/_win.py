"""外殼裡唯一碰 Win32 的地方（ctypes，第一次用到時才載入）。

做的事：
- 建立視窗前把行程設成 per-monitor DPI aware v2，之後讀到的座標都是實體像素。
- 讀主螢幕大小、工作區（扣掉工作列）與縮放。
- 查 WebView2 Runtime 有沒有裝（與 pywebview 6.x 判斷 edgechromium 用的登錄機碼相同）。
- 從 pywebview 視窗找 HWND；把標記層設成點擊穿透、不出現在工作列、不搶焦點；置頂；顯示但不啟用。
- 全域低階鍵盤掛鉤（WH_KEYBOARD_LL）：只看 Esc，按鍵照常傳下去，不吃掉。

非 Windows 上每個函式都是 no-op，回 None 或 False，不會丟例外。
Win32 呼叫失敗也只回 None／False，由呼叫端決定怎麼退回。
"""
from __future__ import annotations

import sys
import threading
from typing import Callable

from .geometry import Rect

IS_WINDOWS = sys.platform == "win32"

# 視窗樣式
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_COLORKEY = 0x1
COLOR_BTNFACE = 15                # WinForms 表單預設背景（SystemColors.Control）
# SetWindowPos / ShowWindow
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
RGN_OR = 2
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
# DPI
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
PROCESS_PER_MONITOR_DPI_AWARE = 2
MDT_EFFECTIVE_DPI = 0
MONITOR_DEFAULTTOPRIMARY = 1
SPI_GETWORKAREA = 0x0030
DWMWA_EXTENDED_FRAME_BOUNDS = 9
# 鍵盤
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
PM_NOREMOVE = 0
WM_QUIT = 0x0012
VK_ESCAPE = 0x1B
LLKHF_INJECTED = 0x10

WEBVIEW2_CLIENTS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # Canary
)
WEBVIEW2_MIN = (86, 0, 622, 0)    # pywebview 要求的最低版本

_api = None


def _load():
    """載入 user32 等函式並設好參數型別（64 位元下 HWND、LPARAM 要用指標大小）。"""
    global _api
    if _api is not None:
        return _api
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    LRESULT = ctypes.c_ssize_t
    LONG_PTR = ctypes.c_ssize_t

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                    ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    def sig(fn, args, res):
        fn.argtypes = args
        fn.restype = res
        return fn

    sig(user32.MonitorFromPoint, [wintypes.POINT, wintypes.DWORD], wintypes.HMONITOR)
    sig(user32.GetMonitorInfoW, [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)], wintypes.BOOL)
    sig(user32.SystemParametersInfoW, [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT], wintypes.BOOL)
    sig(user32.GetSystemMetrics, [ctypes.c_int], ctypes.c_int)
    sig(user32.GetWindowRect, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
    sig(user32.SetWindowPos, [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, wintypes.UINT], wintypes.BOOL)
    sig(user32.ShowWindow, [wintypes.HWND, ctypes.c_int], wintypes.BOOL)
    sig(user32.FindWindowW, [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND)
    sig(user32.IsWindow, [wintypes.HWND], wintypes.BOOL)
    sig(user32.GetSysColor, [ctypes.c_int], wintypes.DWORD)
    sig(user32.SetLayeredWindowAttributes, [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD],
        wintypes.BOOL)
    if hasattr(user32, "GetWindowLongPtrW"):  # 64 位元
        get_long = sig(user32.GetWindowLongPtrW, [wintypes.HWND, ctypes.c_int], LONG_PTR)
        set_long = sig(user32.SetWindowLongPtrW, [wintypes.HWND, ctypes.c_int, LONG_PTR], LONG_PTR)
    else:
        get_long = sig(user32.GetWindowLongW, [wintypes.HWND, ctypes.c_int], ctypes.c_long)
        set_long = sig(user32.SetWindowLongW, [wintypes.HWND, ctypes.c_int, ctypes.c_long], ctypes.c_long)
    sig(user32.SetWindowsHookExW, [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD], wintypes.HHOOK)
    sig(user32.CallNextHookEx, [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM], LRESULT)
    sig(user32.UnhookWindowsHookEx, [wintypes.HHOOK], wintypes.BOOL)
    sig(user32.PeekMessageW, [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                               wintypes.UINT], wintypes.BOOL)
    sig(user32.GetMessageW, [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT],
        wintypes.BOOL)
    sig(user32.PostThreadMessageW, [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM],
        wintypes.BOOL)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    sig(gdi32.CreateRectRgn, [ctypes.c_int] * 4, wintypes.HRGN)
    sig(gdi32.CombineRgn, [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN, ctypes.c_int], ctypes.c_int)
    sig(gdi32.DeleteObject, [wintypes.HGDIOBJ], wintypes.BOOL)
    sig(user32.SetWindowRgn, [wintypes.HWND, wintypes.HRGN, wintypes.BOOL], ctypes.c_int)
    sig(kernel32.GetModuleHandleW, [wintypes.LPCWSTR], wintypes.HMODULE)
    sig(kernel32.GetCurrentThreadId, [], wintypes.DWORD)

    class Api:
        pass

    api = Api()
    api.ctypes, api.wintypes = ctypes, wintypes
    api.user32, api.kernel32, api.gdi32 = user32, kernel32, gdi32
    api.get_long, api.set_long = get_long, set_long
    api.MONITORINFO, api.KBDLLHOOKSTRUCT, api.HOOKPROC = MONITORINFO, KBDLLHOOKSTRUCT, HOOKPROC
    _api = api
    return api


def _rect(r) -> Rect:
    return Rect(r.left, r.top, r.right - r.left, r.bottom - r.top)


# ---------- DPI 與螢幕 ----------

def set_dpi_awareness() -> str | None:
    """建立任何視窗前呼叫。回傳設定成功的等級代號，失敗或非 Windows 回 None。

    pywebview 的 winforms 後端之後會呼叫 SetProcessDPIAware()；行程已設定過時那個呼叫會失敗而不生效，
    所以這裡先設的 per-monitor v2 會留著。"""
    if not IS_WINDOWS:
        return None
    try:
        api = _load()
        ctypes = api.ctypes
        try:
            fn = api.user32.SetProcessDpiAwarenessContext   # Windows 10 1703 以上
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_int
            if fn(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
                return "pmv2"
        except AttributeError:
            pass
        try:
            if ctypes.WinDLL("shcore").SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE) == 0:
                return "pm"
        except (AttributeError, OSError):
            pass
        if api.user32.SetProcessDPIAware():
            return "system"
    except Exception:
        return None
    return None


def primary_monitor() -> tuple[Rect, Rect, float] | None:
    """主螢幕 (螢幕, 工作區, 縮放)，實體像素。主螢幕左上角永遠是 (0, 0)。"""
    if not IS_WINDOWS:
        return None
    try:
        api = _load()
        wt = api.wintypes
        monitor = api.user32.MonitorFromPoint(wt.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        info = api.MONITORINFO()
        info.cbSize = api.ctypes.sizeof(api.MONITORINFO)
        if monitor and api.user32.GetMonitorInfoW(monitor, api.ctypes.byref(info)):
            screen, work = _rect(info.rcMonitor), _rect(info.rcWork)
        else:
            screen = Rect(0, 0, api.user32.GetSystemMetrics(0), api.user32.GetSystemMetrics(1))
            area = wt.RECT()
            ok = api.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, api.ctypes.byref(area), 0)
            work = _rect(area) if ok else screen
        return screen, work, _monitor_scale(api, monitor)
    except Exception:
        return None


def _monitor_scale(api, monitor) -> float:
    ctypes = api.ctypes
    try:
        dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
        shcore = ctypes.WinDLL("shcore")   # Windows 8.1 以上
        shcore.GetDpiForMonitor.argtypes = [api.wintypes.HMONITOR, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        if monitor and shcore.GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x),
                                               ctypes.byref(dpi_y)) == 0 and dpi_x.value:
            return dpi_x.value / 96.0
    except (AttributeError, OSError):
        pass
    try:
        return api.user32.GetDpiForSystem() / 96.0
    except AttributeError:
        return 1.0


def webview2_version() -> str | None:
    """已安裝的 WebView2 Runtime 版本（夠新才回傳），沒有或非 Windows 回 None。"""
    if not IS_WINDOWS:
        return None
    try:
        import platform
        import winreg
    except ImportError:
        return None
    x86 = platform.machine().lower() in ("x86", "i386", "i686")
    for client in WEBVIEW2_CLIENTS:
        for hive, wow in ((winreg.HKEY_LOCAL_MACHINE, not x86), (winreg.HKEY_CURRENT_USER, False)):
            prefix = "WOW6432Node\\" if wow else ""
            path = f"SOFTWARE\\{prefix}Microsoft\\EdgeUpdate\\Clients\\{client}"
            try:
                with winreg.OpenKey(hive, path) as key:
                    version, _ = winreg.QueryValueEx(key, "pv")
            except OSError:
                continue
            if _new_enough(str(version)):
                return str(version)
    return None


def _new_enough(version: str) -> bool:
    try:
        parts = tuple(int(p) for p in version.split("."))
    except ValueError:
        return False
    return parts >= WEBVIEW2_MIN


# ---------- 視窗 ----------

def hwnd_of(window, title: str | None = None) -> int | None:
    """pywebview 視窗的 HWND：先用 window.native（WinForms Form 的 Handle），再用標題找。"""
    if not IS_WINDOWS:
        return None
    native = getattr(window, "native", None)
    handle = getattr(native, "Handle", None)
    for name in ("ToInt64", "ToInt32"):
        try:
            value = int(getattr(handle, name)())
            if value:
                return value
        except Exception:
            continue
    if title:
        try:
            return int(_load().user32.FindWindowW(None, title) or 0) or None
        except Exception:
            return None
    return None


def make_clickthrough(hwnd: int | None) -> bool:
    """標記層：點擊穿透（LAYERED＋TRANSPARENT）、不出現在工作列與 Alt+Tab（TOOLWINDOW）、
    不搶焦點（NOACTIVATE）、置頂。WinForms 表單背景色設成色鍵，WebView2 透明的地方就看得到下面。"""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        api = _load()
        style = api.get_long(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        api.set_long(hwnd, GWL_EXSTYLE, style)
        key = api.user32.GetSysColor(COLOR_BTNFACE)
        api.user32.SetLayeredWindowAttributes(hwnd, key, 255, LWA_COLORKEY)
        api.user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        return bool(api.get_long(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT)
    except Exception:
        return False


def is_clickthrough(hwnd: int | None) -> bool:
    """穿透樣式還在不在。WinForms 改 Opacity 時會重算視窗樣式，先前設好的可能被洗掉。"""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        need = WS_EX_LAYERED | WS_EX_TRANSPARENT
        return _load().get_long(hwnd, GWL_EXSTYLE) & need == need
    except Exception:
        return False


def set_region(hwnd: int | None, rects: list[Rect]) -> bool:
    """把視窗裁成這些矩形（相對於視窗左上角的實體像素）。範圍外不屬於這個視窗，滑鼠直接到下面。"""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        api = _load()
        region = api.gdi32.CreateRectRgn(0, 0, 0, 0)
        if not region:
            return False
        for r in rects:
            part = api.gdi32.CreateRectRgn(r.x, r.y, r.right, r.bottom)
            if not part:
                continue
            api.gdi32.CombineRgn(region, region, part, RGN_OR)
            api.gdi32.DeleteObject(part)
        if api.user32.SetWindowRgn(hwnd, region, True):
            return True                       # 成功後 region 歸系統管，不可以刪
        api.gdi32.DeleteObject(region)
        return False
    except Exception:
        return False


def set_topmost(hwnd: int | None) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        return bool(_load().user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE))
    except Exception:
        return False


def show_no_activate(hwnd: int | None) -> bool:
    """顯示但不搶焦點（標記層用；pywebview 的 show() 會 Activate）。"""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        api = _load()
        api.user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        set_topmost(hwnd)
        return True
    except Exception:
        return False


def hide(hwnd: int | None) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        _load().user32.ShowWindow(hwnd, SW_HIDE)
        return True
    except Exception:
        return False


def window_rect(hwnd: int | None, visible: bool = True) -> Rect | None:
    """視窗位置（實體像素）。visible=True 時扣掉 Windows 10/11 看不見的拉寬邊框。"""
    if not IS_WINDOWS or not hwnd:
        return None
    try:
        api = _load()
        if visible:
            frame = _frame_bounds(api, hwnd)
            if frame is not None:
                return frame
        r = api.wintypes.RECT()
        if api.user32.GetWindowRect(hwnd, api.ctypes.byref(r)):
            return _rect(r)
    except Exception:
        return None
    return None


def _frame_bounds(api, hwnd) -> Rect | None:
    try:
        r = api.wintypes.RECT()
        dwm = api.ctypes.WinDLL("dwmapi")
        if dwm.DwmGetWindowAttribute(api.wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
                                     api.ctypes.byref(r), api.ctypes.sizeof(r)) == 0:
            return _rect(r)
    except (AttributeError, OSError):
        pass
    return None


def set_rect(hwnd: int | None, target: Rect, fit_frame: bool = False) -> bool:
    """依實體像素擺放視窗。fit_frame=True 時讓「看得到的邊緣」貼齊 target（有標題列的視窗用）。"""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        from .geometry import outer_rect

        api = _load()
        place = target
        if fit_frame:
            outer, frame = window_rect(hwnd, visible=False), _frame_bounds(api, hwnd)
            if outer is not None and frame is not None:
                place = outer_rect(target, outer, frame)
        return bool(api.user32.SetWindowPos(hwnd, None, place.x, place.y, place.w, place.h,
                                            SWP_NOZORDER | SWP_NOACTIVATE))
    except Exception:
        return False


# ---------- 全域鍵盤掛鉤 ----------

class KeyboardHook:
    """WH_KEYBOARD_LL，在自己的執行緒跑訊息迴圈。

    on_escape(down) 在 Esc 按下（True）或放開（False）時呼叫；on_other() 在其他鍵按下時呼叫。
    這兩個回呼要很快回來（系統對低階掛鉤有逾時），不要在裡面做事，丟到別的執行緒。
    程式送出的模擬按鍵（LLKHF_INJECTED，例如驅動自己按 Esc）不算。按鍵一律交給 CallNextHookEx 傳下去。"""

    def __init__(self, on_escape: Callable[[bool], None], on_other: Callable[[], None] | None = None):
        self.on_escape = on_escape
        self.on_other = on_other or (lambda: None)
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._ok = False
        self._proc = None  # 保留參考，避免回呼被回收

    def start(self, timeout: float = 3.0) -> bool:
        if not IS_WINDOWS:
            return False
        if self._thread is not None:
            return self._ok
        self._thread = threading.Thread(target=self._run, name="webrelay-esc-hook", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self._ok

    def _run(self) -> None:
        try:
            api = _load()
        except Exception:
            self._ready.set()
            return
        ctypes = api.ctypes
        user32 = api.user32

        def proc(code, wparam, lparam):
            try:
                if code == 0:
                    info = ctypes.cast(lparam, ctypes.POINTER(api.KBDLLHOOKSTRUCT)).contents
                    if not info.flags & LLKHF_INJECTED:
                        if info.vkCode == VK_ESCAPE:
                            if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                                self.on_escape(True)
                            elif wparam in (WM_KEYUP, WM_SYSKEYUP):
                                self.on_escape(False)
                        elif wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                            self.on_other()
            except Exception:
                pass
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = api.HOOKPROC(proc)
        self._thread_id = api.kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, api.kernel32.GetModuleHandleW(None), 0)
        self._ok = bool(hook)
        msg = api.wintypes.MSG()
        # 先建立這條執行緒的訊息佇列，stop() 的 PostThreadMessageW(WM_QUIT) 才不會失敗（Gemini P3）
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._ready.set()
        if not hook:
            return
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            user32.UnhookWindowsHookEx(hook)

    def stop(self) -> None:
        if not IS_WINDOWS or self._thread is None:
            return
        try:
            if self._thread_id:
                _load().user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        self._thread.join(2)
        self._thread = None
        self._ok = False
