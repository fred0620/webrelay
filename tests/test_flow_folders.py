"""v0.5.0 PR 2：流程資料夾、分享／匯入、輸出目錄、歷史與 HTTP API（A14、A14b、A15）。"""
from __future__ import annotations

import io
import json
import os
import shutil
import stat
import time
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

import webrelay.server as server
from webrelay.contracts import fake
from webrelay.contracts.errors import UserError
from webrelay.drivers.browser import BrowserHost
from webrelay.hub import Hub
from webrelay.model.folders import FlowFolderStore, HistoryStore, clean_folder_name, safe_subpath


def _sample_yaml(flow_id: str = "k3v9q2m7x4pd", desc: str = "測試流程") -> str:
    return f"""\
webrelay: 1
id: {flow_id}
description: {desc}
system: web
start: {{url: "https://example.com/list"}}
items:
  from: page
  row: "tr"
  fields:
    名稱: {{css: "td:nth-of-type(1)"}}
    連結: {{css: "a", attr: href}}
  key: [連結]
pick:
  mode: rules
  match: all
  where:
    - {{field: 名稱, op: starts_with, value: A}}
each:
  - download: {{field: 連結, filename: "{{原檔名}}_{{日期}}"}}
"""


@pytest.fixture()
def env(tmp_path):
    flows = tmp_path / "flows"
    state = tmp_path / "state"
    trash = tmp_path / "trash"
    output = tmp_path / "output"
    settings = tmp_path / "settings.json"
    runs = tmp_path / "runs"
    for d in (flows, state, output, runs):
        d.mkdir(parents=True)
    store = FlowFolderStore(flows, state, trash, settings, output)
    history = HistoryStore(state)
    return store, history, tmp_path


def test_clean_folder_name_and_safe_subpath(tmp_path):
    assert clean_folder_name("CON") == "_CON"
    assert clean_folder_name("a/b:c*d?. ") == "a_b_c_d_"
    assert len(clean_folder_name("x" * 100)) == 60
    root = tmp_path / "flow"
    root.mkdir()
    assert safe_subpath(root, "files/list.xlsx") == (root / "files" / "list.xlsx").resolve()
    for bad in ("../outside", "/etc/passwd", "C:\\Windows\\a.xlsx", "files/../../x"):
        with pytest.raises(UserError):
            safe_subpath(root, bad)
    outside = tmp_path / "secret.txt"
    outside.write_text("x", encoding="utf-8")
    link = root / "escape"
    link.symlink_to(outside)
    with pytest.raises(UserError):
        safe_subpath(root, "escape")


def test_a14_rename_move_keeps_history_and_copy_gets_new_id(env):
    store, history, _tmp = env
    entry = store.save(_sample_yaml("aaaabbbb1111"), name="課程檔案", group="")
    history.record(entry.id, "https://example.com/1", "ok")
    assert len(history.load(entry.id)) == 1

    # 改名並移動到分組：id 不變，歷史仍在
    moved = store.save(_sample_yaml("aaaabbbb1111"), name="每週講義", group="教學", flow_id=entry.id)
    assert moved.id == "aaaabbbb1111"
    assert moved.group == "教學"
    assert moved.name == "每週講義"
    assert len(history.load(moved.id)) == 1

    # 在檔案總管複製資料夾：原資料夾保留 id 與歷史，複本拿到新 id 與空歷史
    copy_dir = store.flows_dir / "教學" / "每週講義複本"
    shutil.copytree(moved.folder, copy_dir)
    scanned = store.scan()
    orig = next(e for e in scanned if e.name == "每週講義")
    dup = next(e for e in scanned if e.name == "每週講義複本")
    assert orig.id == "aaaabbbb1111"
    assert dup.id != "aaaabbbb1111"
    assert len(history.load(orig.id)) == 1
    assert history.load(dup.id) == {}


def test_a14b_same_name_different_groups_separate_output_and_safe_delete(env):
    store, _history, _tmp = env
    f1 = store.save(_sample_yaml("1111aaaa2222"), name="月報", group="財務")
    f2 = store.save(_sample_yaml("3333bbbb4444"), name="月報", group="人資")
    now = datetime(2026, 12, 19, 16, 4, 0)
    out1 = store.output_dir_for(f1.group, f1.name, now=now)
    out2 = store.output_dir_for(f2.group, f2.name, now=now)
    out1_clash = store.output_dir_for(f1.group, f1.name, now=now)
    assert out1 != out2
    assert out1.parent.parent.name == "財務"
    assert out2.parent.parent.name == "人資"
    assert out1_clash.name.endswith("(2)")
    (out1 / "report.xlsx").write_bytes(b"ok")

    # 改名與刪除流程皆不會動到既有輸出
    store.save(_sample_yaml("1111aaaa2222"), name="財務月報", group="財務", flow_id=f1.id)
    assert (out1 / "report.xlsx").exists()
    trashed = store.delete(f1.id)
    assert trashed.is_dir() and trashed.parent == store.trash_dir
    assert (out1 / "report.xlsx").exists()


def test_a15_share_and_import_security(env):
    store, history, tmp = env
    entry = store.save(_sample_yaml("aaaa1111bbbb"), name="課程", group="")
    files_dir = entry.folder / "files"
    files_dir.mkdir(exist_ok=True)
    (files_dir / "list.xlsx").write_bytes(b"dummy")
    history.record(entry.id, "k1", "ok")

    preview = store.share_preview(entry.id)
    assert preview["start_url"] == "https://example.com/list"
    assert "flow.yaml" in preview["files"] and "files/list.xlsx" in preview["files"]
    assert any(v["value"] == "A" for v in preview["fixed_values"])

    _zip_name, zbytes = store.share_zip(entry.id)
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        names = zf.namelist()
        assert all("previous" not in n and "history" not in n for n in names)

    imported = store.import_zip(zbytes, group="匯入")
    assert imported.id != entry.id
    assert imported.group == "匯入"
    assert history.load(imported.id) == {}

    # 路徑越界 ../ 必須拒絕
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as zf:
        zf.writestr("../evil.txt", "bad")
    with pytest.raises(UserError, match="越界"):
        store.import_zip(bad_buf.getvalue())

    # symlink 必須拒絕
    sym_buf = io.BytesIO()
    with zipfile.ZipFile(sym_buf, "w") as zf:
        zi = zipfile.ZipInfo("flow.yaml")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")
    with pytest.raises(UserError, match="連結"):
        store.import_zip(sym_buf.getvalue())

    # 超過 200 筆項目必須拒絕
    many_buf = io.BytesIO()
    with zipfile.ZipFile(many_buf, "w") as zf:
        zf.writestr("pkg/flow.yaml", _sample_yaml())
        for i in range(205):
            zf.writestr(f"pkg/files/f{i}.txt", "x")
    with pytest.raises(UserError, match="200"):
        store.import_zip(many_buf.getvalue())


def test_scan_500_flows_under_300ms_and_broken_or_draft_listed(env):
    store, _history, _tmp = env
    for i in range(500):
        fid = f"{i:012d}"
        folder = store.flows_dir / f"流程{i:03d}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "flow.yaml").write_text(_sample_yaml(fid), encoding="utf-8")
    # 壞檔與草稿
    broken_dir = store.flows_dir / "壞流程"
    broken_dir.mkdir()
    (broken_dir / "flow.yaml").write_text("webrelay: 99\n", encoding="utf-8")
    draft_dir = store.flows_dir / "草稿流程"
    draft_dir.mkdir()
    (draft_dir / "draft.yaml").write_text("webrelay: 1\n", encoding="utf-8")

    # 暖機載入快取後再量測（README §4：cache by path, mtime, size）
    first = store.scan()
    assert len(first) == 502
    t0 = time.perf_counter()
    second = store.scan()
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 300, f"scan 500 flows took {elapsed_ms:.1f} ms"
    broken = next(e for e in second if e.name == "壞流程")
    assert broken.broken and broken.error == "這個流程檔有問題" and broken.problems
    draft = next(e for e in second if e.name == "草稿流程")
    assert draft.draft


def test_previous_keeps_at_most_10_and_browser_host_preserves_known_flows(env):
    store, _history, tmp = env
    entry = store.save(_sample_yaml("123456abcdef", "v0"), name="備份測試")
    for i in range(1, 14):
        store.save(_sample_yaml("123456abcdef", f"v{i}"), name="備份測試", flow_id=entry.id)
    prev = list((entry.folder / "previous").glob("flow-*.yaml"))
    assert len(prev) == 10

    # BrowserHost.save 不得覆寫 settings.json 裡的 known_flows
    settings_path = store.settings_path
    before = json.loads(settings_path.read_text(encoding="utf-8"))
    assert "known_flows" in before
    host = BrowserHost(channel="chrome", root=tmp / "browser").load(settings_path)
    host.save()
    after = json.loads(settings_path.read_text(encoding="utf-8"))
    assert after["known_flows"] == before["known_flows"]
    assert after["browser"]["channel"] == "chrome"


def test_history_compaction(tmp_path):
    hist = HistoryStore(tmp_path / "state", compact_threshold=10)
    for i in range(6):
        hist.record("abc123def456", f"item-{i}", "failed")
    for i in range(6):
        hist.record("abc123def456", f"item-{i}", "ok")
    assert hist.count("abc123def456") <= 10
    assert hist.compact("abc123def456") == 6
    assert hist.count("abc123def456") == 6
    loaded = hist.load("abc123def456")
    assert set(loaded.values()) == {"ok"}
    hist.clear("abc123def456")
    assert hist.load("abc123def456") == {}


def test_v05_http_apis(env, monkeypatch):
    store, history, tmp = env
    for name in ("WORKSPACE", "OUTPUT", "LOGS", "UPLOADS", "RUNS", "FLOWS", "STATE", "TRASH"):
        monkeypatch.setattr(server.paths, name, tmp / name.lower())
    legacy = fake.MemoryStore(flows=[fake.demo_flow()])
    hub = Hub(type("E", (), {"current": lambda self: None})(), None)
    server.configure(legacy, hub.engine, hub, None, folders=store, history=history)
    try:
        client = server.app.test_client()
        # create via PUT /api/flows2/<id>
        resp = client.put("/api/flows2/new123456789", json={"name": "講義下載", "group": "課程", "yaml": _sample_yaml("new123456789")})
        assert resp.status_code == 200, resp.get_json()
        opened = []
        monkeypatch.setattr("subprocess.Popen", lambda args: opened.append(Path(args[-1])))
        monkeypatch.setattr(os, "startfile", lambda path: opened.append(Path(path)), raising=False)
        other = store.save(_sample_yaml("xyz123456789"), name="講義下載", group="其他")
        for flow_id in ("new123456789", other.id):
            assert client.post(f"/api/flows2/{flow_id}/output/open", json={}).status_code == 200
        assert opened == [tmp / "output" / group / "講義下載" for group in ("課程", "其他")]
        assert all(path.is_dir() and not list(path.iterdir()) for path in opened)
        # GET /api/flows 同時列舊版與新版
        all_flows = client.get("/api/flows").get_json()
        kinds = {f["id"]: f["kind"] for f in all_flows}
        assert kinds["demo-orders"] == "legacy"
        assert kinds["new123456789"] == "collect"
        # POST /api/flows/check
        bad = client.post("/api/flows/check", json={"yaml": "webrelay: 2\n"}).get_json()
        assert bad["ok"] is False and bad["problems"]
        # POST /api/preview
        prev = client.post("/api/preview", json={
            "yaml": _sample_yaml("new123456789"),
            "rows": [{"名稱": "A1", "連結": "https://example.com/1"}, {"名稱": "B1", "連結": "https://example.com/2"}],
        }).get_json()
        assert prev["counts"]["selected"] == 1 and prev["counts"]["excluded"] == 1
        assert prev["duplicate_count"] == 0
        assert [it["index"] for it in prev["items"]] == [0, 1]
        assert [it["status"] for it in prev["items"]] == ["selected", "excluded"]
        # share preview & ZIP & import
        sp = client.post("/api/flows2/new123456789/share", json={"preview": True}).get_json()
        assert sp["start_url"] == "https://example.com/list"
        zresp = client.post("/api/flows2/new123456789/share", json={})
        assert zresp.status_code == 200 and zresp.mimetype == "application/zip"
        imp = client.post("/api/flows2/import?group=匯入", data=zresp.data, content_type="application/zip")
        assert imp.status_code == 200 and imp.get_json()["id"] != "new123456789"
        # history clear requires confirm
        assert client.post("/api/flows2/new123456789/history/clear", json={}).status_code == 400
        assert client.post("/api/flows2/new123456789/history/clear", json={"confirm": True}).status_code == 200
        # run items endpoint
        run_dir = tmp / "runs" / "r1"
        run_dir.mkdir(parents=True)
        (run_dir / "items.jsonl").write_text(
            json.dumps({"index": 0, "status": "ok"}) + "\n" + json.dumps({"index": 1, "status": "failed"}) + "\n",
            encoding="utf-8",
        )
        items_res = client.get("/api/runs/r1/items?status=failed").get_json()
        assert items_res["total"] == 1 and items_res["items"][0]["index"] == 1
        # delete moves to trash
        assert client.delete("/api/flows2/new123456789").status_code == 200
        assert (store.trash_dir).is_dir()
    finally:
        server.configure(None, None, None, None)


def test_broken_flow_id_is_deterministic_sha256(env):
    import hashlib

    store, _history, _tmp = env
    broken_dir = store.flows_dir / "損毀流程"
    broken_dir.mkdir(parents=True, exist_ok=True)
    (broken_dir / "flow.yaml").write_text("webrelay: 2\n", encoding="utf-8")
    expected = "broken-" + hashlib.sha256("損毀流程".encode("utf-8")).hexdigest()[:12]
    entry = next(e for e in store.scan() if e.name == "損毀流程")
    assert entry.broken is True
    assert entry.id == expected


def test_edit_draft_survives_cached_scan(env):
    store, _, _ = env
    entry = store.save(_sample_yaml(), name="報表")
    assert not store.scan()[0].to_summary().get("has_draft")
    store.save_draft("unfinished:", name="報表")
    current, = store.scan()
    assert current.to_summary()["has_draft"] and not current.draft
    assert current.to_detail()["has_draft"]
    store.save(_sample_yaml(entry.id), name="報表", flow_id=entry.id)
    assert not store.scan()[0].has_draft


def _archive(*names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("flow.yaml", _sample_yaml())
        for name in names:
            z.writestr("files/" + name, b"test")
    return buf.getvalue()


@pytest.mark.parametrize("names", [("CON.txt",), ("a:b.txt",), ("bad./x",), ("x ",),
                                   ("A.txt", "a.TXT"), ("a", "A/x"), ("COM¹.xlsx",)])
def test_reject_windows_names(env, names):
    store, _, _ = env
    with pytest.raises(UserError):
        store.import_zip(_archive(*names))
    assert not list(store.flows_dir.iterdir())


def test_import_write_failure_leaves_no_flow(env, monkeypatch):
    store, _, _ = env
    def fail(*args):
        raise OSError("full")
    monkeypatch.setattr("webrelay.model.folders._atomic_write_bytes", fail)
    with pytest.raises(OSError):
        store.import_zip(_archive("a.txt"))
    assert not list(store.flows_dir.iterdir())
