"""示範網站（/demo/）：掛載靜態測試場 app/webrelay/playground/（ADR-0002、spec 12.4）。

離線可用、不依賴伺服器動態產生資料，也隨發布包一起打包。
/demo/query 與 /demo/result 保留給既有範例與設定相容，對應情境 1 的查詢頁與結果頁。
"""
from __future__ import annotations

from pathlib import Path

from flask import Blueprint, send_from_directory

PLAYGROUND = Path(__file__).resolve().parent.parent / "playground"

bp = Blueprint("demo", __name__, url_prefix="/demo")


@bp.get("/")
def home():
    return send_from_directory(PLAYGROUND, "index.html")


@bp.get("/query")
def query():
    return send_from_directory(PLAYGROUND, "01-query.html")


@bp.get("/result")
def result():
    return send_from_directory(PLAYGROUND, "01-result.html")


@bp.get("/<path:filename>")
def asset(filename: str):
    return send_from_directory(PLAYGROUND, filename)
