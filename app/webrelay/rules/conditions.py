"""三值邏輯條件比對與清單篩選（docs/specs/0.5.0.md §1.1）。

項目不會默默消失：
- 無法判斷的條件回傳 `None`（`undecided`，顯示為「無法判斷」）。
- `match: all`：任一 `False` → 排除；否則任一 `None` → `undecided`；否則選中。
- `match: any`：任一 `True` → 選中；否則任一 `None` → `undecided`；否則排除。
- 執行順序：key 去重（空 key 為 `undecided`）→ 條件 → `only_new` → 穩定排序（無法解析者排最後）→ `limit`。
"""
from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ..contracts.batch import GROUP_FIELD, Level, Condition, Item
from .clean import apply_clean, normalize_text, parse_typed_number
from .dates import last_month_range, parse_date, parse_within, this_month_range, within_range
from .regex_safe import safe_search

TEXT_OPS = frozenset({
    "is", "not_is",
    "contains", "not_contains",
    "starts_with", "not_starts_with",
    "ends_with", "not_ends_with",
    "regex", "not_regex",
    "empty", "not_empty",
})
DATE_OPS = frozenset({"within", "this_month", "last_month", "between", "before", "after"})
NUMBER_OPS = frozenset({"gt", "gte", "lt", "lte", "between"})
ALL_OPS = TEXT_OPS | DATE_OPS | NUMBER_OPS


def key_hash(key_text: str) -> str:
    """本機紀錄檔用的鍵雜湊（SHA-256 of normalized key）。"""
    normalized = "\x1f".join(normalize_text(part) for part in str(key_text).split("\x1f"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def build_key_text(key_values: list[Any]) -> str:
    """將複合 key 轉為穩定文字；全部空白時回空字串（視為 undecided）。"""
    # 保留大小寫：網址與代碼的 A01、a01 可以是兩筆。做過的紀錄（key_hash）仍不分大小寫，舊紀錄才認得
    parts = [unicodedata.normalize("NFKC", "" if v is None else str(v)).strip() for v in key_values]
    if not parts or all(p == "" for p in parts):
        return ""
    return "\x1f".join(parts)


@dataclass
class EvaluatedItem:
    item: Item
    cleaned: dict[str, Any] = field(default_factory=dict)
    flagged: dict[str, str] = field(default_factory=dict)
    status: str = "selected"     # selected | excluded | undecided | skipped_seen | skipped_duplicate
    reason: str | None = None


@dataclass
class PickResult:
    selected: list[EvaluatedItem] = field(default_factory=list)
    excluded: list[EvaluatedItem] = field(default_factory=list)
    undecided: list[EvaluatedItem] = field(default_factory=list)
    skipped_seen: list[EvaluatedItem] = field(default_factory=list)
    duplicate_count: int = 0
    empty_key_count: int = 0
    total_rows: int = 0


def _eval_text(op: str, value: Any, target: Any, *, rule_name: str = "where.regex") -> bool | None:
    text = "" if value is None else str(value)
    norm_val = normalize_text(text)
    if op == "empty":
        return norm_val == ""
    if op == "not_empty":
        return norm_val != ""

    negate = op.startswith("not_")
    base = op[4:] if negate else op
    norm_target = normalize_text(target)

    if base == "is":
        hit = norm_val == norm_target
    elif base == "contains":
        hit = norm_target in norm_val
    elif base == "starts_with":
        hit = norm_val.startswith(norm_target)
    elif base == "ends_with":
        hit = norm_val.endswith(norm_target)
    elif base == "regex":
        pattern = "" if target is None else str(target)
        hit = safe_search(pattern, text, rule_name=rule_name) is not None
    else:
        return None
    return (not hit) if negate else hit


def _eval_date(op: str, value: Any, target: Any, *, today: date, fmt: str | None = None) -> bool | None:
    d = value if isinstance(value, date) else parse_date(value, fmt=fmt)
    if d is None:
        return None
    if op == "within":
        parsed = parse_within(str(target or ""))
        if not parsed:
            return None
        start, end = within_range(today, parsed[0], parsed[1])
        return start <= d <= end
    if op == "this_month":
        start, end = this_month_range(today)
        return start <= d <= end
    if op == "last_month":
        start, end = last_month_range(today)
        return start <= d <= end
    if op == "between":
        if not isinstance(target, (list, tuple)) or len(target) != 2:
            return None
        start = parse_date(target[0])
        end = parse_date(target[1])
        if start is None or end is None:
            return None
        return start <= d <= end
    if op == "before":
        limit = parse_date(target)
        if limit is None:
            return None
        return d < limit
    if op == "after":
        limit = parse_date(target)
        if limit is None:
            return None
        return d > limit
    return None


def _eval_number(op: str, value: Any, target: Any) -> bool | None:
    num = parse_typed_number(value, integer=False)
    if num is None:
        return None
    if op == "between":
        if not isinstance(target, (list, tuple)) or len(target) != 2:
            return None
        low = parse_typed_number(target[0])
        high = parse_typed_number(target[1])
        if low is None or high is None:
            return None
        return low <= num <= high
    cmp_val = parse_typed_number(target)
    if cmp_val is None:
        return None
    if op == "gt":
        return num > cmp_val
    if op == "gte":
        return num >= cmp_val
    if op == "lt":
        return num < cmp_val
    if op == "lte":
        return num <= cmp_val
    return None


def eval_condition(cond: Condition, value: Any, *, field_type: str = "text",
                   date_format: str | None = None, today: date | None = None) -> bool | None:
    """評估單一條件，回傳 True / False / None（無法判斷）。"""
    op = cond.op
    today = today or date.today()
    if op == "between":
        if field_type in ("number", "integer"):
            return _eval_number(op, value, cond.value)
        return _eval_date(op, value, cond.value, today=today, fmt=date_format)
    if op in TEXT_OPS:
        return _eval_text(op, value, cond.value, rule_name=f"{cond.field}.{op}")
    if op in DATE_OPS:
        return _eval_date(op, value, cond.value, today=today, fmt=date_format)
    if op in NUMBER_OPS:
        return _eval_number(op, value, cond.value)
    return None


def combine_results(results: list[bool | None], match_mode: str = "all") -> bool | None:
    if not results:
        return True
    if match_mode == "any":
        if any(r is True for r in results):
            return True
        if any(r is None for r in results):
            return None
        return False
    # all
    if any(r is False for r in results):
        return False
    if any(r is None for r in results):
        return None
    return True


def _clean_item_fields(item: Item, flow: Level) -> tuple[dict[str, Any], dict[str, str]]:
    cleaned: dict[str, Any] = dict(item.raw)
    flagged: dict[str, str] = {}
    for name, spec in flow.items.fields.items():
        raw_val = item.raw.get(name, "")
        val, is_flagged, raw_orig = apply_clean(
            raw_val, spec.clean, spec.type, spec.format, field_name=name
        )
        cleaned[name] = val
        if is_flagged and raw_orig is not None:
            flagged[name] = raw_orig
    return cleaned, flagged


def _sort_items(entries: list[EvaluatedItem], by: str, desc: bool, field_type: str,
                date_format: str | None) -> list[EvaluatedItem]:
    """穩定排序；空白或無法解析的值一律排在最後面（不論 desc）。"""
    def parse_sort_val(entry: EvaluatedItem) -> tuple[bool, Any]:
        raw = entry.cleaned.get(by)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return False, None
        if field_type == "date":
            d = raw if isinstance(raw, date) else parse_date(raw, fmt=date_format)
            return (d is not None), d
        if field_type in ("number", "integer"):
            n = parse_typed_number(raw, integer=(field_type == "integer"))
            return (n is not None), n
        return True, normalize_text(raw)

    parsed: list[EvaluatedItem] = []
    unparsed: list[EvaluatedItem] = []
    for entry in entries:
        ok, _val = parse_sort_val(entry)
        if ok:
            parsed.append(entry)
        else:
            unparsed.append(entry)
    parsed.sort(key=lambda e: parse_sort_val(e)[1], reverse=bool(desc))
    return parsed + unparsed


def evaluate_item(item: Item, flow: Level) -> EvaluatedItem:
    """只清理欄位與計算辨認欄，不重新套用挑選規則。"""
    key_fields = flow.items.key
    cleaned, flagged = _clean_item_fields(item, flow)
    if key_fields:
        k_vals = ["" if cleaned.get(k) is None else str(cleaned.get(k)) for k in key_fields]
        k_text = build_key_text(k_vals)
    else:
        k_vals = list(item.key_values)
        k_text = item.key or build_key_text(k_vals)

    item_copy = Item(
        index=item.index,
        raw=dict(item.raw),
        key=k_text,
        key_values=k_vals,
        page_url=item.page_url,
        row_ref=item.row_ref,
        page=item.page,
    )
    return EvaluatedItem(item=item_copy, cleaned=cleaned, flagged=flagged)


def evaluate_pick(items: list[Item], flow: Level, *,
                  history: dict[str, str] | None = None,
                  today: date | None = None) -> PickResult:
    """依 §1.1 順序評估項目：key 去重 → 條件 → only_new → 排序 → limit。"""
    today = today or date.today()
    history = history or {}
    result = PickResult(total_rows=len(items))
    seen_keys: set[str] = set()
    key_fields = flow.items.key
    candidates: list[EvaluatedItem] = []

    for item in items:
        entry = evaluate_item(item, flow)
        k_text = entry.item.key
        if key_fields and not k_text:
            result.empty_key_count += 1
            entry.status = "undecided"
            entry.reason = "缺少辨認用的欄位值，無法判斷"
            result.undecided.append(entry)
            continue

        # 讀不到組名時，不能當成「不是這一組」就默默略過
        no_group = flow.items.group is not None and not normalize_text(item.raw.get(GROUP_FIELD))
        if no_group and GROUP_FIELD in key_fields:
            entry.status = "undecided"
            entry.reason = "讀不到這一筆是哪一組，無法判斷"
            result.undecided.append(entry)
            continue

        if k_text:
            if k_text in seen_keys:
                result.duplicate_count += 1
                entry.status = "skipped_duplicate"
                entry.reason = "重複項目，已保留第一筆"
                continue
            seen_keys.add(k_text)

        if flow.pick.mode == "rules" and flow.pick.where:
            cond_results: list[bool | None] = []
            bad_fields: list[str] = []
            for cond in flow.pick.where:
                f_spec = flow.items.fields.get(cond.field)
                f_type = f_spec.type if f_spec else "text"
                f_fmt = f_spec.format if f_spec else None
                val = entry.cleaned.get(cond.field)
                verdict = eval_condition(cond, val, field_type=f_type, date_format=f_fmt, today=today)
                if no_group and cond.field == GROUP_FIELD and cond.op not in ("empty", "not_empty"):
                    verdict = None
                cond_results.append(verdict)
                if verdict is None:
                    bad_fields.append(cond.field)
            combined = combine_results(cond_results, flow.pick.match)
            if combined is None:
                entry.status = "undecided"
                entry.reason = "讀不到這一筆是哪一組，無法判斷" if no_group and bad_fields == [GROUP_FIELD] \
                    else f"欄位「{'、'.join(bad_fields)}」無法判斷"
                result.undecided.append(entry)
                continue
            if combined is False:
                entry.status = "excluded"
                entry.reason = "不符合篩選條件"
                result.excluded.append(entry)
                continue

        if flow.pick.only_new is not None and k_text:
            h = key_hash(k_text)
            prev_status = history.get(h)
            if prev_status == "ok":
                entry.status = "skipped_seen"
                entry.reason = "上次已處理完成"
                result.skipped_seen.append(entry)
                continue
            if prev_status == "failed" and not flow.pick.only_new.retry_failed:
                entry.status = "skipped_seen"
                entry.reason = "上次失敗（未勾選重試）"
                result.skipped_seen.append(entry)
                continue

        candidates.append(entry)

    if flow.pick.order is not None and flow.pick.order.by:
        by = flow.pick.order.by
        f_spec = flow.items.fields.get(by)
        candidates = _sort_items(
            candidates,
            by,
            flow.pick.order.desc,
            f_spec.type if f_spec else "text",
            f_spec.format if f_spec else None,
        )

    if flow.pick.limit is not None and flow.pick.limit >= 0:
        over = candidates[flow.pick.limit:]
        candidates = candidates[:flow.pick.limit]
        for entry in over:
            entry.status = "excluded"
            entry.reason = f"超過上限 {flow.pick.limit} 筆"
            result.excluded.append(entry)

    result.selected = candidates
    return result
