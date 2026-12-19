"""只在記憶體暫存一次匯入。檢視結果永遠不包含名稱、值或路徑。"""
from __future__ import annotations

from collections import Counter
from contextlib import suppress
import json
import math
import re
import secrets
import time
from urllib.parse import urlsplit

from ..contracts.driver import DriverError

LIMIT = 5 * 1024 * 1024
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
SAME = {"strict": "Strict", "lax": "Lax", "none": "None", "no_restriction": "None"}


def domain(value):
    if not isinstance(value, str):
        return None
    host = value.lower().removeprefix(".")
    if len(host) > 253 or "." not in host or host.rsplit(".", 1)[1].isdigit():
        return None
    return host if all(LABEL.fullmatch(x) for x in host.split(".")) else None


def normalize(row):
    if not isinstance(row, dict):
        return None
    host = domain(row.get("domain"))
    name, value, path = row.get("name"), row.get("value"), row.get("path", "/")
    if not host or not name or not all(isinstance(x, str) for x in (name, value, path)):
        return None
    if not path.startswith("/") or re.search(r"[\x00-\x1f\x7f;]", name + value + path) or re.search(r"[=\s]", name):
        return None
    expires = row.get("expirationDate", row.get("expires", -1))
    try:
        expires = float(expires)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(expires) or (expires != -1 and expires <= time.time()):
        return None
    host_only = row.get("hostOnly", not row["domain"].startswith("."))
    scope = "." + host if host_only is False else host
    item = dict(name=name, value=value, path=path, domain=scope, expires=expires,
                secure=row.get("secure") is True, httpOnly=row.get("httpOnly") is True)
    same = SAME.get(str(row.get("sameSite")).lower()) if row.get("sameSite") else None
    if same:
        item["sameSite"] = same
    return item


def parse(raw):
    if len(raw) > LIMIT:
        raise DriverError("檔案不可超過 5 MB")
    try:
        text = raw.decode("utf-8-sig").strip()
        if text.startswith("["):
            rows = json.loads(text)
        else:
            rows = []
            for line in text.splitlines():
                private = line.startswith("#HttpOnly_")
                if line.startswith("#") and not private:
                    continue
                fields = line.removeprefix("#HttpOnly_").split("\t")
                if len(fields) != 7:
                    continue
                site, include_subdomains, path, secure, expires, name, value = fields
                rows.append(dict(domain=site, hostOnly=include_subdomains != "TRUE", name=name,
                                 value=value, path=path, httpOnly=private,
                                 secure=secure == "TRUE", expires=-1 if expires == "0" else expires))
        valid = [c for row in rows if (c := normalize(row))]
    except (UnicodeError, ValueError, RecursionError):
        valid = []
    if not valid:
        raise DriverError("沒有有效的登入資料，請確認格式、網站和到期日。")
    return valid


class LoginImport:
    def __init__(self):
        self.connection = None
        self.token = None
        self.deadline = 0
        self.rows = []
        self.sites = {}

    def discard(self):
        if self.connection is not None:
            with suppress(Exception):
                self.connection.close()
        self.__init__()

    def cancel(self, token):
        if self.token and token == self.token:
            self.discard()

    def expire(self):
        if self.token and time.monotonic() >= self.deadline:
            self.discard()

    def inspect(self, host, raw=None):
        self.discard()
        if host.mode != "dedicated":
            raise DriverError("請先改用專用視窗")
        if raw is not None:
            self.rows = parse(raw)
            counts = Counter(domain(c["domain"]) for c in self.rows)
        else:
            host.connect()
            try:
                self.connection = host._pw.chromium.connect_over_cdp(host.channel, no_defaults=True, timeout=30000)
                for page in self.connection.contexts[0].pages:
                    url = urlsplit(page.url)
                    if url.scheme == "https" and domain(url.hostname) and not url.username and not url.password:
                        self.sites[url.hostname] = page
                counts = {site: None for site in self.sites}
                if not counts:
                    raise DriverError("請先開啟要匯入的 HTTPS 網站。")
            except Exception:
                self.discard()
                raise DriverError("找不到可用的網站，請確認瀏覽器授權、HTTPS 分頁和公司政策。") from None
        self.token = secrets.token_urlsafe(32)
        self.deadline = time.monotonic() + 300
        return {"token": self.token, "hosts": [{"host": h, "count": n} for h, n in sorted(counts.items())]}

    def apply(self, host, token, hosts):
        self.expire()
        if not self.token or not isinstance(token, str) or not secrets.compare_digest(token, self.token):
            raise DriverError("請重新選擇登入來源，匯入期限為 5 分鐘。")
        try:
            if host.mode != "dedicated" or not isinstance(hosts, list) or not hosts or not all(domain(h) == h and h for h in hosts):
                raise DriverError("請選擇要匯入的網站")
            if self.connection is not None:
                if len(hosts) != 1 or hosts[0] not in self.sites:
                    raise DriverError("請選擇一個網站")
                site = hosts[0]
                page = self.sites[site]
                if page.is_closed() or urlsplit(page.url).hostname != site or urlsplit(page.url).scheme != "https":
                    raise DriverError("分頁已變更，請重新選擇網站")
                rows = []
                for item in page.context.cookies(page.url):
                    cookie = normalize(item)
                    if cookie:
                        scope = item["domain"]
                        if scope == site or (scope.startswith(".") and (site == scope[1:] or site.endswith(scope))):
                            cookie["domain"] = scope
                            rows.append(cookie)
                if not rows:
                    raise DriverError("選取的網站沒有有效登入資料")
            else:
                rows = [c for c in self.rows if domain(c["domain"]) in hosts and (c["expires"] == -1 or c["expires"] > time.time())]
                if set(hosts) != {domain(c["domain"]) for c in rows}:
                    raise DriverError("選取的網站沒有有效登入資料")
        finally:
            self.discard()
        host.connect()
        host.context.add_cookies(rows)
        failed = []
        unverified = []
        for site in dict.fromkeys(hosts):
            page = host.context.new_page()
            host.track(page)
            try:
                page.goto("https://" + site + "/", wait_until="domcontentloaded", timeout=15000)
                destination = urlsplit(page.url).hostname or ""
                if (destination != site and not destination.endswith("." + site)) or any(
                        frame.locator('input[type="password"]:visible').count() for frame in page.frames):
                    failed.append(site)
            except Exception:
                unverified.append(site)
        result = {"needs_login": failed}
        if unverified:
            result["unverified"] = unverified
        return result
