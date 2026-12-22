"""不同的項目卻得到同樣的內容（docs/specs/0.5.0.md 規則 20）。

只存摘要，不存網址與內容：`page` 是開啟後的網址，`files` 是這一筆自己下載的整組檔案，`read` 是讀到的值。
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

LIMIT = 3       # 連續這麼多筆一樣就停下來問


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def file_digest(paths: Iterable[Path]) -> str | None:
    """整組檔案的摘要。各筆都附同一份說明、但其他檔案不同時，整組就不同。"""
    found = []
    for path in paths:
        try:
            with path.open("rb") as fh:
                found.append(hashlib.file_digest(fh, "sha256").hexdigest())
        except OSError:
            return None         # 檔案已被移走就不比，不能當成一樣
    return digest(sorted(found)) if found else None


def same(a: dict[str, str], b: dict[str, str]) -> bool:
    """檔案一樣就算一樣；只有網址一樣時，下載的檔案或讀到的值不同就不算。"""
    if a.get("files") and b.get("files"):
        return a["files"] == b["files"]
    return bool(a.get("page")) and a.get("page") == b.get("page") and a.get("read") == b.get("read")


class Repeats:
    """同一份清單裡，依序比對每一筆。"""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], list[tuple[str, dict[str, str]]]] = {}
        self._run = 0
        self.asked = False

    def see(self, name: str, prints: dict[str, str]) -> str | None:
        """回傳內容相同的前一筆名稱；沒有就回 None。"""
        keys = [(k, prints[k]) for k in ("files", "page") if prints.get(k)]
        if not keys:
            self._run = 0
            return None
        twin = next((other for k in keys for other, old in self._seen.get(k, ()) if same(prints, old)), None)
        self._run = self._run + 1 if twin is not None else 1
        if twin is None:        # 只記第一次出現的，備註才會都指向同一筆
            for k in keys:
                self._seen.setdefault(k, []).append((name, prints))
        return twin

    def should_ask(self) -> bool:
        """連續三筆一樣時回 True，只問一次。"""
        if self.asked or self._run < LIMIT:
            return False
        self.asked = True
        return True
