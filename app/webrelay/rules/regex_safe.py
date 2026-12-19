"""安全的正規表示式比對（docs/specs/0.5.0.md §1.4）。

使用 `regex` 套件，每次搜尋限制 1 秒逾時、長度最多 500 字元，防止災難性回溯。
逾時丟出 `RegexTimeoutError` 並標明是哪一條規則。
"""
from __future__ import annotations

import regex

from ..contracts.errors import UserError

MAX_REGEX_LEN = 500
REGEX_TIMEOUT = 1.0


class RegexTimeoutError(UserError):
    """正規表示式執行超過 1 秒，停止執行並指出哪一條規則。"""

    def __init__(self, rule_name: str = ""):
        self.rule_name = rule_name or "未命名規則"
        super().__init__(f"規則「{self.rule_name}」的正規表示式比對逾時（超過 1 秒），請簡化條件後再試")


def check_regex(pattern: str) -> str | None:
    """驗證正規表示式長度與語法；合法回 None，不合法回中文錯誤訊息。"""
    if not isinstance(pattern, str) or not pattern:
        return "正規表示式不能是空白"
    if len(pattern) > MAX_REGEX_LEN:
        return f"正規表示式太長（{len(pattern)} 字元，上限 {MAX_REGEX_LEN} 字元）"
    try:
        regex.compile(pattern)
    except regex.error:
        return "正規表示式語法不正確"
    return None


def safe_search(pattern: str, text: str, *, rule_name: str = "", timeout: float = REGEX_TIMEOUT,
                flags: int = 0) -> regex.Match | None:
    """帶逾時保護的搜尋。語法錯誤或過長丟 UserError；逾時丟 RegexTimeoutError。"""
    err = check_regex(pattern)
    if err:
        raise UserError(f"規則「{rule_name or '未命名規則'}」：{err}")
    try:
        return regex.search(pattern, text or "", flags=flags, timeout=timeout)
    except TimeoutError:
        raise RegexTimeoutError(rule_name) from None
