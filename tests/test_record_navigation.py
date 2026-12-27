"""以新文件的初始狀態執行錄製腳本，模擬 Python 尚未更新狀態時的點擊。"""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js")
def test_click_before_python_sets_watch_state():
    script = Path(__file__).parents[1] / "app/webrelay/drivers/_web_record.js"
    subprocess.run(["node", "-e", """
const handlers = {}, reports = [];
global.window = global.document = global;
global.location = {href:"https://example.test/"};
global.addEventListener = (event, fn) => { const old = handlers[event]; handlers[event] = (e) => { old?.(e); fn(e); }; };
global.__webrelayScan = () => ({item:{}, metrics:{}});
global.__webrelayReport = event => reports.push(event);
new Function(require("fs").readFileSync(process.argv[1], "utf8"))();
handlers.click({target:{type:"button"}});
window.__webrelayWatching = false;
handlers.click({target:{type:"button"}});
require("assert").deepStrictEqual(reports.map(x => x.kind).filter(k => k !== "hello"), ["click"]);
""", str(script)], check=True)
