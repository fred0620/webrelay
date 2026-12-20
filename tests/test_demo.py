"""靜態測試場（app/webrelay/playground/）與 /demo/ 掛載測試。"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser

import pytest
from flask import Flask
from openpyxl import load_workbook

import webrelay.server as server
from webrelay.demo import PLAYGROUND, bp

PAGES = [
    "/demo/",
    "/demo/index.html",
    "/demo/query",
    "/demo/result",
    "/demo/01-query.html",
    "/demo/01-result.html",
    "/demo/02-list.html",
    "/demo/02-detail.html",
    "/demo/03-paged.html",
    "/demo/04-delayed.html",
    "/demo/05-confirm.html",
    "/demo/06-save.html",
    "/demo/07-iframe.html",
    "/demo/07-iframe-inner.html",
    "/demo/08-login.html",
    "/demo/09-keyin.html",
    "/demo/10-source.html",
    "/demo/10-target.html",
    "/demo/11-polling.html",
    "/demo/12-long.html",
    "/demo/13-newtab-list.html",
    "/demo/21-reports.html",
    "/demo/22-form.html",
    "/demo/23-company.html",
    "/demo/24-slow-pages.html",
]


@pytest.fixture()
def client():
    app = Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


class Page(HTMLParser):
    """檢查頁面上的元素：無外部資源、無 inline script、無 inline 事件或樣式。"""

    def __init__(self, html: str):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.inline_script = False
        self._in_script = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "script":
            self._in_script = True

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_script = True

    def ids(self) -> set[str]:
        return {a["id"] for _, a in self.tags if a.get("id")}


def get(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response


@pytest.mark.parametrize("url", PAGES)
def test_all_playground_pages_load_and_respect_csp(client, url):
    html = get(client, url).get_data(as_text=True)
    page = Page(html)
    assert not page.inline_script
    for tag, attrs in page.tags:
        assert not any(name.startswith("on") for name in attrs), f"{url}: {tag} 有 inline 事件"
        assert "style" not in attrs, f"{url}: {tag} 有 inline style"
        for name in ("src", "href", "action"):
            value = attrs.get(name) or ""
            assert not re.match(r"^(https?:)?//", value), f"{url}: 外部資源 {value}"
            assert not value.startswith("/"), f"{url}: 非相對路徑 {value}"
            assert not value.startswith("javascript:")


def test_query_and_result_pages_keep_contract_ids(client):
    query = Page(get(client, "/demo/query").get_data(as_text=True))
    assert {"customer", "date_from", "date_to", "status", "run"} <= query.ids()
    result = Page(get(client, "/demo/result").get_data(as_text=True))
    assert {"result", "back", "count", "sum", "top-actions", "bottom-actions"} <= result.ids()


def test_static_assets_and_files_exist_and_are_valid(client):
    assert "PG" in get(client, "/demo/js/common.js").get_data(as_text=True)
    assert ".v2" in get(client, "/demo/css/site.css").get_data(as_text=True)

    for customer, expected_rows in (("C001", 31), ("C002", 21), ("C003", 22), ("default", 31)):
        csv_resp = get(client, f"/demo/files/orders_{customer}.csv")
        raw = csv_resp.get_data()
        assert raw.startswith(b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        assert rows[0] == ["訂單", "客戶", "日期", "狀態", "金額"]
        assert len(rows) == expected_rows

        xlsx_resp = get(client, f"/demo/files/orders_{customer}.xlsx")
        sheet = load_workbook(io.BytesIO(xlsx_resp.get_data())).active
        values = list(sheet.values)
        assert values[0] == ("訂單", "客戶", "日期", "狀態", "金額")
        assert len(values) == expected_rows
        assert all(isinstance(row[4], int) for row in values[1:])

    report_raw = get(client, "/demo/files/report.csv").get_data()
    assert report_raw.startswith(b"\xef\xbb\xbf")
    assert len(list(csv.reader(io.StringIO(report_raw.decode("utf-8-sig"))))) == 6

    for n in range(1, 6):
        pdf = get(client, f"/demo/files/doc-0{n}.pdf").get_data()
        assert pdf.startswith(b"%PDF-") and f"doc-0{n}".encode("ascii") in pdf


def test_server_allows_same_origin_iframe_only_under_demo():
    app_client = server.app.test_client()
    root = app_client.get("/")
    assert root.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in root.headers["Content-Security-Policy"]

    demo_page = app_client.get("/demo/07-iframe-inner.html")
    assert demo_page.status_code == 200
    assert demo_page.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in demo_page.headers["Content-Security-Policy"]
    assert not (PLAYGROUND.parent / "demo" / "templates").exists()
