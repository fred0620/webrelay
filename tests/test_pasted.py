import pytest

from webrelay.rules.pasted import find_template, header, hosts, parse, unique, web_column


@pytest.mark.parametrize("text, names, values", [
    ("0050\n0056\n00123", ["代碼"], ["0050", "0056", "00123"]),
    ("代碼\n0050\n0056", ["代碼"], ["0050", "0056"]),
    ("基金\n0050\n0056", ["基金"], ["0050", "0056"]),
    ("AAPL\n0050\n2330", ["代碼"], ["AAPL", "0050", "2330"]),           # 沒有數字也可能是第一筆
    ("https://a.example/r/summary\nhttps://a.example/r/2024", ["網址"], ["https://a.example/r/summary", "https://a.example/r/2024"]),
    ("甲公司\n乙公司", ["代碼"], ["甲公司", "乙公司"]),                   # 名稱的清單沒有標題列，第一筆不能吃掉
    ("0050、0056, 2330", ["代碼"], ["0050", "0056", "2330"]),
    ("\r\n0050\r\n\r\n0056\r\n", ["代碼"], ["0050", "0056"]),
    ("https://a.example/1\nhttps://b.example/2", ["網址"], ["https://a.example/1", "https://b.example/2"]),
    ("ID\nJP\nUS\nTW", ["代碼"], ["ID", "JP", "US", "TW"]),              # 國碼，不是欄名
    ("ID\n0050\n0056", ["ID"], ["0050", "0056"]),
    ("", [], []),
])
def test_one_column(text, names, values):
    got, rows = parse(text)
    assert got == names and [r[names[0]] for r in rows] == values


def test_columns_from_excel():
    names, rows = parse('代碼\t公司名稱\n0050\t"甲\n公司"\n0056\t')
    assert names == ["代碼", "公司名稱"] and rows == [{"代碼": "0050", "公司名稱": "甲 公司"}, {"代碼": "0056", "公司名稱": ""}]


def test_web_addresses():
    names, rows = parse("名稱\t網址\n甲\thttps://A.example/1\n乙\thttps://b.example/2")
    assert web_column(names, rows) == "網址" and hosts(rows, "網址") == ["a.example", "b.example"]


ROWS = parse("代碼\t名稱\n0050\t甲公司\n0056\t乙 公司\n50\t丙公司\n1\t丁公司\n2\t戊公司")


@pytest.mark.parametrize("one, two, template", [
    ("https://f.example/fund/0050", "https://f.example/fund/0056", "https://f.example/fund/{代碼}"),
    ("https://f.example/fund/0050/info?id=0050", "https://f.example/fund/0056/info?id=0056", "https://f.example/fund/{代碼}/info?id={代碼}"),
    ("https://f.example/2021/1", "https://f.example/2021/2", "https://f.example/2021/{代碼}"),
    ("https://f.example/q?n=%E7%94%B2%E5%85%AC%E5%8F%B8", "https://f.example/q?n=%E4%B9%99%20%E5%85%AC%E5%8F%B8", "https://f.example/q?n={名稱}"),
    ("https://f.example/fund/0050", "https://f.example/fund/9999", None),        # 第二個不在清單裡
    ("https://f.example/fund/0050", "https://f.example/etf/0056", None),         # 別的地方也不一樣
    ("https://f.example/fund/0050", "https://f.example/fund/0050", None),
    ("https://0050.example/a", "https://0056.example/a", None),                  # 主機名稱不能是變數
    ("亂打", "https://f.example/fund/0056", None),
])
def test_template_from_two_examples(one, two, template):
    assert find_template(*ROWS, one, two) == template


def test_every_column_is_kept():
    """欄名重複或空白，都不能少一欄。"""
    names, rows = parse("代碼\t日期\t日期\t\n001\t1/1\t2/1\tx")
    assert names == ["代碼", "日期", "日期2", "欄4"] and list(rows[0].values()) == ["001", "1/1", "2/1", "x"]
    assert header("代碼\t日期\n001\t1/1") == "代碼、日期" and header("001\n002") is None


@pytest.mark.parametrize("names, result", [
    (["代碼", "日期", "項目日期"], ["代碼", "項目日期2", "項目日期"]),
    (["項目日期", "日期", "項目日期2"], ["項目日期", "項目日期3", "項目日期2"]),
    (["日期", "序號"], ["項目日期", "項目序號"]),
    (["甲", "甲", "甲2"], ["甲", "甲3", "甲2"]),
])
def test_renamed_columns_never_meet(names, result):
    assert unique(names, {"日期", "序號"}) == result
