"""執行引擎與建立精靈。兩者都以「對話」呈現：系統說明、問問題、使用者回答或在畫面上指出元素。

前端（Studio 與 Relay 側邊欄／覆蓋層）只負責顯示這條對話與畫面標記，邏輯都在這裡。
"""
from .session import SESSIONS, BuildSession, RunSession, Session, get_session

__all__ = ["SESSIONS", "BuildSession", "RunSession", "Session", "get_session"]
