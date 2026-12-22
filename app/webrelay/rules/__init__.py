"""純函式規則層（docs/specs/0.5.0.md §1）。

不能做任何檔案讀寫，也不能 import 瀏覽器、Flask、openpyxl 或驅動。
"""
from .clean import apply_clean, format_value_for_display, normalize_text, parse_typed_number
from .conditions import (
    ALL_OPS,
    DATE_OPS,
    NUMBER_OPS,
    TEXT_OPS,
    EvaluatedItem,
    PickResult,
    build_key_text,
    eval_condition,
    evaluate_pick,
    key_hash,
)
from .item_sets import Offer, alternatives, describe, offer
from .dates import last_month_range, parse_date, parse_within, subtract_months, this_month_range, within_range
from .regex_safe import MAX_REGEX_LEN, REGEX_TIMEOUT, RegexTimeoutError, check_regex, safe_search
from .steps import confirm_click, confirm_hosts, infer_url_template
from .validate import validate
from .variables import BUILTIN_VARS, expand_filename, expand_template, expand_url, extract_vars
from .yaml_loader import dump_yaml, parse_yaml_with_lines

__all__ = [
    "ALL_OPS",
    "BUILTIN_VARS",
    "DATE_OPS",
    "MAX_REGEX_LEN",
    "Offer",
    "alternatives",
    "describe",
    "offer",
    "NUMBER_OPS",
    "REGEX_TIMEOUT",
    "TEXT_OPS",
    "EvaluatedItem",
    "PickResult",
    "RegexTimeoutError",
    "apply_clean",
    "build_key_text",
    "check_regex",
    "confirm_click",
    "confirm_hosts",
    "infer_url_template",
    "dump_yaml",
    "eval_condition",
    "evaluate_pick",
    "expand_filename",
    "expand_template",
    "expand_url",
    "extract_vars",
    "format_value_for_display",
    "key_hash",
    "last_month_range",
    "normalize_text",
    "parse_date",
    "parse_typed_number",
    "parse_within",
    "parse_yaml_with_lines",
    "safe_search",
    "subtract_months",
    "this_month_range",
    "validate",
    "within_range",
]
