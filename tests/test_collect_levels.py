"""5c 多層收集。使用真 Chrome 核對頁面、附件，獨立程序驗證磁碟續跑。"""
import json
import multiprocessing
import os

import pytest
from openpyxl import load_workbook

from test_web_collect import _run_steps, _steps, _custom, collector, demo_url, query_site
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
        if not isinstance(count, int):
            count = next(count)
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
        assert any(r["path"] == ["a", "報名1", "檔名1"] for r in records)
    retry = Site(tmp_path, reports=4)
    result = _run_steps(retry, tmp_path, _steps(FAKE), run="retry",
                        rerun_failed_from=tmp_path / "one/items.jsonl")
    assert retry.visits == ["報名1"]
    assert (tmp_path / "calls").read_text().splitlines()[len(calls):] == ["B_報名1_1_2_x.pdf"]
    assert result.ok == 2
    expected = {f"{c}/報名{i}/{c}_報名{i}_{i}_{j}_x.pdf"
                for c, n in [("A", 2), ("B", 3)] for i in range(1, n + 1) for j in range(1, 4)}
    assert {p.relative_to(tmp_path).as_posix() for p in tmp_path.glob("*/*/*.pdf")} == expected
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
    site = Site(tmp_path, reports=iter([2, 3]))
    result = _run_steps(site, tmp_path, flow, "AB", callbacks=callbacks, run="two")
    assert site.visits == ["報名3"], result
    assert (tmp_path / "calls").read_text().splitlines()[12:] == [
        f"B_報名3_1_{j}_x.pdf" for j in range(1, 4)]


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


@pytest.mark.parametrize("main", [True, False])
def test_a35(collector, demo_url, tmp_path, main):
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
MAIN_TABLE
  tables:
    - {from: 報告, sheet: 報告, columns: [代碼, 報名]}
    - {from: 清單, sheet: 清單, columns: [代碼, 報名, 檔名]}
    - {from: 日期表, sheet: 日期表, columns: [代碼, 報名, 時間欄]}
""".replace("MAIN_TABLE", '  table: {file: "公司.xlsx", columns: [代碼]}' if main else ""))
    result = _run_steps(collector, tmp_path, flow, "AB", callbacks=dict(table_writer=write_batch_table))
    book = load_workbook(result.output_files[0])
    assert book.sheetnames == (["Data"] if main else []) + ["報告", "清單", "日期表"]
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


@pytest.mark.parametrize("trigger", ["open", "click"])
def test_inner_tab_default_results(collector, query_site, tmp_path, trigger):
    query_site.pages["/next"] = """<ul aria-busy=true><li><b>OLD</b></li></ul>
    <script>setTimeout(() => {
      document.querySelector("b").textContent = "CURRENT";
      document.querySelector("ul").removeAttribute("aria-busy");
    }, 1300)</script>"""
    flow = _custom(query_site, '<div><a target="_blank" href="/next">Report</a></div>', """
  - for_each:
      name: 報告
      items: {from: page, row: div, fields: {報名: {css: a}}, key: [報名]}
      each:
        - TRIGGER: {css: a, then: tab}
        - for_each:
            name: 附件
            items: {from: page, row: li, fields: {檔名: {css: b}}, key: [檔名]}
            each:
              - read: {文字: {css: b}}
""".replace("TRIGGER", trigger))
    result = _run_steps(collector, tmp_path, flow, "A")
    leaf = result.results[0].children["報告"][0].children["附件"][0]
    assert (leaf.values["報名"], leaf.values["檔名"], leaf.values["文字"]) == ("Report", "CURRENT", "CURRENT")
    assert len(collector.page.context.pages) == 1


def test_inner_enter_same_page(collector, query_site, tmp_path):
    flow = _custom(query_site, """<section><b>A</b><input><p><i>OLD</i></p></section>
      <section><b>B</b><input><p><i>OLD</i></p></section><script>
        for (const s of document.querySelectorAll("section")) {
          s.querySelector("input").oninput = async e => {
            await wait(.9); s.querySelector("i").textContent = e.target.value;
          };
        }</script>""", """
  - for_each:
      name: 報告
      items: {from: page, row: section, fields: {報名: {css: b}}, key: [報名]}
      each:
        - for_each:
            name: 附件
            enter:
              - fill: {css: input, value: "{代碼}{報名}"}
            items: {from: page, row: p, fields: {檔名: {css: i}}, key: [檔名]}
            each:
              - read: {文字: {css: i}}
""")
    result = _run_steps(collector, tmp_path, flow, "X")
    assert [r.children["附件"][0].values["文字"] for r in result.results[0].children["報告"]] == ["XA", "XB"]


def test_a37_stop_then_confirm(tmp_path):
    site = Site(tmp_path, reports=1, files=700)
    body = FAKE.split("              - download")[0] + "              - read: {文字: {css: i}}"
    flow = _steps(body)
    first = _run_steps(site, tmp_path, flow, "A")
    assert first.status == "stopped" and "702" in first.stop_reason
    questions = []
    second = _run_steps(site, tmp_path, flow, resume=True,
                        callbacks={"on_confirm_count": lambda n: questions.append(n) or "繼續到 2000 筆"})
    assert questions == [702]
    assert len(second.results[0].children["報告"][0].children["附件"]) == 700


def test_fixed_pick_when(tmp_path):
    flow = _steps(ROOT.replace("URL", "https://example.org") + """
  - for_each:
      name: 年份
      items: {from: list, values: [{年: "2024"}, {年: "2025"}, {年: "2026"}], key: [年]}
      pick: {mode: rules, where: [{field: 年, op: contains, value: "20"}], order: {by: 年, desc: true}, limit: 2}
      each:
        - when: {field: 年, op: is, value: "2026"}
          steps:
            - read: {新: {css: b}}
          else:
            - read: {舊: {css: i}}
""")
    result = _run_steps(Site(tmp_path), tmp_path, flow, "A")
    a, b = result.results[0].children["年份"]
    assert (a.values["年"], a.values["新"], b.values["年"], b.values["舊"]) == ("2026", "X", "2025", "X")


def test_inner_empty_trial(tmp_path):
    flow = _steps(FAKE)
    res = _run_steps(Site(tmp_path, files=0), tmp_path, flow, "A")
    assert res.results[0].children["報告"][0].notes == ["附件 0 筆"]
    flow.each[0].each[-1].empty = "fail"
    res = _run_steps(Site(tmp_path, files=0), tmp_path, flow, "A", run="fail")
    assert res.partial == 1 and all(r.status == "failed" for r in res.results[0].children["報告"])
    trial = _run_steps(Site(tmp_path, reports=4), tmp_path, flow, "A", trial=True, run="trial")
    assert [len(r.children["附件"]) for r in trial.results[0].children["報告"]] == [2, 2]


def test_resume_preserves_details(collector, demo_url, tmp_path):
    flow = _steps(ROOT.replace("URL", demo_url + "/demo/25-levels.html") + """
  - fill: {css: "#code", value: "{代碼}"}
  - for_each:
      name: 報告
      items: {from: page, row: "#reports li", fields: {報名: {css: a}}, key: [報名]}
      pick: {limit: 1}
      each:
        - open: {css: a, then: tab}
        - read_table: {name: 明細, row: "#files li", fields: {檔名: {css: a}}}
""")
    _run_steps(collector, tmp_path, flow, "A")
    resumed = _run_steps(collector, tmp_path, flow, resume=True)
    detail = resumed.results[0].children["報告"][0].children["明細"]
    assert [r.values["檔名"] for r in detail] == ["F1.pdf", "F2.pdf", "F3.pdf"]


def test_trial_history_every_level(tmp_path):
    from webrelay.engine.batch_run import commit_trial_history
    trial = _run_steps(Site(tmp_path), tmp_path, _steps(FAKE), "AB", trial=True)
    keys = []
    commit_trial_history("aabbccddeeff", trial, lambda _, key, status: keys.append(key))
    assert len(set(keys)) == 2 + 4 + 8


def test_missing_optional_after_query(collector, query_site, tmp_path, monkeypatch):
    monkeypatch.setattr("webrelay.drivers.web_collect.PAGE_TIMEOUT", 3)
    flow = _custom(query_site, "", """
  - fill: {css: "#code", value: "{代碼}"}
  - download: {css: "a", optional: true}
""")
    res = _run_steps(collector, tmp_path, flow, "A")
    assert res.ok == 1 and "略過" in res.results[0].notes[0], res


def test_optional_download_waits_for_update(collector, query_site, tmp_path):
    flow = _custom(query_site, """<a download="test.pdf" href="data:application/pdf,OLD">pdf</a>
      <script>code.oninput = async () => {
        await wait(.9); document.querySelector("a").href = "data:application/pdf," + code.value;
      };</script>""", """
  - fill: {css: "#code", value: "{代碼}"}
  - download: {css: a, filename: "{代碼}.pdf", optional: true}
""")
    _run_steps(collector, tmp_path, flow, "AB")
    assert [(tmp_path / f"{c}.pdf").read_bytes() for c in "AB"] == [b"A", b"B"]


def test_confirm_before_processing_leaf_batch(tmp_path):
    flow = _steps(FAKE)
    flow.run.confirm_above = 3
    asked = []
    result = _run_steps(Site(tmp_path), tmp_path, flow, "A",
                        callbacks={"on_confirm_count": lambda n: asked.append(n) or "停止"})
    assert asked == [6] and result.status == "stopped" and not (tmp_path / "calls").exists()


def test_unreadable_when_not_false(tmp_path):
    body = ROOT.replace("URL", "https://example.org") + """
  - read: {金額: {css: b, type: number}}
  - when: {field: 金額, op: gt, value: 0}
    steps:
      - read: {正值: {css: b}}
    else:
      - read: {其他: {css: b}}
"""
    result = _run_steps(Site(tmp_path), tmp_path, _steps(body), "A")
    assert result.failed == 1 and "其他" not in result.results[0].values


def test_folder_validation_with_valid_flow():
    assert _steps(FAKE).each[0].name == "報告"
    for bad in ["a/../b", "/root", "C:/abs", "../abc", "a\\b"]:
        body = FAKE.replace('"{代碼}/{報名}"', "'" + bad + "'")
        problems = validate("webrelay: 1\nid: aabbccddeeff\nsystem: web\n" + body)
        assert any("資料夾" in p.message for p in problems)


@pytest.mark.parametrize("mode", ["tab", "same"])
def test_nested_enter_tab_returns_to_parent(collector, query_site, tmp_path, mode):
    query_site.pages["/inner"] = "<h2>CHILD</h2><p><b>R</b></p>"
    target = "_blank" if mode == "tab" else "_self"
    flow = _custom(query_site, f'<h2>PARENT</h2><a target="{target}" href="/inner">明細</a>', """
  - for_each:
      name: 清單
      enter:
        - click: {css: a, then: tab}
      items: {from: page, row: p, fields: {項目: {css: b}}, key: [項目]}
      each:
        - read: {結果: {css: b}}
  - read: {來源: {css: h2}}
""".replace("then: tab", "then: " + mode))
    result = _run_steps(collector, tmp_path, flow, "A")
    parent = result.results[0]
    assert parent.children["清單"][0].values["結果"] == "R"
    assert parent.values["來源"] == "PARENT"
    assert len(collector.page.context.pages) == 1


def test_sibling_plans_distinct_when_keys_equal(tmp_path):
    body = ROOT.replace("URL", "https://example.org")
    for name in ("甲", "乙"):
        body += """
  - for_each:
      name: 名稱
      items: {from: list, values: [{欄位: X}], key: [欄位]}
      each:
        - read: {值: {css: b}}
""".replace("名稱", name).replace("欄位", name + "欄").replace("值", name + "值")
    flow = _steps(body)
    _run_steps(Site(tmp_path), tmp_path, flow, "A")
    res = _run_steps(Site(tmp_path), tmp_path, flow, resume=True)
    for name in ("甲", "乙"):
        child, = res.results[0].children[name]
        assert child.values[name + "值"] == "X" and child.levels == [name]


def test_failures_are_local_to_siblings(tmp_path):
    site = Site(tmp_path, files=2, fail="pdf")
    result = _run_steps(site, tmp_path, _steps(FAKE), "AB")
    assert result.status == "done" and result.partial == 2
    assert len((tmp_path / "calls").read_text().splitlines()) == 8
    site = Site(tmp_path, files=5, fail="pdf")
    result = _run_steps(site, tmp_path, _steps(FAKE), "AB", run="three")
    assert result.status == "stopped" and "連續 3 筆失敗" in result.stop_reason
    assert len((tmp_path / "calls").read_text().splitlines()) == 11


@pytest.mark.parametrize("mode", ["late", "removed", "absent", "negative"])
def test_when_waits_for_current_result(collector, query_site, tmp_path, mode):
    if mode == "removed":
        body = """<b id=tab>舊合併</b><b id=x>舊一般</b><script>
          code.oninput = () => {
            x.textContent = code.value;
            setTimeout(() => tab.remove(), 1100);
          };</script>"""
        start = '  - fill: {css: "#code", value: "{代碼}"}'
    else:
        script = "" if mode == "absent" else """<script>
          setTimeout(() => r.innerHTML = '<b id=tab>合併</b>', 1000)</script>"""
        query_site.pages["/detail"] = '<meta charset=utf-8><b id=x>一般</b><div id=r></div>' + script
        body = '<ul><li><a target="_blank" href="/detail">A</a></li><li><a target="_blank" href="/detail">B</a></li></ul>'
        start = '  - open: {css: a}'
    items = ("{from: list, source: {kind: paste}, key: [代碼]}" if mode == "removed" else
             "{from: page, row: li, fields: {代碼: {css: a}}, key: [代碼]}")
    check = "not_exists" if mode == "negative" else "exists"
    flow = _custom(query_site, body, start + """
  - when: {CHECK: "#tab"}
    steps: [{read: {名: {css: "#tab"}}}]
    else: [{read: {一般: {css: "#x"}}}]
""".replace("CHECK", check), items=items)
    results = _run_steps(collector, tmp_path, flow, "AB").results
    assert [r.values["代碼"] for r in results] == ["A", "B"]
    if mode == "late":
        assert [r.values.get("名") for r in results] == ["合併", "合併"]
    else:
        assert [r.values.get("一般") for r in results] == (["A", "B"] if mode == "removed" else ["一般"] * 2)
        assert all(any("#tab" in n and "另一種" in n for n in r.notes) for r in results)


def test_when_same_field(collector, query_site, tmp_path):
    body = '<b id=x>一般</b><div id=r></div><script>code.oninput=()=>{if(code.value==="A")r.innerHTML="<b id=tab>合併</b>"}</script>'
    flow = _custom(query_site, body, """
  - fill: {css: "#code", value: "{代碼}"}
  - when: {exists: "#tab"}
    steps: [{read: {名: {css: "#tab"}}}]
    else: [{read: {名: {css: "#x", type: text}}}]
""")
    assert [r.values["名"] for r in _run_steps(collector, tmp_path, flow, "AB").results] == ["合併", "一般"]


@pytest.mark.parametrize("other", ["type: text", 'type: date, format: "%d-%m-%Y"'])
def test_when_mismatched_field(other):
    body = ROOT.replace("URL", "https://example.org") + """
  - when: {exists: b}
    steps: [{read: {名: {css: b, type: date, format: "%Y-%m-%d"}}}]
    else: [{read: {名: {css: i, OTHER}}}]
""".replace("OTHER", other)
    problems = validate("webrelay: 1\nid: aabbccddeeff\nsystem: web\n" + body)
    assert any("型別" in p.message or "格式" in p.message for p in problems)


def test_progress_at_start_of_each_parent(tmp_path, monkeypatch):
    from webrelay.engine.batch_run import _ProgressThrottler
    events = []
    monkeypatch.setattr(_ProgressThrottler, "send", lambda self, data, **kw: events.append(data))
    class Observed(Site):
        def collect_detail(self, spec, **kw):
            if spec.key == ["報名"]:
                starts.append(events[-1].get("path"))
            yield from super().collect_detail(spec, **kw)
    starts = []
    _run_steps(Observed(tmp_path), tmp_path, _steps(FAKE), "AB")
    assert starts == [["a"], ["b"]]


def test_when_only_selector_is_stale(collector, query_site, tmp_path):
    flow = _custom(query_site, """<i id=tab>舊</i><b id=x>初始</b><b id=y>初始</b><script>
        code.oninput = () => {
          x.textContent = "錯誤" + code.value; y.textContent = "正確" + code.value;
          setTimeout(() => tab.remove(), 1400);
        };</script>""", """
  - fill: {css: "#code", value: "{代碼}"}
  - when: {exists: "#tab"}
    steps: [{read: {錯: {css: "#x"}}}]
    else: [{read: {對: {css: "#y"}}}]
""")
    rows = _run_steps(collector, tmp_path, flow, "AB").results
    assert [r.values.get("對") for r in rows] == ["正確A", "正確B"]


def test_when_same_path_rejects_duplicate():
    body = ROOT.replace("URL", "https://example.org") + """
  - when: {exists: b}
    steps: [{read: {名: {css: b}}}]
    else: [{read: {名: {css: i}}}, {read: {名: {css: span}}}]
"""
    problems = validate("webrelay: 1\nid: aabbccddeeff\nsystem: web\n" + body)
    assert any("else[1]" in p.path and "重複" in p.message for p in problems)
