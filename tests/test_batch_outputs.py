"""v0.5.0 PR 4：Level 0／Level 1 樣板輸出、防公式注入與結果.xlsx。"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import zipfile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart
from openpyxl.styles import Font

from webrelay.contracts.batch import BatchFlow, FieldSpec, ItemResult, ItemsSpec, OutputSpec, TableOutputSpec
from webrelay.contracts.errors import UserError
from webrelay.outputs.batch import write_batch_table, write_result_workbook


def _make_flow(template: str | None = None, columns=None) -> BatchFlow:
    return BatchFlow(
        webrelay=1,
        id="k3v9q2m7x4pd",
        items=ItemsSpec(
            from_kind="list",
            fields={
                "代碼": FieldSpec(css="", type="text"),
                "金額": FieldSpec(css="", type="number"),
                "日期": FieldSpec(css="", type="date"),
                "備註": FieldSpec(css="", type="text"),
            },
            key=["代碼"],
        ),
        output=OutputSpec(
            table=TableOutputSpec(file="報表_{日期}.xlsx", columns=columns or ["代碼", "金額", "日期", "備註"], template=template)
        ),
    )


def test_level0_typed_cells_formula_safety_and_leading_zeros(tmp_path):
    flow = _make_flow()
    rows = [
        {"代碼": "00123", "金額": 1250, "日期": date(2026, 12, 1), "備註": "=1+1"},
        {"代碼": "00124", "金額": 890.5, "日期": date(2026, 12, 2), "備註": "+cmd|calc"},
    ]
    out_path, warns = write_batch_table(rows, flow, tmp_path / "out", now=datetime(2026, 12, 19, 10, 0, 0))
    assert warns == []
    assert out_path.name == "報表_20261219.xlsx"
    wb = load_workbook(out_path)
    ws = wb.active
    assert ws["A2"].value == "00123" and ws["A2"].data_type == "s" and ws["A2"].number_format == "@"
    assert ws["B2"].value == 1250
    assert ws["D2"].value == "=1+1" and ws["D2"].data_type == "s" and ws["D2"].number_format == "@"
    assert ws["D3"].data_type == "s"
    wb.close()

    # 第二次寫同名檔會加 (2)，不覆蓋
    out2, _ = write_batch_table(rows, flow, tmp_path / "out", now=datetime(2026, 12, 19, 10, 0, 0))
    assert out2.name == "報表_20261219 (2).xlsx"


def test_level1_template_copies_styles_and_warns_unmatched(tmp_path):
    flow_dir = tmp_path / "flow"
    files = flow_dir / "files"
    files.mkdir(parents=True)
    tmpl = files / "tmpl.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["代碼", "金額", "多餘欄"])
    ws["A2"].font = Font(color="003366", italic=True)
    ws["B2"].number_format = "#,##0.00"
    wb.save(tmpl)
    wb.close()

    flow = _make_flow(template="files/tmpl.xlsx", columns={"代碼": "代碼", "金額": "金額"})
    out_path, warns = write_batch_table(
        [{"代碼": "00123", "金額": 1200}, {"代碼": "00124", "金額": 500}],
        flow,
        tmp_path / "out",
        flow_dir=flow_dir,
        now=datetime(2026, 12, 19),
    )
    assert any("多餘欄" in w for w in warns)
    # 原始樣板不被修改
    orig_wb = load_workbook(tmpl)
    assert orig_wb.active["A2"].value is None
    orig_wb.close()

    out_wb = load_workbook(out_path)
    ows = out_wb.active
    assert ows["A2"].value == "00123" and ows["A2"].font.italic is True
    assert ows["A3"].value == "00124" and ows["A3"].font.italic is True
    assert ows["B3"].number_format == "#,##0.00"
    out_wb.close()

    # 若第 2 列寫入文字（例如資料異常空白/文字），第 3 列仍需保留樣板原本的數值格式
    out_path2, _ = write_batch_table(
        [{"代碼": "00123", "金額": "無法解析"}, {"代碼": "00124", "金額": 500}],
        flow,
        tmp_path / "out",
        flow_dir=flow_dir,
        now=datetime(2026, 12, 19),
    )
    out_wb2 = load_workbook(out_path2)
    assert out_wb2.active["B2"].number_format == "@"
    assert out_wb2.active["B3"].number_format == "#,##0.00"
    out_wb2.close()


def test_level1_template_rejections(tmp_path):
    flow_dir = tmp_path / "flow"
    files = flow_dir / "files"
    files.mkdir(parents=True)

    # 1. 標題列下方已有資料
    dirty = files / "dirty.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["代碼"])
    ws.append(["EXISTING"])
    wb.save(dirty)
    wb.close()
    with pytest.raises(UserError, match="已有資料|已經有資料"):
        write_batch_table([], _make_flow("files/dirty.xlsx"), tmp_path / "out", flow_dir=flow_dir)

    # 2. 含圖表
    charted = files / "chart.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["代碼"])
    ch = BarChart()
    ws.add_chart(ch, "D2")
    wb.save(charted)
    wb.close()
    with pytest.raises(UserError, match="圖表"):
        write_batch_table([], _make_flow("files/chart.xlsx"), tmp_path / "out", flow_dir=flow_dir)

    # 3. 含圖片、樞紐分析表與巨集（直接寫入 ZIP 成員，不需依賴 Pillow）
    base_xlsx = files / "base.xlsx"
    wb = Workbook()
    wb.active.append(["代碼"])
    wb.save(base_xlsx)
    wb.close()

    def _inject_member(out_name: str, member: str, payload: bytes) -> Path:
        dest = files / out_name
        with zipfile.ZipFile(base_xlsx, "r") as zin, zipfile.ZipFile(dest, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr(member, payload)
        return dest

    _inject_member("img.xlsx", "xl/media/image1.png", b"\x89PNG")
    with pytest.raises(UserError, match="圖片"):
        write_batch_table([], _make_flow("files/img.xlsx"), tmp_path / "out", flow_dir=flow_dir)

    _inject_member("pivot.xlsx", "xl/pivotTables/pivotTable1.xml", b"<pivotTableDefinition/>")
    with pytest.raises(UserError, match="樞紐分析表"):
        write_batch_table([], _make_flow("files/pivot.xlsx"), tmp_path / "out", flow_dir=flow_dir)

    _inject_member("macro_in_xlsx.xlsx", "xl/vbaProject.bin", b"vba")
    with pytest.raises(UserError, match="巨集"):
        write_batch_table([], _make_flow("files/macro_in_xlsx.xlsx"), tmp_path / "out", flow_dir=flow_dir)

    # 4. 非 .xlsx（例如 .xlsm）
    xlsm = files / "macro.xlsm"
    xlsm.write_bytes(b"fake")
    with pytest.raises(UserError, match="\\.xlsx"):
        write_batch_table([], _make_flow("files/macro.xlsm"), tmp_path / "out", flow_dir=flow_dir)

    # 5. 路徑越界
    with pytest.raises(UserError, match="相對路徑|跳出"):
        write_batch_table([], _make_flow("../evil.xlsx"), tmp_path / "out", flow_dir=flow_dir)


def test_result_workbook_with_flagged_originals(tmp_path):
    results = [
        ItemResult(index=0, key="00123", key_values=["00123"], status="ok", files=["a.pdf"], notes=["內容沒有變"]),
        ItemResult(index=1, key="00124", key_values=["00124"], status="failed", reason="HTTP 500", flagged={"金額": "N/A", "備註": ""}),
        ItemResult(index=2, key="00125", key_values=["00125"], status="undecided", reason="無法判斷"),
    ]
    path = write_result_workbook(results, ["代碼"], tmp_path / "out")
    assert path.name == "結果.xlsx"
    wb = load_workbook(path)
    ws = wb.active
    assert ws["A2"].value == "00123" and ws["B2"].value == "成功"
    assert ws["F3"].value == "金額=N/A；備註=（空白）"
    assert ws["B4"].value == "無法判斷"
    wb.close()
