"""0.5.0 規則 20：不同項目得到同樣的內容要寫備註，連續三筆就停下來問。"""
from __future__ import annotations

import json
import threading

import pytest

from webrelay.contracts.batch import BatchFlow
from webrelay.contracts.fake import FakeBatchDriver
from webrelay.engine.batch_run import BatchRunner
from webrelay.engine.repeats import Repeats
from webrelay.rules import validate


def _flow(each="- open: {field: 連結, then: tab}\n  - read: {內容: {css: p}}"):
    flow = validate(f"""
webrelay: 1
id: aabbccddeeff
system: web
start: {{url: "https://example.com/list"}}
items: {{from: page, row: li, fields: {{連結: {{css: a, attr: href}}, 名稱: {{css: a}}}}, key: [連結]}}
each:
  {each}
""")
    assert isinstance(flow, BatchFlow), flow
    return flow


class Driver(FakeBatchDriver):
    """pages：每一筆 (開啟後的網址, 讀到的內容, 下載到的檔案)。"""

    def __init__(self, pages):
        self.pages, self.at = pages, 0
        super().__init__([{"連結": f"https://example.com/{i}", "名稱": f"文件{i}"} for i in range(len(pages))])

    def open_item(self, item, action, **kw):
        self.at = item.index
        return "tab"

    def opened_address(self):
        return self.pages[self.at][0]

    def read_fields(self, fields, **kw):
        return {name: self.pages[self.at][1] for name in fields}

    def download_item(self, action, folder, filename, *, item=None, **kw):
        path = folder / f"{item.index}-{len(list(folder.iterdir()))}.pdf"
        path.write_bytes(self.pages[item.index][2].encode())
        return path


def _run(tmp_path, pages, flow=None, *, run_id="r", resume=False, **kw):
    return BatchRunner(Driver(pages), **kw).run(flow or _flow(), run_id=run_id, runs_dir=tmp_path / "runs",
                                                output_dir=tmp_path / "out", resume=resume)


def test_same_address_is_noted_with_a_readable_name(tmp_path):
    pages = [("https://x/a", "甲", ""), ("https://x/a", "甲", ""), ("https://x/c", "丙", "")]
    result = _run(tmp_path, pages)
    assert result.status == "done" and result.ok == 3
    assert [r.notes for r in result.results] == [[], ["和「文件0」的內容一樣"], []]
    saved = (tmp_path / "runs/r/items.jsonl").read_text(encoding="utf-8")
    assert "https://x/a" not in json.dumps([json.loads(x).get("prints") for x in saved.splitlines()])


@pytest.mark.parametrize("pages", [
    [("https://x/view", str(i), "") for i in range(5)],     # 網址都一樣，但讀到的不同
    [(None, "正常", "") for _ in range(5)],                   # 在原頁展開，讀到的值剛好一樣
])
def test_not_the_same_content(tmp_path, pages):
    result = _run(tmp_path, pages)
    assert result.ok == 5 and not any(r.notes for r in result.results)


def test_three_in_a_row_stop_and_are_redone(tmp_path):
    """停下來時，可疑的那幾筆不算做完、不寫歷史；修好步驟後續跑會重做。"""
    bad = [("https://x/0", "0", "")] + [("https://x/a", "甲", "")] * 5
    history = []
    options = {"history_record": lambda _id, key, status: history.append((key[-1], status))}
    result = _run(tmp_path, bad, **options)
    assert (result.status, result.ok) == ("stopped", 1) and history == [("0", "ok")]
    assert "文件1" in result.stop_reason and "https" not in result.stop_reason
    assert [r.status for r in result.results] == ["ok", "pending", "pending", "pending"]
    # 沒修好就續跑：再停一次，不會默默做完
    assert _run(tmp_path, bad, resume=True, **options).ok == 1
    fixed = _run(tmp_path, [(f"https://x/{i}", str(i), "") for i in range(6)], resume=True, **options)
    assert (fixed.status, fixed.ok) == ("done", 6)
    assert [r.values["內容"] for r in fixed.results] == list("012345")
    assert history == [(str(i), "ok") for i in range(6)]


def test_after_continue_a_resume_does_not_ask_again(tmp_path):
    pages, stop = [("https://x/a", "甲", "")] * 7, threading.Event()
    first = BatchRunner(Driver(pages), on_same_content=lambda m: True, stop_event=stop).run(
        _flow(), run_id="r", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out",
        on_item_done=lambda r: r.index == 3 and stop.set())
    assert first.ok == 4
    again = _run(tmp_path, pages, resume=True)
    assert (again.status, again.ok) == ("done", 7)


def test_answering_continue_is_asked_once(tmp_path):
    asked = []
    result = _run(tmp_path, [("https://x/a", "甲", "")] * 7, on_same_content=lambda m: asked.append(m) or True)
    assert result.status == "done" and result.ok == 7 and len(asked) == 1


def test_same_file_and_shared_attachment(tmp_path):
    one = _flow("- download: {css: a}")
    result = _run(tmp_path, [("", "", "同一份")] * 4, one, run_id="same")
    assert result.status == "stopped" and result.ok == 0
    # 每一筆都附同一份說明，但另一個檔案不同：整組不同，不算一樣
    two = _flow("- download: {css: a}\n  - download: {css: b}")

    class Shared(Driver):
        def download_item(self, action, folder, filename, *, item=None, **kw):
            path = folder / f"{item.index}-{action.css}.pdf"
            path.write_bytes(b"shared" if action.css == "b" else str(item.index).encode())
            return path
    ok = BatchRunner(Shared([("", "", "")] * 4)).run(two, run_id="two", runs_dir=tmp_path / "runs",
                                                     output_dir=tmp_path / "out2")
    assert ok.status == "done" and not any(r.notes for r in ok.results)


def test_inner_list_stops_too(tmp_path):
    """內層清單每一筆都點到同一個檔案，也要停。"""
    flow = validate("""
webrelay: 1
id: aabbccddeeff
system: web
start: {url: "https://example.com/list"}
items: {from: page, row: li, fields: {名稱: {css: a}}, key: [名稱]}
each:
  - for_each:
      name: 附件
      items: {from: page, row: p, fields: {檔名: {css: a}}, key: [檔名]}
      each:
        - download: {css: a}
""")
    assert isinstance(flow, BatchFlow), flow
    from contextlib import contextmanager

    from webrelay.contracts.batch import CollectedBatch

    class Nested(FakeBatchDriver):
        @contextmanager
        def inner_list(self, *a, **kw):
            yield self, iter([CollectedBatch(rows=[{"檔名": f"附件{i}"} for i in range(5)])])

        def download_item(self, action, folder, filename, *, item=None, **kw):
            path = folder / f"{threading.get_ident()}-{len(list(folder.iterdir()))}.pdf"
            path.write_bytes(b"same")
            return path
    result = BatchRunner(Nested([{"名稱": "甲"}])).run(flow, run_id="n", runs_dir=tmp_path / "runs",
                                                     output_dir=tmp_path / "out")
    assert result.status == "stopped" and "附件0" in result.stop_reason, result


def test_shared_form_on_different_pages_is_only_noted(tmp_path):
    """公告各不相同，但都附同一份申請表：提醒，不停。"""
    flow = _flow("- open: {field: 連結, then: tab}\n  - read: {內容: {css: p}}\n  - download: {css: a}")
    result = _run(tmp_path, [(f"https://x/{i}", f"公告{i}", "申請表") for i in range(6)], flow)
    assert result.status == "done" and result.ok == 6
    assert result.results[5].notes == ["下載的檔案和「文件0」一樣"]


INNER = """
webrelay: 1
id: aabbccddeeff
system: web
start: {url: "https://example.com/list"}
items: {from: page, row: li, fields: {公司: {css: a}}, key: [公司]}
each:
  - for_each:
      name: 報告
      items: {from: page, row: p, fields: {檔名: {css: a}}, key: [檔名]}
      each:
        - download: {css: a}
"""


def _nested(company_of, rows=("Q1", "Q2")):
    """company_of(第幾家) → 畫面上實際顯示的是哪一家。"""
    from contextlib import contextmanager

    from webrelay.contracts.batch import CollectedBatch

    class Nested(FakeBatchDriver):
        def __init__(self):
            super().__init__([{"公司": f"公司{i}"} for i in range(5)])
            self.outer, self.wrote = -1, 0

        @contextmanager
        def inner_list(self, spec, *, item=None):
            self.outer = item.index
            yield self, iter([CollectedBatch(rows=[{"檔名": n} for n in rows])])

        def download_item(self, action, folder, filename, *, item=None, **kw):
            self.wrote += 1
            path = folder / f"{len(list(folder.iterdir()))}.pdf"
            path.write_bytes(f"{company_of(self.outer)}-{item.raw['檔名']}".encode())
            return path
    return Nested()


def _run_nested(tmp_path, driver, **kw):
    options = {k: kw.pop(k) for k in ("on_same_content", "history_record") if k in kw}
    flow = validate(INNER)
    assert isinstance(flow, BatchFlow), flow
    return BatchRunner(driver, **options).run(flow, run_id="n", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out", **kw)


def test_outer_step_not_following_is_caught_and_redone(tmp_path):
    """查詢沒有換公司：每家都拿到同一組報告。續跑要重新收集內層清單並重抓檔案。"""
    history = []
    options = {"history_record": lambda _id, key, status: history.append(key)}
    result = _run_nested(tmp_path, _nested(lambda i: 0), **options)
    assert result.status == "stopped" and result.ok == 0 and not history
    driver = _nested(lambda i: i, rows=("Q1", "Q2", "Q3"))
    fixed = _run_nested(tmp_path, driver, resume=True, **options)
    assert fixed.status == "done" and fixed.ok == 5 and driver.wrote == 15
    for i, company in enumerate(fixed.results):
        got = [(tmp_path / "out" / f).read_text(encoding="utf-8") for f in company.files]
        assert got == [f"{i}-Q1", f"{i}-Q2", f"{i}-Q3"]
    files = [p.relative_to(tmp_path / "out") for p in (tmp_path / "out").rglob("*.pdf")]
    assert len([f for f in files if f.parts[0] == "_待確認"]) == 6 and len(files) == 21      # 錯的移開，沒有刪掉
    assert len(history) == 20                       # 5 家＋15 份，各記一次
    assert _run_nested(tmp_path, _nested(lambda i: i), resume=True).ok == 5


def test_continue_counts_for_every_parent(tmp_path):
    asked = []
    driver = _nested(lambda i: i, rows=("a", "b", "c", "d"))
    driver.download_item = lambda action, folder, filename, *, item=None, **kw: _write(folder, driver.outer)
    result = _run_nested(tmp_path, driver, on_same_content=lambda m: asked.append(m) or True)
    assert result.ok == 5 and len(asked) == 1


def _write(folder, text):
    path = folder / f"{len(list(folder.iterdir()))}.pdf"
    path.write_text(str(text), encoding="utf-8")
    return path


def test_url_template_sent_back_to_the_same_page(tmp_path):
    flow = validate("""
webrelay: 1
id: aabbccddeeff
system: web
items: {from: list, source: {kind: paste}, url: "https://example.com/{代碼}", key: [代碼]}
each:
  - read: {標題: {css: h1}}
""")
    assert isinstance(flow, BatchFlow), flow

    class Home(FakeBatchDriver):
        def opened_address(self):
            return "https://example.com/home"

        def read_fields(self, fields, **kw):
            return {"標題": "首頁"}
    result = BatchRunner(Home()).run(flow, run_id="u", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out",
                                     input_rows=[{"代碼": str(i)} for i in range(6)])
    assert result.status == "stopped" and result.ok == 0


def test_wrong_files_do_not_keep_the_right_name(tmp_path):
    flow = _flow("- download: {css: a}")

    class Named(Driver):
        def download_item(self, action, folder, filename, *, item=None, **kw):
            path = folder / f"文件{item.index}.pdf"
            path.write_text(self.pages[item.index][2], encoding="utf-8")
            return path

    def run(texts, **kw):
        return BatchRunner(Named([("", "", t) for t in texts])).run(flow, run_id="w", runs_dir=tmp_path / "runs",
                                                                    output_dir=tmp_path / "out", **kw)
    first = run(["錯"] * 4)
    assert first.status == "stopped" and "_待確認" in first.stop_reason
    assert first.results[0].files == ["_待確認/文件0.pdf"]
    assert not list((tmp_path / "out").glob("*.pdf"))
    assert run(list("對些內容"), resume=True).ok == 4
    assert [(tmp_path / "out" / f"文件{i}.pdf").read_text(encoding="utf-8") for i in range(4)] == list("對些內容")


@pytest.mark.parametrize("files, status, ok", [("ABAB", "done", 4), ("AABB", "done", 4), ("ABBAA", "done", 5),
                                                ("ABBB", "stopped", 1), ("ABAAA", "stopped", 2)])
def test_only_neighbours_count_as_in_a_row(tmp_path, files, status, ok):
    """以前見過只寫備註；要和上一筆一樣才算連續。"""
    history = []
    result = _run(tmp_path, [("", "", c) for c in files], _flow("- download: {css: a}"),
                  history_record=lambda _id, key, state: history.append(state))
    assert (result.status, result.ok) == (status, ok) and history == ["ok"] * ok
    noted = [bool(r.notes) for r in result.results]
    assert noted == [c in files[:i] for i, c in enumerate(files)][:len(noted)]
    assert (tmp_path / "out/_待確認").exists() == (status == "stopped")


def test_history_written_before_is_taken_back(tmp_path):
    """前兩筆一樣、第三筆失敗；只重跑失敗的，第三筆也一樣：三筆都要重做，歷史也不能留著做完。"""
    history = {}
    options = {"history_record": lambda _id, key, status: history.update({key: status})}

    class Third(Driver):
        def read_fields(self, fields, **kw):
            return super().read_fields(fields, **kw) if self.at < 2 or self.pages[2][1] else {}
    good = ("https://x/a", "甲", "")
    BatchRunner(Third([good, good, ("https://x/a", "", "")]), **options).run(
        _flow(), run_id="h1", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out")
    assert sorted(history.values()) == ["failed", "ok", "ok"]
    again = BatchRunner(Third([good] * 3), **options).run(
        _flow(), run_id="h2", runs_dir=tmp_path / "runs", output_dir=tmp_path / "out",
        rerun_failed_from=tmp_path / "runs/h1/items.jsonl")
    assert again.status == "stopped" and again.ok == 0
    assert set(history.values()) == {"failed"}


def test_items_without_evidence_break_the_streak():
    seen, done = Repeats(), []

    def see(name, prints):
        return seen.see(name, prints, name, lambda: done.append(name))
    x = {"files": "x", "read": "r"}
    assert see("甲", x) is None and "甲" in see("乙", x) and not seen.suspicious and not done
    assert see("失敗", {}) is None and done == ["甲", "乙", "失敗"]
    see("丙", x), see("丁", x)
    assert not seen.suspicious
    see("戊", x)
    assert seen.suspicious and done == ["甲", "乙", "失敗"]
