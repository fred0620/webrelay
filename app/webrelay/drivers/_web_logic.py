"""網頁驅動用到的純函式：座標換算、線索比對打分、按鍵名稱、檔名去重、找瀏覽器的順序。

這裡不 import Playwright，也不碰瀏覽器，方便單元測試。WebDriver（web.py）只負責把頁面上讀到的資料
交給這些函式，再把結果轉成 contracts.driver 的型別。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..contracts.driver import Box, DriverError
from ..contracts.model import Cues, ElementKind
from ..filenames import clean_filename
from ..filenames import unique_path as _unique_path

# 對到線索時的信心分數（contracts：不是用 id 對到時應低於 1）
CONFIDENCE = {"id": 1.0, "label": 0.85, "role": 0.75, "text": 0.75, "css": 0.7, "near": 0.6}

Rect = tuple[float, float, float, float]   # x, y, width, height（頁面 CSS 像素，相對於視窗內容區左上角）


# ---------- 座標 ----------

@dataclass(frozen=True)
class Metrics:
    """瀏覽器視窗的尺寸資訊（window.screenX 等，單位是 CSS 像素）。"""
    screen_x: float
    screen_y: float
    outer_width: float
    outer_height: float
    inner_width: float
    inner_height: float
    dpr: float = 1.0

    @classmethod
    def from_js(cls, data: dict[str, Any]) -> Metrics:
        def num(key: str, default: float = 0.0) -> float:
            try:
                return float(data.get(key, default))
            except (TypeError, ValueError):
                return default
        dpr = num("dpr", 1.0)
        return cls(num("screenX"), num("screenY"), num("outerWidth"), num("outerHeight"),
                   num("innerWidth"), num("innerHeight"), dpr if dpr > 0 else 1.0)


def chrome_offsets(m: Metrics) -> tuple[float, float]:
    """視窗外框到網頁內容區左上角的距離（CSS 像素）：(左邊框, 上方工具列＋分頁列)。

    左右邊框＝(outerWidth − innerWidth) / 2；下邊框視為和左右一樣寬，
    所以上方高度＝outerHeight − innerHeight − 邊框。"""
    border = max(0.0, (m.outer_width - m.inner_width) / 2)
    top = max(0.0, m.outer_height - m.inner_height - border)
    return border, top


def to_screen_box(rect: Rect, m: Metrics) -> Box:
    """頁面上的元素位置（client rect）→ 螢幕實體像素。"""
    left, top = chrome_offsets(m)
    x, y, w, h = rect
    return (round((m.screen_x + left + x) * m.dpr), round((m.screen_y + top + y) * m.dpr),
            round(w * m.dpr), round(h * m.dpr))


def window_box_from(m: Metrics) -> Box:
    """整個瀏覽器視窗（含工具列）在螢幕上的位置，實體像素。"""
    return (round(m.screen_x * m.dpr), round(m.screen_y * m.dpr),
            round(m.outer_width * m.dpr), round(m.outer_height * m.dpr))


def to_window_bounds(box: Box, dpr: float) -> dict[str, int]:
    """螢幕實體像素 → CDP Browser.setWindowBounds 用的 DIP（裝置獨立像素）。"""
    scale = dpr if dpr > 0 else 1.0
    x, y, w, h = box
    return {"left": round(x / scale), "top": round(y / scale),
            "width": max(200, round(w / scale)), "height": max(200, round(h / scale))}


def in_viewport(rect: Rect, m: Metrics) -> bool:
    """元素至少有一部分在目前看得到的範圍裡。"""
    x, y, w, h = rect
    if w <= 0 or h <= 0:
        return False
    return x + w > 0 and y + h > 0 and x < m.inner_width and y < m.inner_height


# ---------- 元素種類與線索比對 ----------

def kind_of(tag: str, input_type: str = "", role: str = "", editable: bool = False) -> ElementKind:
    tag, input_type, role = tag.lower(), input_type.lower(), role.lower()
    if role == "tab":
        return "tab"
    if role in ("menuitem", "menu"):
        return "menu"
    if tag == "table" or role in ("table", "grid"):
        return "table"
    if tag == "button" or role == "button" or (tag == "input" and input_type in ("submit", "button", "reset", "image")):
        return "button"
    if role == "link" or tag == "a":
        return "link"
    if tag in ("input", "select", "textarea") or editable or role in ("textbox", "combobox", "checkbox", "radio",
                                                                       "searchbox", "spinbutton", "listbox"):
        return "field"
    return "other"


_TRAILING = re.compile(r"[\s:：*＊]+$")
_SPACES = re.compile(r"\s+")


def normalize(text: str | None) -> str:
    """比對用：去頭尾空白、連續空白變一個、去掉結尾的冒號與必填星號、不分大小寫。"""
    if not text:
        return ""
    return _TRAILING.sub("", _SPACES.sub(" ", text).strip()).casefold()


@dataclass
class Candidate:
    """掃描到的一個元素，只留比對需要的欄位。"""
    ref: str
    id: str = ""
    testid: str = ""
    label: str = ""
    role: str = ""
    tag: str = ""
    text: str = ""
    rect: Rect | None = None
    css_hit: bool = False


def _agreement(cues: Cues, c: Candidate) -> int:
    """次要線索有幾條相符，用來在同一層的多個候選裡分高下。"""
    score = 0
    if cues.label and normalize(cues.label) == normalize(c.label):
        score += 1
    if cues.role and cues.role.lower() == c.role.lower():
        score += 1
    if cues.type and cues.type.lower() == c.tag.lower():
        score += 1
    if cues.text and normalize(cues.text) == normalize(c.text):
        score += 1
    if cues.css and c.css_hit:
        score += 1
    return score


def _best(cues: Cues, hits: list[Candidate]) -> list[Candidate]:
    if len(hits) <= 1:
        return hits
    scores = [_agreement(cues, c) for c in hits]
    top = max(scores)
    return [c for c, s in zip(hits, scores) if s == top]


def strip_id(value: str | None) -> str:
    value = (value or "").strip()
    return value.removeprefix("#")


def verify_hit(cues: Cues, label: str, text: str) -> bool:
    """驗證 id 或 css 直接命中的元素是否仍與儲存的 label／text 相符。
    stored cues 有 label 或 text 時，至少一條正規化相符才算通過；都沒有時直接通過。"""
    want_label = normalize(cues.label)
    want_text = normalize(cues.text)
    if not want_label and not want_text:
        return True
    if want_label and normalize(label) == want_label:
        return True
    if want_text and normalize(text) == want_text:
        return True
    return False


_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")
_ACTION_TAGS = frozenset({"button", "a"})
_ACTION_ROLES = frozenset({"button", "link", "tab", "menuitem", "menu"})
_FIELD_TAGS = frozenset({"input", "select", "textarea"})
_FIELD_ROLES = frozenset({"textbox", "combobox", "checkbox", "radio", "searchbox", "spinbutton", "listbox", "slider"})


def _strip_digits(text: str | None) -> str:
    return normalize(_DIGITS.sub("", text or ""))


def _elem_category(tag: str, role: str) -> str:
    t, r = (tag or "").lower(), (role or "").lower()
    if r in _ACTION_ROLES or t in _ACTION_TAGS:
        return "action"
    if r in _FIELD_ROLES or t in _FIELD_TAGS:
        return "field"
    return "other"


def fallback_accept(cues: Cues, c: Candidate) -> bool:
    """核對沒過的 id／css 在最後一層的接受條件：
    - 純文字／儲存格／表格（非按鈕、連結、輸入欄位）：tag 相同就接受。
    - 按鈕／連結：tag 與 role 相同，且去掉數字後文字相同才接受。
    - 輸入欄位：label 不同就不接受。"""
    if cues.type and cues.type.lower() != c.tag.lower():
        return False
    if cues.role and cues.role.lower() != c.role.lower():
        return False
    c_cat = _elem_category(c.tag, c.role)
    cues_cat = _elem_category(cues.type or "", cues.role or "")
    if cues.type and cues_cat == "other" and c_cat != "other":
        return False
    if c_cat == "field" or cues_cat == "field":
        return bool(cues.label) and normalize(cues.label) == normalize(c.label)
    if c_cat == "action" or cues_cat == "action":
        if cues.label:
            wl = _strip_digits(cues.label)
            if wl and wl == _strip_digits(c.label):
                return True
        if cues.text:
            wt = _strip_digits(cues.text)
            if wt and wt == _strip_digits(c.text):
                return True
        return False
    return True


def match_cues(cues: Cues, items: list[Candidate],
               anchors: list[Rect] | None = None) -> tuple[str, list[Candidate]] | None:
    """依 核對通過的 id → label → role/text → 核對通過的 css → near → 核對沒過的 id/css 順序比對。

    回傳 (用到的線索, 候選)：候選只有一個代表找到；不只一個代表同分分不出來（呼叫端丟 Ambiguous）。
    全部都對不到回 None。同一層有多個候選時，用其他線索相符的條數打分，取最高分。"""
    want_id = strip_id(cues.id)
    if want_id:
        hits = [c for c in items if want_id in (c.id, c.testid) and verify_hit(cues, c.label, c.text)]
        if hits:
            return "id", _best(cues, hits)
    if cues.label:
        want = normalize(cues.label)
        hits = [c for c in items if want and normalize(c.label) == want]
        if hits:
            return "label", _best(cues, hits)
    if cues.text or cues.role:
        skip_bare_role = not cues.text and bool(cues.label)
        if not (skip_bare_role and _elem_category(cues.type or "", cues.role or "") in ("field", "action")):
            hits = []
            for c in items:
                if cues.text and normalize(c.text) != normalize(cues.text):
                    continue
                if cues.role and cues.role.lower() != c.role.lower():
                    continue
                if cues.type and cues.type.lower() != c.tag.lower():
                    continue
                if skip_bare_role and _elem_category(c.tag, c.role) in ("field", "action"):
                    continue
                hits.append(c)
            if hits:
                return ("text" if cues.text else "role"), _best(cues, hits)
    if cues.css:
        hits = [c for c in items if c.css_hit and verify_hit(cues, c.label, c.text)]
        if hits:
            return "css", _best(cues, hits)
    if cues.near and cues.near.label and anchors:
        hits = pick_near(anchors, cues.near.side, items)
        if hits:
            return "near", hits
    if want_id:
        hits = [c for c in items if want_id in (c.id, c.testid) and fallback_accept(cues, c)]
        if hits:
            return "id", _best(cues, hits)
    if cues.css:
        hits = [c for c in items if c.css_hit and fallback_accept(cues, c)]
        if hits:
            return "css", _best(cues, hits)
    return None


def pick_near(anchors: list[Rect], side: str, items: list[Candidate], slack: float = 4.0) -> list[Candidate]:
    """在標籤（anchor）指定的一邊、同一列（或同一欄）找最近的元素。距離相同的都回傳。"""
    best: dict[str, float] = {}
    for ax, ay, aw, ah in anchors:
        for c in items:
            if c.rect is None:
                continue
            x, y, w, h = c.rect
            if w <= 0 or h <= 0:
                continue
            same_row = y < ay + ah and y + h > ay
            same_col = x < ax + aw and x + w > ax
            if side == "right" and same_row and x >= ax + aw - slack:
                dist = x - (ax + aw)
            elif side == "left" and same_row and x + w <= ax + slack:
                dist = ax - (x + w)
            elif side == "below" and same_col and y >= ay + ah - slack:
                dist = y - (ay + ah)
            elif side == "above" and same_col and y + h <= ay + slack:
                dist = ay - (y + h)
            else:
                continue
            dist = max(0.0, dist)
            if dist < best.get(c.ref, float("inf")):
                best[c.ref] = dist
    if not best:
        return []
    nearest = min(best.values())
    refs = {ref for ref, d in best.items() if d - nearest <= 1.0}
    return [c for c in items if c.ref in refs]


# ---------- 按鍵 ----------

_MODIFIERS = {"ctrl": "Control", "control": "Control", "ctl": "Control", "strg": "Control",
              "alt": "Alt", "option": "Alt", "shift": "Shift",
              "meta": "Meta", "cmd": "Meta", "command": "Meta", "win": "Meta", "windows": "Meta"}
_KEYS = {"enter": "Enter", "return": "Enter", "tab": "Tab", "esc": "Escape", "escape": "Escape",
         "backspace": "Backspace", "delete": "Delete", "del": "Delete", "insert": "Insert", "ins": "Insert",
         "space": "Space", "home": "Home", "end": "End", "pageup": "PageUp", "pagedown": "PageDown",
         "pgup": "PageUp", "pgdn": "PageDown", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft",
         "right": "ArrowRight", "arrowup": "ArrowUp", "arrowdown": "ArrowDown", "arrowleft": "ArrowLeft",
         "arrowright": "ArrowRight"}
_FKEY = re.compile(r"f([1-9]|1[0-2])")


def playwright_key(name: str) -> str:
    """「Ctrl+S」「F8」「Esc」→ Playwright 的按鍵名稱（Control+s、F8、Escape）。不認得丟 DriverError。"""
    parts = [p.strip() for p in (name or "").replace(" + ", "+").split("+")]
    if not parts or any(not p for p in parts):
        raise DriverError("不認得這個按鍵")
    *mods, main = parts
    out = []
    for mod in mods:
        mapped = _MODIFIERS.get(mod.lower())
        if not mapped:
            raise DriverError("不認得這個按鍵")
        out.append(mapped)
    low = main.lower()
    if _FKEY.fullmatch(low):
        key = low.upper()
    elif low in _KEYS:
        key = _KEYS[low]
    elif len(main) == 1:
        key = main.lower() if mods else main   # 有修飾鍵時用小寫，避免變成 Shift 組合
    else:
        raise DriverError("不認得這個按鍵")
    return "+".join([*out, key])


# ---------- 檔名 ----------

def safe_filename(raw: str | None, limit: int = 120) -> str:
    """共用的檔名清理（webrelay.filenames）。"""
    return clean_filename(raw, "download", limit)


def unique_path(folder: Path, name: str) -> Path:
    """folder/name 已經存在時改成「name (2).ext」「name (3).ext」…，不覆蓋舊檔。"""
    return _unique_path(folder, name)


def item_labels(keys: list[str], rows: list[list[str]]) -> list[str]:
    """元素迴圈的項目怎麼辨認：文字都不重複就用自己的文字；有重複時用所在列第一個「每列都不同」的欄，
    再不行就在文字後面加序號（最後手段，位置會變）。"""
    if len(set(keys)) == len(keys) and all(keys):
        return list(keys)
    width = min((len(r) for r in rows), default=0)
    for col in range(width):
        values = [r[col] for r in rows]
        if all(values) and len(set(values)) == len(values):
            return values
    return [f"{k or '項目'}（第 {i} 個）" for i, k in enumerate(keys, start=1)]


def strip_url(url: str) -> str:
    """元素所在網址只留到路徑，不留查詢參數與 #（可能含資料）。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


# ---------- 開瀏覽器 ----------

def launch_attempts(browser: str | None, env: dict[str, str]) -> list[dict[str, str]]:
    """開瀏覽器要依序嘗試的設定：指定的執行檔 → 環境變數 WEBRELAY_BROWSER → Edge → Chrome。"""
    attempts: list[dict[str, str]] = []
    for path in (browser, env.get("WEBRELAY_BROWSER")):
        if path and {"executable_path": str(path)} not in attempts:
            attempts.append({"executable_path": str(path)})
    attempts += [{"channel": "msedge"}, {"channel": "chrome"}]
    return attempts


def launch_first(launch: Callable[..., Any], attempts: list[dict[str, str]], **options: Any) -> Any:
    """依序試，第一個開得起來的就用。全部失敗丟 DriverError。"""
    for attempt in attempts:
        try:
            return launch(**attempt, **options)
        except Exception:  # noqa: BLE001 這個瀏覽器不在或打不開，換下一個
            continue
    raise DriverError("找不到 Edge 或 Chrome，請確認電腦上有安裝其中一個")
