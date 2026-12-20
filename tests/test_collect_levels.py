"""5c 多層收集。使用真 Chrome 核對頁面、附件，獨立程序驗證磁碟續跑。"""
import json
import multiprocessing
import os
from pathlib import Path

import pytest
from openpyxl import load_workbook

from test_web_collect import _run_steps, _steps, collector, demo_url
from webrelay.contracts.batch import CollectedBatch
from webrelay.contracts.driver import DriverError
from webrelay.outputs.batch import write_batch_table
from webrelay.rules import validate
from webrelay.rules.conditions import key_hash

ROOT = """
start: {url: "URL"}
items: {from: list, source: {kind: paste}, key: [代碼]}
each:
"""
REPORTS = """
  - for_each:
      name: 報告
      items: {from: page, row: "#reports li", fields: {報名: {css: a}}, key: [報名]}
      each:
        - open: {css: a, then: tab}
        - read: {日期欄: {css: "#date"}}
        - for_each:
            name: 附件
            items: {from: page, row: "#files li", fields: {檔名: {css: a}}, key: [檔名]}
            each:
              - download: {css: a, folder: "{代碼}/{報名}", filename: "{代碼}_{報名}_{報告.序號}_{序號}_{原檔名}"}
"""
FAKE = ROOT.replace("URL", "https://example.org") + REPORTS


@pytest.mark.parametrize("mode", ["tab", "same", "lost"])
def test_a31_a34(collector, demo_url, tmp_path, mode):
    flow = _steps(ROOT.replace("URL", f"{demo_url}/demo/25-levels.html?mode={mode}") +
                  '  - fill: {css: "#code", value: "{代碼}"}\n' +
                  REPORTS.replace("then: tab", "then: " + ("tab" if mode == "tab" else "same")))
    result = _run_steps(collector, tmp_path, flow, "ABC")
    expected = {}
    for c in "ABC":
        for i in range(1, 5):
            for j in range(1, 4):
                expected[f"{c}/R{i}/{c}_R{i}_{i}_{j}_F{j}.pdf"] = f"{c}-R{i}-F{j}".encode()
    assert {p.relative_to(tmp_path).as_posix(): p.read_bytes()
            for p in tmp_path.glob("*/*/*.pdf")} == expected, result
    assert [(r.values["代碼"], r.values["報名"], r.values["日期欄"])
            for p in result.results for r in p.children["報告"]] == [
                (c, f"R{i}", f"{c}-R{i}") for c in "ABC" for i in range(1, 5)]
    assert len(collector.page.context.pages) == 1


class Site:
    def __init__(self, root, reports=2, files=3, crash=False, fail=None):
        self.root, self.reports, self.files = root, reports, files
        self.crash, self.fail = crash, fail
        self.visits = []

    def login_needed(self):
        return False

    def open_url(self, url):
        pass

    def collect_detail(self, spec, **kw):
        name, = spec.key
        count = self.reports if name == "報名" else self.files
        yield CollectedBatch([{name: f"{name}{i}"} for i in range(1, count + 1)])

    def open_item(self, item, action, **kw):
        self.visits.append(item.key)
        return "tab"

    def close_item(self, mode):
        pass

    def read_fields(self, fields, **kw):
        return {k: self.visits[-1] if self.visits else "X" for k in fields}

    def download_item(self, action, folder, filename, **kw):
        name = kw["name_resolver"]("x.pdf")
        with (self.root / "calls").open("a") as stream:
            stream.write(name + "\n")
        if self.crash and "_2_2_" in name:
            os._exit(37)
        if self.fail and self.fail in name:
            raise DriverError("測試失敗")
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
        return path


def crash_run(root):
    _run_steps(Site(root, crash=True), root, _steps(FAKE), "AB")


def test_a33(tmp_path):
    proc = multiprocessing.get_context("spawn").Process(target=crash_run, args=(tmp_path,))
    proc.start()
    proc.join(20)
    assert proc.exitcode == 37
    site = Site(tmp_path, reports=3, fail="B_報名1_1_2_")
    result = _run_steps(site, tmp_path, _steps(FAKE), resume=True)
    assert result.partial == 1 and result.failed == 0
    parent = result.results[1]
    assert parent.status == parent.children["報告"][0].status == "partial"
    assert "部分完成" in parent.reason
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls.count("A_報名1_1_1_x.pdf") == 1
    assert "A_報名3_3_1_x.pdf" not in calls
    for file in ["items", "plan"]:
        records = [json.loads(line) for line in (tmp_path / f"one/{file}.jsonl").read_text().splitlines()]
        assert any(r["path"] == ["A", "報名1", "檔名1"] for r in records)
    retry = Site(tmp_path, reports=4)
    result = _run_steps(retry, tmp_path, _steps(FAKE), run="retry",
                        rerun_failed_from=tmp_path / "one/items.jsonl")
    assert retry.visits == ["報名1"]
    assert (tmp_path / "calls").read_text().splitlines()[len(calls):] == ["B_報名1_1_2_x.pdf"]
    assert result.ok == 2
    for p in tmp_path.glob("*/*/*.pdf"):
        assert p.read_text() == p.name


def test_a38(tmp_path):
    history = {}
    callbacks = dict(history_load=lambda _: history,
                     history_record=lambda _, key, status: history.update({key_hash(key): status}))
    flow = _steps(FAKE)
    from webrelay.contracts.batch import OnlyNewSpec
    flow.pick.only_new = OnlyNewSpec()
    _run_steps(Site(tmp_path), tmp_path, flow, "AB", callbacks=callbacks)
    site = Site(tmp_path, reports=3)
    result = _run_steps(site, tmp_path, flow, "AB", callbacks=callbacks, run="two")
    assert site.visits == ["報名3", "報名3"], result
    assert (tmp_path / "calls").read_text().splitlines()[12:] == [
        f"{c}_報名3_1_{j}_x.pdf" for c in "AB" for j in range(1, 4)]


def test_a32_a37(tmp_path):
    body = FAKE.split("              - download")[0] + """
              - for_each:
                  name: 頁面
                  items: {from: page, row: p, fields: {頁: {css: b}}, key: [頁]}
                  each:
                    - read: {內容: {css: span}}
"""
    questions, events = [], []
    result = _run_steps(Site(tmp_path, reports=1, files=71), tmp_path, _steps(body), "A",
                        callbacks=dict(on_confirm_count=lambda n: questions.append(n) or "all",
                                       emit=lambda kind, data: events.append(data)))
    assert len(questions) == 1 and 500 < questions[0] <= 600
    pages = result.results[0].children["報告"][0].children["附件"][-1].children["頁面"]
    assert len(pages) == 71 and pages[-1].values["頁"] == "頁71"
    assert pages[-1].values["檔名"] == "檔名71" and pages[-1].values["內容"] == "報名1"
    assert any(isinstance(e, dict) and len(e.get("path", [])) == 4 and "至少" in e["total_label"]
               for e in events)


def test_a35(collector, demo_url, tmp_path):
    flow = _steps(ROOT.replace("URL", demo_url + "/demo/25-levels.html") + """
  - fill: {css: "#code", value: "{代碼}"}
  - for_each:
      name: 報告
      items: {from: page, row: "#reports li", fields: {報名: {css: a}}, key: [報名]}
      each:
        - open: {css: a, then: tab}
        - read_table: {name: 清單, row: "#files li", fields: {檔名: {css: a}}}
        - read_table: {name: 日期表, row: "#date", fields: {時間欄: {css: ""}}}
output:
  table: {file: "公司.xlsx", columns: [代碼]}
  tables:
    - {from: 報告, sheet: 報告, columns: [代碼, 報名]}
    - {from: 清單, sheet: 清單, columns: [代碼, 報名, 檔名]}
    - {from: 日期表, sheet: 日期表, columns: [代碼, 報名, 時間欄]}
""")
    result = _run_steps(collector, tmp_path, flow, "AB", callbacks=dict(table_writer=write_batch_table))
    book = load_workbook(result.output_files[0])
    pairs = [(c, f"R{i}") for c in "AB" for i in range(1, 5)]
    assert list(book["報告"].values)[1:] == pairs
    assert list(book["清單"].values)[1:] == [(c, r, f"F{j}.pdf") for c, r in pairs for j in range(1, 4)]
    assert list(book["日期表"].values)[1:] == [(c, r, f"{c}-{r}") for c, r in pairs]


def test_a36(collector, demo_url, tmp_path):
    body = ROOT.replace("URL", demo_url + "/demo/26-optional.html") + """
  - fill: {css: "#code", value: "{代碼}"}
  - click: {css: ".close", text: 關閉, optional: true}
  - when: {exists: "#audit"}
    steps:
      - click: {css: "#audit", text: 查核意見}
      - read: {意見: {css: "#answer"}}
    else:
      - read: {原因: {css: "#reason"}}
  - download: {css: "a", optional: true, filename: "{代碼}.pdf"}
"""
    a, b = _run_steps(collector, tmp_path, _steps(body), "AB").results
    assert a.values["意見"] == "查核A" and b.values["原因"] == "無B"
    assert (tmp_path / "A.pdf").read_bytes() == b"A" and not (tmp_path / "B.pdf").exists()
    assert len(b.notes) >= 2
    broken = body.replace('exists: "#audit"', 'exists: "["')
    assert _run_steps(collector, tmp_path, _steps(broken), "A", run="bad").failed == 1


@pytest.mark.parametrize("folder", ["../abc", "/abs", "C:/abs", "a/../b", r"\server"])
def test_bad_folder(folder):
    assert isinstance(validate("webrelay: 1\nid: aabbccddeeff\nsystem: web\n" +
                               FAKE.replace("{代碼}/{報名}", folder)), list)
