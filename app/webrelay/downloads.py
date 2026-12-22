"""專用視窗的下載保存，以及只接受伺服器核發識別碼的開啟功能。"""
from contextlib import contextmanager
import mimetypes
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time

from .contracts.driver import DriverError
from .filenames import clean_filename, unique_path, with_suffix_from


def downloads_folder():
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
                return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / "Downloads"


class DownloadRegistry:
    SAFE = {".xls", ".doc", ".ppt", ".zip", ".odt", ".ods", ".xml", ".pdf", ".txt", ".csv", ".xlsx", ".docx", ".pptx", ".png", ".jpg", ".jpeg", ".gif"}

    def __init__(self, *folders):
        self.roots = [Path(p).resolve() for p in folders]
        self.files = {}

    def _check(self, path):
        if not path or not path.is_file() or path.resolve() != path or not any(
                path.is_relative_to(root) for root in self.roots):
            raise ValueError("找不到檔案，或檔案不在允許的資料夾")

    def register(self, path):
        path = Path(path).resolve()
        self._check(path)
        key = secrets.token_urlsafe()
        self.files[key] = path
        return dict(id=key, name=path.name, can_open=path.suffix.lower() in self.SAFE)

    def open(self, key, *, folder):
        path = self.files.get(key)
        self._check(path)
        if not folder and path.suffix.lower() not in self.SAFE:
            raise ValueError("這種檔案只能開啟資料夾")
        self._launch(path, folder)

    @staticmethod
    def _launch(path, folder):
        if sys.platform == "win32":
            if folder:
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
            else:
                os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)] if folder else ["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent if folder else path)])


def extension(head, mime):
    if mime and mime != "application/octet-stream":
        ext = mimetypes.guess_extension(mime)
        if ext:
            return ext
    for prefix, ext in [(b"%PDF-", ".pdf"), (b"\x89PNG", ".png"), (b"\xff\xd8", ".jpg"),
                        (b"PK\x03\x04", ".zip"), (b"GIF8", ".gif")]:
        if head.startswith(prefix):
            return ext
    return ""


class Downloads:
    def __init__(self):
        self.directory = downloads_folder()
        self.run = None
        self.pending = []
        self.expected_pages = set()
        self.notify = lambda path, manual: None
        self.error = lambda reason: None
        self.types = {}
        self.progress = lambda text: None
        self.check_stop = lambda: None

    def set_run(self, folder):
        self.flush()
        self.run = folder

    def bind(self, context):
        context.on("page", self.watch)
        for page in context.pages:
            self.watch(page)

    def watch(self, page):
        page.on("download", self._queue)
        page.on("response", self._response)

    def _response(self, response):
        if response.request.resource_type == "document":
            if len(self.types) >= 64:
                self.types.pop(next(iter(self.types)))
            self.types[response.url] = response.headers.get("content-type", "").split(";")[0].lower()

    def _queue(self, download):
        if download.page in self.expected_pages:
            self.expected_pages.discard(download.page)
        else:
            # 同步 API 的 failure() 會阻塞。排到 Playwright 自己的事件迴圈，pump 只收已完成的工作。
            task = download._loop.create_task(download._impl_obj.failure())
            self.pending.append((download, self.run or self.directory, task))
            self.progress("下載中")

    @contextmanager
    def expected(self, page):
        self.expected_pages.add(page)
        try:
            yield
        finally:
            self.expected_pages.discard(page)

    def flush(self, expected=None):
        result = None
        for _ in range(len(self.pending)):
            download, folder, task = self.pending.pop(0)
            if not task.done():
                self.pending.append((download, folder, task))
                continue
            try:
                if task.cancelled() or task.result():
                    raise DriverError("下載沒有完成")
                path = self.save(download, folder)
                if download == expected:
                    result = path
            except DriverError as exc:
                self.error(str(exc))
            except Exception:
                self.error("下載沒有完成，請確認資料夾可以寫入")

        return result

    def wait_pending(self, expected=None):
        while self.pending:
            self.check_stop()
            result = self.flush(expected)
            if result or not self.pending:
                return result
            page = self.pending[0][0].page
            if page.is_closed():
                page = next((p for p in page.context.pages if not p.is_closed()), None)
                if not page:
                    raise DriverError("下載尚未完成就關閉了瀏覽器")
            page.wait_for_timeout(50)

    def save(self, download, folder, filename=None):
        if filename is not None:
            task = download._loop.create_task(download._impl_obj.failure())
            delay, told = 1, False          # 小檔幾毫秒就好，等待時間從短到長，不讓每個檔案都多等
            while not task.done():
                self.check_stop()
                download.page.wait_for_timeout(delay)
                delay = min(50, delay * 2)
                if delay >= 32 and not told and not task.done():
                    self.progress("下載中")
                    told = True
        if download.failure():
            raise DriverError("下載沒有完成")
        return self._store(download.path(), folder, filename, download.suggested_filename, download.url)

    def attached(self, page, click, folder, filename, timeout):
        """附加模式不接管下載。僅在指定步驟期間以 CDP 接收該分頁的檔案。"""
        session = page.context.new_cdp_session(page)
        began, completed = [], {}
        session.on("Browser.downloadWillBegin", began.append)
        session.on("Browser.downloadProgress", lambda e: completed.update({e["guid"]: e}))
        try:
            # allow 和 allowAndName 也會改動其他分頁。使用原生下載，完成後只複製本頁的檔案。
            session.send("Browser.setDownloadBehavior", {"behavior": "default", "eventsEnabled": True})
            click()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self.check_stop()
                if began:
                    event = began[0]
                    result = completed.get(event["guid"], {})
                    if result.get("state") == "canceled":
                        raise DriverError("下載取消了")
                    if result.get("state") == "completed":
                        source = Path(result.get("filePath") or "")
                        if not source.is_file():
                            raise DriverError("找不到下載檔案")
                        return self._store(source, folder, filename, event["suggestedFilename"], event["url"])
                page.wait_for_timeout(50)
            raise DriverError("等不到下載完成")
        finally:
            session.detach()

    def _store(self, source, folder, filename, suggested, url):
        mime = self.types.pop(url, "")
        if url.startswith("data:"):
            mime = url[5:].split(",", 1)[0].split(";")[0]
        with source.open("rb") as stream:
            head = stream.read(4096)
            name = with_suffix_from(clean_filename(filename or suggested), suggested)
            if not Path(name).suffix:
                name += extension(head, mime)
            if name.lower().endswith(".pdf") and (mime == "text/html" or
                    head.lstrip(b"\xef\xbb\xbf \r\n\t").lower().startswith((b"<!doctype html", b"<html", b"<form"))):
                raise DriverError("下載的是網頁，請重新登入後再試")
            folder.mkdir(parents=True, exist_ok=True)
            while True:
                target = unique_path(folder, name)
                try:
                    dest = target.open("xb")
                    break
                except FileExistsError:
                    continue
            try:
                with dest:
                    dest.write(head)
                    shutil.copyfileobj(stream, dest)
            except OSError:
                target.unlink(missing_ok=True)
                raise
        self.notify(target, filename is None)
        return target
