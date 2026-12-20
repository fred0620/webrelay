"""第 5 部分：DesktopShell、BrowserShell、make_shell 的選擇邏輯、_win 在非 Windows 是 no-op。

用假的 webview 模組與假的 _win，不開真的視窗。
"""
import sys
import threading
import time

import pytest

import webrelay.shell as shell_pkg
from webrelay.contracts.ports import Shell
from webrelay.shell import _win, browser
from webrelay.shell.desktop import DesktopShell
from webrelay.shell.geometry import Rect

URL = "http://127.0.0.1:8765"


# ---------- 假的 pywebview ----------

class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self, *args):
        results = [h(*args) for h in self.handlers]
        return any(r is False for r in results)   # 跟 pywebview 一樣：有 False 就取消


class FakeEvents:
    def __init__(self):
        for name in ("before_show", "shown", "loaded", "closing", "closed", "resized"):
            setattr(self, name, FakeEvent())


class FakeWindow:
    def __init__(self, title, url, **kwargs):
        self.title, self.url, self.kwargs = title, url, kwargs
        self.events = FakeEvents()
        self.calls = []
        self.visible = not kwargs.get("hidden", False)
        self.x, self.y = kwargs.get("x", 0), kwargs.get("y", 0)
        self.width, self.height = kwargs.get("width", 800), kwargs.get("height", 600)
        self.native = None

    def show(self):
        self.calls.append("show")
        self.visible = True

    def hide(self):
        self.calls.append("hide")
        self.visible = False

    def destroy(self):
        self.calls.append("destroy")
        if not self.events.closing.fire():
            self.visible = False
            self.events.closed.fire()

    def resize(self, width, height, fix_point=None):
        self.calls.append(("resize", width, height))
        self.width, self.height = width, height

    def move(self, x, y):
        self.calls.append(("move", x, y))


class FakeScreen:
    def __init__(self, x, y, width, height, scale):
        self.x, self.y, self.width, self.height, self.scale = x, y, width, height, scale


class FakeWebview:
    def __init__(self, screens=None, during_start=None):
        self.windows = []
        self.started = None
        self.screens = screens or [FakeScreen(0, 0, 1440, 900, 2.0)]
        self.during_start = during_start

    def create_window(self, title, url, **kwargs):
        window = FakeWindow(title, url, **kwargs)
        self.windows.append(window)
        return window

    def start(self, **kwargs):
        self.started = kwargs
        for window in self.windows:
            window.events.before_show.fire()
            if window.visible:
                window.events.shown.fire()
            window.events.loaded.fire()
        if self.during_start:
            self.during_start(self)


class FakeHook:
    instances = []

    def __init__(self, on_escape, on_other=None):
        self.on_escape, self.on_other = on_escape, on_other
        self.stopped = False
        FakeHook.instances.append(self)

    def start(self):
        return True

    def stop(self):
        self.stopped = True


class FakeWin:
    """假的 _win：記錄呼叫，假裝 Windows 上一切成功。"""

    def __init__(self, monitor=(Rect(0, 0, 2400, 1350), Rect(0, 0, 2400, 1290), 1.25), clickthrough=True):
        self.monitor = monitor
        self.clickthrough = clickthrough
        self.calls = []
        self.KeyboardHook = FakeHook
        self.visible = {}
        self.styled = False
        self.region = None

    def is_clickthrough(self, hwnd):
        return self.styled

    def set_region(self, hwnd, rects):
        self.calls.append(("region", hwnd))
        self.region = rects
        return True

    def set_dpi_awareness(self):
        self.calls.append("dpi")
        return "pmv2"

    def primary_monitor(self):
        return self.monitor

    def hwnd_of(self, window, title=None):
        return {"WebRelay": 1, "WebRelay 對話": 2, "WebRelay 標記": 3}[title]

    def make_clickthrough(self, hwnd):
        self.calls.append(("clickthrough", hwnd))
        self.styled = self.clickthrough
        return self.clickthrough

    def set_topmost(self, hwnd):
        self.calls.append(("topmost", hwnd))
        return True

    def show_no_activate(self, hwnd):
        self.calls.append(("show_na", hwnd))
        self.visible[hwnd] = True
        return True

    def hide(self, hwnd):
        self.calls.append(("hide", hwnd))
        self.visible[hwnd] = False
        return True

    def set_rect(self, hwnd, rect, fit_frame=False):
        self.calls.append(("rect", hwnd, tuple(rect), fit_frame))
        return True

    def window_rect(self, hwnd, visible=True):
        return Rect(1900, 0, 500, 1290) if hwnd == 1 else None


def windows_shell(**kw):
    web = FakeWebview(**kw)
    win = FakeWin()
    return DesktopShell(webview_module=web, win=win, platform="win32"), web, win


def by_title(web, title):
    return next(w for w in web.windows if w.title == title)


# ---------- DesktopShell ----------

def test_desktop_shell_satisfies_protocol():
    members = {n for n in vars(Shell) if not n.startswith("_")} | set(Shell.__annotations__)
    assert members >= {"available", "start", "set_view", "view", "info", "on_escape_twice", "quit"}
    for cls in (DesktopShell, browser.BrowserShell):
        for name in members:
            assert hasattr(cls, name), (cls.__name__, name)
    assert DesktopShell.available is True and browser.BrowserShell.available is False


def test_start_creates_three_windows_with_expected_options():
    shell, web, win = windows_shell()
    shell.start(URL)
    assert [w.title for w in web.windows] == ["WebRelay", "WebRelay 對話", "WebRelay 標記"]
    side, dialog, marks = web.windows
    assert side.url == URL and dialog.url == URL + "?view=dialog" and marks.url == URL + "?view=marks"
    # 1.25 倍：實體 2400×1290 工作區 → 邏輯 1920×1032
    assert (side.kwargs["x"], side.kwargs["y"], side.kwargs["width"], side.kwargs["height"]) == (1520, 0, 400, 1032)
    assert side.kwargs["on_top"] and not side.kwargs["frameless"] and side.kwargs["resizable"]
    assert dialog.kwargs["frameless"] and dialog.kwargs["easy_drag"] and dialog.kwargs["hidden"]
    assert (dialog.kwargs["width"], dialog.kwargs["height"]) == (420, 220)
    assert dialog.kwargs["x"] == 1920 - 420 - 16 and dialog.kwargs["y"] == 1032 - 220 - 16
    assert marks.kwargs["transparent"] and marks.kwargs["hidden"] and marks.kwargs["focus"] is False
    assert (marks.kwargs["x"], marks.kwargs["y"], marks.kwargs["width"], marks.kwargs["height"]) == (0, 0, 1920, 1080)
    assert web.started["gui"] == "edgechromium"
    assert win.calls[0] == "dpi"


def test_start_applies_native_styles_on_windows():
    shell, web, win = windows_shell()
    shell.start(URL)
    assert ("clickthrough", 3) in win.calls
    assert ("topmost", 1) in win.calls and ("topmost", 2) in win.calls
    assert ("rect", 1, (1900, 0, 500, 1290), True) in win.calls     # 側邊欄依實體像素擺放並補隱形邊框
    assert win.visible.get(3) is False                                # 載入後標記層被藏回去


def test_url_with_query_gets_ampersand():
    shell, web, _ = windows_shell()
    shell.start(URL + "/?client=a")
    assert web.windows[1].url == URL + "/?client=a&view=dialog"


BOX = {"id": "b", "kind": "box", "box": [400, 300, 200, 40], "text": "登入"}


def test_marks_reapply_clickthrough_washed_away_by_winforms():
    """負責人在 Windows 遇到的問題：先設好的穿透被洗掉，標記層蓋住整個螢幕，什麼都點不到。"""
    seen = {}

    def during(web):
        shell.set_view("overlay")
        win.styled = False                       # WinForms 重算樣式
        shell.set_marks([BOX])
        seen.update(styled=win.styled, visible=win.visible.get(3), region=win.region)
        shell.set_marks([])
        seen["after"] = win.visible.get(3)

    shell, web, win = windows_shell(during_start=during)
    shell.start(URL)
    assert seen["styled"] and seen["visible"] and seen["region"]
    assert sum(r.w * r.h for r in seen["region"]) < 2400 * 1350 * .02     # 裁到只剩框線
    assert seen["after"] is False


@pytest.mark.parametrize("broken", ["style", "region"])
def test_marks_stay_hidden_when_they_would_block_the_mouse(broken):
    seen = {}

    def during(web):
        if broken == "style":
            win.styled = win.clickthrough = False
        else:
            win.set_region = lambda hwnd, rects: False
        shell.set_view("overlay")
        shell.set_marks([BOX])
        seen["marks"] = win.visible.get(3)

    shell, web, win = windows_shell(during_start=during)
    shell.start(URL)
    assert not seen["marks"]


def test_dialog_is_a_bar_until_an_answer_is_needed():
    sizes = []

    def during(web):
        def last():
            return [c[2][2:] for c in win.calls if c[0] == "rect" and c[1] == 2][-1]
        shell.set_view("overlay")
        sizes.append(last())
        shell.set_compact(False)
        sizes.append(last())
        shell.set_compact(True)
        sizes.append(last())

    shell, web, win = windows_shell(during_start=during)
    shell.start(URL)
    assert sizes == [(425, 55), (525, 275), (425, 55)]     # 340×44 與 420×220，1.25 倍


def test_set_view_overlay_and_back():
    states = {}

    def during(web):
        shell.set_view("overlay")
        states["overlay"] = {w.title: w.visible for w in web.windows}
        states["marks_empty"] = win.visible.get(3)
        shell.set_marks([BOX])
        states["marks_overlay"] = win.visible.get(3)
        shell.set_view("sidebar")
        states["sidebar"] = {w.title: w.visible for w in web.windows}
        states["marks_sidebar"] = win.visible.get(3)

    shell, web, win = windows_shell(during_start=during)
    shell.start(URL)
    assert states["overlay"]["WebRelay"] is False and states["overlay"]["WebRelay 對話"] is True
    assert not states["marks_empty"]                          # 沒有東西要畫就不顯示，不蓋住螢幕
    assert states["marks_overlay"] is True                     # 標記層用不搶焦點的方式顯示
    assert states["sidebar"]["WebRelay"] is True and states["sidebar"]["WebRelay 對話"] is False
    assert states["marks_sidebar"] is False
    marks = by_title(web, "WebRelay 標記")
    assert "show" not in marks.calls                           # 沒有用會 Activate 的 show()


def test_overlay_without_clickthrough_shows_only_dialog():
    seen = {}

    def during(web):
        shell.set_view("overlay")
        seen["marks"] = by_title(web, "WebRelay 標記").visible
        seen["dialog"] = by_title(web, "WebRelay 對話").visible

    web = FakeWebview(during_start=during)
    shell = DesktopShell(webview_module=web, win=_win, platform="linux")   # 真的 _win：非 Windows 全部 no-op
    shell.start(URL)
    assert seen == {"marks": False, "dialog": True}
    assert web.started["gui"] is None


def test_set_view_before_start_only_records_and_rejects_unknown():
    shell = DesktopShell(webview_module=FakeWebview(), win=FakeWin(), platform="win32")
    shell.set_view("overlay")
    assert shell.view() == "overlay"
    with pytest.raises(ValueError):
        shell.set_view("fullscreen")


def test_set_view_is_safe_from_other_threads():
    errors = []

    def during(web):
        def flip(i):
            try:
                shell.set_view("overlay" if i % 2 else "sidebar")
            except Exception as exc:   # pragma: no cover - 失敗時才會進來
                errors.append(exc)
        threads = [threading.Thread(target=flip, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        shell.set_view("sidebar")

    shell, web, win = windows_shell(during_start=during)
    shell.start(URL)
    assert not errors
    assert by_title(web, "WebRelay").visible is True and by_title(web, "WebRelay 對話").visible is False


def test_info_reports_physical_pixels():
    captured = {}

    def during(web):
        captured.update(shell.info())

    shell, web, win = windows_shell(during_start=during)
    shell.on_escape_twice(lambda: None)
    shell.start(URL)
    assert captured["available"] is True and captured["platform"] == "windows"
    assert captured["scale"] == 1.25 and captured["clickthrough"] is True
    assert captured["screen"] == [0, 0, 2400, 1350]
    assert captured["work_area"] == [0, 0, 2400, 1290]
    assert captured["sidebar"] == [1900, 0, 500, 1290]
    assert captured["view"] == "sidebar" and captured["escape"] == "global"


def test_info_on_macos_uses_pywebview_screens():
    shell = DesktopShell(webview_module=FakeWebview(), win=_win, platform="darwin")
    shell.start(URL)
    info = shell.info()
    assert info["platform"] == "macos" and info["scale"] == 2.0
    assert info["screen"] == [0, 0, 2880, 1800]
    assert info["clickthrough"] is False and info["escape"] == "window"


def test_screen_failure_falls_back_to_default():
    class Broken(FakeWebview):
        @property
        def screens(self):
            raise RuntimeError("no screens")

        @screens.setter
        def screens(self, value):
            pass

    shell = DesktopShell(webview_module=Broken(), win=_win, platform="linux")
    shell.start(URL)
    assert shell.info()["screen"] == [0, 0, 1920, 1080]


def test_closing_sidebar_closes_everything():
    shell, web, win = windows_shell(during_start=lambda web: by_title(web, "WebRelay").destroy())
    shell.start(URL)
    assert all("destroy" in w.calls for w in web.windows)
    assert all(not w.visible for w in web.windows)


def test_alt_f4_on_dialog_is_cancelled_and_returns_to_sidebar():
    result = {}

    def during(web):
        shell.set_view("overlay")
        dialog = by_title(web, "WebRelay 對話")
        result["cancelled"] = dialog.events.closing.fire()
        deadline = time.time() + 2
        while shell.view() != "sidebar" and time.time() < deadline:
            time.sleep(0.01)

    shell, web, win = windows_shell(during_start=during)
    shell.start(URL)
    assert result["cancelled"] is True
    assert shell.view() == "sidebar"


def test_quit_destroys_windows_and_stops_hook():
    FakeHook.instances.clear()
    shell, web, win = windows_shell(during_start=lambda web: shell.quit())
    shell.on_escape_twice(lambda: None)
    shell.start(URL)
    assert all("destroy" in w.calls for w in web.windows)
    assert FakeHook.instances[-1].stopped is True
    assert shell.info()["escape"] == "window"


def test_sidebar_resize_is_clamped_to_720():
    shell, web, win = windows_shell(during_start=lambda web: by_title(web, "WebRelay").events.resized.fire(900, 1032))
    shell.start(URL)
    assert ("resize", 720, 1032) in by_title(web, "WebRelay").calls


def test_sidebar_resize_within_limit_is_left_alone():
    shell, web, win = windows_shell(during_start=lambda web: by_title(web, "WebRelay").events.resized.fire(600, 1032))
    shell.start(URL)
    assert not any(isinstance(c, tuple) and c[0] == "resize" for c in by_title(web, "WebRelay").calls)


def test_set_sidebar_width_keeps_right_edge():
    shell, web, win = windows_shell(during_start=lambda web: shell.set_sidebar_width(720))
    shell.start(URL)
    assert ("rect", 1, (1500, 0, 900, 1290), True) in win.calls


def test_escape_twice_calls_callback_on_windows():
    FakeHook.instances.clear()
    fired = threading.Event()
    shell = DesktopShell(webview_module=FakeWebview(), win=FakeWin(), platform="win32")
    shell.on_escape_twice(fired.set)
    hook = FakeHook.instances[-1]
    hook.on_escape(True)
    hook.on_escape(False)
    hook.on_escape(True)
    assert fired.wait(2)


def test_escape_callback_errors_do_not_escape():
    FakeHook.instances.clear()
    shell = DesktopShell(webview_module=FakeWebview(), win=FakeWin(), platform="win32")

    def boom():
        raise RuntimeError("x")

    shell.on_escape_twice(boom)
    shell._fire_escape()   # 只記日誌，不丟例外


def test_no_global_hook_outside_windows():
    FakeHook.instances.clear()
    shell = DesktopShell(webview_module=FakeWebview(), win=FakeWin(), platform="darwin")
    shell.on_escape_twice(lambda: None)
    assert FakeHook.instances == []
    assert shell.info()["escape"] == "window"


# ---------- BrowserShell ----------

def test_browser_shell_opens_url_and_blocks_until_quit(monkeypatch):
    opened = []
    monkeypatch.setattr(browser.webbrowser, "open", lambda url: opened.append(url))
    shell = browser.BrowserShell("no_webview2")
    thread = threading.Thread(target=shell.start, args=(URL,))
    thread.start()
    time.sleep(0.1)
    assert thread.is_alive() and opened == [URL]
    shell.quit()
    thread.join(2)
    assert not thread.is_alive()


def test_browser_shell_view_and_info(monkeypatch):
    shell = browser.BrowserShell("env_browser")
    shell.set_view("overlay")
    info = shell.info()
    assert shell.available is False
    assert info["available"] is False and info["view"] == "overlay" and info["scale"] == 1.0
    assert info["clickthrough"] is False and info["reason"] == "env_browser"
    with pytest.raises(ValueError):
        shell.set_view("x")
    shell.on_escape_twice(lambda: None)   # 不註冊全域掛鉤


def test_browser_shell_survives_browser_failure(monkeypatch):
    def fail(url):
        raise OSError("no browser")

    monkeypatch.setattr(browser.webbrowser, "open", fail)
    shell = browser.BrowserShell()
    threading.Timer(0.05, shell.quit).start()
    shell.start(URL)   # 不丟例外，quit 後回來


# ---------- make_shell ----------

@pytest.fixture
def fake_env(monkeypatch):
    state = {"webview": True, "modules": {"clr", "gi", "AppKit"}, "webview2": "120.0.2210.91"}

    def import_webview():
        if not state["webview"]:
            raise ImportError("webview")
        return object()

    monkeypatch.setattr(shell_pkg, "_import_webview", import_webview)
    monkeypatch.setattr(shell_pkg, "_has_module", lambda name: name in state["modules"])
    monkeypatch.setattr(shell_pkg._win, "webview2_version", lambda: state["webview2"])
    return state


def test_make_shell_desktop_when_everything_present(fake_env):
    s = shell_pkg.make_shell(platform="win32", environ={})
    assert isinstance(s, DesktopShell) and s.available


def test_make_shell_env_forces_browser(fake_env):
    s = shell_pkg.make_shell(platform="win32", environ={"WEBRELAY_SHELL": "Browser"})
    assert isinstance(s, browser.BrowserShell) and s.reason == "env_browser"


def test_make_shell_prefer_false(fake_env):
    assert shell_pkg.make_shell(prefer=False).reason == "not_preferred"


@pytest.mark.parametrize("platform, change, environ, reason", [
    ("win32", {"webview": False}, {}, "no_webview"),
    ("win32", {"webview2": None}, {}, "no_webview2"),
    ("win32", {"modules": {"gi"}}, {}, "no_pythonnet"),
    ("darwin", {"modules": {"clr"}}, {}, "no_cocoa"),
    ("linux", {}, {}, "no_display"),
    ("linux", {"modules": set()}, {"DISPLAY": ":0"}, "no_gui_backend"),
])
def test_make_shell_falls_back_with_reason(fake_env, platform, change, environ, reason):
    fake_env.update(change)
    s = shell_pkg.make_shell(platform=platform, environ=environ)
    assert isinstance(s, browser.BrowserShell)
    assert s.reason == reason


@pytest.mark.parametrize("platform, environ", [
    ("darwin", {}),
    ("linux", {"DISPLAY": ":0"}),
    ("linux", {"WAYLAND_DISPLAY": "wayland-0"}),
])
def test_make_shell_desktop_on_other_platforms(fake_env, platform, environ):
    assert isinstance(shell_pkg.make_shell(platform=platform, environ=environ), DesktopShell)


def test_make_shell_linux_qt_only(fake_env):
    fake_env["modules"] = {"PyQt6"}
    assert isinstance(shell_pkg.make_shell(platform="linux", environ={"DISPLAY": ":0"}), DesktopShell)


def test_make_shell_check_crash_falls_back(fake_env, monkeypatch):
    def boom():
        raise RuntimeError("registry exploded")

    monkeypatch.setattr(shell_pkg._win, "webview2_version", boom)
    s = shell_pkg.make_shell(platform="win32", environ={})
    assert isinstance(s, browser.BrowserShell) and s.reason == "check_failed"


# ---------- _win 在非 Windows ----------

@pytest.mark.skipif(sys.platform == "win32", reason="只在非 Windows 檢查 no-op")
def test_win_helpers_are_noops_off_windows():
    assert _win.set_dpi_awareness() is None
    assert _win.primary_monitor() is None
    assert _win.webview2_version() is None
    assert _win.hwnd_of(object(), "WebRelay") is None
    assert _win.make_clickthrough(123) is False
    assert _win.set_topmost(123) is False
    assert _win.show_no_activate(123) is False
    assert _win.hide(123) is False
    assert _win.window_rect(123) is None
    assert _win.set_rect(123, Rect(0, 0, 1, 1)) is False
    hook = _win.KeyboardHook(lambda down: None)
    assert hook.start() is False
    hook.stop()


def test_webview2_version_threshold():
    assert _win._new_enough("120.0.2210.91")
    assert _win._new_enough("86.0.622.0")
    assert not _win._new_enough("86.0.600.0")
    assert not _win._new_enough("0")
    assert not _win._new_enough("abc")
