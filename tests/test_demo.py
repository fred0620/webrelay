"""示範網站（Flask Blueprint）：頁面、下載、改版畫面 v=2、沒有外部資源、沒有 inline script。用 Flask test client。"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser

import pytest
from flask import Flask
from openpyxl import load_workbook
from webrelay.demo import bp, orders_for


@pytest.fixture()
def client():
    app = Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


class Page(HTMLParser):
    """收集頁面上的元素，檢查 id、外部資源與 inline script。"""

    def __init__(self, html: str):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.inline_script = False
        self._in_script = False
        self.rows = 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "script":
            self._in_script = True
        if tag == "tr":
            self.rows += 1

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_script = True

    def ids(self) -> set[str]:
        return {a["id"] for _, a in self.tags if a.get("id")}

    def by_id(self, element_id: str) -> tuple[str, dict]:
        return next((t, a) for t, a in self.tags if a.get("id") == element_id)


def get(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response


def test_query_page_has_fields_with_contract_ids(client):
    page = Page(get(client, "/demo/query").get_data(as_text=True))
    assert {"customer", "date_from", "date_to", "status", "run"} <= page.ids()
    assert page.by_id("status")[0] == "select"
    assert page.by_id("run")[0] == "button"
    labels = [a.get("for") for t, a in page.tags if t == "label"]
    assert {"customer", "date_from", "date_to", "status"} <= set(labels)


def test_home_redirects_to_query_and_keeps_v2(client):
    assert client.get("/demo/").headers["Location"].endswith("/demo/query")
    assert client.get("/demo/?v=2").headers["Location"].endswith("/demo/query?v=2")


def test_result_page_for_c001_has_about_30_rows_count_and_total(client):
    html = get(client, "/demo/result?customer=C001").get_data(as_text=True)
    page = Page(html)
    assert {"result", "export", "download-xlsx", "back", "count", "sum"} <= page.ids()
    assert page.rows == 31                              # 標題列＋30 列
    rows = orders_for("C001")
    assert len(rows) == 30
    assert "共 <b id=\"count\">30</b> 筆" in html
    assert f"{sum(int(r['金額']) for r in rows):,}" in html
    assert page.by_id("result")[1]["aria-label"] == "結果"


def test_result_page_for_c999_has_no_rows(client):
    html = get(client, "/demo/result?customer=C999").get_data(as_text=True)
    assert Page(html).rows == 1 and 'id="empty"' in html and "共 <b id=\"count\">0</b> 筆" in html


def test_filters_by_date_and_status(client):
    rows = orders_for("C001")
    shipped = [r for r in rows if r["狀態"] == "已出貨" and "2026-11-05" <= r["日期"] <= "2026-11-20"]
    html = get(client, "/demo/result?customer=c001&date_from=2026/11/05&date_to=2026-11-20&status=shipped"
               ).get_data(as_text=True)
    assert f"共 <b id=\"count\">{len(shipped)}</b> 筆" in html
    assert 0 < len(shipped) < 30


def test_data_is_fixed_per_customer():
    assert orders_for("C002") == orders_for("C002")
    assert orders_for("C002") != orders_for("C003")
    assert orders_for("X1") == [] and orders_for("C999") == []


def test_csv_download_has_bom_and_rows(client):
    response = get(client, "/demo/export.csv?customer=C001")
    assert "attachment" in response.headers["Content-Disposition"]
    assert "orders_C001.csv" in response.headers["Content-Disposition"]
    data = response.get_data()
    assert data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert rows[0] == ["訂單", "客戶", "日期", "狀態", "金額"]
    assert len(rows) == 31


def test_csv_download_name_does_not_use_bad_input(client):
    response = get(client, "/demo/export.csv?customer=../../x")
    assert 'filename=orders.csv' in response.headers["Content-Disposition"]


def test_xlsx_download(client):
    response = get(client, "/demo/export.xlsx?customer=C001&status=open")
    sheet = load_workbook(io.BytesIO(response.get_data())).active
    values = list(sheet.values)
    assert values[0] == ("訂單", "客戶", "日期", "狀態", "金額")
    assert all(row[3] == "未出貨" and isinstance(row[4], int) for row in values[1:])


def test_v2_changes_export_id_keeps_text_and_v(client):
    page = Page(get(client, "/demo/result?customer=C001&v=2").get_data(as_text=True))
    assert "export" not in page.ids() and "export-v2" in page.ids()
    html = get(client, "/demo/result?customer=C001&v=2").get_data(as_text=True)
    assert re.search(r'id="export-v2"[^>]*>匯出</button>', html)
    assert 'class="v2"' in html
    # 返回時保留 v=2；查詢頁送出時也帶 v=2
    assert re.search(r'name="v" value="2"', html)
    query = get(client, "/demo/query?v=2").get_data(as_text=True)
    assert 'name="v" value="2"' in query and 'class="v2"' in query
    v1 = get(client, "/demo/query").get_data(as_text=True)
    assert 'name="v"' not in v1


@pytest.mark.parametrize("url", ["/demo/query", "/demo/query?v=2", "/demo/result?customer=C001",
                                 "/demo/result?customer=C001&v=2", "/demo/result?customer=C999"])
def test_no_external_resources_and_no_inline_script(client, url):
    html = get(client, url).get_data(as_text=True)
    page = Page(html)
    assert not page.inline_script
    for tag, attrs in page.tags:
        assert not any(name.startswith("on") for name in attrs), f"{tag} 有 inline 事件"
        assert "style" not in attrs
        for name in ("src", "href", "action"):
            value = attrs.get(name) or ""
            assert not re.match(r"^(https?:)?//", value), f"外部資源：{value}"
            assert not value.startswith("javascript:")
        if tag == "script":
            assert attrs.get("src", "").startswith("/demo/static/")


def test_static_files_and_escaping(client):
    assert "addEventListener" in get(client, "/demo/static/demo.js").get_data(as_text=True)
    assert ".v2" in get(client, "/demo/static/demo.css").get_data(as_text=True)
    html = get(client, '/demo/query?customer=<script>x</script>').get_data(as_text=True)
    assert "<SCRIPT>" not in html and "&lt;SCRIPT&gt;" in html      # 輸入值會被跳脫
