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


def test_three_in_a_row_stop_and_resume_does_not_ask_again(tmp_path):
    pages = [("https://x/0", "0", "")] + [("https://x/a", "甲", "")] * 5
    result = _run(tmp_path, pages)
    assert (result.status, result.ok) == ("stopped", 4)
    assert "文件1" in result.stop_reason and "https" not in result.stop_reason
    again = _run(tmp_path, pages, resume=True)
    assert (again.status, again.ok) == ("done", 6)


def test_answering_continue_is_asked_once(tmp_path):
    asked = []
    result = _run(tmp_path, [("https://x/a", "甲", "")] * 7, on_same_content=lambda m: asked.append(m) or True)
    assert result.status == "done" and result.ok == 7 and len(asked) == 1


def test_same_file_and_shared_attachment(tmp_path):
    one = _flow("- download: {css: a}")
    result = _run(tmp_path, [("", "", "同一份")] * 4, one, run_id="same")
    assert result.status == "stopped" and result.ok == 3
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


def test_items_without_evidence_break_the_streak():
    seen = Repeats()
    assert seen.see("甲", {"files": "x"}) is None and seen.see("乙", {"files": "x"}) == "甲"
    assert seen.see("失敗", {}) is None and seen.see("丙", {"files": "x"}) == "甲"
    assert not seen.should_ask()
    seen.see("丁", {"files": "x"}), seen.see("戊", {"files": "x"})
    assert seen.should_ask() and not seen.should_ask()
