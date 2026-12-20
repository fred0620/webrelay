"""外殼的幾何計算與連按兩下 Esc 的判斷（純函式，不碰視窗，可以直接測）。

座標單位：
- 「實體像素」：螢幕真正的像素。驅動回報的元素位置、/api/shell 的 screen、work_area、sidebar 都用這個。
- 「邏輯像素」：實體像素 ÷ 縮放（例如 125% 時 1250 實體＝1000 邏輯），也就是網頁的 CSS 像素。

pywebview 6.x 的 create_window(x, y, width, height)、window.move()、window.resize() 吃的是邏輯像素：
在 Windows（winforms 後端）它會乘上視窗所在螢幕的 DPI（GetDpiForWindow / 96）再交給系統，
window.x / window.width 讀回來時也除回邏輯像素（已對照 pywebview 6.2.1 的 platforms/winforms.py）。
macOS 與 GTK 本來就以邏輯單位（point）擺放視窗。所以這裡算好實體像素，交給 pywebview 前用 to_logical 換算；
Windows 上視窗出現後，外殼再用 Win32 依實體像素擺一次，消掉四捨五入的誤差。

所有矩形都是 (x, y, w, h)。
"""
from __future__ import annotations

import time
from typing import Callable, NamedTuple

SIDEBAR_WIDTH = 400          # 邏輯像素
SIDEBAR_MAX_WIDTH = 720
SIDEBAR_MIN_HEIGHT = 300
DIALOG_WIDTH = 420           # 需要使用者回答時
DIALOG_HEIGHT = 220
DIALOG_COMPACT = (340, 44)   # 自動執行中：一條，只有進度與停止
DIALOG_MARGIN = 16           # 浮動對話框離工作區右下角
TOAST_SIZE = (560, 60)       # 標記層的 Toast（螢幕下方置中，離下緣 48）
TOAST_BOTTOM = 48
ESC_WINDOW_MS = 600


class Rect(NamedTuple):
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def as_list(self) -> list[int]:
        return [self.x, self.y, self.w, self.h]


def rect(value) -> Rect:
    """把 [x, y, w, h] 或 Rect 轉成 Rect（整數）。"""
    x, y, w, h = value
    return Rect(int(round(x)), int(round(y)), int(round(w)), int(round(h)))


def valid_scale(scale) -> float:
    """縮放不合理（0、負數、讀不到）時當作 100%。"""
    try:
        value = float(scale)
    except (TypeError, ValueError):
        return 1.0
    return value if 0.5 <= value <= 5.0 else 1.0


def px(logical: float, scale: float) -> int:
    """邏輯像素 → 實體像素。"""
    return int(round(logical * valid_scale(scale)))


def to_logical(r: Rect, scale: float) -> Rect:
    """實體像素矩形 → pywebview create_window / move / resize 要的邏輯像素。"""
    s = valid_scale(scale)
    return Rect(int(round(r.x / s)), int(round(r.y / s)), int(round(r.w / s)), int(round(r.h / s)))


def to_physical(r: Rect, scale: float) -> Rect:
    """邏輯像素矩形（pywebview 讀回的 window.x / width）→ 實體像素。"""
    s = valid_scale(scale)
    return Rect(int(round(r.x * s)), int(round(r.y * s)), int(round(r.w * s)), int(round(r.h * s)))


def css_point(x: int, y: int, screen: Rect, scale: float) -> tuple[float, float]:
    """螢幕實體像素 → 標記層頁面的 CSS 像素（contracts.md 第 2 節：css = (px - screen.x) / scale）。"""
    s = valid_scale(scale)
    return (x - screen.x) / s, (y - screen.y) / s


def clamp_sidebar_width(width: float, work_area: Rect | None = None, scale: float = 1.0) -> int:
    """側邊欄寬度（邏輯像素）限制在 400–720，且不超過工作區寬。"""
    value = int(round(width))
    value = max(SIDEBAR_WIDTH, min(SIDEBAR_MAX_WIDTH, value))
    if work_area is not None:
        value = min(value, int(work_area.w / valid_scale(scale)))
    return value


def sidebar_rect(work_area: Rect, scale: float, width: float = SIDEBAR_WIDTH) -> Rect:
    """側邊欄：貼工作區右緣、高＝工作區高。回傳實體像素。

    工作列在右邊時工作區右緣就是工作列左緣，側邊欄自然貼在工作列旁。"""
    w = min(px(clamp_sidebar_width(width), scale), work_area.w)
    return Rect(work_area.right - w, work_area.y, w, work_area.h)


def dialog_rect(work_area: Rect, scale: float, width: float = DIALOG_WIDTH,
                height: float = DIALOG_HEIGHT, margin: float = DIALOG_MARGIN) -> Rect:
    """浮動對話框：工作區右下角，不擋網頁上方。回傳實體像素。"""
    w = min(px(width, scale), work_area.w)
    h = min(px(height, scale), work_area.h)
    gap = px(margin, scale)
    return Rect(max(work_area.x, work_area.right - w - gap), max(work_area.y, work_area.bottom - h - gap), w, h)


def resize_dialog(current: Rect, size: Rect, work_area: Rect) -> Rect:
    """展開或縮小時右下角不動（使用者可能拖過），並留在工作區內。size 只看寬高。"""
    x = min(max(work_area.x, current.right - size.w), work_area.right - size.w)
    y = min(max(work_area.y, current.bottom - size.h), work_area.bottom - size.h)
    return Rect(x, y, size.w, size.h)


def marks_region(marks: list[dict], screen: Rect, scale: float, toast: bool = False) -> list[Rect]:
    """標記層真正要畫的地方（相對於標記層左上角的實體像素）。

    標記層蓋滿螢幕，外殼把視窗裁成這些矩形，其他地方（包含框的裡面）就不屬於它，
    滑鼠一定點得到下面。尺寸對應 app.css 的 .mark-box、.mark-box__label、.mark-cursor。"""
    s = valid_scale(scale)
    out: list[Rect] = []

    def add(x, y, w, h):
        if w > 0 and h > 0:
            out.append(Rect(int(round(x)), int(round(y)), int(round(w)), int(round(h))))

    def label(text, x, y):
        wide = sum(12.5 if ord(c) > 0x2E7F else 7.5 for c in str(text)) + 20
        add(x, y, wide * s, 23 * s)

    for mark in marks:
        box = mark.get("box")
        if not box or len(box) < 2:
            continue
        x, y = box[0] - screen.x, box[1] - screen.y
        w, h = (box[2], box[3]) if len(box) >= 4 else (0, 0)
        if mark.get("kind") == "cursor":
            add(x - 4 * s, y - 4 * s, 32 * s, 32 * s)
        elif mark.get("kind") == "label":
            label(mark.get("text") or "", x, y)
        else:
            edge = 6 * s                      # 外框 2＋柔光 3，多留 1
            add(x - edge, y - edge, w + 2 * edge, edge)
            add(x - edge, y + h, w + 2 * edge, edge)
            add(x - edge, y, edge, h)
            add(x + w, y, edge, h)
            if mark.get("text"):
                label(mark["text"], x - 3 * s, y - 32 * s)
    if toast:
        w, h = TOAST_SIZE[0] * s, TOAST_SIZE[1] * s
        add((screen.w - w) / 2, screen.h - TOAST_BOTTOM * s - h, w, h)
    return out


def marks_rect(screen: Rect) -> Rect:
    """標記層：蓋滿整個主螢幕（含工作列）。實際畫得到的範圍由 marks_region 裁掉，不擋操作。"""
    return Rect(screen.x, screen.y, screen.w, screen.h)


def target_rect(work_area: Rect, sidebar: Rect | None) -> Rect:
    """目標視窗（瀏覽器、SAP）可以排的位置：工作區扣掉右邊的側邊欄。"""
    if sidebar is None or sidebar.x <= work_area.x or sidebar.x >= work_area.right:
        return work_area
    return Rect(work_area.x, work_area.y, sidebar.x - work_area.x, work_area.h)


def outer_rect(visible: Rect, window: Rect, frame: Rect) -> Rect:
    """有標題列的視窗在 Windows 10/11 四周有看不見的拉寬邊框（約 7 像素）。

    visible：想讓使用者看到的位置；window：GetWindowRect（含隱形邊框）；
    frame：DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)（看得到的部分）。
    回傳要交給 SetWindowPos 的矩形，讓看得到的邊緣剛好貼齊 visible。"""
    left = frame.x - window.x
    top = frame.y - window.y
    right = window.right - frame.right
    bottom = window.bottom - frame.bottom
    if min(left, top, right, bottom) < 0 or max(left, top, right, bottom) > 64:
        return visible  # 讀到不合理的值，不調整
    return Rect(visible.x - left, visible.y - top, visible.w + left + right, visible.h + top + bottom)


class Layout(NamedTuple):
    """主螢幕的版面（全部實體像素）。"""
    screen: Rect
    work_area: Rect
    scale: float
    sidebar: Rect
    dialog: Rect
    marks: Rect


def layout(screen: Rect, work_area: Rect | None, scale: float) -> Layout:
    """依主螢幕與工作區算出三個視窗的位置。工作區讀不到或不在螢幕內時用整個螢幕。"""
    screen = rect(screen)
    scale = valid_scale(scale)
    area = rect(work_area) if work_area is not None else screen
    if area.w <= 0 or area.h <= 0 or area.x < screen.x or area.y < screen.y \
            or area.right > screen.right or area.bottom > screen.bottom:
        area = screen
    return Layout(screen, area, scale, sidebar_rect(area, scale), dialog_rect(area, scale), marks_rect(screen))


class EscDetector:
    """連按兩下 Esc 的判斷（純邏輯，時間可注入）。

    - 只算「按下」，而且要先放開才算下一次（按住不放的自動重複不算）。
    - 兩次按下間隔不超過 window_ms 就觸發，觸發後重新計算（連按三下只觸發一次）。
    """

    def __init__(self, window_ms: int = ESC_WINDOW_MS, clock: Callable[[], float] | None = None):
        self.window = window_ms / 1000.0
        self.clock = clock or time.monotonic
        self._last: float | None = None
        self._held = False

    def key_down(self, now: float | None = None) -> bool:
        """Esc 按下。回傳 True 代表剛好構成連按兩下。"""
        if self._held:
            return False  # 自動重複
        self._held = True
        t = self.clock() if now is None else now
        if self._last is not None and 0 <= t - self._last <= self.window:
            self._last = None
            return True
        self._last = t
        return False

    def key_up(self) -> None:
        self._held = False

    def other_key(self) -> None:
        """中間按了別的鍵，就不算連按。"""
        self._last = None

    def reset(self) -> None:
        self._last = None
        self._held = False
