"""給人看的錯誤（v0.3 新增，Gemini P3）。

UserError 的訊息是寫給使用者看的白話，不含輸入值、檔名或路徑：伺服器把它原樣回給前端、也可以寫進日誌。
其他例外（含套件自己丟的 ValueError）的訊息可能帶著資料內容，伺服器只回一般訊息、日誌只記例外種類。
UserError 繼承 ValueError，原本接 ValueError 的地方照樣接得到。
"""


class UserError(ValueError):
    """訊息可以直接給使用者看的錯誤。"""
