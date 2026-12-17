"""整合層：PlacedDriver 補上本機網址、開啟後把目標視窗排到側邊欄左邊。"""
from webrelay.contracts import fake
from webrelay.contracts.model import Start
from webrelay.wiring import PlacedDriver


class Shell:
    available = True

    def info(self):
        return {"work_area": [0, 0, 1920, 1040], "sidebar": [1520, 0, 400, 1040]}


def test_relative_start_url_gets_local_origin():
    inner = fake.FakeDriver()
    driver = PlacedDriver(inner, "http://127.0.0.1:8799/")
    driver.open(Start(url="/demo/query"))
    driver.reset(Start(url="/demo/query"))
    assert [c[1] for c in inner.calls if c[0] in ("open", "reset")] == [
        "http://127.0.0.1:8799/demo/query", "http://127.0.0.1:8799/demo/query"]
    driver.open(Start(url="https://intranet.example/x"))
    assert inner.calls[-1][1] == "https://intranet.example/x"


def test_target_window_is_placed_left_of_sidebar():
    inner = fake.FakeDriver()
    driver = PlacedDriver(inner, "", Shell())
    driver.open(Start(url="http://x/"))
    assert ("move_window", (0, 0, 1520, 1040)) in inner.calls
    driver.click("run")
    assert driver.read_table("result").total_rows == 3  # 其他方法原封不動轉過去


def test_no_shell_means_no_move():
    inner = fake.FakeDriver()
    PlacedDriver(inner, "").open(Start(url="http://x/"))
    assert not [c for c in inner.calls if c[0] == "move_window"]
