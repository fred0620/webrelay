"""不同的項目卻得到同樣的內容（docs/specs/0.5.0.md 規則 20）。

只存摘要，不存網址與內容：`page` 是開啟後的網址，`files` 是這一筆自己下載的整組檔案，`read` 是讀到的值。
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from pathlib import Path

SUSPECT = "_待確認"    # 內容可疑的檔案移到輸出資料夾的這裡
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


class Repeats:
    """同一份清單裡，依序比對每一筆；連續一樣的先扣著，確認沒問題才記成做完。"""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], list[tuple[str, dict[str, str]]]] = {}
        self._last: dict[str, str] = {}
        self.held: list[tuple[object, Callable[[], None] | None]] = []

    def see(self, name: str, prints: dict[str, str], result: object = None,
            record: Callable[[], None] | None = None) -> str | None:
        """回傳備註。網址、讀到的值、檔案都一樣才算同樣的內容；只有檔案一樣可能是共用附件，只提醒。"""
        keys = [(k, prints[k]) for k in ("files", "page") if prints.get(k)]
        others = [entry for k in keys for entry in self._seen.get(k, ())]
        twin = next((other for other, old in others if old == prints), None)
        if prints != self._last:
            self.release()              # 連續是和上一筆比；更早以前見過的只寫備註
        self._last = prints
        self.held.append((result, record))
        if not keys:
            self.release()              # 沒有證據（失敗、只讀清單）：不算，也打斷連續
        if twin is not None:
            return f"和「{twin}」的內容一樣"
        for k in keys:                  # 只記第一次出現的，備註才會都指向同一筆
            self._seen.setdefault(k, []).append((name, prints))
        same_files = next((other for other, old in others if old.get("files") and old["files"] == prints.get("files")), None)
        return f"下載的檔案和「{same_files}」一樣" if same_files is not None else None

    @property
    def suspicious(self) -> bool:
        return len(self.held) >= LIMIT

    def release(self) -> None:
        """確認不是重複，或使用者說繼續：把扣著的記成做完。"""
        for _, record in self.held:
            if record:
                record()
        self.held = []
