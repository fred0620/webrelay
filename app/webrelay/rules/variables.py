"""變數展開：檔名、輸出表名、URL 樣板（docs/specs/0.5.0.md §1.3）。

- `{{` 與 `}}` 是字面大括號。
- 內建變數：`{原檔名}`、`{日期}`、`{時間}`、`{日期時間}`、`{序號}`、`{流程名}`、`{date}`、`{time}`。
- 格式：`{日期:YYYY-MM}`、`{序號:3}` → `001`。
- 檔名中展開為空白的變數會變成 `無`；副檔名自動保留並經 `filenames.clean_filename` 清理。
- URL 樣板禁止主機名稱包含變數，所有值都會 percent-encode，且結果必須是 http(s) 並維持原 host。
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from ..contracts.errors import UserError
from ..filenames import clean_filename, with_suffix_from
from .dates import to_strftime

BUILTIN_VARS = frozenset({"原檔名", "日期", "時間", "日期時間", "序號", "流程名", "date", "time"})
_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]+)\}")


def extract_vars(template: str) -> list[tuple[str, str | None]]:
    """回傳樣板裡的 `(變數名, 格式或 None)` 清單（略過 `{{` / `}}`）。"""
    out: list[tuple[str, str | None]] = []
    for m in _TOKEN.finditer(template or ""):
        inner = m.group(1)
        if inner is None:
            continue
        if ":" in inner:
            name, fmt = inner.split(":", 1)
            out.append((name.strip(), fmt.strip()))
        else:
            out.append((inner.strip(), None))
    return out


def _format_builtin_date(now: datetime, name: str, fmt: str | None) -> str:
    if fmt:
        return now.strftime(to_strftime(fmt))
    if name in ("日期", "date"):
        return now.strftime("%Y%m%d")
    if name in ("時間", "time"):
        return now.strftime("%H%M%S")
    return now.strftime("%Y%m%d%H%M%S")


def _format_value(value: Any, name: str, fmt: str | None, *, empty_fallback: str = "") -> str:
    if value is None or (isinstance(value, str) and value == ""):
        return empty_fallback
    if name == "序號" or (fmt and fmt.isdigit()):
        try:
            num = int(value)
            if fmt and fmt.isdigit():
                return f"{num:0{int(fmt)}d}"
            return str(num)
        except (TypeError, ValueError):
            return str(value)
    if hasattr(value, "strftime"):
        if fmt:
            return value.strftime(to_strftime(fmt))
        return value.isoformat()
    if fmt and isinstance(value, (int, float)):
        try:
            return format(value, fmt)
        except ValueError:
            return str(value)
    text = str(value)
    return text if text != "" else empty_fallback


def expand_template(template: str, values: dict[str, Any] | None = None, *,
                    now: datetime | None = None, seq: int | None = None,
                    flow_name: str = "", orig_filename: str | None = None,
                    empty_fallback: str = "", encoder=None) -> str:
    """展開一般樣板字串。未指定的自訂變數預設變成 `empty_fallback`。"""
    now = now or datetime.now()  # noqa: DTZ005 本機時間
    vals = values or {}

    def repl(m: re.Match) -> str:
        raw = m.group(0)
        if raw == "{{":
            return "{"
        if raw == "}}":
            return "}"
        inner = m.group(1)
        if ":" in inner:
            name, fmt = inner.split(":", 1)
            name, fmt = name.strip(), fmt.strip()
        else:
            name, fmt = inner.strip(), None

        if name in ("日期", "時間", "日期時間", "date", "time"):
            result = _format_builtin_date(now, name, fmt)
        elif name == "序號":
            result = _format_value(seq if seq is not None else "", name, fmt, empty_fallback=empty_fallback)
        elif name == "流程名":
            result = flow_name if flow_name else empty_fallback
        elif name == "原檔名":
            stem = Path(orig_filename).stem if orig_filename else ""
            result = stem if stem else empty_fallback
        elif name in vals:
            result = _format_value(vals[name], name, fmt, empty_fallback=empty_fallback)
        else:
            result = empty_fallback
        return encoder(result) if encoder else result

    return _TOKEN.sub(repl, template or "")


def expand_filename(template: str, values: dict[str, Any] | None = None, *,
                    now: datetime | None = None, seq: int | None = None,
                    flow_name: str = "", orig_filename: str | None = None,
                    default_ext: str | None = None, default_name: str = "download") -> str:
    """展開下載或輸出表檔名：空值補「無」、自動保留副檔名、經過 filenames.py 清理。"""
    raw = expand_template(
        template,
        values,
        now=now,
        seq=seq,
        flow_name=flow_name,
        orig_filename=orig_filename,
        empty_fallback="無",
    )
    cleaned = clean_filename(raw, default=default_name)
    hint = orig_filename if orig_filename and Path(orig_filename).suffix else (
        f"x{default_ext}" if default_ext else None
    )
    return with_suffix_from(cleaned, hint)


def has_var_in_host(url_template: str) -> bool:
    """檢查 URL 樣板的 scheme 或 host（netloc）是否含 `{...}` 變數。"""
    parts = urlsplit(url_template or "")
    return "{" in parts.scheme or "}" in parts.scheme or "{" in parts.netloc or "}" in parts.netloc


def expand_url(url_template: str, values: dict[str, Any] | None = None, *,
               now: datetime | None = None, seq: int | None = None,
               flow_name: str = "") -> str:
    """展開 URL 樣板：禁止主機名稱有變數、值 percent-encode、維持原 host 且僅限 http(s)。"""
    parts = urlsplit(url_template or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UserError("網址樣板必須是 http 或 https 並包含主機名稱")
    if has_var_in_host(url_template):
        raise UserError("網址樣板的主機名稱不能放變數")
    expanded = expand_template(
        url_template,
        values,
        now=now,
        seq=seq,
        flow_name=flow_name,
        empty_fallback="",
        encoder=lambda s: quote(str(s), safe=""),
    )
    final = urlsplit(expanded)
    if final.scheme not in ("http", "https") or final.netloc != parts.netloc:
        raise UserError("展開後的網址與原本的網站不符")
    return expanded
