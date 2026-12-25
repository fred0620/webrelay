import pytest

from webrelay.rules.headings import settle


@pytest.mark.parametrize("texts, result", [
    (["核准"] * 3, ("核准", False)),
    (["", "", ""], ("", False)),                                                    # 都沒有標題：後面多出「已作廢」也要看得出來
    (["C# 101 教材"] * 3, ("C# 101 教材", False)),
    (["訂單 1 核准", "訂單 2 核准", "訂單 3 核准"], ("訂單 ＃ 核准", False)),
    (["訂單 1", "訂單 2"], ("訂單 ＃", False)),
    (["王記實業 核准", "李記實業 核准", "陳記實業 核准"], ("＊ 核准", False)),
    (["國文", "數學", "英文"], (None, False)),                                       # 各筆自己的名稱
    (["1", "2", "3"], (None, False)),
    (["核准", "核准", "申請"], ("核准", True)),
    (["第1季營收", "第1季營收", "第2季營收"], ("第1季營收", True)),
    (["核准", "申請"], ("核准", True)),                                              # 只比得到兩筆，不當成各筆的名稱
    (["核准"], ("核准", True)),
    (["核准", "", ""], ("核准", True)),
    (["甲 乙 核准", "丙 核准", "丁 戊 核准"], ("甲 乙 核准", True)),                 # 有共同的字，但字數不同
])
def test_what_is_checked_and_what_is_asked(texts, result):
    assert settle(texts) == result
