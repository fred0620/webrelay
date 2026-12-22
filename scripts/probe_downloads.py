"""比較兩款瀏覽器的磁碟路徑及下載清單。僅使用暫存設定檔與本機假資料。"""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from playwright.sync_api import sync_playwright


def probe(browser, exe, native):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        out = root / "out"
        out.mkdir()
        profile = root / "browser"
        (profile / "Default").mkdir(parents=True)
        (profile / "Default/Preferences").write_text(json.dumps({
            "download": {"default_directory": str(out), "prompt_for_download": False}}))
        context = browser.launch_persistent_context(profile, executable_path=str(exe), headless=True,
                                                    accept_downloads=True, downloads_path=out)
        page = context.pages[0]
        print(exe.name, page.evaluate("navigator.userAgent"), "native", native, flush=True)
        if native != "playwright":
            session = context.new_cdp_session(page)
            session.send("Browser.setDownloadBehavior", {"behavior": native, "downloadPath": str(out),
                                                         "eventsEnabled": True})
        for i, tab in enumerate([page, context.new_page()]):
            tab.set_content(f'<a download="報告.pdf" href="data:application/pdf,%25PDF-1.4-{i}">save</a>')
            with tab.expect_download(timeout=10000) as event:
                tab.locator("a").click()
            print("suggested", event.value.suggested_filename, "failure", event.value.failure())
            tab.wait_for_timeout(500)
        def files():
            return sorted((p.name, p.read_bytes().decode()[-1]) for p in out.iterdir() if p.is_file())
        before = files()
        context.close()
        time.sleep(1)
        print("after", files())
        with sqlite3.connect(profile / "Default" / "History") as db:
            history = [(Path(path).name, Path(path).exists(), state)
                              for path, state in db.execute("select target_path,state from downloads")]
            print(f"::notice::{exe.name} {native} before={before} after={files()} history={history}", flush=True)


if __name__ == "__main__":
    with sync_playwright() as pw:
        for key, rel in [("CHROME", "Google/Chrome/Application/chrome.exe"),
                         ("EDGE", "Microsoft/Edge/Application/msedge.exe")]:
            path = os.environ.get(key) or next(str(Path(os.environ[x]) / rel)
                                                for x in ("ProgramFiles", "ProgramFiles(x86)")
                                                if (Path(os.environ[x]) / rel).exists())
            for use_native in ("playwright", "allow", "default"):
                probe(pw.chromium, Path(path), use_native)
