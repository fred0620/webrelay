"""產生靜態測試場（app/webrelay/playground/files/）需要的假下載檔。

所有資料都是假的；訂單演算法與 app/webrelay/playground/js/common.js 完全一致（Park–Miller PRNG）。
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
FILES = ROOT / "app" / "webrelay" / "playground" / "files"

COLUMNS = ["訂單", "客戶", "日期", "狀態", "金額"]
STATUS_PICK = ["未出貨", "已出貨", "已出貨", "已取消"]
FIRST_DAY = date(2026, 11, 1)

REPORT_COLUMNS = ["部門", "項目", "數量", "金額"]
REPORT_ROWS = [
    ["業務一課", "標準訂單", "12", "48000"],
    ["業務二課", "急件訂單", "5", "22500"],
    ["採購部", "備品補貨", "20", "16000"],
    ["資材部", "例行調撥", "8", "9600"],
    ["客服組", "換貨處理", "3", "4500"],
]


def _rng(seed: int):
    s = seed % 2147483647
    if s <= 0:
        s += 2147483646

    def nxt() -> int:
        nonlocal s
        s = (s * 16807) % 2147483647
        return s

    return nxt


def orders_for(customer: str) -> list[dict[str, str]]:
    if customer == "C999" or len(customer) != 4 or not customer.startswith("C") or not customer[1:].isdigit():
        return []
    n = int(customer[1:])
    nxt = _rng(n * 7919 + 17)
    count = 30 if customer == "C001" else 18 + (n % 15)
    rows: list[dict[str, str]] = []
    for i in range(count):
        a, b = nxt(), nxt()
        rows.append({
            "訂單": f"SO{n:03d}{i + 1:03d}",
            "客戶": customer,
            "日期": (FIRST_DAY + timedelta(days=i)).isoformat(),
            "狀態": STATUS_PICK[a % 4],
            "金額": str(50 + (b % 495) * 10),
        })
    return rows


def write_csv(path: Path, columns: list[str], rows: list[list[str]]) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerows(rows)
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))


def write_orders_xlsx(path: Path, rows: list[dict[str, str]]) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "訂單"
    sheet.append(COLUMNS)
    for r in rows:
        sheet.append([r["訂單"], r["客戶"], r["日期"], r["狀態"], int(r["金額"])])
    book.save(path)


def make_pdf(doc_id: str, title: str) -> bytes:
    stream = f"BT\n/F1 14 Tf\n50 720 Td\n({doc_id} - {title}) Tj\nET\n".encode("ascii")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream\nendobj\n"),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def main() -> None:
    FILES.mkdir(parents=True, exist_ok=True)
    for customer in ("C001", "C002", "C003"):
        rows = orders_for(customer)
        write_csv(FILES / f"orders_{customer}.csv", COLUMNS, [[r[c] for c in COLUMNS] for r in rows])
        write_orders_xlsx(FILES / f"orders_{customer}.xlsx", rows)

    default_rows = orders_for("C001")
    write_csv(FILES / "orders_default.csv", COLUMNS, [[r[c] for c in COLUMNS] for r in default_rows])
    write_orders_xlsx(FILES / "orders_default.xlsx", default_rows)

    write_csv(FILES / "report.csv", REPORT_COLUMNS, REPORT_ROWS)

    docs = [
        ("doc-01", "Sample Order Report"),
        ("doc-02", "Monthly Inventory Summary"),
        ("doc-03", "Customer Statement"),
        ("doc-04", "Supplier Delivery Notice"),
        ("doc-05", "Quality Inspection Log"),
        ("doc-06", "Quarterly Reconciliation"),
    ]
    for doc_id, title in docs:
        (FILES / f"{doc_id}.pdf").write_bytes(make_pdf(doc_id, title))


if __name__ == "__main__":
    main()
