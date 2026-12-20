"""桌面外殼：用 pywebview 開三個視窗，實作 contracts.ports.Shell。

- sidebar：側邊欄（`url`），有標題列（Windows 上可以直接拉左緣拖寬、按 X 關閉），置頂，
  寬 400、高＝工作區高、貼工作區右緣；拖寬上限 720。使用者關掉它＝結束整個工具。
- dialog：覆蓋模式的浮動對話框（`url?view=dialog`），無邊框、置頂、可拖曳、工作區右下角、一開始隱藏；
  自動執行中縮成 340×44 一條，需要使用者回答時展開成 420×220。
- marks：覆蓋模式的標記層（`url?view=marks`），無邊框、透明、置頂、蓋滿主螢幕、一開始隱藏、不取得焦點；
  有東西要畫才顯示。Windows 上設成點擊穿透，再把視窗裁到只剩框線（兩道保險，見 _refresh_marks）。其他平台沒有穿透，覆蓋模式只顯示浮動對話框（spec 3.2）。

外殼不知道流程與對話，只管視窗。pywebview 的 show／hide／move／resize／destroy 會自己排到 GUI 執行緒
（winforms 用 Form.Invoke、cocoa 用 AppHelper.callAfter、GTK 用 glib.idle_add；已對照 pywebview 6.2.1 原始碼），
所以 set_view 可以從任何執行緒呼叫；這裡再用鎖讓切換不會交錯。
"""
from __future__ import annotations

import sys
import threading
from typing import Any, Callable, Literal

from ..logs import log
from . import _win
from . import geometry as geo
from .geometry import Layout, Rect
from ..contracts.errors import UserError

View = Literal["sidebar", "overlay"]
VIEWS = ("sidebar", "overlay")

TOAST_SECONDS = 3.2           # marks.js 顯示 2.6 秒，加上淡出
TITLE_SIDEBAR = "WebRelay"
TITLE_DIALOG = "WebRelay 對話"
TITLE_MARKS = "WebRelay 標記"
FALLBACK_SCREEN = Rect(0, 0, 1920, 1080)


def _with_view(url: str, view: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}view={view}"


def _platform_name(platform: str) -> str:
    if platform == "win32":
        return "windows"
    if platform == "darwin":
        return "macos"
    return "linux"


class DesktopShell:
    """pywebview 外殼。webview_module、win 可注入假的（測試用）。"""

    available = True

    def __init__(self, webview_module: Any = None, win: Any = None, platform: str | None = None):
        self._webview = webview_module
        self._win = win if win is not None else _win
        self._platform = platform or sys.platform
        self._is_windows = self._platform == "win32"
        self._lock = threading.RLock()
        self._view: View = "sidebar"
        self._windows: dict[str, Any] = {}
        self._hwnd: dict[str, int | None] = {}
        self._layout: Layout = geo.layout(FALLBACK_SCREEN, None, 1.0)
        self._clickthrough = False
        self._marks: list[dict] = []
        self._marks_shown = False
        self._toast_timer: threading.Timer | None = None
        self._compact = True
        self._escape_callback: Callable[[], None] | None = None
        self._escape_detector = geo.EscDetector()
        self._hook = None
        self._quitting = False
        self._started = False

    # ---------- 啟動 ----------

    def _module(self):
        if self._webview is None:
            import webview  # 延遲 import：沒有桌面環境時 make_shell 已經退回瀏覽器

            self._webview = webview
        return self._webview

    def _measure(self) -> Layout:
        """主螢幕版面（實體像素）。讀不到就用 1920×1080、100%。"""
        if self._is_windows:
            measured = self._win.primary_monitor()
            if measured:
                screen, work, scale = measured
                return geo.layout(screen, work, scale)
            log.warning("外殼：讀不到主螢幕資訊 code=monitor_unavailable")
        try:
            screens = list(self._module().screens)
            first = screens[0]
            scale = geo.valid_scale(getattr(first, "scale", 1.0))
            screen = geo.to_physical(Rect(first.x, first.y, first.width, first.height), scale)
            work = self._mac_work_area(first, scale) if self._platform == "darwin" else None
            return geo.layout(screen, work, scale)
        except Exception:
            log.warning("外殼：讀不到螢幕資訊 code=screens_unavailable")
            return geo.layout(FALLBACK_SCREEN, None, 1.0)

    @staticmethod
    def _mac_work_area(screen, scale: float) -> Rect | None:
        """macOS：主螢幕的 NSScreen.visibleFrame（扣掉選單列與 Dock），原點在左下角，換成左上角。"""
        try:
            import AppKit  # type: ignore[import-not-found]

            main = AppKit.NSScreen.screens()[0]
            full, vis = main.frame(), main.visibleFrame()
            top = full.size.height - (vis.origin.y + vis.size.height)
            return geo.to_physical(Rect(vis.origin.x, top, vis.size.width, vis.size.height), scale)
        except Exception:
            return None

    def start(self, url: str) -> None:
        """建立三個視窗並進入事件迴圈（阻塞，直到側邊欄被關掉或呼叫 quit）。必須在主執行緒呼叫。"""
        webview = self._module()
        if self._is_windows:
            level = self._win.set_dpi_awareness()
            log.info("外殼：DPI 設定 code=%s", level or "unchanged")
        layout = self._measure()
        scale = layout.scale
        side, dialog, marks = (geo.to_logical(r, scale) for r in (layout.sidebar, layout.dialog, layout.marks))
        with self._lock:
            self._layout = layout
            self._quitting = False
            self._windows = {
                "sidebar": webview.create_window(
                    TITLE_SIDEBAR, url, x=side.x, y=side.y, width=side.w, height=side.h,
                    min_size=(geo.SIDEBAR_WIDTH, geo.SIDEBAR_MIN_HEIGHT), resizable=True,
                    on_top=True, frameless=False, background_color="#FFFFFF"),
                "dialog": webview.create_window(
                    TITLE_DIALOG, _with_view(url, "dialog"), x=dialog.x, y=dialog.y,
                    width=dialog.w, height=dialog.h, min_size=(300, 40), resizable=False,
                    frameless=True, easy_drag=True, on_top=True, hidden=True),
                "marks": webview.create_window(
                    TITLE_MARKS, _with_view(url, "marks"), x=marks.x, y=marks.y,
                    width=marks.w, height=marks.h, min_size=(200, 100), resizable=False,
                    frameless=True, easy_drag=False, transparent=True, on_top=True,
                    hidden=True, focus=False, shadow=False),
            }
            self._hwnd = {}
        self._bind_events()
        self._started = True
        log.info("外殼：啟動 code=desktop platform=%s scale=%s", _platform_name(self._platform), scale)
        try:
            webview.start(gui="edgechromium" if self._is_windows else None, private_mode=True)
        finally:
            self._started = False
            self._stop_hook()
            with self._lock:
                self._windows = {}
                self._hwnd = {}
            log.info("外殼：視窗已全部關閉 code=closed")

    def _bind_events(self) -> None:
        sidebar, dialog, marks = (self._windows[name] for name in ("sidebar", "dialog", "marks"))
        events = sidebar.events
        events.before_show += lambda: self._prepare("sidebar")
        events.shown += lambda: self._place("sidebar")
        events.closed += self._on_sidebar_closed
        events.resized += self._on_sidebar_resized
        dialog.events.before_show += lambda: self._prepare("dialog")
        dialog.events.shown += lambda: self._place("dialog")
        dialog.events.closing += self._on_child_closing
        marks.events.before_show += lambda: self._prepare("marks")
        marks.events.loaded += self._enforce_marks
        marks.events.closing += self._on_child_closing

    # ---------- Windows 原生設定 ----------

    def _handle(self, name: str) -> int | None:
        if not self._is_windows:
            return None
        hwnd = self._hwnd.get(name)
        if not hwnd:
            title = {"sidebar": TITLE_SIDEBAR, "dialog": TITLE_DIALOG, "marks": TITLE_MARKS}[name]
            hwnd = self._win.hwnd_of(self._windows.get(name), title)
            if hwnd:
                self._hwnd[name] = hwnd
        return hwnd

    def _prepare(self, name: str) -> None:
        """視窗第一次顯示前（pywebview 的 before_show，在 GUI 執行緒同步執行）。"""
        if not self._is_windows:
            return
        hwnd = self._handle(name)
        if name == "marks":
            self._clickthrough = bool(self._win.make_clickthrough(hwnd))
            if not self._clickthrough:
                log.warning("外殼：標記層無法設成穿透 code=clickthrough_failed")
        else:
            self._win.set_topmost(hwnd)

    def _place(self, name: str) -> None:
        """視窗出現後用實體像素重新擺一次（消掉邏輯／實體換算的誤差與隱形邊框）。"""
        if not self._is_windows:
            return
        target = self._layout.sidebar if name == "sidebar" else self._layout.dialog
        self._win.set_rect(self._handle(name), target, fit_frame=(name == "sidebar"))

    def _enforce_marks(self) -> None:
        """pywebview 在 Windows 上會在透明視窗開始載入時自己 Show()，這裡依目前外觀再藏回去。"""
        with self._lock:
            if self._is_windows:
                hwnd = self._handle("marks")
                self._win.set_rect(hwnd, self._layout.marks)
            self._marks_shown = True          # 不確定目前的狀態，強制重新套用
            self._refresh_marks()

    def _ensure_clickthrough(self) -> bool:
        """pywebview 先發 before_show 才改 Opacity，WinForms 會重算樣式，所以每次要顯示都重新確認。"""
        if not self._is_windows:
            return False
        hwnd = self._handle("marks")
        if not self._win.is_clickthrough(hwnd):
            self._win.make_clickthrough(hwnd)
        self._clickthrough = bool(self._win.is_clickthrough(hwnd))
        if not self._clickthrough:
            log.warning("外殼：標記層無法設成穿透 code=clickthrough_failed")
        return self._clickthrough

    def _refresh_marks(self) -> None:
        """有東西要畫才顯示標記層，而且裁到只剩框線。裁不成或設不成穿透就不顯示：寧可沒有框，也不能擋住滑鼠。"""
        toast = self._toast_timer is not None
        rects = geo.marks_region(self._marks, self._layout.marks, self._layout.scale, toast=toast)
        show = bool(rects) and self._view == "overlay" and not self._quitting
        if show and self._ensure_clickthrough() and self._win.set_region(self._handle("marks"), rects):
            if not self._marks_shown:
                self._show("marks")
                self._win.set_topmost(self._handle("dialog"))      # 對話框永遠在標記層上面
            self._marks_shown = True
        elif self._marks_shown:
            self._hide("marks")
            self._marks_shown = False

    def set_marks(self, marks: list[dict]) -> None:
        with self._lock:
            self._marks = list(marks or [])
            if self._windows:
                self._refresh_marks()

    def show_toast(self) -> None:
        """標記層要顯示一則 Toast：暫時多留一塊位置，時間到就收回。"""
        with self._lock:
            if not self._windows or self._view != "overlay":
                return
            if self._toast_timer is not None:
                self._toast_timer.cancel()
            timer = threading.Timer(TOAST_SECONDS, lambda: self._toast_done(timer))
            timer.daemon = True
            self._toast_timer = timer
            timer.start()
            self._refresh_marks()

    def _toast_done(self, timer: threading.Timer) -> None:
        with self._lock:
            if self._toast_timer is timer:
                self._toast_timer = None
                if self._windows:
                    self._refresh_marks()

    def set_compact(self, compact: bool) -> None:
        """浮動對話框縮成一條（自動執行中）或展開（等使用者回答）。右下角不動。"""
        with self._lock:
            if compact == self._compact:
                return
            self._compact = compact
            if self._windows and self._view == "overlay":
                self._fit_dialog()

    def _fit_dialog(self) -> None:
        layout = self._layout
        width, height = geo.DIALOG_COMPACT if self._compact else (geo.DIALOG_WIDTH, geo.DIALOG_HEIGHT)
        size = Rect(0, 0, geo.px(width, layout.scale), geo.px(height, layout.scale))
        window = self._windows.get("dialog")
        current = self._win.window_rect(self._handle("dialog"), visible=False) if self._is_windows else None
        target = geo.resize_dialog(current or layout.dialog, size, layout.work_area)
        self._layout = layout._replace(dialog=target)
        if self._is_windows and self._win.set_rect(self._handle("dialog"), target):
            return
        logical = geo.to_logical(target, layout.scale)
        try:
            window.resize(logical.w, logical.h)
            window.move(logical.x, logical.y)
        except Exception:
            log.warning("外殼：無法調整對話框大小 code=resize_failed")

    # ---------- 事件 ----------

    def _on_sidebar_closed(self) -> None:
        """使用者關掉側邊欄＝結束整個工具：其他視窗跟著關，webview.start() 就會回來。"""
        log.info("外殼：側邊欄關閉 code=sidebar_closed")
        self._close_all(skip="sidebar")

    def _on_child_closing(self) -> bool:
        """對話框或標記層被 Alt+F4 關閉時不關，改回側邊欄（回傳 False＝取消關閉）。"""
        if self._quitting:
            return True
        threading.Thread(target=self.set_view, args=("sidebar",), daemon=True).start()
        return False

    def _on_sidebar_resized(self, width: int, height: int) -> None:
        """拖寬超過 720 時拉回 720（右緣不動）。width 是邏輯像素。"""
        limit = geo.clamp_sidebar_width(width, self._layout.work_area, self._layout.scale)
        if width > limit:
            self._resize_sidebar(limit, height)

    def _resize_sidebar(self, width: int, height: int) -> None:
        window = self._windows.get("sidebar")
        if window is None:
            return
        try:
            from webview.window import FixPoint  # type: ignore[import-not-found]

            window.resize(width, height, FixPoint.NORTH | FixPoint.EAST)
        except ImportError:
            window.resize(width, height)

    def set_sidebar_width(self, width: float) -> None:
        """「展開」：把側邊欄改成 width（邏輯像素，限制在 400–720），右緣仍貼工作區右緣。"""
        layout = self._layout
        w = geo.clamp_sidebar_width(width, layout.work_area, layout.scale)
        target = geo.sidebar_rect(layout.work_area, layout.scale, w)
        with self._lock:
            self._layout = layout._replace(sidebar=target)
            window = self._windows.get("sidebar")
            if window is None:
                return
            if self._is_windows and self._win.set_rect(self._handle("sidebar"), target, fit_frame=True):
                return
            logical = geo.to_logical(target, layout.scale)
            try:
                window.move(logical.x, logical.y)
                window.resize(logical.w, logical.h)
            except Exception:
                log.warning("外殼：無法調整側邊欄寬度 code=resize_failed")

    # ---------- 切換外觀 ----------

    def view(self) -> View:
        return self._view

    def set_view(self, view: View) -> None:
        if view not in VIEWS:
            raise UserError("外觀只能是側邊欄或覆蓋")
        with self._lock:
            self._view = view
            if not self._windows or self._quitting:
                return
            try:
                if view == "overlay":
                    self._fit_dialog()
                    self._show("dialog")
                    self._hide("sidebar")
                    self._refresh_marks()
                else:
                    self._show("sidebar")
                    self._hide("dialog")
                    self._marks_shown = True   # 一定要收掉，不管記錄的狀態
                    self._refresh_marks()
            except Exception:
                log.warning("外殼：切換外觀失敗 code=set_view_failed view=%s", view)

    def _show(self, name: str) -> None:
        window = self._windows.get(name)
        if window is None:
            return
        if name == "marks" and self._win.show_no_activate(self._handle(name)):
            return  # pywebview 的 show() 會 Activate，標記層不能搶焦點
        window.show()
        if self._is_windows and name != "marks":
            self._win.set_topmost(self._handle(name))

    def _hide(self, name: str) -> None:
        window = self._windows.get(name)
        if window is None:
            return
        if name == "marks" and self._win.hide(self._handle(name)):
            return
        window.hide()

    # ---------- 資訊 ----------

    def _sidebar_now(self) -> Rect:
        """側邊欄目前位置（實體像素）。使用者拖寬過就跟著變。"""
        layout = self._layout
        window = self._windows.get("sidebar")
        if window is None or not self._started:
            return layout.sidebar
        if self._is_windows:
            measured = self._win.window_rect(self._handle("sidebar"))
            if measured:
                return measured
        try:
            return geo.to_physical(Rect(window.x, window.y, window.width, window.height), layout.scale)
        except Exception:
            return layout.sidebar

    def info(self) -> dict:
        layout = self._layout
        return {
            "available": True,
            "platform": _platform_name(self._platform),
            "view": self._view,
            "clickthrough": self._clickthrough,
            "scale": layout.scale,
            "screen": layout.screen.as_list(),
            "work_area": layout.work_area.as_list(),
            "sidebar": self._sidebar_now().as_list(),
            # global：Windows 全域掛鉤；window：只在本工具視窗有焦點時，由前端自己聽 Esc
            "escape": "global" if self._hook is not None else "window",
        }

    # ---------- 連按兩下 Esc ----------

    def on_escape_twice(self, callback: Callable[[], None]) -> None:
        self._escape_callback = callback
        if not self._is_windows or self._hook is not None:
            return
        hook = self._win.KeyboardHook(self._on_escape_key, self._escape_detector.other_key)
        if hook.start():
            self._hook = hook
            log.info("外殼：Esc 全域掛鉤 code=hook_on")
        else:
            log.warning("外殼：Esc 全域掛鉤失敗 code=hook_failed")

    def _on_escape_key(self, down: bool) -> None:
        """在掛鉤執行緒裡呼叫：只做判斷，真正的處理丟到別的執行緒，按鍵不會被擋住。"""
        if not down:
            self._escape_detector.key_up()
            return
        if self._escape_detector.key_down() and self._escape_callback is not None:
            threading.Thread(target=self._fire_escape, daemon=True).start()

    def _fire_escape(self) -> None:
        callback = self._escape_callback
        if callback is None:
            return
        try:
            callback()
        except Exception:
            log.error("外殼：Esc 處理發生錯誤 code=escape_callback_failed")

    def _stop_hook(self) -> None:
        hook, self._hook = self._hook, None
        if hook is not None:
            hook.stop()

    # ---------- 結束 ----------

    def _close_all(self, skip: str | None = None) -> None:
        with self._lock:
            self._quitting = True
            if self._toast_timer is not None:
                self._toast_timer.cancel()
                self._toast_timer = None
            windows = [(name, w) for name, w in self._windows.items() if name != skip]
        self._stop_hook()
        for name, window in windows:
            try:
                window.destroy()
            except Exception:
                log.warning("外殼：關閉視窗失敗 code=destroy_failed window=%s", name)

    def quit(self) -> None:
        """關閉所有視窗、移除掛鉤。webview.start() 會因此回來。"""
        log.info("外殼：結束 code=quit")
        self._close_all()
