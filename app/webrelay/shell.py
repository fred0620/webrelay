"""桌面外殼（實驗中）：用 pywebview 把同一個本機頁面開成獨立視窗。

- Studio：一般視窗。
- Relay 側邊欄：無邊框、置頂，貼在螢幕右緣，目標系統留在左邊。
- Relay 覆蓋對話：全螢幕、置頂、透明，只畫對話面板和標記。點擊穿透（讓滑鼠點到下面的 SAP／網頁）
  要用 pywin32 設定 WS_EX_TRANSPARENT，還在驗證中。

沒有安裝 pywebview 時，退回用瀏覽器開啟（python -m webrelay 的預設行為）。是否正式加入 pywebview 待負責人決定。
"""
from __future__ import annotations

SIDEBAR_WIDTH = 400


def available() -> bool:
    try:
        import webview  # noqa: F401
    except ImportError:
        return False
    return True


class Bridge:
    """給頁面呼叫的 API（window.pywebview.api）。"""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.relay = None

    def open_relay(self, path: str, mode: str = "sidebar"):
        import webview

        if self.relay is not None:
            self.relay.destroy()
        screen = webview.screens[0]
        url = self.base_url + path
        if mode == "overlay":
            self.relay = webview.create_window("WebRelay 引導", url + "&backdrop=0", x=0, y=0,
                                               width=screen.width, height=screen.height, frameless=True,
                                               on_top=True, transparent=True, js_api=self)
        else:
            self.relay = webview.create_window("WebRelay 引導", url, x=screen.width - SIDEBAR_WIDTH, y=0,
                                               width=SIDEBAR_WIDTH, height=screen.height - 40,
                                               frameless=False, on_top=True, js_api=self)
        return True

    def set_relay_mode(self, mode: str):
        return mode


def run(url: str) -> None:
    import webview

    bridge = Bridge(url)
    webview.create_window("WebRelay", url, width=1280, height=820, js_api=bridge)
    webview.start()
