"""網頁紀錄：`<流程資料夾>/snapshots/`（docs/specs/0.5.0.md §2.2）。

只留在這台電腦：不進分享 ZIP、匯出、日誌與 repo，流程刪除時一起刪掉。
每一頁（不含網址 ? 後面的內容）最多留最近五份。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..logs import log

FOLDER = "snapshots"
KEEP = 5
MAX_BYTES = 2 * 1024 * 1024


def _code(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class PageSnapshots:
    def __init__(self, flow_dir: Path):
        self.folder = Path(flow_dir) / FOLDER

    def _files(self, page: str) -> list[Path]:
        """同一頁的紀錄，舊到新。檔名：頁面代號-時間-結構代號.json"""
        return sorted(self.folder.glob(f"{_code(page)}-*.json"))

    def save(self, snapshot: dict[str, str], *, only_if_changed: bool = False,
             now: datetime | None = None) -> Path | None:
        """存一份。`only_if_changed`：和最近一份的結構一樣就不存。太大或存不進去時略過，不影響流程。"""
        data = snapshot["text"].encode()
        shape = _code(snapshot["shape"])
        if len(data) > MAX_BYTES:
            log.warning("網頁紀錄太大，略過 bytes=%d", len(data))
            return None
        try:
            old = self._files(snapshot["page"])
            if only_if_changed and old and old[-1].stem.endswith(shape):
                return None
            self.folder.mkdir(parents=True, exist_ok=True)
            stamp = (now or datetime.now()).strftime("%Y%m%d%H%M%S%f")  # noqa: DTZ005
            path = self.folder / f"{_code(snapshot['page'])}-{stamp}-{shape}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            for extra in self._files(snapshot["page"])[:-KEEP]:
                extra.unlink(missing_ok=True)
        except OSError:
            log.warning("網頁紀錄存不進去，略過")
            return None
        return path

    def latest(self, page: str) -> dict[str, Any] | None:
        for path in reversed(self._files(page)):
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return None

    def clear(self) -> None:
        if self.folder.exists():
            shutil.rmtree(self.folder)
