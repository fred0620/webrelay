"""把排好序的項目組合變成使用者看得懂的選項（docs/specs/0.5.0.md §2.1）。

只決定「先選哪一個、列出哪幾個、怎麼說」；計分在 drivers/_web_items.js。
畫面上不顯示機率。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..contracts.batch import ItemSet

SURE = 0.8          # 第一名至少要這麼確定
LEAD = 0.3          # 而且要領先第二名這麼多，才預先選好
MAX_CHOICES = 3
LEAST = 0.03        # 比這個還不可能的不列出來，免得使用者困惑


@dataclass
class Offer:
    question: str
    choices: list[tuple[str, ItemSet]] = field(default_factory=list)
    preselected: ItemSet | None = None


def describe(option: ItemSet) -> str:
    text = _describe(option)
    return f"{text}（另有 {option.unclear} 個分不出來，不會處理）" if option.unclear else text


def _describe(option: ItemSet) -> str:
    """例如「第 5 週」的 12 個、整頁共 60 個、只要 PDF，整頁共 48 個。"""
    if option.group_name:
        where = f"「{option.group_name}」的 {option.count} 個"
    elif option.reach == "group":
        where = f"點的這一組，共 {option.count} 個"
    elif option.group is not None:
        where = f"整頁共 {option.count} 個"
    else:
        where = f"這一排共 {option.count} 個"
    if option.kind == "ext":
        return f"只要 {str(option.value).upper()}，{where}"
    if option.kind == "label":
        return f"只要「{option.value}」，{where}"
    if option.kind == "class":
        return f"只要和點的同一種，{where}"
    return where


# 縮小範圍的說法，越容易看懂的越先列
PLAIN = {"ext": 0, "label": 1, "class": 2}


def alternatives(sets: list[ItemSet], current: ItemSet) -> list[tuple[str, ItemSet]]:
    """已經選了一種時，旁邊列出的另外兩種：換範圍（這一組／整頁）、換種類（只要 PDF／全部）。

    這樣每一種組合都換得到，又不用一次列出全部。
    """
    def first(match):
        found = [s for s in sets if s is not current and s.probability >= LEAST / 10 and match(s)]
        return min(found, key=lambda s: (PLAIN.get(s.kind, -1), -s.probability), default=None)

    same_unit = [s for s in sets if (s.unit, s.row) == (current.unit, current.row) or s.group == current.group]
    out = []
    for option in (first(lambda s: s in same_unit and s.reach == current.reach and s.kind != current.kind),
                   first(lambda s: s in same_unit and s.reach != current.reach and (s.kind, s.value) == (current.kind, current.value)),
                   *sets):
        if option is None or option is current or (option.probability < LEAST and len(out) >= 2):
            continue
        text = describe(option)
        if text != describe(current) and all(text != other for other, _ in out):
            out.append((text, option))
        if len(out) == MAX_CHOICES - 1:
            break
    return out


def offer(sets: list[ItemSet]) -> Offer:
    """選項最多三個，說法不重複。不夠確定時不預選。"""
    choices: list[tuple[str, ItemSet]] = []
    # 差不多可能的縮小方式，先列看得懂的：「只要 PDF」比「只要和點的同一種」清楚
    ranked = sorted(sets, key=lambda s: (s.kind != "all" and s is not sets[0], PLAIN.get(s.kind, -1) if s is not sets[0] else -1,
                                         -s.probability))
    for option in ranked:
        # 「只要 PDF」一看就懂，機率低一點也值得列
        if choices and option.probability < (LEAST / 3 if option.kind in ("ext", "label") else LEAST):
            continue
        text = describe(option)
        if all(text != other for other, _ in choices):
            choices.append((text, option))
        if len(choices) == MAX_CHOICES:
            break
    if not choices:
        return Offer("這裡找不到同一種的項目。改點清單裡別的地方試試看")
    first = sets[0]
    second = sets[1].probability if len(sets) > 1 else 0.0
    if not first.unclear and not first.mixed and first.probability >= SURE and first.probability - second >= LEAD:
        return Offer(f"找到{choices[0][0]}。", choices, first)
    return Offer("有幾種可能，你要哪一種？", choices)
