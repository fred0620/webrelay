"""檔名清理：網頁下載、SAP 存檔、Excel 新檔三處共用（Gemini #11）。

- 斜線、反斜線與 Windows 不允許的字元換成「_」（不再只取最後一段：「訂單_2026/12/17.csv」→「訂單_2026_12_17.csv」）。
- 去掉控制字元、結尾的點與空白；Windows 保留名稱（CON、NUL、COM1…）前面加「_」。
- 長度有上限；清完是空的就用預設名稱。
"""
from __future__ import annotations

import re
from pathlib import Path
from .contracts.errors import UserError

BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
MAX_STEM = 120


def clean_filename(raw: str | None, default: str = "download", limit: int = MAX_STEM) -> str:
    name = BAD_CHARS.sub("_", raw or "").strip().strip(". ").strip()
    if not name.strip("._ "):
        name = default
    if name.split(".")[0].strip().lower() in RESERVED:
        name = "_" + name
    if len(name) > limit:
        suffix = Path(name).suffix if len(Path(name).suffix) <= 10 else ""
        name = name[: limit - len(suffix)].rstrip(". ") + suffix
    return name or default


def with_suffix_from(name: str, suggested: str | None) -> str:
    """檔名沒有副檔名時，補上建議檔名（例如瀏覽器下載的 suggested_filename）的副檔名。"""
    if Path(name).suffix or not suggested:
        return name
    suffix = Path(suggested).suffix
    return name + suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", suffix or "") else name


def unique_path(folder: Path, name: str, limit: int = 999) -> Path:
    """folder/name 已經存在時改成「name (2).ext」…，不覆蓋舊檔；確認結果在 folder 之內。"""
    folder = Path(folder)
    base = folder.resolve()
    stem, suffix = Path(name).stem, Path(name).suffix
    for n in range(1, limit + 1):
        candidate = folder / (name if n == 1 else f"{stem} ({n}){suffix}")
        if candidate.resolve().parent != base:
            raise UserError("檔名不能指到資料夾以外的地方")
        if not candidate.exists():
            return candidate
    raise UserError("同名的檔案太多了，請整理輸出資料夾或在檔名加上 {date}、{time}")
