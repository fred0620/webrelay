"""0.5.0 §2.2：網頁紀錄只有結構，不含使用者填的東西，也不會跟著分享出去（A44）。"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta

import pytest

from webrelay.contracts.fake import FakeBatchDriver
from webrelay.engine.batch_run import BatchRunner
from webrelay.model.folders import FlowFolderStore
from webrelay.model.snapshots import MAX_BYTES, PageSnapshots

FLOW = """webrelay: 1
id: aabbccddeeff
system: web
start: {url: "https://example.com/list"}
items: {from: page, row: li, fields: {連結: {css: a, attr: href}}, key: [連結]}
each:
  - read: {內容: {css: p}}
"""


def _snap(shape="s", page="https://example.com/list"):
    return {"text": json.dumps({"tree": {"t": "body"}, "shape": shape}), "page": page, "shape": shape}


@pytest.fixture
def store(tmp_path):
    names = ("flows", "state", "trash", "output")
    for name in names:
        (tmp_path / name).mkdir()
    return FlowFolderStore(tmp_path / "flows", tmp_path / "state", tmp_path / "trash",
                           tmp_path / "settings.json", tmp_path / "output")


def test_keep_five_per_page_and_only_changes_in_full_runs(tmp_path):
    snaps = PageSnapshots(tmp_path)
    start = datetime(2026, 12, 1)
    for i in range(7):
        snaps.save(_snap(str(i)), now=start + timedelta(seconds=i))
    snaps.save(_snap("別頁", "https://example.com/other"), now=start)
    assert len(list(snaps.folder.iterdir())) == 6
    assert snaps.latest("https://example.com/list")["shape"] == "6"
    assert snaps.save(_snap("6"), only_if_changed=True) is None
    assert snaps.save(_snap("新版"), only_if_changed=True) is not None
    assert snaps.save({**_snap(), "text": "x" * (MAX_BYTES + 1)}) is None
    snaps.clear()
    assert not snaps.folder.exists()


def test_snapshots_stay_out_of_sharing_and_are_deleted_with_the_flow(store):
    entry = store.save(FLOW, name="公告")
    store.save_snapshot(entry.id, _snap(), True)
    assert (entry.folder / "snapshots").is_dir()
    _, data = store.share_zip(entry.id)
    assert zipfile.ZipFile(io.BytesIO(data)).namelist() == ["公告/flow.yaml"]
    assert "snapshots" not in json.dumps(store.share_preview(entry.id), ensure_ascii=False)
    copy = store.import_folder(entry.folder, name="複本")
    assert not (copy.folder / "snapshots").exists()
    assert len(store.scan()) == 2               # snapshots 不會被當成分組或流程
    store.clear_snapshots(entry.id)
    assert not (entry.folder / "snapshots").exists() and store.get(entry.id)
    store.save_snapshot(entry.id, _snap(), True)
    trashed = store.delete(entry.id)
    assert (trashed / "flow.yaml").is_file() and not (trashed / "snapshots").exists()


def test_run_takes_one_and_a_failure_does_not_matter(store, tmp_path):
    entry = store.save(FLOW, name="公告")
    rows = [{"連結": f"https://example.com/{i}"} for i in range(4)]

    def run(run_id, trial, driver=None):
        return BatchRunner(driver or FakeBatchDriver(rows), on_snapshot=lambda s, t: store.save_snapshot(entry.id, s, t)).run(
            entry.flow, run_id=run_id, runs_dir=tmp_path / "runs", output_dir=tmp_path / "out", trial=trial)
    count = lambda: len(list((entry.folder / "snapshots").glob("*.json")))  # noqa: E731
    run("a", True), run("b", True)
    assert count() == 2                         # 試跑每次都存
    run("c", False)
    assert count() == 2                         # 正式執行：結構沒變不存

    class Broken(FakeBatchDriver):
        def page_snapshot(self, frame=None):
            raise RuntimeError("壞了")
    assert run("d", False, Broken(rows)).status == "done"


@pytest.mark.parametrize("where", [{"name": "snapshots"}, {"name": "公告", "group": "snapshots"}])
def test_a_flow_or_group_called_snapshots_is_still_listed(store, where):
    store.save(FLOW, **where)
    assert len(store.scan()) == 1


def test_share_preview_lists_examples_of_every_level(store):
    entry = store.save(FLOW.replace("key: [連結]}", 'key: [連結], examples: {wanted: ["外層王小明"]}}') + """  - for_each:
      name: 附件
      items: {from: page, row: p, fields: {檔名: {css: a}}, key: [檔名], examples: {unwanted: ["內層陳小華"]}}
      pick: {mode: rules, where: [{field: 檔名, op: contains, value: 內層條件}]}
      each:
        - download: {css: a}
""", name="分享")
    shown = json.dumps(store.share_preview(entry.id), ensure_ascii=False)
    assert all(text in shown for text in ("外層王小明", "內層陳小華", "內層條件"))


pytest.importorskip("playwright.sync_api", reason="需要 playwright")
from test_web_collect import collector, demo_url  # noqa: E402,F401

SECRETS = ["王小明輸入", "祕密密碼", "tok123", "藏起來的值", "多行輸入", "正在打的字", "程式機密", "看不見的字", "cookie456", "片段789", "搜尋的字", "圖內程式"]
FORM = """<form id=named><input name=id><input name=tag></form><script>const s = "程式機密";</script><style>.x{}</style>
<form><input id=who value=x><input type=password value=祕密密碼><input type=hidden name=csrf value=藏起來的值>
<textarea>多行輸入</textarea><select><option>選項內容</option></select><div contenteditable><p>正在打的字</p></div></form>
<div role=searchbox>搜尋的字</div><svg><script>圖內程式</script></svg>
<div style="display:none">看不見的字</div><h1>公告</h1>
<ul class=list><li class="item item_123456"><a href="/view/1?token=tok123#片段789">第一則公告</a></li>
<li class=item><a href="javascript:run('tok123')">第二則</a></li></ul>"""


def test_a44_nothing_private_in_the_snapshot(collector, demo_url, tmp_path, caplog):  # noqa: F811
    collector.open_url(f"{demo_url}/demo/02-list.html?token=tok123")
    page = collector.page
    page.evaluate("html => { document.body.innerHTML = html; document.cookie = 'k=cookie456'; }", FORM)
    page.fill("#who", "王小明輸入")
    snap = collector.page_snapshot()
    PageSnapshots(tmp_path).save(snap)
    saved = next((tmp_path / "snapshots").iterdir())
    blob = saved.read_text(encoding="utf-8") + saved.name + snap["shape"] + snap["page"]
    blob += "".join(r.getMessage() for r in caplog.records if not r.name.startswith("werkzeug"))    # 測試網站自己的紀錄不算
    assert not [s for s in SECRETS if s in blob]
    assert "第一則公告" in blob and "/view/1" in blob and "item_123456" not in blob and '"password"' not in blob


@pytest.mark.parametrize("text", [
    "/view?token=tok123", "https://user:tok123@example.com/view", "請看 example.com/a/b?tok123 謝謝", "/view#tok123",
    "/view?<wbr>token=tok123", "/view?token=<wbr>tok123", "/view?token=<b>tok123</b>", "/view#<span>tok123</span>", "view?tok123",
    "/view?<b>token=tok123</b>", "?a=1&amp;token=tok123", "https://x.example/cb#access_token=tok123",
])
def test_address_shown_as_text_keeps_no_parameters(collector, demo_url, text):  # noqa: F811
    collector.open_url(f"{demo_url}/demo/02-list.html")
    collector.page.evaluate("html => { document.body.innerHTML = html; }", f"<a href='/view?token=tok123'>{text}</a><p>第 1/2 頁？ A1</p>")
    saved = collector.page_snapshot()["text"]
    assert "tok123" not in saved and "第 1/2 頁？ A1" in saved


CODE = "ЖЩЮ"       # 別處不會出現的字，漏掉半個代碼也看得出來
ADDRESSES = ["/view?token=ЖЩЮ", "/view?ЖЩЮ", "view?ЖЩЮ", "view#ЖЩЮ", "?ЖЩЮ", "#ЖЩЮ", "https://x.example/a/b?a=1&t=ЖЩЮ&b=ЖЩЮ",
             "https://me:ЖЩЮ@x.example/a", "https://:ЖЩЮ@x.example/a", "https://ЖЩЮ@x.example/a", "me:ЖЩЮ@x.example",
             "x.example/cb#access_token=ЖЩЮ", "/a;jsessionid=ЖЩЮ?x=1", "/view%3Ftoken%3DЖЩЮ", "view%3FЖЩЮ", "view%23ЖЩЮ"]
CUTS = ["<wbr>", "<br>", "\n", "\n<b>|</b>", "<b>|</b>", "<span><i>|</i></span>", "<!-- -->", "&#8203;", "&#65279;", "&#847;",
        "<span hidden> </span>", "<input type=hidden>", "<i style='visibility:hidden'> </i>",
        "<span style='display:block'>|</span>", "<x-part>|</x-part>"]


@pytest.mark.parametrize("cut", [*CUTS, "<div>|</div>", "<p>|</p>"])
def test_no_parameter_survives_any_way_of_cutting_the_address(collector, demo_url, cut):  # noqa: F811
    """網址在每一個位置切開、換各種標籤：參數與帳密一個字都不能留下，隔壁的文字不受影響。"""
    collector.open_url(f"{demo_url}/demo/02-list.html")
    before, _, after = cut.partition("|")
    pieces = [f"{address[:i]}{before}{address[i:]}{after}" for address in ADDRESSES for i in range(len(address) + 1)]
    kinds = ["<li><a href='/view?t=ЖЩЮ'>{}</a></li>"]
    if cut in CUTS:         # 連結外面換到另一個區塊的文字，已經看不出是網址
        kinds += ["<li>前文 {} 後文</li>", "<div style='display:flex'><span>{}</span></div>"]
    page = "".join(kind.format(p) + "<li>隔壁</li>" for p in pieces for kind in kinds)
    collector.page.evaluate("html => { document.body.innerHTML = html; }", page)
    snap = collector.page_snapshot()
    assert not json.loads(snap["text"])["truncated"]
    assert not set(CODE) & set(snap["text"]), re.findall(r'"x":"[^"]*[ЖЩЮ][^"]*"', snap["text"])[:5]
    assert snap["text"].count("隔壁") == len(pieces) * len(kinds)


def test_ordinary_text_is_kept(collector, demo_url):  # noqa: F811
    collector.open_url(f"{demo_url}/demo/02-list.html")
    collector.page.evaluate("html => { document.body.innerHTML = html; }",
                            "<table><tr><td>view?abc</td><td>合約一</td><td>第 1/2 頁？對</td><td>工單 #123</td><td>Order #45 已結案</td></tr></table>"
                            "<p>說明 <b>重點</b>在這裡<br>第二行</p><p>me@example.com 12:30</p><p>完成 50%，A+B</p>"
                            "<a href='/a/b;jsessionid=ЖЩЮ'>附件.pdf</a><i id='x?t=ЖЩЮ'>字</i>")
    saved = collector.page_snapshot()["text"]
    for kept in ("合約一", "第 1/2 頁？對", "工單 #123", "Order #45 已結案", "重點", "在這裡", "第二行",
                 "me@example.com 12:30", "完成 50%，A+B", "附件.pdf", "/a/b"):
        assert kept in saved, kept
    assert "abc" not in saved and not set(CODE) & set(saved)


def test_shape_changes_with_structure_not_with_rows(collector, demo_url):  # noqa: F811
    collector.open_url(f"{demo_url}/demo/02-list.html")

    def shape(html):
        collector.page.evaluate("html => { document.body.innerHTML = html; }", html)
        return collector.page_snapshot()["shape"]
    row = "<li class=item><a href=/1>甲</a></li>"
    assert shape(f"<ul>{row}</ul>") == shape(f"<ul>{row * 9}</ul>")
    assert shape(f"<ul>{row}</ul>") != shape(f"<ol>{row}</ol>")


def test_huge_page_is_cut_to_the_limit(collector, demo_url):  # noqa: F811
    collector.open_url(f"{demo_url}/demo/02-list.html")
    collector.page.evaluate("""() => { document.body.innerHTML = '<header id=top>站名</header><main>' +
        ('<p class="alpha beta gamma">' + '字'.repeat(80) + '</p>').repeat(30000) + '</main><footer id=end>頁尾</footer>'; }""")
    snap = collector.page_snapshot()
    data = json.loads(snap["text"])
    assert len(snap["text"].encode()) <= MAX_BYTES and data["truncated"]
    assert [k["t"] for k in data["tree"]["k"]] == ["header", "main", "footer"]      # 上層結構都還在
