"""示範網站：給練習與測試用的「訂單查詢系統」，由本機服務提供 /demo/…（第 7 部分註冊這個 Blueprint）。

兩頁：查詢頁（客戶、日期起、日期迄、狀態、執行）→ 結果頁（約 30 列的表格、共 N 筆、合計、匯出 CSV、下載 xlsx、返回）。
?v=2 是改版後的畫面：匯出按鈕的 id 從 export 改成 export-v2、換了位置，文字一樣是「匯出」，用來練習修復。
v=2 在查詢頁與結果頁之間會保留。

資料是固定的假資料，依客戶編號產生（C001 有 30 筆、C999 沒有資料）。不載入任何外部資源，
JavaScript 與 CSS 放在 demo/static/，頁面沒有 inline script（符合本機服務的 CSP）。
元素 id 和 contracts/fake.py 的 demo_screens 一致：customer、date_from、run、result、export、back。
"""
from __future__ import annotations

import csv
import io
import random
import re
from datetime import date, timedelta

from flask import Blueprint, redirect, render_template, request, send_file, url_for

bp = Blueprint("demo", __name__, url_prefix="/demo", static_folder="static", static_url_path="/static",
               template_folder="templates")

CUSTOMER = re.compile(r"C\d{3}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
EMPTY_CUSTOMER = "C999"
COLUMNS = ["訂單", "客戶", "日期", "狀態", "金額"]
STATUSES = {"open": "未出貨", "shipped": "已出貨", "cancelled": "已取消"}
FIRST_DAY = date(2026, 11, 1)


def orders_for(customer: str) -> list[dict[str, str]]:
    """某客戶的全部假訂單。格式不對或 C999 回空清單；同一個客戶每次都一樣。"""
    if not CUSTOMER.fullmatch(customer or "") or customer == EMPTY_CUSTOMER:
        return []
    number = int(customer[1:])
    rng = random.Random(f"webrelay-demo-{customer}")
    count = 30 if customer == "C001" else 18 + number % 15
    rows = []
    for i in range(count):
        rows.append({
            "訂單": f"SO{number:03d}{i + 1:03d}",
            "客戶": customer,
            "日期": (FIRST_DAY + timedelta(days=i)).isoformat(),
            "狀態": STATUSES[rng.choice(["open", "shipped", "shipped", "cancelled"])],
            "金額": str(rng.randrange(50, 5000, 10)),
        })
    return rows


def _date(raw: str) -> str:
    value = (raw or "").strip().replace("/", "-")
    return value if DATE.fullmatch(value) else ""


def query_args() -> dict[str, str]:
    """從網址取查詢條件，只留看得懂的值。"""
    args = request.args
    status = args.get("status", "all")
    return {
        "customer": (args.get("customer") or "").strip().upper()[:10],
        "date_from": _date(args.get("date_from", "")),
        "date_to": _date(args.get("date_to", "")),
        "status": status if status in STATUSES else "all",
    }


def filtered(q: dict[str, str]) -> list[dict[str, str]]:
    rows = orders_for(q["customer"])
    if q["date_from"]:
        rows = [r for r in rows if r["日期"] >= q["date_from"]]
    if q["date_to"]:
        rows = [r for r in rows if r["日期"] <= q["date_to"]]
    if q["status"] != "all":
        rows = [r for r in rows if r["狀態"] == STATUSES[q["status"]]]
    return rows


def _v2() -> bool:
    return request.args.get("v") == "2"


def _download_name(customer: str, suffix: str) -> str:
    return f"orders_{customer}.{suffix}" if CUSTOMER.fullmatch(customer) else f"orders.{suffix}"


@bp.get("/")
def home():
    return redirect(url_for("demo.query", **({"v": "2"} if _v2() else {})))


@bp.get("/query")
def query():
    q = query_args()
    return render_template("demo/query.html", v2=_v2(), q=q, statuses=STATUSES, title="訂單查詢")


@bp.get("/result")
def result():
    q = query_args()
    rows = filtered(q)
    total = sum(int(r["金額"]) for r in rows)
    return render_template("demo/result.html", v2=_v2(), q=q, rows=rows, columns=COLUMNS, count=len(rows),
                           total=f"{total:,}", status_name=STATUSES.get(q["status"], "全部"), title="查詢結果")


@bp.get("/export.csv")
def export_csv():
    q = query_args()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    writer.writerows([r[c] for c in COLUMNS] for r in filtered(q))
    data = buffer.getvalue().encode("utf-8-sig")   # 有 BOM，Excel 才不會把中文變亂碼
    return send_file(io.BytesIO(data), mimetype="text/csv", as_attachment=True,
                     download_name=_download_name(q["customer"], "csv"))


@bp.get("/export.xlsx")
def export_xlsx():
    from openpyxl import Workbook

    q = query_args()
    book = Workbook()
    sheet = book.active
    sheet.title = "訂單"
    sheet.append(COLUMNS)
    for r in filtered(q):
        sheet.append([r["訂單"], r["客戶"], r["日期"], r["狀態"], int(r["金額"])])
    buffer = io.BytesIO()
    book.save(buffer)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=_download_name(q["customer"], "xlsx"),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
