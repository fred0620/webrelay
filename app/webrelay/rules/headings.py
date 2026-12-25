"""標題與旁邊的字要不要核對：比過幾筆之後決定（docs/specs/0.5.0.md「As built in 6a」）。

存的字裡「＃」是每一筆不同的數字，「＊」是每一筆不同的一個詞，「{欄位}」是那一筆在清單上的名稱。
執行時的比對在 drivers/_web_collect.js 的 sameHeading，兩邊的分隔字元要一樣。
"""
from __future__ import annotations

import re

SEPARATORS = re.compile(r"([\s:：|｜/()（）\[\]【】「」,，、·_-]+)")
WORD = re.compile(r"[^\W\d_]")


def plain(text: str) -> str:
    """網頁自己寫的「＃」「＊」換成半形，才不會和記號混在一起。"""
    return text.replace("＃", "#").replace("＊", "*")


def settle(texts: list[str]) -> tuple[str | None, bool]:
    """每一筆的字 → (要核對的字, 要不要問使用者)。第一個是示範的那一筆。None 是不核對。

    全部一樣就照樣核對；看得出只差數字或一個詞的，核對其餘的字；三筆以上而且完全不同的是各筆自己的名稱，不核對。
    其他的程式分不出來：先照示範的那一筆，並請使用者決定。"""
    mine = texts[0]
    if len(texts) > 1 and len(set(texts)) == 1:
        return mine, False
    if len(set(texts)) == len(texts) > 1 and all(texts):
        rows = [SEPARATORS.split(t) for t in texts]
        if len({len(r) for r in rows}) == 1:
            parts = [column[0] if len(set(column)) == 1 else numbers.pop() if len(numbers := {re.sub(r"\d+", "＃", x) for x in column}) == 1 else "＊"
                     for column in zip(*rows, strict=True)]
            if all(p != "＊" for p in parts[1::2]) and WORD.search(pattern := "".join(parts)):
                return pattern, False
            if not WORD.search("".join(parts)) and (len(texts) > 2 or "＊" not in parts):
                return None, False
        same_end = len({r[0] for r in rows}) == 1 or len({r[-1] for r in rows}) == 1
        if len(texts) > 2 and not same_end:
            return None, False
    return mine, True
