"""示範網站（/demo/）：掛載靜態測試場 app/webrelay/playground/（ADR-0002、spec 12.4）。

離線可用、不依賴伺服器動態產生資料，也隨發布包一起打包。
/demo/query 與 /demo/result 保留給既有範例與設定相容，對應情境 1 的查詢頁與結果頁。
"""
from __future__ import annotations

from pathlib import Path

import threading

from flask import Blueprint, Response, jsonify, request, send_from_directory

PLAYGROUND = Path(__file__).resolve().parent.parent / "playground"

bp = Blueprint("demo", __name__, url_prefix="/demo")
_flaky_lock = threading.Lock()
_flaky_counts: dict[str, int] = {}


@bp.get("/")
def home():
    return send_from_directory(PLAYGROUND, "index.html")


@bp.get("/query")
def query():
    return send_from_directory(PLAYGROUND, "01-query.html")


@bp.get("/result")
def result():
    return send_from_directory(PLAYGROUND, "01-result.html")


@bp.post("/api/flaky-429-reset")
def flaky_429_reset():
    with _flaky_lock:
        _flaky_counts.clear()
    return jsonify({"ok": True})


@bp.get("/api/flaky-429/<item_id>")
def flaky_429(item_id: str):
    """本機測試專用：前 fails 次回傳 HTTP 429＋Retry-After，之後回傳示範 PDF。"""
    try:
        fails = max(0, min(5, int(request.args.get("fails", "2"))))
    except ValueError:
        fails = 2
    try:
        retry_after = max(0, min(5, int(request.args.get("retry_after", "1"))))
    except ValueError:
        retry_after = 1
    with _flaky_lock:
        seen = _flaky_counts.get(item_id, 0) + 1
        _flaky_counts[item_id] = seen
    if seen <= fails:
        return Response("Too Many Requests", status=429, headers={"Retry-After": str(retry_after)})
    pdf = (PLAYGROUND / "files" / "doc-01.pdf").read_bytes()
    return Response(pdf, status=200, mimetype="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="flaky-ok.pdf"'})


@bp.get("/<path:filename>")
def asset(filename: str):
    return send_from_directory(PLAYGROUND, filename)
