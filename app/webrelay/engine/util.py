"""引擎用的小工具：時間、流程與步驟 id、步驟走訪、{變數} 展開、數字解析、步驟狀態。

這些都是純函式，不碰驅動、不碰執行緒，方便單獨測試。
"""
from __future__ import annotations

import fnmatch
import math
import re
from datetime import datetime
from typing import Iterable, Iterator
from urllib.parse import urlsplit

from ..contracts.messages import StepState
from ..contracts.model import Anchor, Cues, Flow, ITEM, Step

_SLUG = re.compile(r"[^a-z0-9]+")
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
SAVES_WORDS = ("儲存", "過帳", "存檔", "save", "post", "submit")


class Stopped(Exception):
    """使用者按了停止；工作執行緒收到後在下一個檢查點結束。"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def make_flow_id(name: str, taken: Iterable[str], when: datetime | None = None) -> str:
    """英文名稱轉成小寫英數與連字號；中文或空的名稱用 flow-YYYYMMDD-HHMM；重複時加 -2、-3。"""
    when = when or datetime.now()
    base = _SLUG.sub("-", name.lower()).strip("-")
    if not base or not re.search(r"[a-z]", base) or not name.isascii():
        base = f"flow-{when:%Y%m%d-%H%M}"
    taken = set(taken)
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def walk(steps: list[Step], depth: int = 0) -> Iterator[tuple[Step, int]]:
    """依序走訪所有步驟（loop 的子步驟 depth+1）。"""
    for step in steps:
        yield step, depth
        if step.steps:
            yield from walk(step.steps, depth + 1)


def find_step(steps: list[Step], step_id: str) -> tuple[list[Step], int] | None:
    """找出步驟所在的清單與位置（可能在 loop 裡）。"""
    for i, step in enumerate(steps):
        if step.id == step_id:
            return steps, i
        if step.steps:
            hit = find_step(step.steps, step_id)
            if hit:
                return hit
    return None


def next_step_id(flow: Flow) -> str:
    numbers = [int(s.id[1:]) for s, _ in walk(flow.steps) if re.fullmatch(r"s\d+", s.id or "")]
    return f"s{max(numbers, default=0) + 1}"


def step_number(flow: Flow, step_id: str) -> int:
    """給人看的「第 N 步」：依走訪順序從 1 起算。"""
    for n, (step, _) in enumerate(walk(flow.steps), start=1):
        if step.id == step_id:
            return n
    return 0


def expand(template: str | None, values: dict[str, str], when: datetime | None = None) -> str:
    """把 {名稱} 換成值；{date}＝YYYYMMDD、{time}＝HHMMSS；不認得的名稱保留原樣。"""
    if template is None:
        return ""
    when = when or datetime.now()
    builtin = {"date": f"{when:%Y%m%d}", "time": f"{when:%H%M%S}"}

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key in values and values[key] is not None:
            return str(values[key])
        return builtin.get(key, m.group(0))
    return _PLACEHOLDER.sub(sub, template)


def placeholders(text: str | None) -> list[str]:
    return _PLACEHOLDER.findall(text or "")


def parse_number(text: object) -> float | None:
    """「1,200」「 3 」「-5.5」都轉成數字；不是數字回 None。"""
    if text is None:
        return None
    raw = str(text).strip().replace(",", "").replace("，", "")
    if not raw:
        return None
    try:
        val = float(raw)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d")


def is_date(text: str) -> bool:
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(text.strip(), fmt)
            return True
        except ValueError:
            continue
    return False


def safe_fullmatch(pattern: str, text: str) -> bool:
    """整串比對；格式本身寫錯（re.error）時不怪使用者的值，當作符合（存檔驗證會擋格式）。"""
    try:
        return re.fullmatch(pattern, text) is not None
    except re.error:
        return True


def same_cues(a: Cues, b: Cues) -> bool:
    """兩組線索是不是同一個元素：有 id 就比 id，沒有就比標籤＋種類＋文字。"""
    if a.id or b.id:
        return bool(a.id) and a.id == b.id
    return (a.label, a.type, a.role, a.text) == (b.label, b.type, b.role, b.text) and bool(a.label or a.text)


def looks_like_save(*texts: str | None) -> bool:
    joined = " ".join(t for t in texts if t).lower()
    return any(word in joined for word in SAVES_WORDS)


def badges(step: Step) -> list[str]:
    out = []
    if step.value and step.value.kind in ("var", "column", "item"):
        out.append("var")
    if step.action == "loop":
        out.append("loop")
    if step.check or step.action == "check":
        out.append("check")
    if step.safe_point:
        out.append("safe")
    if step.saves_data:
        out.append("saves")
    return out


def step_states(flow: Flow, status: dict[str, str]) -> list[StepState]:
    out = []
    for step, depth in walk(flow.steps):
        mode = "manual" if step.action == "manual" else step.mode
        out.append(StepState(id=step.id, title=step.title, system=step.system or flow.system,
                             action=step.action, mode=mode, status=status.get(step.id, "pending"),
                             depth=depth, badges=badges(step)))
    return out


# ---------- 錨點比對 ----------

_LOCAL_PORT = re.compile(r"^(https?://(?:127\.0\.0\.1|localhost))(?::(?:\d+|\*))?(?=/|$)", re.IGNORECASE)


def normalize_url(url: str) -> str:
    raw = (url or "").split("#", 1)[0].split("?", 1)[0]
    return _LOCAL_PORT.sub(r"\1", raw)


def anchor_matches(anchor: Anchor | None, sig: dict | None) -> bool:
    """比對目前頁面特徵是否符合迴圈起點頁的 Anchor（只比 URL／交易代碼／標題；marker 由呼叫端定位）。"""
    if anchor is None or sig is None:
        return True
    if anchor.url:
        sig_url = (sig.get("url") or "").split("#", 1)[0].split("?", 1)[0]
        a_clean = anchor.url.split("#", 1)[0].split("?", 1)[0]
        if a_clean.startswith("/"):
            if not fnmatch.fnmatch(urlsplit(sig_url).path, a_clean):
                return False
        elif not (fnmatch.fnmatch(normalize_url(sig_url), normalize_url(a_clean))
                  or fnmatch.fnmatch(sig_url, a_clean)):
            return False
    if anchor.tcode:
        if (sig.get("tcode") or "").strip().casefold() != anchor.tcode.strip().casefold():
            return False
    if not anchor.url and not anchor.tcode and anchor.title:
        sig_title = (sig.get("title") or "").strip()
        if sig_title and anchor.title.strip() not in sig_title and not fnmatch.fnmatch(sig_title, anchor.title):
            return False
    return True


# ---------- 草稿 ----------

NEEDS_ELEMENT = {"input", "click", "read", "download", "copy_table", "special"}


def _complete(step: Step) -> bool:
    """草稿只留完整的步驟（存檔時模型會完整驗證）。"""
    if step.action in NEEDS_ELEMENT and not step.element:
        return False
    if step.action == "input" and step.value is None:
        return False
    if step.action == "copy_table" and step.output is None:
        return False
    if step.action == "check" and not (step.check and step.check.rules):
        return False
    if step.action == "key" and not step.args.get("key"):
        return False
    if step.action == "loop":
        if not step.steps:
            return False
        if step.loop == "elements":
            return bool(step.item)
        return bool(step.over)
    return True


def complete_steps(steps: list[Step]) -> list[Step]:
    out = []
    for step in steps:
        if step.steps:
            step.steps = complete_steps(step.steps)
        if _complete(step):
            out.append(step)
    return out


def uses_source(flow: Flow, name: str) -> bool:
    return any((s.action == "loop" and s.over == name) or
               (s.value and s.value.kind == "column" and s.value.source == name) for s, _ in walk(flow.steps))


def parse_tsv(text: str) -> tuple[list[str], list[list[str]]]:
    """從 Excel 複製的多列（Tab 分隔、引號包住含換行的格子）。回傳 (標題, 資料列)。"""
    import csv
    import io
    rows = [r for r in csv.reader(io.StringIO((text or "").lstrip("\ufeff"), newline=""), delimiter="\t")
            if any(c.strip() for c in r)]
    if not rows:
        return [], []
    return [h.strip() for h in rows[0]], rows[1:]
