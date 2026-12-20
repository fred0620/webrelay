"""第 5 部分：幾何純函式與連按兩下 Esc 的狀態機。"""
import pytest

from webrelay.shell import geometry as geo
from webrelay.shell.geometry import EscDetector, Rect


@pytest.mark.parametrize("scale, width", [(1.0, 400), (1.25, 500), (1.5, 600), (2.0, 800)])
def test_sidebar_hugs_right_edge_with_scaled_width(scale, width):
    screen = Rect(0, 0, int(1920 * scale), int(1080 * scale))
    work = Rect(0, 0, screen.w, screen.h - int(40 * scale))    # 工作列在下面
    side = geo.sidebar_rect(work, scale)
    assert side.w == width
    assert side.right == work.right
    assert side.y == work.y and side.h == work.h


def test_sidebar_with_taskbar_on_left_and_top():
    left = Rect(62, 0, 1858, 1080)
    side = geo.sidebar_rect(left, 1.0)
    assert side == Rect(1520, 0, 400, 1080)
    top = Rect(0, 48, 2400, 1452)
    side = geo.sidebar_rect(top, 1.25)
    assert side == Rect(1900, 48, 500, 1452)


def test_sidebar_never_wider_than_work_area():
    tiny = Rect(0, 0, 300, 600)
    assert geo.sidebar_rect(tiny, 1.0).w == 300
    assert geo.sidebar_rect(tiny, 1.0).x == 0


@pytest.mark.parametrize("value, expected", [(100, 400), (400, 400), (555.4, 555), (720, 720), (2000, 720)])
def test_clamp_sidebar_width(value, expected):
    assert geo.clamp_sidebar_width(value) == expected


def test_clamp_sidebar_width_respects_small_work_area():
    assert geo.clamp_sidebar_width(720, Rect(0, 0, 1000, 700), 2.0) == 500


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
def test_dialog_at_bottom_right_of_work_area(scale):
    work = Rect(0, 30, int(2560 * scale), int(1400 * scale))
    dialog = geo.dialog_rect(work, scale)
    assert dialog.w == round(420 * scale) and dialog.h == round(220 * scale)
    assert work.right - dialog.right == work.bottom - dialog.bottom == round(16 * scale)


def test_resize_dialog_keeps_bottom_right_and_stays_on_screen():
    work = Rect(0, 0, 1920, 1040)
    assert geo.resize_dialog(Rect(1000, 500, 420, 220), Rect(0, 0, 340, 44), work) == Rect(1080, 676, 340, 44)
    assert geo.resize_dialog(Rect(0, 0, 340, 44), Rect(0, 0, 420, 220), work) == Rect(0, 0, 420, 220)


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_marks_region_never_covers_the_inside_of_a_box(scale):
    """框的裡面與其他地方都不屬於標記層，滑鼠才點得到。"""
    screen = Rect(100, 50, 3000, 2000)
    box = [700, 600, 300, 80]
    marks = [{"kind": "box", "box": box, "text": "以計中帳號登入"}]
    region = geo.marks_region(marks, screen, scale)

    def covered(x, y):
        return any(r.x <= x - screen.x < r.right and r.y <= y - screen.y < r.bottom for r in region)

    assert not covered(702, 602) and not covered(850, 640) and not covered(998, 678)
    assert covered(698, 640) and covered(850, 598) and covered(1001, 640) and covered(850, 681)   # 四邊的線
    assert covered(710, 600 - 20 * scale)                                                       # 標籤
    assert not covered(1500, 1500) and not covered(110, 60)
    assert geo.marks_region([], screen, scale) == []
    assert len(geo.marks_region([], screen, scale, toast=True)) == 1


def test_dialog_fits_tiny_work_area():
    dialog = geo.dialog_rect(Rect(10, 10, 300, 100), 1.0)
    assert dialog.w == 300 and dialog.h == 100 and dialog.y == 10


def test_marks_cover_whole_screen():
    assert geo.marks_rect(Rect(0, 0, 3840, 2160)) == Rect(0, 0, 3840, 2160)


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
def test_logical_physical_round_trip(scale):
    physical = Rect(int(1520 * scale), 0, int(400 * scale), int(1040 * scale))
    logical = geo.to_logical(physical, scale)
    assert logical == Rect(1520, 0, 400, 1040)
    back = geo.to_physical(logical, scale)
    assert all(abs(a - b) <= 1 for a, b in zip(back, physical))


def test_bad_scale_treated_as_100_percent():
    assert geo.valid_scale(0) == 1.0
    assert geo.valid_scale(None) == 1.0
    assert geo.valid_scale("x") == 1.0
    assert geo.valid_scale(1.75) == 1.75
    assert geo.to_logical(Rect(10, 10, 10, 10), 0) == Rect(10, 10, 10, 10)


def test_css_point_matches_contract_formula():
    # contracts.md 第 2 節：css = (px - screen.x) / scale
    assert geo.css_point(1250, 625, Rect(0, 0, 2400, 1350), 1.25) == (1000.0, 500.0)
    assert geo.css_point(-1000, 50, Rect(-1920, 0, 1920, 1080), 1.0) == (920.0, 50.0)


def test_target_rect_is_work_area_left_of_sidebar():
    work = Rect(0, 0, 1920, 1040)
    assert geo.target_rect(work, Rect(1520, 0, 400, 1040)) == Rect(0, 0, 1520, 1040)
    assert geo.target_rect(work, None) == work
    assert geo.target_rect(work, Rect(3000, 0, 400, 1040)) == work


def test_outer_rect_compensates_invisible_borders():
    visible = Rect(1520, 0, 400, 1040)
    window = Rect(100, 100, 414, 507)       # GetWindowRect：左右下各 7 像素隱形邊框
    frame = Rect(107, 100, 400, 500)
    assert geo.outer_rect(visible, window, frame) == Rect(1513, 0, 414, 1047)


def test_outer_rect_ignores_nonsense():
    visible = Rect(0, 0, 10, 10)
    assert geo.outer_rect(visible, Rect(0, 0, 10, 10), Rect(-5, 0, 30, 10)) == visible


def test_layout_combines_everything():
    lay = geo.layout(Rect(0, 0, 2880, 1800), Rect(0, 0, 2880, 1728), 1.5)
    assert lay.sidebar == Rect(2280, 0, 600, 1728)
    assert lay.marks == Rect(0, 0, 2880, 1800)
    assert lay.dialog.bottom == 1728 - 24


def test_layout_falls_back_to_screen_when_work_area_invalid():
    screen = Rect(0, 0, 1920, 1080)
    assert geo.layout(screen, None, 1.0).work_area == screen
    assert geo.layout(screen, Rect(0, 0, 0, 0), 1.0).work_area == screen
    assert geo.layout(screen, Rect(0, 0, 5000, 1080), 1.0).work_area == screen


# ---------- Esc ----------

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def press(detector, clock, at):
    clock.now = at
    fired = detector.key_down()
    detector.key_up()
    return fired


def test_two_presses_within_600ms_fire():
    clock = Clock()
    d = EscDetector(clock=clock)
    assert press(d, clock, 10.0) is False
    assert press(d, clock, 10.5) is True


def test_two_presses_too_far_apart_do_not_fire():
    clock = Clock()
    d = EscDetector(clock=clock)
    assert press(d, clock, 1.0) is False
    assert press(d, clock, 1.61) is False
    assert press(d, clock, 2.0) is True     # 1.61 與 2.0 成一對


def test_holding_escape_does_not_count_as_twice():
    clock = Clock()
    d = EscDetector(clock=clock)
    clock.now = 1.0
    assert d.key_down() is False
    clock.now = 1.03
    assert d.key_down() is False             # 自動重複
    clock.now = 1.06
    assert d.key_down() is False
    d.key_up()
    clock.now = 1.2
    assert d.key_down() is True


def test_triple_press_fires_once_then_restarts():
    clock = Clock()
    d = EscDetector(clock=clock)
    results = [press(d, clock, t) for t in (0.0, 0.2, 0.4, 0.6)]
    assert results == [False, True, False, True]


def test_other_key_between_breaks_the_pair():
    clock = Clock()
    d = EscDetector(clock=clock)
    press(d, clock, 0.0)
    d.other_key()
    assert press(d, clock, 0.2) is False
    assert press(d, clock, 0.3) is True


def test_custom_window_and_explicit_time():
    d = EscDetector(window_ms=200)
    assert d.key_down(now=5.0) is False
    d.key_up()
    assert d.key_down(now=5.3) is False
    d.reset()
    assert d.key_down(now=6.0) is False
