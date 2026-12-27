"""流程 YAML 驗證器（docs/specs/0.5.0.md §1.5）。

`validate(yaml_text) -> BatchFlow | list[Problem]`
一次回報所有問題（不中途停止），每筆問題附 path、行號、中文訊息與建議（打錯字自動提示最接近的鍵）。
"""
from __future__ import annotations

import difflib
import re
from typing import Any
from urllib.parse import urlsplit

from ..contracts.batch import GROUP_FIELD, BatchFlow, Problem
from .clean import CLEAN_DICT_OPS, CLEAN_SIMPLE_OPS, parse_typed_number
from .conditions import ALL_OPS, DATE_OPS, NUMBER_OPS, TEXT_OPS
from .dates import parse_date, parse_within
from .regex_safe import check_regex
from .variables import BUILTIN_VARS, extract_vars, has_var_in_host
from .steps import needs_query_confirmation
from .yaml_loader import parse_yaml_with_lines

FLOW_ID_RE = re.compile(r"^[a-z0-9]{12}$")
DRIVE_RE = re.compile(r"^[A-Za-z]:")
ALLOWED_ATTRS = frozenset({"href", "src", "title", "value", "alt"})

TOP_KEYS = frozenset({"webrelay", "id", "description", "system", "start", "inputs", "enter", "items", "pick", "each", "output", "run"})
START_KEYS = frozenset({"url"})
ITEMS_KEYS = frozenset({"from", "row", "frame", "fields", "more", "source", "url", "key", "hosts", "group", "examples"})
GROUP_KEYS = frozenset({"css", "name", "before"})
EXAMPLES_KEYS = frozenset({"wanted", "unwanted", "chosen"})
FIELD_KEYS = frozenset({"css", "attr", "type", "format", "clean", "label", "tag", "line", "section", "title", "frame", "shape"})
FIELD_TYPES = frozenset({"text", "number", "integer", "date"})
MORE_KEYS = frozenset({"next", "text", "size", "max_pages", "scroll", "max_items"})
SOURCE_KEYS = frozenset({"kind", "path", "sheet"})
PICK_KEYS = frozenset({"mode", "match", "where", "order", "limit", "only_new"})
COND_KEYS = frozenset({"field", "op", "value"})
ORDER_KEYS = frozenset({"by", "desc"})
ONLY_NEW_KEYS = frozenset({"retry_failed", "check_children"})
OPEN_KEYS = frozenset({"field", "css", "then", "find"})
DOWNLOAD_KEYS = frozenset({"css", "field", "filename", "then", "all", "empty", "folder", "optional", "find"})
OUTPUT_KEYS = frozenset({"table", "tables"})
TABLE_OUT_KEYS = frozenset({"file", "columns", "template"})
RUN_KEYS = frozenset({"trial", "trial_inner", "confirm_above", "stop_after_failures", "delay_ms", "between_items"})


TARGET = {"css", "frame", "text", "label"}
STEP_KEYS = {
    "click": TARGET | {"query", "then", "title", "state", "like", "chooses"}, "fill": TARGET | {"value"},
    "select": TARGET | {"value"}, "key": TARGET | {"value", "query", "submits"},
    "wait": TARGET | {"no_data"}, "pause": {"message"},
}


class _Validator:
    def __init__(self, lines: dict[str, int]):
        self.lines = lines
        self.prefix = ""
        self.names = set()
        self.questions = set()
        self.read_types = {}
        self.alternatives = set()
        self.tables = {}
        self.problems: list[Problem] = []

    def line(self, path: str, fallback: int | None = 1) -> int | None:
        if path in self.lines:
            return self.lines[path]
        # 往回退到父層
        cur = path
        while cur:
            if "." in cur:
                cur = cur.rsplit(".", 1)[0]
            elif "[" in cur:
                cur = cur.rsplit("[", 1)[0]
            else:
                break
            if cur in self.lines:
                return self.lines[cur]
        return fallback

    def add(self, path: str, message: str, suggestion: str | None = None, *, line: int | None = None) -> None:
        path = self.prefix + path
        self.problems.append(Problem(
            path=path,
            line=self.line(path) if line is None else line,
            message=message,
            suggestion=suggestion,
        ))

    def check_unknown_keys(self, mapping: dict[Any, Any], allowed: frozenset[str], prefix: str) -> None:
        str_allowed = sorted(allowed)
        for key in mapping:
            k = str(key)
            if k not in allowed:
                path = f"{prefix}.{k}" if prefix else k
                matches = difflib.get_close_matches(k, str_allowed, n=1, cutoff=0.5)
                suggestion = f"你是不是想寫「{matches[0]}」？" if matches else f"可用欄位：{', '.join(str_allowed)}"
                self.add(path, f"不認得的欄位「{k}」", suggestion)

    def check_rel_path(self, value: Any, path: str, *, require_ext: str | None = None) -> None:
        if not isinstance(value, str) or not value.strip():
            self.add(path, "檔案路徑不能是空白")
            return
        raw = value.strip()
        if raw.startswith(("/", "\\")) or DRIVE_RE.match(raw):
            self.add(path, "路徑必須是流程資料夾內的相對路徑", "請改成例如 files/list.xlsx，不要用絕對路徑或磁碟機代號")
            return
        parts = re.split(r"[/\\]+", raw)
        if ".." in parts:
            self.add(path, "路徑不能包含「..」跳出流程資料夾", "請把檔案放進這個流程的 files/ 資料夾再引用")
            return
        if require_ext and not raw.lower().endswith(require_ext):
            self.add(path, f"檔案必須是 {require_ext} 格式", f"請指定副檔名為 {require_ext} 的檔案")

    def check_url(self, value: Any, path: str, *, allow_vars: bool = False) -> None:
        if not isinstance(value, str) or not value.strip():
            self.add(path, "網址不能是空白")
            return
        s = value.strip()
        try:
            parts = urlsplit(s)
        except ValueError:
            self.add(path, "網址格式不正確")
            return
        if allow_vars and has_var_in_host(s):
            self.add(path, "網址樣板的主機名稱不能放變數", "變數只能放在路徑或查詢參數，例如 https://example.com/item/{代碼}")
            return
        if parts.scheme not in ("http", "https") or not parts.hostname:
            self.add(path, "網址必須是 http:// 或 https:// 開頭並包含主機名稱")

    def check_clean_steps(self, steps: Any, path: str) -> None:
        if not isinstance(steps, list):
            self.add(path, "clean 必須是清單")
            return
        for idx, step in enumerate(steps):
            sp = f"{path}[{idx}]"
            if isinstance(step, str):
                if step not in CLEAN_SIMPLE_OPS:
                    hint = difflib.get_close_matches(step, sorted(CLEAN_SIMPLE_OPS | CLEAN_DICT_OPS), n=1, cutoff=0.5)
                    sug = f"你是不是想寫「{hint[0]}」？" if hint else "可用步驟：trim、digits、after、before、replace、regex、date"
                    self.add(sp, f"不認得的清理步驟「{step}」", sug)
                continue
            if not isinstance(step, dict) or len(step) != 1:
                self.add(sp, "每個清理步驟只能是一個名稱或單一鍵物件")
                continue
            op, arg = next(iter(step.items()))
            if op not in CLEAN_DICT_OPS:
                hint = difflib.get_close_matches(str(op), sorted(CLEAN_SIMPLE_OPS | CLEAN_DICT_OPS), n=1, cutoff=0.5)
                sug = f"你是不是想寫「{hint[0]}」？" if hint else "可用步驟：trim、digits、after、before、replace、regex、date"
                self.add(sp, f"不認得的清理步驟「{op}」", sug)
                continue
            if op in ("after", "before"):
                if not isinstance(arg, str) or not arg:
                    self.add(sp, f"{op} 需要非空白文字")
            elif op == "replace":
                if not isinstance(arg, list) or len(arg) != 2 or not all(isinstance(x, str) for x in arg):
                    self.add(sp, "replace 需要兩個文字組成的清單：[原本, 換成]")
            elif op == "regex":
                err = check_regex(arg)
                if err:
                    self.add(sp, err)
            elif op == "date":
                if arg is not None and (not isinstance(arg, str) or not arg.strip()):
                    self.add(sp, "date 格式必須是非空白文字")

    def check_field_spec(self, spec: Any, path: str, *, require_css: bool = True) -> str:
        if not isinstance(spec, dict):
            self.add(path, "欄位設定必須是物件（例如 {css: \"td a\"}）")
            return "text"
        self.check_unknown_keys(spec, FIELD_KEYS, path)
        if require_css and "css" not in spec:
            self.add(f"{path}.css", "缺少 css 選擇器（若要取列本身請寫 css: \"\"）")
        elif "css" in spec and spec["css"] is not None and not isinstance(spec["css"], str):
            self.add(f"{path}.css", "css 必須是文字")
        if "attr" in spec and spec["attr"] is not None:
            attr = spec["attr"]
            if not isinstance(attr, str) or (attr not in ALLOWED_ATTRS and not attr.startswith("data-")):
                self.add(f"{path}.attr", f"不支援的屬性「{attr}」", "可用：href、src、title、value、alt 或 data-*")
        for key in ("label", "tag", "line", "section", "title", "shape"):
            if spec.get(key) is not None and not isinstance(spec[key], str):
                self.add(f"{path}.{key}", f"{key} 必須是文字")
        if spec.get("frame") is not None and not (isinstance(spec["frame"], list) and all(isinstance(x, str) for x in spec["frame"])):
            self.add(f"{path}.frame", "frame 必須是文字清單")
        if isinstance(spec.get("tag"), str) and not re.fullmatch(r"[a-z][a-z0-9-]*", spec["tag"]):
            self.add(f"{path}.tag", "tag 必須是標籤名稱，例如 td")
        f_type = spec.get("type", "text")
        if not isinstance(f_type, str) or f_type not in FIELD_TYPES:
            self.add(f"{path}.type", f"不認得的欄位型別「{f_type}」", "可用：text、number、integer、date")
            f_type = "text"
        if "format" in spec and spec["format"] is not None:
            if not isinstance(spec["format"], str) or not spec["format"].strip():
                self.add(f"{path}.format", "format 必須是非空白文字，例如 \"%d/%m/%Y\"")
        if "clean" in spec and spec["clean"] is not None:
            self.check_clean_steps(spec["clean"], f"{path}.clean")
        return f_type

    def check_template_vars(self, template: str, path: str, known_fields: set[str], *,
                            allow_orig: bool = False) -> None:
        allowed = set(BUILTIN_VARS) | known_fields
        if not allow_orig:
            allowed.discard("原檔名")
        for var_name, _fmt in extract_vars(template):
            if var_name not in allowed:
                hint = difflib.get_close_matches(var_name, sorted(allowed), n=1, cutoff=0.5)
                sug = f"你是不是想寫 {{{hint[0]}}}？" if hint else f"可用變數：{{{'}、{'.join(sorted(allowed))}}}"
                self.add(path, f"不認得的變數 {{{var_name}}}", sug)

    def check_more(self, more, path):
        if more is not None:
            if not isinstance(more, dict):
                self.add(path, "items.more 必須是物件")
            else:
                self.check_unknown_keys(more, MORE_KEYS, path)
                has_next = bool(more.get("next"))
                has_scroll = bool(more.get("scroll"))
                if has_next and has_scroll:
                    self.add(path, "more 不能同時設定 next 和 scroll", "請只選一種：換頁或捲動")
                elif not has_next and not has_scroll:
                    self.add(path, "more 需要設定 next 選擇器或 scroll: true")
                if "text" in more and (not has_next or not isinstance(more["text"], str) or not more["text"].strip()):
                    self.add(path + ".text", "more.text 是「下一頁」按鈕上的字，要和 next 一起用")
                if "size" in more and (not has_next or not isinstance(more["size"], int) or isinstance(more["size"], bool) or more["size"] < 1):
                    self.add(path + ".size", "more.size 是一頁有幾筆，必須是大於 0 的整數，要和 next 一起用")
                if "max_pages" in more and (not isinstance(more["max_pages"], int) or isinstance(more["max_pages"], bool) or more["max_pages"] < 1):
                    self.add(path + ".max_pages", "max_pages 必須是大於 0 的整數")
                if "max_items" in more and (not isinstance(more["max_items"], int) or isinstance(more["max_items"], bool) or more["max_items"] < 1):
                    self.add(path + ".max_items", "max_items 必須是大於 0 的整數")

    def check_step(self, kind, spec, path, fields):
        if kind not in STEP_KEYS or not isinstance(spec, dict):
            self.add(path, "請指定一個網頁操作步驟")
            return
        self.check_unknown_keys(spec, frozenset(STEP_KEYS[kind] | {"optional"}), path)
        required = {"message"} if kind == "pause" else {"css"}
        if kind in ("fill", "select", "key"):
            required.add("value")
        for k in (set(spec) | required) - {"query", "optional", "chooses"}:
            if not isinstance(spec.get(k), str) or not (spec[k].strip() or k == "value" and kind in ("fill", "select")):      # 空白的 value 是清空
                self.add(f"{path}.{k}", "請填入非空白文字")
        if type(spec.get("optional", False)) is not bool:
            self.add(path, "optional 必須是布林值")
        if "query" in spec and type(spec["query"]) is not bool:
            self.add(path, "query 必須是 true 或 false")
        if kind == "click":
            if spec.get("then", "none") not in ("same", "tab", "none"):
                self.add(path, "then 只能是 same、tab 或 none")
            if spec.get("state", "on") not in ("on", "off"):
                self.add(path, "state 只能是 on 或 off")
            guarded = needs_query_confirmation(spec.get("text"), spec.get("label"), spec.get("title"),
                                               selector=spec.get("css"))
            if guarded and spec.get("query") is not True:
                self.add(path, "這個操作可能改動資料。確認只是查詢後才能設定 query: true")
        if type(spec.get("chooses", False)) is not bool:
            self.add(path, "chooses 必須是 true 或 false")
        elif spec.get("chooses") and isinstance(spec.get("text"), str):
            self.check_template_vars(spec["text"], f"{path}.text", fields)
        if kind == "key" and needs_query_confirmation(spec.get("submits")) and spec.get("query") is not True:
            self.add(path, "按 Enter 可能改動資料。確認只是查詢後才能設定 query: true")
        if kind == "key" and spec.get("value") not in ("Enter", "Tab", "Escape"):
            self.add(path, "只接受 Enter、Tab、Escape")
        if re.search(r"type\s*=\s*['\"]?password", str(spec.get("css")), re.I):
            self.add(path, "不能操作密碼欄位")
        for k in ("value", "message"):
            if isinstance(spec.get(k), str):
                self.check_template_vars(spec[k], f"{path}.{k}", fields)

    def check_table(self, spec, path, tables, all_fields):
        if not isinstance(spec, dict):
            self.add(path, "read_table 需要表格設定")
            return
        self.check_unknown_keys(spec, frozenset({"name", "row", "frame", "fields", "more", "optional"}), path)
        name = spec.get("name")
        if not isinstance(name, str) or not name.strip() or name in self.names:
            self.add(path, "明細表名稱不能空白或重複")
            return
        self.names.add(name)
        fields = spec.get("fields")
        if not isinstance(fields, dict) or not fields:
            self.add(path, "明細表需要欄位")
            return
        if not isinstance(spec.get("row"), str) or not spec["row"].strip():
            self.add(path, "明細表需要列選擇器")
        if "frame" in spec and not isinstance(spec["frame"], str):
            self.add(path, "frame 必須是文字")
        for key, field in fields.items():
            if key in self.names:
                self.add(path, f"欄位「{key}」重複")
            self.check_field_spec(field, f"{path}.fields.{key}")
        self.names.update(fields)
        tables[name] = all_fields | set(fields)
        if "more" in spec:
            self.check_more(spec["more"], path + ".more")

    def check_group(self, group: Any, item_fields: set[str], field_types: dict[str, str]) -> None:
        path = "items.group"
        if not isinstance(group, dict):
            self.add(path, "items.group 必須是物件（例如 {css: section, name: {css: h2}}）")
            return
        self.check_unknown_keys(group, GROUP_KEYS, path)
        name = group.get("name")
        if not isinstance(group.get("css", ""), str):
            self.add(f"{path}.css", "items.group.css 必須是文字")
        if not isinstance(name, dict):
            self.add(f"{path}.name", "items.group.name 要寫組名在哪裡（例如 {css: h2}）")
        else:
            self.check_unknown_keys(name, frozenset({"css", "attr"}), f"{path}.name")
            if not isinstance(name.get("css", ""), str) or not isinstance(name.get("attr", ""), str):
                self.add(f"{path}.name", "組名的 css 與 attr 必須是文字")
            elif name.get("attr") and name["attr"] not in ("aria-label", "title") and not name["attr"].startswith("data-"):
                self.add(f"{path}.name.attr", f"不支援的屬性「{name['attr']}」", "可用：aria-label、title 或 data-*")
            elif not name.get("css") and (group.get("before") or not name.get("attr")):
                self.add(f"{path}.name.css", "要寫組名的 CSS 選擇器")
        if not isinstance(group.get("before", False), bool):
            self.add(f"{path}.before", "items.group.before 只能是 true 或 false")
        elif not group.get("css") and not group.get("before"):
            self.add(f"{path}.css", "items.group 要寫整組的 CSS 選擇器")
        if GROUP_FIELD in item_fields:
            self.add(path, f"用了 items.group，就不能再有叫「{GROUP_FIELD}」的欄位")
        item_fields.add(GROUP_FIELD)
        field_types[GROUP_FIELD] = "text"

    def check_examples(self, examples: Any) -> None:
        path = "items.examples"
        if not isinstance(examples, dict):
            self.add(path, "items.examples 必須是物件")
            return
        self.check_unknown_keys(examples, EXAMPLES_KEYS, path)
        for name in ("wanted", "unwanted"):
            texts = examples.get(name, [])
            if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
                self.add(f"{path}.{name}", "示範的項目必須是文字清單")
        chosen = examples.get("chosen", {})
        if not isinstance(chosen, dict) or not all(isinstance(v, str) for v in chosen.values()):
            self.add(f"{path}.chosen", "chosen 必須是文字的對照")
        else:
            self.check_unknown_keys(chosen, frozenset({"unit", "reach", "kind"}), f"{path}.chosen")

    def level(self, data, variables, level_name=""):
        enter = data.get("enter", [])
        if not isinstance(enter, list):
            self.add("enter", "前置步驟必須是清單")
        else:
            for i, step in enumerate(enter):
                if not isinstance(step, dict) or len(step) != 1:
                    self.add(f"enter[{i}]", "每次只能設定一個操作")
                else:
                    kind, spec = next(iter(step.items()))
                    self.check_step(kind, spec, f"enter[{i}].{kind}", variables)

        # items（先解析以蒐集欄位與型別）
        items = data.get("items")
        field_types: dict[str, str] = {}
        item_fields: set[str] = set()
        key_fields: list[str] = []
        from_kind: str | None = None

        if not isinstance(items, dict):
            self.add("items", "缺少 items 區塊（說明要處理哪幾筆）")
        else:
            self.check_unknown_keys(items, ITEMS_KEYS | ({"values"} if level_name else set()), "items")
            from_kind = items.get("from")
            if not isinstance(from_kind, str) or from_kind not in ("page", "list"):
                self.add("items.from", "items.from 只能是 page 或 list")
                from_kind = None
            if from_kind == "page":
                if not isinstance(items.get("row"), str) or not items["row"].strip():
                    self.add("items.row", "from: page 需要非空白的 row CSS 選擇器")
                if "frame" in items and items["frame"] is not None and not isinstance(items["frame"], str):
                    self.add("items.frame", "items.frame 必須是文字")
                fields_raw = items.get("fields")
                if not isinstance(fields_raw, dict) or not fields_raw:
                    self.add("items.fields", "from: page 至少要定義一個欄位")
                else:
                    for fname, fspec in fields_raw.items():
                        ft = self.check_field_spec(fspec, f"items.fields.{fname}")
                        item_fields.add(str(fname))
                        field_types[str(fname)] = ft
                self.check_more(items.get("more"), "items.more")
                if "group" in items:
                    self.check_group(items["group"], item_fields, field_types)
                if "examples" in items:
                    self.check_examples(items["examples"])
            elif from_kind == "list":
                for only_page in ("group", "examples"):
                    if only_page in items:
                        self.add(f"items.{only_page}", f"items.{only_page} 只能用在 from: page")
                source = items.get("source")
                if level_name:
                    rows = items.get("values")
                    if not isinstance(rows, list) or not all(isinstance(r, dict) and
                            all(isinstance(k, str) for k in r) for r in rows) or source is not None:
                        self.add("items.values", "內層清單需要固定的欄位與值")
                    else:
                        for row in rows:
                            item_fields.update(row)
                elif not isinstance(source, dict):
                    self.add("items.source", "from: list 需要設定 source")
                else:
                    self.check_unknown_keys(source, SOURCE_KEYS, "items.source")
                    skind = source.get("kind")
                    if not isinstance(skind, str) or skind not in ("paste", "excel"):
                        self.add("items.source.kind", "source.kind 只能是 paste 或 excel")
                    elif skind == "excel":
                        self.check_rel_path(source.get("path"), "items.source.path", require_ext=".xlsx")
                if "url" in items:
                    if re.fullmatch(r"\{[^{}:]+\}", str(items["url"])):
                        hosts = items.get("hosts")
                        if not isinstance(hosts, list) or not hosts or not all(
                                isinstance(h, str) and re.fullmatch(r"[\w.-]+", h) for h in hosts):
                            self.add("items.hosts", "整欄網址需要先確認所有網站主機")
                    else:
                        self.check_url(items.get("url"), "items.url", allow_vars=True)
                elif not level_name and not data.get("start"):
                    self.add("items.url", "from: list 需要設定 url 樣板或起點網頁")
                fields_raw = items.get("fields")
                if isinstance(fields_raw, dict):
                    for fname, fspec in fields_raw.items():
                        ft = self.check_field_spec(fspec, f"items.fields.{fname}", require_css=False)
                        item_fields.add(str(fname))
                        field_types[str(fname)] = ft

            key_raw = items.get("key")
            if not isinstance(key_raw, list) or not key_raw or not all(isinstance(k, str) and k.strip() for k in key_raw):
                self.add("items.key", "items.key 必須是至少包含一個欄位名稱的清單")
            else:
                key_fields = [k.strip() for k in key_raw]
                if from_kind == "page":
                    for idx, kf in enumerate(key_fields):
                        if kf not in item_fields:
                            self.add(f"items.key[{idx}]", f"key 欄位「{kf}」不在 items.fields 裡")
                else:
                    for kf in key_fields:
                        item_fields.add(kf)
                        field_types.setdefault(kf, "text")

            if from_kind == "list" and isinstance(items.get("url"), str):
                self.check_template_vars(items["url"], "items.url", item_fields | variables)
                if re.fullmatch(r"\{[^{}:]+\}", items["url"]) and items["url"][1:-1] not in item_fields:
                    self.add("items.url", "完整網址必須來自清單欄位")

        # start
        start = data.get("start")
        if start is not None:
            if not isinstance(start, dict):
                self.add("start", "start 必須是物件（例如 {url: \"https://example.com\"}）")
            else:
                self.check_unknown_keys(start, START_KEYS, "start")
                self.check_url(start.get("url"), "start.url", allow_vars=True)
                if isinstance(start.get("url"), str):
                    self.check_template_vars(start["url"], "start.url", variables)
        elif not level_name and (from_kind == "page" or enter):
            self.add("start", "from: page 需要設定 start.url")

        # pick
        pick = data.get("pick")
        if pick is not None:
            if not isinstance(pick, dict):
                self.add("pick", "pick 必須是物件")
            else:
                self.check_unknown_keys(pick, PICK_KEYS, "pick")
                mode = pick.get("mode", "all")
                if not isinstance(mode, str) or mode not in ("all", "rules", "ask"):
                    self.add("pick.mode", "pick.mode 只能是 all、rules 或 ask")
                match = pick.get("match", "all")
                if not isinstance(match, str) or match not in ("all", "any"):
                    self.add("pick.match", "pick.match 只能是 all 或 any")
                where = pick.get("where")
                if where is not None:
                    if not isinstance(where, list):
                        self.add("pick.where", "pick.where 必須是條件清單")
                    else:
                        for idx, cond in enumerate(where):
                            cp = f"pick.where[{idx}]"
                            if not isinstance(cond, dict):
                                self.add(cp, "每個條件必須是物件")
                                continue
                            self.check_unknown_keys(cond, COND_KEYS, cp)
                            cf = cond.get("field")
                            op = cond.get("op")
                            val = cond.get("value")
                            if not isinstance(cf, str) or not cf.strip():
                                self.add(f"{cp}.field", "條件缺少 field")
                                ftype = "text"
                            elif from_kind == "page" and cf not in item_fields:
                                self.add(f"{cp}.field", f"欄位「{cf}」不在 items.fields 裡")
                                ftype = "text"
                            else:
                                ftype = field_types.get(cf, "text")
                            if not isinstance(op, str) or op not in ALL_OPS:
                                hint = difflib.get_close_matches(str(op or ""), sorted(ALL_OPS), n=1, cutoff=0.5)
                                sug = f"你是不是想寫「{hint[0]}」？" if hint else None
                                self.add(f"{cp}.op", f"不認得的比較方式「{op}」", sug)
                                continue
                            def uses_input(v):
                                return isinstance(v, str) and any("{" + name + "}" in v for name in variables)

                            # 型別與運算子檢查
                            if op == "between":
                                if ftype not in ("date", "number", "integer"):
                                    self.add(f"{cp}.op", "between 只能用在日期或數字欄位", f"請在欄位「{cf}」加上 type: date 或 type: number")
                                elif not isinstance(val, list) or len(val) != 2:
                                    self.add(f"{cp}.value", "between 需要兩個值的清單：[起, 迄]")
                                elif ftype == "date":
                                    if any(not uses_input(v) and parse_date(v) is None for v in val):
                                        self.add(f"{cp}.value", "between 的日期格式不正確")
                                else:
                                    if any(not uses_input(v) and parse_typed_number(v) is None for v in val):
                                        self.add(f"{cp}.value", "between 的上下限必須是數字")
                            elif op in (DATE_OPS - {"between"}) and ftype != "date":
                                self.add(f"{cp}.op", f"日期條件「{op}」只能用在 type: date 的欄位", f"請在欄位「{cf}」加上 type: date")
                            elif op in (NUMBER_OPS - {"between"}) and ftype not in ("number", "integer"):
                                self.add(f"{cp}.op", f"數字條件「{op}」只能用在 number 或 integer 欄位", f"請在欄位「{cf}」加上 type: number")
                            elif uses_input(val):
                                continue
                            elif op in ("regex", "not_regex"):
                                err = check_regex(val)
                                if err:
                                    self.add(f"{cp}.value", err)
                            elif op == "within":
                                if not parse_within(str(val or "")):
                                    self.add(f"{cp}.value", "within 格式必須像 7 days、2 weeks 或 3 months")
                            elif op in ("before", "after"):
                                if parse_date(val) is None:
                                    self.add(f"{cp}.value", f"{op} 的日期格式不正確")
                            elif op in ("gt", "gte", "lt", "lte"):
                                if parse_typed_number(val) is None:
                                    self.add(f"{cp}.value", f"{op} 的比較值必須是數字")
                order = pick.get("order")
                if order is not None:
                    if not isinstance(order, dict):
                        self.add("pick.order", "pick.order 必須是物件（{by: 欄位, desc: true}）")
                    else:
                        self.check_unknown_keys(order, ORDER_KEYS, "pick.order")
                        by = order.get("by")
                        if not isinstance(by, str) or (from_kind == "page" and by not in item_fields):
                            self.add("pick.order.by", f"排序欄位「{by}」不在 items.fields 裡")
                        if "desc" in order and not isinstance(order["desc"], bool):
                            self.add("pick.order.desc", "desc 必須是 true 或 false")
                if "limit" in pick and pick["limit"] is not None:
                    if not isinstance(pick["limit"], int) or isinstance(pick["limit"], bool) or pick["limit"] < 1:
                        self.add("pick.limit", "limit 必須是大於 0 的整數")
                only_new = pick.get("only_new")
                if only_new is not None:
                    if not isinstance(only_new, dict):
                        self.add("pick.only_new", "only_new 必須是物件（例如 {retry_failed: true}）")
                    else:
                        self.check_unknown_keys(only_new, ONLY_NEW_KEYS, "pick.only_new")
                        if type(only_new.get("check_children", True)) is not bool:
                            self.add("pick.only_new.check_children", "請填入布林值")
                        if "retry_failed" in only_new and not isinstance(only_new["retry_failed"], bool):
                            self.add("pick.only_new.retry_failed", "retry_failed 必須是 true 或 false")

        # each
        each = data.get("each")
        clash = self.names & item_fields
        if GROUP_FIELD not in self.questions:                # 內層清單自己的組別蓋過外層的
            clash -= {GROUP_FIELD}
        if clash:
            self.add("inputs", "問題名稱不能與清單欄位重複")
        all_fields = item_fields | variables
        if level_name:
            all_fields.add(level_name + ".序號")
        self.names.update(item_fields)
        if not self.actions(each, all_fields, from_kind, "each"):
            self.add("each", "each 至少要包含一個 read、read_table 或 download 動作")
        return all_fields, from_kind


    def check_find(self, spec: dict, path: str) -> None:
        """find 由工具產生。壞掉的不能用：缺了特徵會變成什麼都符合。"""
        find = spec.get("find")
        if find is None:
            return
        want = find.get("want") if isinstance(find, dict) else None
        lists = ("words", "signs", "classes")
        rules = find.get("choose", []) if isinstance(find, dict) else None
        near = find.get("near", {}) if isinstance(find, dict) else None
        ok = (isinstance(near, dict) and all(k in ("column", "line", "before", "after", "section", "title", "slot", "file") and isinstance(v, str) for k, v in near.items())
              and isinstance(want, dict) and isinstance(want.get("tag"), str) and re.fullmatch(r"[a-z][a-z0-9-]*", want["tag"])
              and isinstance(want.get("text"), str) and isinstance(want.get("file"), bool)
              and all(isinstance(want.get(k), list) and all(isinstance(x, str) for x in want[k]) for k in lists)
              and all(type(find.get(k, False)) is bool for k in ("self", "direct"))
              and isinstance(find.get("strip", []), list) and all(isinstance(x, str) for x in find.get("strip", []))
              and isinstance(rules, list) and all(isinstance(r, dict) and (
                  r.get("by") in ("name", "heading", "exact") and isinstance(r.get("text"), str) and r["text"]
                  or r.get("by") == "any"
                  or r.get("by") == "nth" and type(r.get("index")) is int and r["index"] >= 0) for r in rules))
        if not ok:
            self.add(f"{path}.find", "這一段是工具產生的，內容不完整", "刪掉這個流程步驟，重新指一次")
        elif not isinstance(spec.get("css"), str):
            self.add(f"{path}.css", "有 find 時也要有 css")

    def actions(self, each, all_fields, from_kind, path):
        tables = self.tables
        has_work = False
        if not isinstance(each, list) or not each:
            self.add(path, "步驟需要非空白清單")
        else:
            for idx, entry in enumerate(each):
                ep = f"{path}[{idx}]"
                if isinstance(entry, dict) and "when" in entry:
                    self.check_unknown_keys(entry, {"when", "steps", "else"}, ep)
                    cond = entry["when"]
                    if not isinstance(cond, dict):
                        self.add(ep, "when 需要條件")
                    elif set(cond) in ({"exists"}, {"not_exists"}):
                        css = next(iter(cond.values()))
                        if not isinstance(css, str) or not css.strip():
                            self.add(ep, "條件需要選擇器")
                    elif (set(cond) != COND_KEYS or not isinstance(cond["field"], str)
                          or cond["field"] not in all_fields or not isinstance(cond["op"], str)
                          or cond["op"] not in ALL_OPS):
                        self.add(ep, "條件欄位或運算子無效")
                    elif cond["op"] in ("regex", "not_regex") and check_regex(cond["value"]):
                        self.add(ep, "正規表示式無效")
                    # 兩支都從進入 when 前的欄位開始。只有同層互斥的 read 能共用輸出欄。
                    before = all_fields.copy()
                    outer = self.alternatives
                    has_work |= self.actions(entry.get("steps"), all_fields, from_kind, ep + ".steps")
                    if "else" in entry:
                        self.alternatives = outer | ((all_fields - before) & self.read_types.keys())
                        visible = before.copy()
                        has_work |= self.actions(entry["else"], visible, from_kind, ep + ".else")
                        self.alternatives = outer
                        all_fields.update(visible)
                    continue
                if not isinstance(entry, dict) or len(entry) != 1:
                    self.add(ep, "each 的每一項只能設定一個動作")
                    continue
                kind, spec = next(iter(entry.items()))
                if isinstance(spec, dict) and kind in ("download", "read_table") and type(spec.get("optional", False)) is not bool:
                    self.add(ep, "optional 必須是布林值")
                if kind == "for_each":
                    has_work = True
                    if not isinstance(spec, dict):
                        self.add(ep, "for_each 需要設定")
                        continue
                    self.check_unknown_keys(spec, {"name", "items", "pick", "each", "enter", "empty"}, ep)
                    name = spec.get("name")
                    if not isinstance(name, str) or not name.strip() or name in self.names:
                        self.add(ep, "清單名稱不能空白或重複")
                        continue
                    if spec.get("empty", "ok") not in ("ok", "fail"):
                        self.add(ep, "empty 只能是 ok 或 fail")
                    self.names.add(name)
                    prefix = self.prefix
                    self.prefix += ep + ".for_each."
                    tables[name], _ = self.level(spec, all_fields, name)
                    self.prefix = prefix
                elif kind in STEP_KEYS:
                    self.check_step(kind, spec, f"{ep}.{kind}", all_fields)
                elif kind == "read_table":
                    has_work = True
                    self.check_table(spec, ep + ".read_table", tables, all_fields)
                elif kind == "open":
                    if not isinstance(spec, dict):
                        self.add(f"{ep}.open", "open 必須是物件")
                        continue
                    self.check_unknown_keys(spec, OPEN_KEYS, f"{ep}.open")
                    self.check_find(spec, f"{ep}.{kind}")
                    has_css = isinstance(spec.get("css"), str)
                    has_field = isinstance(spec.get("field"), str) and bool(spec["field"].strip())
                    if "css" in spec and spec["css"] is not None and not isinstance(spec["css"], str):
                        self.add(f"{ep}.open.css", "css 必須是文字")
                    if not has_field and not has_css:
                        self.add(f"{ep}.open", "open 需要指定 field 或 css")
                    elif spec.get("field") is not None and not isinstance(spec.get("field"), str):
                        self.add(f"{ep}.open.field", "open.field 必須是文字")
                    elif has_field and from_kind == "page" and spec["field"] not in all_fields:
                        self.add(f"{ep}.open.field", f"欄位「{spec['field']}」不在 items.fields 裡")
                    if "then" in spec and (not isinstance(spec["then"], str) or spec["then"] not in ("same", "tab", "none")):
                        self.add(f"{ep}.open.then", "open.then 只能是 same、tab 或 none")
                elif kind == "read":
                    has_work = True
                    if not isinstance(spec, dict) or not spec:
                        self.add(f"{ep}.read", "read 至少要定義一個欄位")
                        continue
                    for rname, rspec in spec.items():
                        kind_name = self.check_field_spec(rspec, f"{ep}.read.{rname}")
                        signature = (kind_name, rspec.get("format") if isinstance(rspec, dict) else None)
                        if rname in self.alternatives and rname not in all_fields:
                            if self.read_types[rname] != signature:
                                self.add(f"{ep}.read.{rname}", f"兩個分支的「{rname}」型別與格式必須相同")
                        elif rname in self.names:
                            self.add(f"{ep}.read.{rname}", f"欄位「{rname}」重複")
                        self.read_types.setdefault(rname, signature)
                        all_fields.add(str(rname))
                        self.names.add(str(rname))
                elif kind == "download":
                    has_work = True
                    if not isinstance(spec, dict):
                        self.add(f"{ep}.download", "download 必須是物件")
                        continue
                    self.check_unknown_keys(spec, DOWNLOAD_KEYS, f"{ep}.download")
                    if type(spec.get("all", False)) is not bool or (spec.get("all") and not spec.get("css")):
                        self.add(ep, "all 必須是布林值，全部下載需要 css")
                    if spec.get("empty", "fail") not in ("ok", "fail"):
                        self.add(ep, "empty 只能是 ok 或 fail")
                    self.check_find(spec, f"{ep}.{kind}")
                    has_css = isinstance(spec.get("css"), str)
                    has_field = isinstance(spec.get("field"), str) and bool(spec["field"].strip())
                    if "css" in spec and spec["css"] is not None and not isinstance(spec["css"], str):
                        self.add(f"{ep}.download.css", "css 必須是文字")
                    if not has_css and not has_field:
                        self.add(f"{ep}.download", "download 需要指定 css 或 field")
                    elif spec.get("field") is not None and not isinstance(spec.get("field"), str):
                        self.add(f"{ep}.download.field", "download.field 必須是文字")
                    elif has_field and from_kind == "page" and spec["field"] not in all_fields:
                        self.add(f"{ep}.download.field", f"欄位「{spec['field']}」不存在")
                    if "folder" in spec:
                        folder = spec["folder"]
                        if (not isinstance(folder, str) or DRIVE_RE.match(folder) or "\\" in folder
                                or any(part.strip() in ("", ".", "..") for part in folder.split("/"))):
                            self.add(ep, "資料夾需為相對路徑，不能包含 ..")
                        else:
                            self.check_template_vars(folder, ep + ".folder", all_fields)
                    if "filename" in spec and spec["filename"] is not None:
                        if not isinstance(spec["filename"], str):
                            self.add(f"{ep}.download.filename", "filename 必須是文字")
                        else:
                            self.check_template_vars(spec["filename"], f"{ep}.download.filename", all_fields | ({"檔序"} if spec.get("all") else set()), allow_orig=True)
                    if "then" in spec and (not isinstance(spec["then"], str) or spec["then"] not in ("download", "same", "tab", "none")):
                        self.add(f"{ep}.download.then", "download.then 只能是 download、same、tab 或 none")
                else:
                    hint = difflib.get_close_matches(str(kind), ["open", "read", "download"], n=1, cutoff=0.5)
                    sug = f"你是不是想寫「{hint[0]}」？" if hint else "可用動作：open、read、download"
                    self.add(f"{ep}.{kind}", f"不認得的動作「{kind}」", sug)
        return has_work

    def validate_dict(self, data: Any) -> BatchFlow | None:
        if not isinstance(data, dict):
            self.add("", "流程檔最外層必須是鍵值物件", line=1)
            return None

        self.check_unknown_keys(data, TOP_KEYS, "")

        # webrelay
        if type(data.get("webrelay")) is not int or data.get("webrelay") != 1:
            self.add("webrelay", "webrelay 版本必須是 1", "請加上 webrelay: 1")

        # id
        fid = data.get("id")
        if not isinstance(fid, str) or not FLOW_ID_RE.match(fid):
            self.add("id", "id 必須是 12 碼小寫英數字", "例如：k3v9q2m7x4pd（存檔時也可由工具自動產生）")

        # description
        if "description" in data and data["description"] is not None and not isinstance(data["description"], str):
            self.add("description", "description 必須是文字")

        # system
        if data.get("system") != "web":
            self.add("system", "0.5.0 的 system 必須是 web", "請寫 system: web")

        inputs = data.get("inputs", {})
        if not isinstance(inputs, dict):
            self.add("inputs", "inputs 必須是物件")
            inputs = {}
        for name, question in inputs.items():
            if not isinstance(name, str) or not isinstance(question, dict):
                self.add("inputs", "每個問題需要名稱和設定")
                continue
            self.check_unknown_keys(question, frozenset({"label", "default"}), f"inputs.{name}")
            if not isinstance(question.get("label"), str) or not isinstance(question.get("default", ""), str):
                self.add(f"inputs.{name}", "問題及預設值必須是文字")
        variables = set(map(str, inputs))
        self.names.update(variables)
        self.questions = variables
        all_fields, from_kind = self.level(data, variables)
        tables = self.tables

        # output
        output = data.get("output")
        if output is not None:
            if not isinstance(output, dict):
                self.add("output", "output 必須是物件")
            else:
                self.check_unknown_keys(output, OUTPUT_KEYS, "output")
                extra = output.get("tables", [])
                sheets = {"data"} if output.get("table") else set()
                if not isinstance(extra, list):
                    self.add("output.tables", "明細工作表必須是清單")
                else:
                    for i, t in enumerate(extra):
                        path = f"output.tables[{i}]"
                        if not isinstance(t, dict):
                            self.add(path, "工作表設定必須是物件")
                            continue
                        self.check_unknown_keys(t, frozenset({"from", "sheet", "columns"}), path)
                        source, sheet, cols = t.get("from"), t.get("sheet"), t.get("columns")
                        if not isinstance(source, str) or source not in tables:
                            self.add(path, "找不到指定的明細表")
                            continue
                        if not isinstance(sheet, str) or not sheet.strip() or len(sheet) > 31 or sheet.casefold() in sheets or re.search(r"[\[\]:*?/\\]", sheet):
                            self.add(path, "工作表名稱重複或無效")
                        else:
                            sheets.add(sheet.casefold())
                        if (not isinstance(cols, list) or not cols or
                                not all(isinstance(k, str) and k in all_fields | tables[source] for k in cols)
                                or len(set(cols)) != len(cols)):
                            self.add(path, "工作表欄位重複或不存在")
                table = output.get("table")
                if table is not None:
                    if not isinstance(table, dict):
                        self.add("output.table", "output.table 必須是物件")
                    else:
                        self.check_unknown_keys(table, TABLE_OUT_KEYS, "output.table")
                        fname = table.get("file")
                        if not isinstance(fname, str) or not fname.strip():
                            self.add("output.table.file", "輸出檔名不能是空白")
                        else:
                            if "/" in fname or "\\" in fname or ".." in fname or DRIVE_RE.match(fname.strip()):
                                self.add("output.table.file", "輸出檔名不能包含路徑分隔符或「..」", "請只寫檔名，例如 報表_{日期}.xlsx")
                            self.check_template_vars(fname, "output.table.file", all_fields, allow_orig=False)
                        cols = table.get("columns")
                        if isinstance(cols, list):
                            if not cols:
                                self.add("output.table.columns", "columns 至少要有一個欄位")
                            seen_cols: set[str] = set()
                            for idx, col in enumerate(cols):
                                c = str(col)
                                if c in seen_cols:
                                    self.add(f"output.table.columns[{idx}]", f"輸出欄名「{c}」重複了")
                                seen_cols.add(c)
                                if from_kind == "page" and c not in all_fields:
                                    self.add(f"output.table.columns[{idx}]", f"欄位「{c}」不存在於 items 或 read")
                        elif isinstance(cols, dict):
                            if not cols:
                                self.add("output.table.columns", "columns 至少要有一個欄位")
                            seen_targets: set[str] = set()
                            for src_col, dst_col in cols.items():
                                if from_kind == "page" and str(src_col) not in all_fields:
                                    self.add(f"output.table.columns.{src_col}", f"欄位「{src_col}」不存在於 items 或 read")
                                d = str(dst_col)
                                if d in seen_targets:
                                    self.add(f"output.table.columns.{src_col}", f"輸出欄名「{d}」重複了")
                                seen_targets.add(d)
                        else:
                            self.add("output.table.columns", "columns 必須是欄位名稱清單")
                        tmpl = table.get("template")
                        if tmpl is not None:
                            self.check_rel_path(tmpl, "output.table.template", require_ext=".xlsx")

        # run
        run = data.get("run")
        if run is not None:
            if not isinstance(run, dict):
                self.add("run", "run 必須是物件")
            else:
                self.check_unknown_keys(run, RUN_KEYS, "run")
                if run.get("between_items", "reload") not in ("stay", "reload"):
                    self.add("run.between_items", "只能是 stay 或 reload")
                for key in ("trial_inner", "confirm_above"):
                    if key in run and (type(run[key]) is not int or run[key] < 0):
                        self.add("run." + key, "請填入 0 以上的整數")
                if "trial" in run and (not isinstance(run["trial"], int) or isinstance(run["trial"], bool) or run["trial"] < 0):
                    self.add("run.trial", "trial 必須是 0 以上的整數")
                if "stop_after_failures" in run and (not isinstance(run["stop_after_failures"], int) or isinstance(run["stop_after_failures"], bool) or run["stop_after_failures"] < 1):
                    self.add("run.stop_after_failures", "stop_after_failures 必須是大於 0 的整數")
                if "delay_ms" in run and (not isinstance(run["delay_ms"], int) or isinstance(run["delay_ms"], bool) or run["delay_ms"] < 0):
                    self.add("run.delay_ms", "delay_ms 必須是 0 以上的整數")

        if self.problems:
            return None
        return BatchFlow.from_dict(data)


def validate(yaml_text: str) -> BatchFlow | list[Problem]:
    """驗證 flow.yaml。成功回傳 BatchFlow，失敗一次回傳全部 Problem 清單。"""
    data, lines, load_problems = parse_yaml_with_lines(yaml_text)
    if data is None and load_problems:
        return load_problems
    validator = _Validator(lines)
    validator.problems.extend(load_problems)
    flow = validator.validate_dict(data)
    if validator.problems:
        return validator.problems
    assert flow is not None
    return flow
