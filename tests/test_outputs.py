"""第 6b 部分：寫新的 xlsx（檔名、內容、型別、公式注入防護）。"""
import logging
import zipfile
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest
from webrelay.contracts.driver import Table
from webrelay.contracts.model import Output
from webrelay.contracts.ports import ExcelOutput
from webrelay.outputs import ExcelWriter, _values, make_output, xlsx

NOW = datetime(2026, 12, 16, 9, 5, 7)  # noqa: DTZ001


def writer() -> ExcelWriter:
    return ExcelWriter(clock=lambda: NOW)


def read_back(path: Path):
    wb = openpyxl.load_workbook(path)
    return wb, wb.worksheets[0]


def test_make_output_implements_protocol():
    out = make_output()
    for name in ("write_new", "open_workbooks", "plan_clear", "write_open"):
        assert callable(getattr(out, name))
    _: ExcelOutput = out      # 型別上相容


# ---------- 數字轉換 ----------

@pytest.mark.parametrize("text, expected", [
    ("1234", 1234),
    ("1,234", 1234),
    ("1,234.50", 1234.5),
    ("-12", -12),
    ("+7", 7),
    ("1.234-", -1.234),            # SAP 尾端負號
    ("12,345,678-", -12345678),
    (" 3.5 ", 3.5),
    ("0", 0),
    ("0.25", 0.25),
    (".5", 0.5),
])
def test_parse_number_accepts(text, expected):
    assert _values.parse_number(text) == expected


@pytest.mark.parametrize("text", [
    "", "abc", "1,23", "12a", "-1-", "00123", "1.2.3", "1e5", "-", ",", "1234567890123456",
])
def test_parse_number_rejects(text):
    assert _values.parse_number(text) is None


def test_numeric_columns_written_as_numbers_and_text_columns_as_text(tmp_path):
    table = Table(columns=["訂單", "金額", "數量", "料號", "備註"],
                  rows=[["A01", "1,234.50", "3", "000123", "ok"],
                        ["A02", "99.9-", "-4", "000124", ""],
                        ["A03", "", "10", "000125", "1"]])
    path = writer().write_new(table, Output(filename="t"), tmp_path, {})
    _, ws = read_back(path)
    assert [c.value for c in ws[2]] == ["A01", 1234.5, 3, "000123", "ok"]
    assert ws["B3"].value == -99.9 and ws["C3"].value == -4
    assert ws["B4"].value is None                    # 空白維持空白，不影響整欄是數字
    assert ws["B2"].data_type == "n" and ws["B2"].number_format == "#,##0.00"
    assert ws["D2"].data_type == "s" and ws["D2"].number_format == "@"   # 開頭是 0 的代碼保留文字
    assert ws["E3"].value is None and ws["E4"].value == "1"              # 混合的欄整欄是文字
    assert ws["E4"].data_type == "s"


# ---------- 公式注入與控制字元 ----------

def test_formula_like_text_is_never_a_formula(tmp_path):
    bad = ["=1+1", "+cmd|' /C calc'!A0", "-2+3", "@SUM(A1)", "=HYPERLINK(\"http://x\")"]
    table = Table(columns=["值"], rows=[[v] for v in bad])
    path = writer().write_new(table, Output(filename="f"), tmp_path, {})
    _, ws = read_back(path)
    for i, v in enumerate(bad, start=2):
        cell = ws.cell(row=i, column=1)
        assert cell.value == v
        assert cell.data_type == "s"
        assert cell.number_format == "@"
    with zipfile.ZipFile(path) as z:
        sheet_xml = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet_xml and "<f " not in sheet_xml


def test_control_characters_removed_but_newline_kept(tmp_path):
    table = Table(columns=["名\x07稱"], rows=[["a\x00b\x1bc"], ["第一行\n第二行"]])
    path = writer().write_new(table, Output(filename="c"), tmp_path, {})
    _, ws = read_back(path)
    assert ws["A1"].value == "名稱"
    assert ws["A2"].value == "abc"
    assert ws["A3"].value == "第一行\n第二行"


# ---------- 版面 ----------

def test_header_bold_frozen_and_widths(tmp_path):
    table = Table(columns=["客戶", "說明"], rows=[["C001", "x" * 200], ["C002", "短"]])
    path = writer().write_new(table, Output(filename="h"), tmp_path, {})
    _, ws = read_back(path)
    assert ws["A1"].font.b is True and ws["A2"].font.b is not True
    assert ws.freeze_panes == "A2"
    assert ws.column_dimensions["B"].width == 60           # 上限
    assert 8 <= ws.column_dimensions["A"].width < 20


def test_wide_characters_count_double_for_width(tmp_path):
    table = Table(columns=["A", "B"], rows=[["一二三四五六七八九十", "abcdefghij"]])
    path = writer().write_new(table, Output(filename="w"), tmp_path, {})
    _, ws = read_back(path)
    assert ws.column_dimensions["A"].width > ws.column_dimensions["B"].width


def test_no_header_row_when_header_false(tmp_path):
    table = Table(columns=["客戶"], rows=[["C001"], ["C002"]])
    path = writer().write_new(table, Output(filename="n", header=False), tmp_path, {})
    _, ws = read_back(path)
    assert [r[0].value for r in ws.iter_rows()] == ["C001", "C002"]
    assert ws.freeze_panes is None


def test_ragged_rows_are_padded(tmp_path):
    table = Table(columns=["a", "b", "c"], rows=[["1"], ["2", "x", "y", "extra"]])
    path = writer().write_new(table, Output(filename="r"), tmp_path, {})
    _, ws = read_back(path)
    assert ws.max_column == 4
    assert ws["A2"].value == 1 and ws["B2"].value is None
    assert ws["D3"].value == "extra" and ws["D1"].value is None


@pytest.mark.parametrize("given, expected", [
    (None, "Data"),
    ("訂單", "訂單"),
    ("a[b]:c*d?e/f\\g", "abcdefg"),
    ("x" * 40, "x" * 31),
    ("'quoted'", "quoted"),
    ("[]", "Data"),
    ("History", "History_"),
])
def test_sheet_name_cleaned(given, expected):
    assert xlsx.safe_sheet_name(given) == expected


def test_sheet_name_used_in_file(tmp_path):
    path = writer().write_new(Table(["a"], [["1"]]), Output(filename="s", sheet="結果/清單"), tmp_path, {})
    wb, _ = read_back(path)
    assert wb.sheetnames == ["結果清單"]


# ---------- 檔名 ----------

def test_filename_expands_variables_date_and_time(tmp_path):
    path = writer().write_new(Table(["a"], [["1"]]), Output(filename="訂單_{客戶}_{date}_{time}"),
                              tmp_path, {"客戶": "C001"})
    assert path.name == "訂單_C001_20261216_090507.xlsx"
    assert path.parent == tmp_path.resolve()


def test_unknown_placeholder_kept_literally():
    assert xlsx.expand_name("a_{不存在}_{date}", {}, NOW) == "a_{不存在}_20261216"


def test_variable_overrides_builtin_name():
    assert xlsx.expand_name("{date}", {"date": "自訂"}, NOW) == "自訂"


@pytest.mark.parametrize("name, expected", [
    ("報表", "報表.xlsx"),
    ("報表.xlsx", "報表.xlsx"),
    ("報表.XLSX", "報表.xlsx"),
    ("報表.csv", "報表.csv.xlsx"),
    ('a<b>c:d"e|f?g*h', "a_b_c_d_e_f_g_h.xlsx"),
    ("tab\there", "tab_here.xlsx"),
    ("CON", "_CON.xlsx"),
    ("nul.xlsx", "_nul.xlsx"),
    ("com1.report", "_com1.report.xlsx"),
    ("LPT9", "_LPT9.xlsx"),
    ("COM10", "COM10.xlsx"),
    ("   ", "output.xlsx"),
    ("..", "output.xlsx"),
    ("name. . ", "name.xlsx"),
])
def test_safe_filename(name, expected):
    assert xlsx.safe_filename(name) == expected


def test_filename_length_limited():
    name = xlsx.safe_filename("長" * 500)
    assert name.endswith(".xlsx") and len(name) == xlsx.MAX_STEM + 5


@pytest.mark.parametrize("template, variables", [
    ("../../evil", {}),
    ("..\\..\\evil", {}),
    ("/etc/passwd", {}),
    ("C:\\Windows\\x", {}),
    ("{客戶}", {"客戶": "../../outside"}),
])
def test_path_escape_is_blocked(tmp_path, template, variables):
    folder = tmp_path / "output"
    path = writer().write_new(Table(["a"], [["1"]]), Output(filename=template), folder, variables)
    assert path.parent == folder.resolve()
    assert list(tmp_path.iterdir()) == [folder]
    assert "/" not in path.name and "\\" not in path.name


def test_same_name_gets_numbered_copies(tmp_path):
    w = writer()
    out = Output(filename="訂單_{date}")
    paths = [w.write_new(Table(["a"], [[str(i)]]), out, tmp_path, {}) for i in range(3)]
    assert [p.name for p in paths] == ["訂單_20261216.xlsx", "訂單_20261216 (2).xlsx",
                                       "訂單_20261216 (3).xlsx"]
    assert read_back(paths[0])[1]["A2"].value == 0         # 第一個檔沒被覆蓋
    assert read_back(paths[2])[1]["A2"].value == 2


def test_unique_path_rejects_escape(tmp_path):
    with pytest.raises(ValueError):
        xlsx.unique_path(tmp_path, "../x.xlsx")


def test_empty_table_still_writes_header(tmp_path):
    path = writer().write_new(Table(["a", "b"], []), Output(filename="e"), tmp_path, {})
    _, ws = read_back(path)
    assert [c.value for c in ws[1]] == ["a", "b"] and ws.max_row == 1


def test_log_has_counts_not_names_or_values(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="webrelay")
    writer().write_new(Table(["機密欄"], [["機密值"], ["x"]]), Output(filename="機密檔名_{客戶}"),
                       tmp_path, {"客戶": "C999"})
    text = caplog.text
    assert "rows=2" in text and "cols=1" in text
    for secret in ("機密", "C999", ".xlsx"):
        assert secret not in text
