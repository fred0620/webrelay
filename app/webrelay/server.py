"""本機網頁工具的後端。只綁定 127.0.0.1，資料不會離開這台電腦。

已經內建、新增功能時要維持的：
- 只接受 Host 為本機的請求（擋 DNS rebinding），/api/ 擋跨站請求（擋 CSRF）。
- 回應加安全標頭；錯誤只回一般訊息，細節寫進 workspace/logs。
- 頁面全部關閉後自動結束（頁面保持一條 /api/live 連線，瀏覽器關掉時連線會斷）；
  已經開著時再啟動，只開啟原本的頁面。
新增 API 時放在「功能」區塊，使用者資料只寫到 paths 定義的位置。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server

from . import __version__, logs, paths
from .logs import clean as log_text
from .logs import log
from .contracts.errors import UserError

WEB = Path(__file__).resolve().parent / "web"
MAX_CLIENTS = 50
PORT_RANGE = 20
CLOSE_GRACE_SECONDS = 8          # 容許重新整理頁面，不會誤關
LIVE_PING_SECONDS = 5            # 頁面連線的保持訊號間隔；瀏覽器關掉後最晚這麼久會發現
CLIENT_TIMEOUT_SECONDS = 180     # 沒有保持連線、只靠 heartbeat 的頁面，多久沒消息就當作已關閉
NO_CLIENT_TIMEOUT_SECONDS = 600  # 啟動後一直沒有開啟頁面
WATCH_SECONDS = 2
SLEEP_GAP_SECONDS = 30           # 檢查間隔突然變長，代表電腦剛從睡眠醒來

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
HOME_ID = hashlib.sha256(str(paths.HOME).encode("utf-8")).hexdigest()[:16]  # 不把完整路徑（含使用者名稱）傳出去

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024


def _register_demo() -> None:
    """示範網站（/demo）：沒有 SAP 或真的網頁系統時也能練習建立與執行。受同樣的 Host 檢查與 CSP 保護。"""
    from .demo import bp as demo_bp
    app.register_blueprint(demo_bp)


_register_demo()

_clients: dict[str, float] = {}
_live: dict[str, int] = {}        # 保持連線中的頁面 → 連線數
_clients_lock = threading.Lock()
_jobs: dict[str, dict] = {}       # 背景工作；有未完成的工作時不會自動結束


class Missing(Exception):
    """找不到使用者要的東西，訊息會直接顯示在頁面上。"""


def _error(message: str, code: int = 400):
    return jsonify({"error": message}), code


def _json_body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise UserError("請求內容格式不正確")
    return body


# ---------- 安全 ----------

def _is_local(netloc: str) -> bool:
    host = netloc.rsplit(":", 1)[0] if not netloc.endswith("]") else netloc
    return host.lower() in LOCAL_HOSTS


@app.before_request
def _guard():
    """本機服務也會被瀏覽器裡其他網站呼叫，這裡擋掉非本工具頁面發出的請求。"""
    if not _is_local(request.host):
        log.warning("拒絕請求：Host 不是本機 host=%s path=%s", log_text(request.host), log_text(request.path))
        return _error("只接受本機連線", 403)
    if not request.path.startswith("/api/"):
        return None
    site = request.headers.get("Sec-Fetch-Site")
    if site and site not in ("same-origin", "none"):
        log.warning("拒絕請求：跨站呼叫 site=%s path=%s", log_text(site), log_text(request.path))
        return _error("只接受本工具頁面發出的請求", 403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin is not None and origin.split("://", 1)[-1] != request.host:
            log.warning("拒絕請求：來源不符 origin=%s path=%s", log_text(origin), log_text(request.path))
            return _error("只接受本工具頁面發出的請求", 403)
    return None


@app.after_request
def _headers(response):
    demo = request.path.startswith("/demo/")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if demo else "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if response.mimetype == "text/html":
        response.headers["Content-Security-Policy"] = (
            CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'") if demo else CSP
        )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"  # 資料不留在瀏覽器快取
    return response


@app.errorhandler(Missing)
def _missing(exc):
    return _error(str(exc), 404)


@app.errorhandler(UserError)
def _user_error(exc):
    """只有 UserError 的訊息會回給前端與寫進日誌（訊息本來就是給人看的白話，不含資料）。"""
    log.info("輸入不正確 path=%s：%s", log_text(request.path), log_text(exc, 300))
    return _error(str(exc))


@app.errorhandler(ValueError)
def _bad_value(exc):
    """其他 ValueError（例如套件丟的）可能帶著輸入內容或路徑：只記種類、回一般訊息。"""
    log.info("輸入不正確 path=%s err=%s", log_text(request.path), type(exc).__name__)
    return _error("輸入的內容不正確")


@app.errorhandler(HTTPException)
def _http_error(exc):
    messages = {404: "找不到這個頁面", 405: "不支援這個操作", 413: "檔案太大，請分批加入"}
    return _error(messages.get(exc.code, "請求無法處理"), exc.code or 400)


@app.errorhandler(Exception)
def _unexpected(exc):
    """其他錯誤只回一般訊息，細節（含程式位置）只寫進本機日誌。"""
    log.error("處理請求時發生錯誤 path=%s", log_text(request.path), exc_info=exc)
    return _error("處理時發生錯誤，詳細內容已記錄在 workspace/logs", 500)


# ---------- 頁面與說明文件 ----------

@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/web/<path:name>")
def web_file(name):
    return send_from_directory(WEB, name)


@app.get("/manual")
def manual():
    return redirect(f"/docs/{paths.MANUAL.name}")


@app.get("/docs/<name>")
def guide(name):
    """使用手冊與換版說明。只開放固定的檔案，文件之間用相對連結互通。"""
    if name not in paths.GUIDES or not (paths.APP / name).exists():
        raise Missing("找不到這份說明")
    return send_from_directory(paths.APP, name)


@app.get("/api/ping")
def ping():
    """給第二次啟動判斷「工具是否已經開著」。"""
    return jsonify({"app": "webrelay", "home": HOME_ID})


@app.get("/api/status")
def status():
    return jsonify({"version": __version__})


@app.post("/api/heartbeat")
def heartbeat():
    client = request.args.get("client", "")
    if not re.fullmatch(r"[\w\-]{1,64}", client):
        raise UserError("連線代號不正確")
    with _clients_lock:
        if client not in _clients and len(_clients) >= MAX_CLIENTS:
            return _error("開啟的頁面太多，請關閉一些分頁", 429)
        _clients[client] = time.time()
    return jsonify({"ok": True})


@app.get("/api/live")
def live():
    """頁面開著時保持一條連線（Server-Sent Events）。

    瀏覽器整個關掉、當掉或直接結束時，頁面來不及通知 /api/bye，但這條連線一定會斷：
    下一次送保持訊號時寫入失敗，就知道這個頁面已經不在了。背景分頁的計時器會被瀏覽器放慢，
    連線不會，所以不靠 heartbeat 判斷。"""
    client = request.args.get("client", "")
    if not re.fullmatch(r"[\w\-]{1,64}", client):
        raise UserError("連線代號不正確")
    with _clients_lock:
        if client not in _clients and len(_clients) >= MAX_CLIENTS:
            return _error("開啟的頁面太多，請關閉一些分頁", 429)
        _clients[client] = time.time()
        _live[client] = _live.get(client, 0) + 1

    def stream():
        try:
            yield "retry: 3000\n\n"
            while True:
                time.sleep(LIVE_PING_SECONDS)
                yield ": ping\n\n"
                with _clients_lock:
                    _clients[client] = time.time()
        finally:  # 連線斷了（頁面關閉、瀏覽器結束）
            with _clients_lock:
                if client in _live:
                    _live[client] -= 1
                    if _live[client] <= 0:
                        del _live[client]
                        _clients.pop(client, None)

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/bye")
def bye():
    with _clients_lock:
        _clients.pop(request.args.get("client", ""), None)
    return jsonify({"ok": True})


# ---------- 功能：在這裡加上這個工具自己的 API ----------
# 介面見 docs/contracts.md 第 6 節。各部分由 configure() 接上（啟動時用真的，測試時可換成假的）。

SESSION_EVENT_PING_SECONDS = 15
RUN_ID = re.compile(r"[\w-]{1,100}")
SHOT_NAME = re.compile(r"[\w-]{1,80}\.png")


class Services:
    store = None      # contracts.ports.FlowStore
    engine = None     # contracts.ports.Engine
    hub = None        # webrelay.hub.Hub
    derive = None     # 模組：form_spec、chart_spec、parse_paste
    folders = None    # webrelay.model.folders.FlowFolderStore
    history = None    # webrelay.model.folders.HistoryStore


services = Services()


def _browser_call(operation):
    from .contracts.driver import DriverError

    if not getattr(services.engine, "browser_call", None) or getattr(services.engine, "_host", None) is None:
        return _error("瀏覽器服務尚未啟動", 503)
    try:
        return jsonify(services.engine.browser_call(operation))
    except RuntimeError:
        return _error("請先完成或停止目前的流程", 409)
    except DriverError as exc:
        return _error(str(exc))
    except Exception:
        return _error("瀏覽器操作失敗，請重新連線或確認資料夾權限")


@app.route("/api/settings", methods=["GET", "PUT"])
def browser_settings():
    if request.method == "PUT":
        data = _json_body()
        return _browser_call(lambda host: host.configure(data))
    return _browser_call(lambda host: host.settings())


@app.post("/api/browser/connect")
def browser_connect():
    consent = _json_body().get("consent") is True

    def connect(host):
        host.connect(consent)
        return host.settings()
    return _browser_call(connect)


@app.get("/api/tabs")
def browser_tabs():
    return _browser_call(lambda host: host.list_tabs())


@app.post("/api/browser/clear")
def browser_clear():
    if _json_body().get("confirm") is not True:
        return _error("請先確認要清除專用視窗的登入紀錄")
    return _browser_call(lambda host: host.clear())


@app.post("/api/browser/cookies/inspect")
def inspect_login():
    from .drivers.login_import import LIMIT

    if request.mimetype == "application/octet-stream":
        if request.content_length is None or request.content_length > LIMIT:
            return _error("檔案不可超過 5 MB", 413)
        raw = request.stream.read(LIMIT + 1)
        return _browser_call(lambda host: host.login_import.inspect(host, raw))
    body = _json_body()
    if body.get("cancel") is True:
        return _browser_call(lambda host: host.login_import.cancel(body.get("token")))
    if body.get("source") != "browser" or body.get("consent") is not True:
        return _error("請確認只帶入自己的登入資料")
    return _browser_call(lambda host: host.login_import.inspect(host))


@app.post("/api/browser/cookies/import")
def import_login():
    data = _json_body()
    return _browser_call(lambda host: host.login_import.apply(host, data.get("token"), data.get("hosts")))


def configure(store, engine, hub, derive, *, folders=None, history=None) -> None:
    services.store, services.engine, services.hub, services.derive = store, engine, hub, derive
    services.folders, services.history = folders, history


def _need(name: str):
    value = getattr(services, name)
    if value is None:
        raise Missing("工具還在啟動，請稍後再試")
    return value


def _flow_summary(flow) -> dict:
    store = _need("store")
    runs = store.runs(flow.id, limit=1)
    last = runs[0] if runs else None
    return {"id": flow.id, "name": flow.name, "kind": "legacy", "system": flow.system, "steps": _count_steps(flow.steps),
            "updated_at": flow.updated_at, "updated_by": flow.updated_by,
            "last_run": {"status": last.status, "ended_at": last.ended_at or last.started_at} if last else None}


def _count_steps(steps) -> int:
    return sum(1 + _count_steps(s.steps) for s in steps)


def _get_flow(flow_id: str):
    if not re.fullmatch(r"[a-z0-9-]{1,64}", flow_id):
        raise Missing("找不到這個流程")
    try:
        return _need("store").get_flow(flow_id)
    except KeyError:
        raise Missing("找不到這個流程") from None


@app.get("/api/flows")
def flows():
    store = _need("store")
    items = sorted(store.list_flows(), key=lambda f: f.updated_at or "", reverse=True)
    out = [_flow_summary(f) for f in items]
    if services.folders is not None:
        for entry in services.folders.scan():
            runs = store.runs(entry.id, limit=1)
            last = runs[0] if runs else None
            last_info = {"status": last.status, "ended_at": last.ended_at or last.started_at} if last else None
            out.append(entry.to_summary(last_run=last_info))
    return jsonify(out)


@app.get("/api/flows/<flow_id>")
def flow_detail(flow_id):
    flow = _get_flow(flow_id)
    derive = _need("derive")
    dictionary = _need("store").dictionary()
    return jsonify({"flow": flow.to_dict(), "form": derive.form_spec(flow).to_dict(),
                    "chart": derive.chart_spec(flow, dictionary).to_dict()})


@app.put("/api/flows/<flow_id>")
def flow_update(flow_id):
    from .contracts.model import Flow

    if services.hub is not None and services.hub.session() is not None:
        return _error("有流程正在進行，請先停止再修改", 409)
    existing = _get_flow(flow_id)
    body = _json_body()
    if not body.get("id"):
        body["id"] = existing.id
    elif body.get("id") != existing.id:
        return jsonify({"error": "流程代號不能修改", "problems": [{"step": None, "message": "流程代號不能修改"}]}), 400
    try:
        flow = Flow.from_dict(body)
    except (ValueError, TypeError):
        return jsonify({"error": "流程資料格式不正確", "problems": [{"step": None, "message": "流程資料格式不正確"}]}), 400
    if not flow.updated_by:
        flow.updated_by = existing.updated_by
    store = _need("store")
    derive = _need("derive")
    dictionary = store.dictionary()
    validator = getattr(derive, "validate_problems", None)
    if validator is None:
        from .model.validate import validate_problems as validator
    problems = validator(flow, dictionary)
    if problems:
        return jsonify({"error": "；".join(p["message"] for p in problems), "problems": problems}), 400
    try:
        saved = store.save_flow(flow)
    except UserError as exc:
        return jsonify({"error": str(exc), "problems": [{"step": None, "message": str(exc)}]}), 400
    except ValueError:
        return jsonify({"error": "流程資料不正確", "problems": [{"step": None, "message": "流程資料不正確"}]}), 400
    log.info("更新流程 %s", log_text(saved.id))
    return jsonify({"flow": saved.to_dict(), "form": derive.form_spec(saved).to_dict(),
                    "chart": derive.chart_spec(saved, dictionary).to_dict()})


@app.delete("/api/flows/<flow_id>")
def flow_delete(flow_id):
    flow = _get_flow(flow_id)
    _need("store").delete_flow(flow.id)
    log.info("刪除流程 %s", log_text(flow.id))
    return jsonify({"ok": True})


@app.post("/api/flows/<flow_id>/parse")
def flow_parse(flow_id):
    flow = _get_flow(flow_id)
    text = str(_json_body().get("text", ""))
    if len(text) > 5_000_000:
        raise UserError("貼上的內容太大")
    form = _need("derive").form_spec(flow)
    columns = (form.paste or {}).get("columns") or [f["name"] for f in form.fields] or None
    result = _need("derive").parse_paste(text, columns=columns, variables=flow.variables)
    log.info("解析貼上 rows=%d errors=%d", len(result.get("rows", [])), len(result.get("errors", [])))
    return jsonify(result)


# ---------- v0.5.0 資料夾流程 API ----------

def _need_folders():
    return _need("folders")


def _get_folder_flow(flow_id: str):
    if not re.fullmatch(r"[a-z0-9_-]{1,64}", flow_id or ""):
        raise Missing("找不到這個流程")
    try:
        return _need_folders().get(flow_id)
    except KeyError:
        raise Missing("找不到這個流程") from None


def _require_idle():
    if services.hub is not None and services.hub.session() is not None:
        return _error("有流程正在進行，請先停止再修改", 409)
    return None


@app.get("/api/flows2/<flow_id>")
def flow2_detail(flow_id):
    return jsonify(_get_folder_flow(flow_id).to_detail())


@app.put("/api/flows2/<flow_id>")
def flow2_update(flow_id):
    from .model.folders import _ValidationFailed

    busy = _require_idle()
    if busy is not None:
        return busy
    body = _json_body()
    yaml_text = body.get("yaml")
    if not isinstance(yaml_text, str):
        raise UserError("缺少 YAML 內容")
    folders = _need_folders()
    try:
        existing = folders.get(flow_id)
    except KeyError:
        existing = None
    name = body.get("name") or (existing.name if existing else "")
    group = body.get("group") if "group" in body else (existing.group if existing else "")
    if not isinstance(name, str) or not name.strip():
        raise UserError("請填寫流程名稱")
    try:
        entry = folders.save(yaml_text, name=name, group=str(group or ""), flow_id=flow_id if existing else None)
    except _ValidationFailed as exc:
        return jsonify({"error": str(exc), "problems": [p.to_dict() for p in exc.problems]}), 400
    return jsonify(entry.to_detail())


@app.delete("/api/flows2/<flow_id>")
def flow2_delete(flow_id):
    busy = _require_idle()
    if busy is not None:
        return busy
    _get_folder_flow(flow_id)
    _need_folders().delete(flow_id)
    return jsonify({"ok": True})


@app.post("/api/flows/check")
def flow_check():
    from .contracts.batch import BatchFlow
    from .rules import validate

    yaml_text = _json_body().get("yaml")
    if not isinstance(yaml_text, str):
        raise UserError("請提供要檢查的 YAML 內容")
    result = validate(yaml_text)
    if isinstance(result, BatchFlow):
        return jsonify({"ok": True, "flow": result.to_dict(), "problems": []})
    return jsonify({"ok": False, "problems": [p.to_dict() for p in result]})


@app.post("/api/preview")
def flow_preview():
    from datetime import date as date_cls

    from .contracts.batch import BatchFlow, Item
    from .rules import apply_clean, evaluate_pick, expand_filename, format_value_for_display, validate

    body = _json_body()
    yaml_text = body.get("yaml")
    raw_rows = body.get("rows") or []
    if not isinstance(yaml_text, str) or not isinstance(raw_rows, list) or len(raw_rows) > 5000:
        raise UserError("預覽請求格式不正確")
    checked = validate(yaml_text)
    if not isinstance(checked, BatchFlow):
        return jsonify({"ok": False, "problems": [p.to_dict() for p in checked]}), 400
    items = [
        Item(index=i, raw={str(k): ("" if v is None else str(v)) for k, v in (r.items() if isinstance(r, dict) else [])})
        for i, r in enumerate(raw_rows)
    ]
    today = None
    if isinstance(body.get("today"), str):
        try:
            today = date_cls.fromisoformat(body["today"])
        except ValueError:
            today = None
    history = body.get("history")
    if not isinstance(history, dict) and services.history is not None:
        history = services.history.load(checked.id)
    pick_res = evaluate_pick(items, checked, history=history if isinstance(history, dict) else None, today=today)

    # 預覽前 3 筆的清理與檔名結果
    sample = pick_res.selected[:3]
    cleaning = []
    filenames = []
    dl_action = next((a for a in checked.each if hasattr(a, "filename") and a.filename), None)
    for seq, entry in enumerate(sample, start=1):
        row_preview = {}
        for fname, fspec in checked.items.fields.items():
            raw_val = entry.item.raw.get(fname, "")
            val, flagged, _orig = apply_clean(raw_val, fspec.clean, fspec.type, fspec.format, field_name=fname)
            row_preview[fname] = {"raw": raw_val, "cleaned": format_value_for_display(val), "flagged": flagged}
        cleaning.append(row_preview)
        if dl_action is not None:
            filenames.append(expand_filename(
                dl_action.filename, entry.cleaned, seq=seq,
                flow_name=str(body.get("flow_name") or ""), orig_filename="sample.pdf",
            ))

    def _pack(entries):
        return [
            {
                "index": e.item.index,
                "key": e.item.key,
                "status": e.status,
                "reason": e.reason,
                "values": {k: format_value_for_display(v) for k, v in e.cleaned.items()},
                "flagged": e.flagged,
            }
            for e in entries
        ]

    selected_packed = _pack(pick_res.selected)
    excluded_packed = _pack(pick_res.excluded)
    undecided_packed = _pack(pick_res.undecided)
    skipped_packed = _pack(pick_res.skipped_seen)
    all_items = sorted(
        selected_packed + excluded_packed + undecided_packed + skipped_packed,
        key=lambda row: row["index"],
    )

    return jsonify({
        "ok": True,
        "items": all_items,
        "duplicate_count": pick_res.duplicate_count,
        "counts": {
            "total": pick_res.total_rows,
            "selected": len(pick_res.selected),
            "excluded": len(pick_res.excluded),
            "undecided": len(pick_res.undecided),
            "skipped_seen": len(pick_res.skipped_seen),
            "duplicates": pick_res.duplicate_count,
            "empty_keys": pick_res.empty_key_count,
        },
        "selected": selected_packed,
        "excluded": excluded_packed,
        "undecided": undecided_packed,
        "skipped_seen": skipped_packed,
        "cleaning": cleaning,
        "filenames": filenames,
    })


@app.post("/api/flows2/<flow_id>/share")
def flow2_share(flow_id):
    from urllib.parse import quote

    _get_folder_flow(flow_id)
    body = request.get_json(silent=True) or {}
    folders = _need_folders()
    if isinstance(body, dict) and body.get("preview"):
        return jsonify(folders.share_preview(flow_id))
    filename, data = folders.share_zip(flow_id)
    encoded = quote(filename)
    return Response(
        data,
        mimetype="application/zip",
        headers={"Content-Disposition": f"attachment; filename=\"flow.zip\"; filename*=UTF-8''{encoded}"},
    )


@app.post("/api/flows2/import")
def flow2_import():
    from .model.folders import MAX_IMPORT_BYTES, _ValidationFailed

    busy = _require_idle()
    if busy is not None:
        return busy
    if request.content_length is not None and request.content_length > MAX_IMPORT_BYTES:
        return _error("匯入檔太大（上限 100 MB）", 413)
    if "file" in request.files:
        raw = request.files["file"].stream.read(MAX_IMPORT_BYTES + 1)
    else:
        raw = request.stream.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        return _error("匯入檔太大（上限 100 MB）", 413)
    group = request.args.get("group", "")
    name = request.args.get("name") or None
    try:
        entry = _need_folders().import_zip(raw, group=group, name=name)
    except _ValidationFailed as exc:
        return jsonify({"error": str(exc), "problems": [p.to_dict() for p in exc.problems]}), 400
    return jsonify(entry.to_detail())


@app.post("/api/flows2/<flow_id>/history/clear")
def flow2_history_clear(flow_id):
    _get_folder_flow(flow_id)
    if _json_body().get("confirm") is not True:
        return _error("請先確認要清除執行紀錄")
    _need("history").clear(flow_id)
    return jsonify({"ok": True})


@app.get("/api/runs/<run_id>/items")
def run_items(run_id):
    if not RUN_ID.fullmatch(run_id):
        raise Missing("找不到這次執行紀錄")
    items_file = paths.RUNS / run_id / "items.jsonl"
    if not items_file.is_file():
        return jsonify({"total": 0, "offset": 0, "limit": 0, "items": []})
    status_filter = request.args.get("status", "").strip()
    try:
        offset = max(0, int(request.args.get("offset", "0")))
        limit = min(500, max(1, int(request.args.get("limit", "100"))))
    except ValueError:
        raise UserError("分頁參數不正確") from None
    matched = []
    with items_file.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not status_filter or rec.get("status") == status_filter:
                matched.append(rec)
    return jsonify({
        "total": len(matched),
        "offset": offset,
        "limit": limit,
        "items": matched[offset:offset + limit],
    })


@app.get("/api/dictionary")
def dictionary():
    store = _need("store")
    return jsonify({"elements": {k: v.to_dict() for k, v in store.dictionary().items()},
                    "pending": [u.to_dict() for u in store.pending()],
                    "usage": store.usage()})


@app.post("/api/dictionary/pending/<update_id>")
def dictionary_decide(update_id):
    if not re.fullmatch(r"[\w-]{1,64}", update_id):
        raise Missing("找不到這筆更新")
    approve = bool(_json_body().get("approve"))
    try:
        _need("store").decide(update_id, approve)
    except KeyError:
        raise Missing("找不到這筆更新") from None
    log.info("字典更新 %s approve=%s", log_text(update_id), approve)
    return jsonify({"ok": True})


@app.get("/api/session")
def session_get():
    hub = _need("hub")
    session = hub.session()
    return jsonify(session.snapshot() if session is not None else None)


@app.post("/api/session")
def session_start():
    body = _json_body()
    engine, hub = _need("engine"), _need("hub")
    kind = body.get("kind")
    try:
        if kind == "build":
            flow_id = body.get("flow")
            if flow_id is not None:
                flow_id = _get_flow(str(flow_id)).id
            step_id = body.get("step")
            if step_id is not None:
                step_id = str(step_id)
                if not re.fullmatch(r"[\w-]{1,64}", step_id):
                    raise UserError("步驟代號不正確")
                if flow_id is None:
                    raise UserError("重新指定元素要提供流程代號")
                session = engine.start_build(hub.emit, flow_id, step_id=step_id)
            else:
                session = engine.start_build(hub.emit, flow_id)
        elif kind == "collect":
            session = engine.start_collect(hub.emit)
        elif kind == "run":
            flow = _get_flow(str(body.get("flow", "")))
            rows = body.get("rows") or [{}]
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows) or len(rows) > 5000:
                raise UserError("輸入資料格式不正確")
            rows = [{str(k)[:100]: ("" if v is None else str(v)[:2000]) for k, v in r.items()} for r in rows]
            rows = _rows_from_excel_sources(flow, rows)
            mode = body.get("mode", "auto")
            if mode not in ("auto", "step"):
                raise UserError("跑法只能是全自動或逐步確認")
            session = engine.start_run(hub.emit, flow.id, rows, mode)
        else:
            raise UserError("不知道要建立還是執行")
    except RuntimeError:
        return _error("已經有一個流程在進行，請先停止", 409)
    log.info("開始 session kind=%s", log_text(kind))
    return jsonify({"id": session.id})


def _rows_from_excel_sources(flow, rows: list[dict]) -> list[dict]:
    """流程的迴圈資料來源是 workspace 裡的 Excel 檔時，執行前讀出每一列（表單填的值套到每一列）。"""
    sources = [s for s in flow.sources if s.kind == "excel" and s.path]
    if not sources:
        return rows
    source = sources[0]
    excel_rows = _need("derive").read_excel_rows(paths.WORKSPACE, source.path, source.sheet, source.header_row or 1)
    if not excel_rows:
        raise UserError("Excel 檔裡沒有資料列")
    form_values = rows[0] if rows else {}
    log.info("讀取 Excel 資料來源 rows=%d", len(excel_rows))
    return [{**form_values, **row} for row in excel_rows]


@app.post("/api/session/answer")
def session_answer():
    from .contracts.messages import Answer

    session = _need("hub").session()
    if session is None:
        raise Missing("目前沒有進行中的流程")
    try:
        answer = Answer.from_dict(_json_body())
    except (AttributeError, TypeError, ValueError):
        raise UserError("回答的格式不對") from None
    if not answer.message:
        raise UserError("回答缺少對應的訊息")
    session.answer(answer)
    return jsonify({"ok": True})


@app.post("/api/session/control")
def session_control():
    body = _json_body()
    hub = _need("hub")
    action = body.get("action")
    if action == "stop":
        hub.stop()
    elif action == "view":
        hub.set_view(str(body.get("view", "")))
    elif action == "width":
        hub.set_width(body.get("width"))
    else:
        raise UserError("不認得的控制")
    return jsonify({"ok": True})


@app.get("/api/session/events")
def session_events():
    """SSE：側邊欄、浮動對話框、標記層都連這條。也算是頁面保持連線（取代 /api/live）。"""
    client = request.args.get("client", "")
    if not re.fullmatch(r"[\w\-]{1,64}", client):
        raise UserError("連線代號不正確")
    hub = _need("hub")
    with _clients_lock:
        if client not in _clients and len(_clients) >= MAX_CLIENTS:
            return _error("開啟的頁面太多，請關閉一些分頁", 429)
        _clients[client] = time.time()
        _live[client] = _live.get(client, 0) + 1
    try:
        q, replay = hub.open_stream()
    except Exception:
        _release_live(client)      # 沒進到 stream 的 finally，計數要自己扣回（Gemini #9）
        raise

    def stream():
        import queue as queue_module
        try:
            yield "retry: 2000\n\n"
            for name, data in replay:
                payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                yield f"event: {name}\ndata: {payload}\n\n"
            while True:
                try:
                    name, data = q.get(timeout=SESSION_EVENT_PING_SECONDS)
                except queue_module.Empty:
                    yield ": ping\n\n"
                else:
                    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                    yield f"event: {name}\ndata: {payload}\n\n"
                with _clients_lock:
                    _clients[client] = time.time()
        finally:
            hub.unsubscribe(q)
            _release_live(client)

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _release_live(client: str) -> None:
    with _clients_lock:
        if client in _live:
            _live[client] -= 1
            if _live[client] <= 0:
                del _live[client]
                _clients.pop(client, None)


@app.get("/api/runs/<run_id>/<name>")
def run_screenshot(run_id, name):
    """出錯截圖。只開放目前 session 或最近一次執行的資料夾（spec 第 10 節），檔名只允許固定格式。"""
    if not RUN_ID.fullmatch(run_id) or not SHOT_NAME.fullmatch(name):
        raise Missing("找不到這張截圖")
    folder = paths.RUNS / run_id
    allowed = set(sorted((p.name for p in paths.RUNS.iterdir()
                          if p.is_dir() and not p.name.startswith("_")), reverse=True)[:1]) \
        if paths.RUNS.is_dir() else set()
    session = services.hub.session() if services.hub is not None else None
    if session is not None and getattr(session, "id", None):
        allowed.add(session.id)
    record = getattr(session, "record", None)
    if record is not None:
        allowed.add(record.id)
    if run_id not in allowed or not (folder / name).is_file():
        raise Missing("找不到這張截圖")
    return send_from_directory(folder, name, mimetype="image/png")


@app.post("/api/download/open")
def download_open():
    body = _json_body()
    if set(body) != {"id", "folder"} or not isinstance(body["id"], str) or not isinstance(body["folder"], bool):
        return _error("請指定下載紀錄")
    try:
        _need("engine").files.open(body["id"], folder=body["folder"])
    except ValueError as exc:
        return _error(str(exc))
    except OSError:
        return _error("無法開啟檔案或資料夾")
    return jsonify({"ok": True})


@app.post("/api/output/open")
def output_open():
    """用檔案總管開產出資料夾。只開這個固定的資料夾。"""
    import subprocess
    import sys

    paths.OUTPUT.mkdir(parents=True, exist_ok=True)
    target = str(paths.OUTPUT)
    if sys.platform == "win32":
        os.startfile(target)  # noqa: S606 固定的本機資料夾
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", target])  # noqa: S603,S607
    return jsonify({"ok": True})


@app.get("/api/shell")
def shell_info():
    hub = services.hub
    if hub is None:
        return jsonify({"available": False, "view": "sidebar", "scale": 1, "screen": [0, 0, 0, 0]})
    return jsonify(hub.shell_info())


# ---------- 啟動與自動結束 ----------

def _busy() -> bool:
    """有背景工作或正在自動執行的流程時不自動結束（Gemini #8）。
    流程停下來等人回答時不算：頁面都關了就沒人能回答，結束前 _shutdown 會先收好它。"""
    if any(not job.get("finished", True) for job in _jobs.values()):
        return True
    try:
        session = services.hub.session() if services.hub is not None else None
        return session is not None and session.state.status == "running"
    except Exception:  # noqa: BLE001
        return False


def _shutdown(reason: str) -> None:
    print(f"\n  {reason}，工具已關閉。\n", flush=True)
    log.info("關閉：%s", reason)
    if services.hub is not None:
        try:
            services.hub.shutdown()   # 停止流程、存草稿、關掉它開的瀏覽器，執行紀錄標成停止
        except Exception:  # noqa: BLE001
            log.exception("結束時收尾失敗")
    shutil.rmtree(paths.UPLOADS, ignore_errors=True)
    os._exit(0)  # 結束整個行程，連接埠、檔案和記憶體都由系統回收


def _watch_clients() -> None:
    """所有頁面都關閉後自動結束，避免背景程式一直留著。"""
    started = last_tick = time.time()
    empty_since: float | None = None
    seen_client = False
    while True:
        time.sleep(WATCH_SECONDS)
        now = time.time()
        with _clients_lock:
            if now - last_tick > SLEEP_GAP_SECONDS:  # 睡眠期間頁面也無法回報，不算離線
                for client in _clients:
                    _clients[client] = now
            for client, seen in list(_clients.items()):
                if client not in _live and now - seen > CLIENT_TIMEOUT_SECONDS:
                    del _clients[client]
            seen_client = seen_client or bool(_clients)
            active = bool(_clients)
        last_tick = now
        if active or _busy():
            empty_since = None
            continue
        if not seen_client:
            if now - started > NO_CLIENT_TIMEOUT_SECONDS:
                _shutdown("沒有開啟頁面")
            continue
        empty_since = empty_since or now
        if now - empty_since >= CLOSE_GRACE_SECONDS:
            _shutdown("頁面已全部關閉")


def _port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        if os.name != "nt":  # Windows 的這個選項會允許搶佔使用中的埠，不能設定
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _is_this_tool(port: int) -> bool:
    # 不走系統代理：公司電腦常設 HTTP_PROXY，會讓 127.0.0.1 的檢查失敗
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=2) as response:
            data = json.loads(response.read())
    except (OSError, ValueError):
        return False
    return data.get("app") == "webrelay" and data.get("home") == HOME_ID


def _pick_port(start: int) -> tuple[int, bool]:
    """回傳 (埠, 工具是否已在這個埠上執行)。"""
    for port in range(start, start + PORT_RANGE):
        if _port_is_free(port):
            return port, False
        if _is_this_tool(port):
            return port, True
    raise OSError(f"連接埠 {start} 到 {start + PORT_RANGE - 1} 都被其他程式佔用")


def serve(port: int = 8765, open_browser: bool = True, desktop: bool = True) -> None:
    """啟動本機服務。

    desktop=True 且能開桌面視窗時：服務在背景執行緒，主執行緒交給外殼（pywebview 一定要在主執行緒），
    側邊欄關掉就結束整個工具。不能開桌面視窗時退回原本的做法：開瀏覽器，頁面全部關閉後自動結束。
    """
    paths.prepare()
    logs.setup(paths.LOGS)
    for attempt in range(3):
        chosen, running = _pick_port(port)
        url = f"http://127.0.0.1:{chosen}"
        if running:
            print(f"\n  工具已經開著，直接開啟 {url}\n", flush=True)
            if open_browser:
                webbrowser.open(url)
            return
        if attempt == 0:
            shutil.rmtree(paths.UPLOADS, ignore_errors=True)  # 清掉上次異常結束留下的暫存
        shell = _make_shell(desktop and open_browser)
        _wire(shell, url)
        print(f"\n  WebRelay {__version__} 已啟動：{url}\n  使用完畢後關閉工具視窗，或關閉這個視窗。\n", flush=True)
        log.info("啟動 version=%s port=%d desktop=%s", __version__, chosen, bool(shell and shell.available))
        if shell is not None and shell.available:
            try:
                server = make_server("127.0.0.1", chosen, app, threaded=True)
            except OSError:  # 兩次啟動幾乎同時發生，等一下再判斷
                time.sleep(1)
                continue
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                shell.start(url)
            finally:
                _shutdown("工具視窗已關閉")   # 會先 hub.shutdown()
            return
        if open_browser:
            threading.Timer(0.8, webbrowser.open, args=(url,)).start()
            threading.Thread(target=_watch_clients, daemon=True).start()
        try:
            try:
                app.run(host="127.0.0.1", port=chosen, threaded=True)
            finally:
                if services.hub is not None:
                    services.hub.shutdown()
            return
        except (OSError, SystemExit):  # 兩次啟動幾乎同時發生，等一下再判斷
            time.sleep(1)
    raise SystemExit("無法啟動工具，請關閉其他視窗後再試一次。")


def _make_shell(prefer: bool):
    """能開桌面視窗就回 DesktopShell，否則回 BrowserShell（只提供狀態，不負責開瀏覽器）。"""
    try:
        from .shell import make_shell
        return make_shell(prefer=prefer)
    except Exception:  # noqa: BLE001 外殼壞掉時一樣可以用瀏覽器
        log.exception("外殼無法建立，改用瀏覽器")
        return None


def _wire(shell, url: str) -> None:
    from .wiring import wire
    wire(shell, url)
