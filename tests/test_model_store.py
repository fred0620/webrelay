"""第 1 部分：FileStore（流程、字典、待審更新、執行紀錄）。只用 tmp_path。"""
import json
import logging

import pytest

from webrelay.contracts import fake
from webrelay.contracts.model import Cues, Element, Flow, RunRecord
from webrelay.contracts.ports import FlowStore
from webrelay.model import FileStore
from webrelay.model.store import write_json


@pytest.fixture
def store(tmp_path):
    s = FileStore(tmp_path / "flows", tmp_path / "dictionary.json", tmp_path / "pending.json", tmp_path / "runs")
    for name, el in fake.demo_dictionary().items():
        s.save_element(name, el)
    return s


def loop_flow(flow_id="loop-flow"):
    return Flow.from_dict({
        "id": flow_id, "name": "迴圈", "sources": [{"name": "清單", "kind": "paste"}],
        "steps": [{"id": "s1", "action": "open"},
                  {"id": "s2", "action": "loop", "over": "清單", "steps": [
                      {"id": "s3", "action": "input", "element": "日期起",
                       "value": {"kind": "column", "source": "清單", "column": "日期"}},
                      {"id": "s4", "action": "click", "element": "執行",
                       "check": {"rules": [{"kind": "count", "element": "結果表"}]}}]}]})


def test_satisfies_protocol_methods(store):
    for name in FlowStore.__dict__:
        if not name.startswith("_"):
            assert callable(getattr(store, name)), name


def test_save_and_get_round_trip_writes_utf8_indented(store, tmp_path):
    flow = fake.demo_flow()
    saved = store.save_flow(flow)
    assert saved.updated_at
    text = (tmp_path / "flows" / "demo-orders.json").read_text(encoding="utf-8")
    assert "示範：查客戶訂單" in text            # ensure_ascii=False
    assert text.startswith('{\n  "schema"')    # 縮排 2
    again = store.get_flow("demo-orders")
    assert again == saved
    assert [f.id for f in store.list_flows()] == ["demo-orders"]
    assert not list((tmp_path / "flows").glob(".tmp-*"))   # 暫存檔不留下


def test_get_missing_or_bad_id_raises_keyerror(store):
    with pytest.raises(KeyError):
        store.get_flow("nope")
    with pytest.raises(KeyError):
        store.get_flow("../dictionary")


def test_save_invalid_flow_raises_valueerror_with_joined_messages(store, tmp_path):
    flow = Flow.from_dict({"id": "Bad ID", "name": "", "steps": [{"id": "s1", "action": "click"}]})
    with pytest.raises(ValueError) as exc:
        store.save_flow(flow)
    msg = str(exc.value)
    assert "流程代號" in msg and "名稱" in msg and "；" in msg
    assert not (tmp_path / "flows").exists() or not list((tmp_path / "flows").iterdir())


def test_corrupt_flow_file_is_skipped_and_logged(store, tmp_path, caplog):
    store.save_flow(fake.demo_flow())
    (tmp_path / "flows" / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "flows" / "weird.json").write_text("[1, 2]", encoding="utf-8")
    logging.getLogger("webrelay").propagate = True
    try:
        with caplog.at_level(logging.WARNING, logger="webrelay"):
            flows = store.list_flows()
    finally:
        logging.getLogger("webrelay").propagate = False
    assert [f.id for f in flows] == ["demo-orders"]
    assert "count=2" in caplog.text
    with pytest.raises(KeyError):
        store.get_flow("broken")


def test_delete_flow(store):
    store.save_flow(fake.demo_flow())
    store.delete_flow("demo-orders")
    store.delete_flow("demo-orders")      # 重複刪不出錯
    store.delete_flow("../../etc")        # 不合格式的代號不碰檔案
    assert store.list_flows() == []


def test_corrupt_dictionary_reads_as_empty(tmp_path):
    (tmp_path / "dictionary.json").write_text("garbage", encoding="utf-8")
    s = FileStore(tmp_path / "flows", tmp_path / "dictionary.json", tmp_path / "pending.json", tmp_path / "runs")
    assert s.dictionary() == {}
    (tmp_path / "dictionary.json").write_text(json.dumps({"好": {"kind": "button"}, "壞": 3}), encoding="utf-8")
    assert list(s.dictionary()) == ["好"]


def test_save_element_sets_updated_at(store):
    store.save_element("返回", Element(kind="button", cues=Cues(id="back")))
    el = store.dictionary()["返回"]
    assert el.cues.id == "back" and el.updated_at


def test_propose_and_approve_updates_dictionary_cues(store):
    update = store.propose("匯出", Cues(id="export-v2", label="匯出"), "demo-orders", "s5")
    assert update.id == "u1" and update.old.id == "export"
    assert [u.id for u in store.pending()] == ["u1"]
    before = store.dictionary()["匯出"].updated_at
    store.decide("u1", True)
    el = store.dictionary()["匯出"]
    assert el.cues.id == "export-v2"
    assert el.updated_at and el.updated_at >= before
    assert store.pending() == []
    with pytest.raises(ValueError):
        store.decide("u1", False)        # 已處理過


def test_reject_keeps_dictionary_and_unknown_update_raises(store):
    store.propose("匯出", Cues(id="x"), None, None)
    second = store.propose("客戶", Cues(id="y"), None, None)
    assert second.id == "u2"
    store.decide("u1", False)
    assert store.dictionary()["匯出"].cues.id == "export"
    assert [u.id for u in store.pending()] == ["u2"]
    with pytest.raises(KeyError):
        store.decide("u99", True)


def test_usage_walks_loop_steps_and_checks(store):
    store.save_flow(fake.demo_flow())
    store.save_flow(loop_flow())
    el_flow = Flow.from_dict({
        "id": "el-flow", "name": "項目迴圈", "sources": [{"name": "表", "kind": "paste"}],
        "steps": [
            {"id": "s1", "action": "loop", "loop": "elements", "item": "匯出",
             "anchor": {"marker": "結果表"},
             "steps": [{"id": "s2", "action": "click", "element": "@item"}]},
            {"id": "s3", "action": "input", "element": "客戶",
             "value": {"kind": "fixed", "value": "A"},
             "table": {"overflow": "button", "button": "執行"}},
        ],
    })
    store.save_flow(el_flow)
    usage = store.usage()
    assert usage["日期起"] == ["loop-flow"]                 # 只在迴圈子步驟裡
    assert usage["結果表"] == ["demo-orders", "el-flow", "loop-flow"]   # 檢查規則與 anchor.marker 都算
    assert usage["執行"] == ["demo-orders", "el-flow", "loop-flow"]     # table.button 也算
    assert usage["匯出"] == ["demo-orders", "el-flow"]                  # loop.item 也算
    assert "@item" not in usage


def test_save_run_and_runs_filter_sorted_newest_first(store, tmp_path):
    for i, flow in enumerate(["a", "b", "a"]):
        store.save_run(RunRecord(id=f"20261216-10000{i}-{flow}", flow=flow, status="done",
                                 started_at=f"2026-12-16T10:00:0{i}", rows=1))
    assert (tmp_path / "runs" / "20261216-100000-a" / "run.json").is_file()
    assert [r.id for r in store.runs("a")] == ["20261216-100002-a", "20261216-100000-a"]
    assert len(store.runs(limit=2)) == 2
    with pytest.raises(ValueError):
        store.save_run(RunRecord(id="../x", flow="a"))


def test_runs_skips_corrupt_record(store, tmp_path):
    store.save_run(RunRecord(id="r1", flow="a", started_at="2026-12-16T10:00:00"))
    bad = tmp_path / "runs" / "r2"
    bad.mkdir()
    (bad / "run.json").write_text("{", encoding="utf-8")
    assert [r.id for r in store.runs()] == ["r1"]


def test_prune_runs_keeps_newest(store, tmp_path):
    for i in range(5):
        store.save_run(RunRecord(id=f"run-{i}", flow="a", started_at=f"2026-12-16T10:00:0{i}"))
        (tmp_path / "runs" / f"run-{i}" / "error.png").write_bytes(b"x")
    assert store.prune_runs(keep=2) == 3
    assert sorted(p.name for p in (tmp_path / "runs").iterdir()) == ["run-3", "run-4"]
    assert store.prune_runs(keep=2) == 0


def test_write_json_is_atomic_on_failure(tmp_path):
    path = tmp_path / "x.json"
    write_json(path, {"a": 1})
    with pytest.raises(TypeError):
        write_json(path, {"a": object()})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}   # 舊檔完好
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]
