"""使用者貼上的代碼或網址清單：分出欄位與每一筆，從兩個網址例子找出代碼在哪一段（docs/specs/0.5.0.md §3.2 Card 1）。"""
from __future__ import annotations

import csv
import io
import re
from urllib.parse import quote, urlsplit

HEADERS = re.compile(r"\S{0,6}(代碼|代號|編號|編碼|號碼|名稱|網址|連結|日期|年度)|公司|code|id|no\.?|name|url|link|date", re.I)
WEB = re.compile(r"https?://[^\s/]+", re.I)


def parse(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """貼上的文字 → (欄位名稱, 每一筆)。第一列看起來是欄位名稱時才當成名稱；值一律是文字，00123 不會變成 123。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    rows = [[" ".join(c.split()) for c in row] for row in csv.reader(io.StringIO(text), delimiter="\t")]
    rows = [r for r in rows if any(r)]
    if len(rows) == 1 and len(rows[0]) == 1 and not WEB.match(rows[0][0]):       # 一行寫完的：0050、0056, 2330
        rows = [[c] for c in re.split(r"[,，、;；\s]+", rows[0][0]) if c]
    if not rows:
        return [], []
    width = max(map(len, rows))
    rows = [r + [""] * (width - len(r)) for r in rows]
    first, rest = rows[0], rows[1:]
    titled = bool(rest) and all(first) and len(set(first)) == width and not any(re.search(r"\d", c) for c in first) and (
        any(HEADERS.fullmatch(c) for c in first) or all(re.search(r"\d", r[0]) for r in rest))
    if titled:
        names, rows = [re.sub(r"[{}:]", "", c).strip() or f"欄{i}" for i, c in enumerate(first, 1)], rest
    else:
        names = ["網址" if all(WEB.match(r[0]) for r in rows) else "代碼", *(f"欄{i}" for i in range(2, width + 1))]
    return names, [dict(zip(names, r, strict=True)) for r in rows]


def web_column(names: list[str], rows: list[dict[str, str]]) -> str | None:
    """整欄都是網址的那一欄。"""
    return next((n for n in names if rows and all(WEB.match(r[n]) for r in rows)), None)


def hosts(rows: list[dict[str, str]], column: str) -> list[str]:
    return sorted({(urlsplit(r[column]).hostname or "").lower() for r in rows})


def find_template(names: list[str], rows: list[dict[str, str]], one: str, two: str) -> str | None:
    """兩筆的網址只差代碼那一段：回傳「https://…/fund/{代碼}」。看不出來就是 None，不猜。

    同一個代碼在網址裡出現好幾次時，先試全部都換，再試只換其中一段；換完兩個網址要完全一樣。"""
    head = re.match(r"https?://[^/?#]+", one)
    if not head or not two.startswith(head[0]) or one == two:
        return None
    found: list[str] = []
    for name in names:
        texts = sorted({r[name] for r in rows if r[name]}, key=len, reverse=True)
        for text in (t for t in texts if t in one or quote(t, safe="") in one):
            for shown in dict.fromkeys((quote(text, safe=""), text)):
                spots = [m.start() for m in re.finditer(re.escape(shown), one) if m.start() >= head.end()]
                for places in ([spots] if len(spots) < 2 else [spots, *([s] for s in spots)]):
                    if not places:
                        continue
                    cut, at = [], 0
                    for s in places:
                        if s < at:
                            break
                        cut.append(one[at:s])
                        at = s + len(shown)
                    cut.append(one[at:])
                    if any(quote(o, safe="").join(cut) == two or o.join(cut) == two for o in texts if o != text):
                        found.append((f"{{{name}}}").join(c.replace("{", "%7B").replace("}", "%7D") for c in cut))
    return found[0] if len(set(found)) == 1 else None
