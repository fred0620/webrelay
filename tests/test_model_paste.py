"""第 1 部分：從 Excel 貼上的 TSV 解析與每列檢查。"""
import pytest
from webrelay.contracts.model import Variable
from webrelay.model import parse_paste, validate_rows
from webrelay.model.paste import MAX_ROWS


def test_basic_tsv_with_crlf_and_trailing_blank_rows():
    result = parse_paste("客戶\t日期\r\nC001\t2026-12-01\r\nC002\t2026-12-02\r\n\r\n\t\r\n")
    assert result["columns"] == ["客戶", "日期"]
    assert result["rows"] == [{"客戶": "C001", "日期": "2026-12-01"}, {"客戶": "C002", "日期": "2026-12-02"}]
    assert result["errors"] == []


def test_quoted_cells_with_newline_tab_and_quotes():
    text = '客戶\t備註\nC001\t"第一行\n第二行"\nC002\t"有\tTab 與 ""引號"""\n'
    rows = parse_paste(text)["rows"]
    assert rows[0]["備註"] == "第一行\n第二行"
    assert rows[1]["備註"] == '有\tTab 與 "引號"'


def test_short_rows_are_filled_and_long_rows_flagged():
    result = parse_paste("a\tb\n1\n1\t2\t3\n")
    assert result["rows"][0] == {"a": "1", "b": ""}
    assert result["errors"] == [{"row": 2, "column": "", "message": "這一列的欄數比標題多"}]


def test_header_problems_and_missing_expected_columns():
    result = parse_paste("客戶\t\t客戶\nC1\tx\tC2\n", columns=["客戶", "日期"])
    messages = [e["message"] for e in result["errors"]]
    assert "第 2 欄沒有標題" in messages
    assert "標題「客戶」重複了" in messages
    assert any("缺少「日期」" in m for m in messages)
    assert all(e["row"] == 0 for e in result["errors"])


def test_empty_and_header_only():
    assert parse_paste("")["errors"][0]["message"] == "沒有貼上任何資料"
    assert parse_paste("  \n\n")["errors"][0]["message"] == "沒有貼上任何資料"
    assert parse_paste("客戶\n")["errors"][0]["message"] == "只有標題，沒有資料列"


def test_too_many_rows():
    text = "客戶\n" + "C001\n" * (MAX_ROWS + 1)
    result = parse_paste(text)
    assert result["rows"] == []
    assert "最多 5000 列" in result["errors"][0]["message"]
    assert len(parse_paste("客戶\n" + "C001\n" * MAX_ROWS)["rows"]) == MAX_ROWS


def test_variables_checked_per_row_only_for_pasted_columns():
    variables = [Variable(name="客戶", pattern=r"C\d{3}", hint="C 加三位數字"),
                 Variable(name="數量", type="number"),
                 Variable(name="日期", type="date", required=False),
                 Variable(name="狀態", type="choice", options=["開", "關"]),
                 Variable(name="沒貼的欄")]
    text = "客戶\t數量\t日期\t狀態\nC001\t1,200\t2026/12/01\t開\nX1\tabc\t12/01\t半\n\t3\t\t關\n"
    errors = parse_paste(text, variables=variables)["errors"]
    got = {(e["row"], e["column"]) for e in errors}
    assert got == {(2, "客戶"), (2, "數量"), (2, "日期"), (2, "狀態"), (3, "客戶")}
    assert any("C 加三位數字" in e["message"] for e in errors)
    assert all("X1" not in e["message"] and "abc" not in e["message"] for e in errors)


def test_validate_rows_single_form_row():
    variables = [Variable(name="客戶", label="客戶編號", pattern="^C\\d{3}$"), Variable(name="備註", required=False)]
    assert validate_rows([{"客戶": "C001"}], variables) == []
    assert validate_rows([{}], variables) == [{"row": 1, "column": "客戶", "message": "「客戶編號」必填"}]
    bad_pattern = [Variable(name="x", pattern="([")]
    assert validate_rows([{"x": "1"}], bad_pattern) == []


def test_read_excel_rows_inside_workspace_only(tmp_path):
    from openpyxl import Workbook

    from webrelay.model import read_excel_rows

    book = Workbook()
    book.active.title = "清單"
    book.active.append(["說明"])
    book.active.append(["客戶", "金額"])
    book.active.append(["C001", 12])
    book.active.append([None, None])
    book.save(tmp_path / "a.xlsx")
    assert read_excel_rows(tmp_path, "a.xlsx", "清單", header_row=2) == [{"客戶": "C001", "金額": "12"}]
    for bad in ("../a.xlsx", "/etc/passwd", "a.csv"):
        with pytest.raises(ValueError):
            read_excel_rows(tmp_path, bad)
    with pytest.raises(ValueError):
        read_excel_rows(tmp_path, "a.xlsx", "不存在")
    with pytest.raises(ValueError):
        read_excel_rows(tmp_path, "missing.xlsx")


def test_number_validation_fullwidth_comma_and_nonfinite():
    from webrelay.engine.util import parse_number

    num_var = [Variable(name="金額", type="number")]
    assert validate_rows([{"金額": "1，200.5"}], num_var) == []
    assert validate_rows([{"金額": "nan"}], num_var)
    assert validate_rows([{"金額": "inf"}], num_var)
    assert parse_number("nan") is None and parse_number("-inf") is None
