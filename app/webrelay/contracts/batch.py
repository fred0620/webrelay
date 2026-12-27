"""v0.5.0 批次抓資料流程的資料結構與驅動合約（docs/specs/0.5.0.md）。

流程檔是 flow.yaml（`webrelay: 1`），與 0.3 的 JSON 流程並存。
本檔只定形狀與 Protocol；驗證、條件、清理、變數展開在 rules/ 實作。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, Protocol, runtime_checkable

FieldType = Literal["text", "number", "integer", "date"]
ItemStatus = Literal["pending", "running", "ok", "failed", "skipped", "undecided", "partial"]
FromKind = Literal["page", "list"]
PickMode = Literal["all", "rules", "ask"]
MatchMode = Literal["all", "any"]
ThenMode = Literal["same", "tab", "none", "download"]


def _clean_dict(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None and v != [] and v != {}}


@dataclass
class Problem:
    """YAML 或流程設定的一個問題。一次回報全部問題，不中途停止。"""
    path: str = ""
    line: int | None = None
    message: str = ""
    suggestion: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _clean_dict({
            "path": self.path,
            "line": self.line,
            "message": self.message,
            "suggestion": self.suggestion,
        })

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Problem":
        return cls(
            path=str(data.get("path", "")),
            line=int(data["line"]) if data.get("line") is not None else None,
            message=str(data.get("message", "")),
            suggestion=str(data["suggestion"]) if data.get("suggestion") is not None else None,
        )


@dataclass
class StartSpec:
    url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _clean_dict({"url": self.url})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StartSpec":
        return cls(url=data.get("url"))


@dataclass
class FieldSpec:
    """一個要讀取或清理的欄位。css 為空字串 "" 代表列元素本身。"""
    css: str = ""
    attr: str | None = None
    type: FieldType = "text"
    format: str | None = None
    clean: list[Any] = field(default_factory=list)
    label: str | None = None           # 旁邊寫的名稱（「金額」）。對不上時改找同名的，找不到就是找不到
    tag: str | None = None             # 有 label 時，要的是哪一種標籤
    line: str | None = None            # 同一欄有好幾列時，是第一格寫著什麼的那一列
    section: str | None = None         # 同一頁有好幾個同名的：在哪個小標題底下
    title: str | None = None           # 小標題上面的標題（整頁的標題）
    frame: list[str] | None = None     # 沒有名稱時，周圍固定的字的順序
    shape: str | None = None           # 沒有名稱時，路徑上的結構；多一欄少一欄時不拿同位置的

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"css": self.css}
        if self.attr:
            out["attr"] = self.attr
        if self.type and self.type != "text":
            out["type"] = self.type
        if self.format:
            out["format"] = self.format
        if self.clean:
            out["clean"] = list(self.clean)
        if self.label:
            out["label"] = self.label
        if self.tag:
            out["tag"] = self.tag
        if self.line is not None:
            out["line"] = self.line
        if self.section is not None:
            out["section"] = self.section
        if self.title is not None:
            out["title"] = self.title
        if self.frame:
            out["frame"] = list(self.frame)
        if self.shape:
            out["shape"] = self.shape
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FieldSpec":
        return cls(
            css="" if data.get("css") is None else str(data.get("css")),
            attr=data.get("attr"),
            type=data.get("type") or "text",
            format=data.get("format"),
            clean=list(data.get("clean") or []),
            label=data.get("label"), tag=data.get("tag"), line=data.get("line"), section=data.get("section"), title=data.get("title"), frame=data.get("frame"), shape=data.get("shape"),
        )


@dataclass
class MoreSpec:
    """分頁或往下捲動載入更多。"""
    next: str | None = None
    text: str | None = None            # 按鈕寫什麼（「下一頁」）。有它就認字，next 只說是哪一種標籤
    size: int | None = None            # 建立時一頁有幾筆。只用來判斷「這一頁好像還沒到齊」
    max_pages: int | None = None
    scroll: bool = False
    max_items: int | None = None

    def to_dict(self) -> dict[str, Any]:
        if self.scroll:
            return _clean_dict({"scroll": True, "max_items": self.max_items})
        return _clean_dict({"next": self.next, "text": self.text, "size": self.size, "max_pages": self.max_pages})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MoreSpec":
        return cls(
            next=data.get("next"),
            text=data.get("text"),
            size=data.get("size"),
            max_pages=data.get("max_pages"),
            scroll=bool(data.get("scroll", False)),
            max_items=data.get("max_items"),
        )


@dataclass
class ListSource:
    """from: list 的來源。path 必須是流程資料夾底下的相對路徑。"""
    kind: Literal["paste", "excel"] = "paste"
    path: str | None = None
    sheet: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _clean_dict({"kind": self.kind, "path": self.path, "sheet": self.sheet})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ListSource":
        return cls(kind=data.get("kind") or "paste", path=data.get("path"), sheet=data.get("sheet"))


GROUP_FIELD = "組別"


@dataclass
class GroupSpec:
    """項目分成好幾組時，每一筆的「組別」從哪裡讀。css 空白代表列本身；before 代表組名是前面的同層標題。"""
    css: str = ""
    name: FieldSpec = field(default_factory=FieldSpec)
    before: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"css": self.css, "name": self.name.to_dict(), **({"before": True} if self.before else {})}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GroupSpec":
        return cls(css=str(data.get("css") or ""), name=FieldSpec.from_dict(data.get("name") or {}),
                   before=bool(data.get("before", False)))


@dataclass
class ExamplesSpec:
    """使用者點過的項目與選到的組合，改版後可以重新排序。只存項目上看得到的文字。"""
    wanted: list[str] = field(default_factory=list)
    unwanted: list[str] = field(default_factory=list)
    chosen: dict[str, str] = field(default_factory=dict)      # unit、reach、kind

    def to_dict(self) -> dict[str, Any]:
        return _clean_dict({"wanted": list(self.wanted), "unwanted": list(self.unwanted), "chosen": dict(self.chosen)})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExamplesSpec":
        return cls(wanted=[str(x) for x in data.get("wanted") or []], unwanted=[str(x) for x in data.get("unwanted") or []],
                   chosen={str(k): str(v) for k, v in (data.get("chosen") or {}).items()})


@dataclass
class ItemsSpec:
    """要處理哪些項目。YAML 鍵名是 `from`，Python 屬性是 `from_kind`。"""
    from_kind: FromKind = "page"
    row: str | None = None
    frame: str | None = None
    fields: dict[str, FieldSpec] = field(default_factory=dict)
    more: MoreSpec | None = None
    source: ListSource | None = None
    url: str | None = None
    key: list[str] = field(default_factory=list)
    values: list[dict[str, Any]] | None = None
    hosts: list[str] = field(default_factory=list)
    group: GroupSpec | None = None
    examples: ExamplesSpec | None = None

    def reads(self) -> dict[str, dict[str, Any]]:
        """收集時每一列要讀的欄位，含組別。"""
        out: dict[str, dict[str, Any]] = {k: {"css": v.css, "attr": v.attr} for k, v in self.fields.items()}
        if self.group is not None:
            out[GROUP_FIELD] = {"group": {"css": self.group.css, "before": self.group.before,
                                          "name": {"css": self.group.name.css, "attr": self.group.name.attr}}}
        return out

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"from": self.from_kind}
        if self.from_kind == "page":
            if self.row is not None:
                out["row"] = self.row
            if self.frame:
                out["frame"] = self.frame
            if self.fields:
                out["fields"] = {k: v.to_dict() for k, v in self.fields.items()}
            if self.group is not None:
                out["group"] = self.group.to_dict()
            if self.more is not None:
                out["more"] = self.more.to_dict()
            if self.examples is not None:
                out["examples"] = self.examples.to_dict()
        else:
            if self.values is not None:
                out["values"] = self.values
            if self.source is not None:
                out["source"] = self.source.to_dict()
            if self.url is not None:
                out["url"] = self.url
            if self.fields:
                out["fields"] = {k: v.to_dict() for k, v in self.fields.items()}
        if self.hosts:
            out["hosts"] = self.hosts
        if self.key:
            out["key"] = list(self.key)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ItemsSpec":
        fields_raw = data.get("fields") or {}
        more_raw = data.get("more")
        source_raw = data.get("source")
        return cls(
            from_kind=data.get("from") or "page",
            row=data.get("row"),
            frame=data.get("frame"),
            fields={k: FieldSpec.from_dict(v) for k, v in fields_raw.items()},
            more=MoreSpec.from_dict(more_raw) if isinstance(more_raw, dict) else None,
            source=ListSource.from_dict(source_raw) if isinstance(source_raw, dict) else None,
            url=data.get("url"),
            key=list(data.get("key") or []),
            values=data.get("values"),
            hosts=list(data.get("hosts") or []),
            group=GroupSpec.from_dict(data["group"]) if isinstance(data.get("group"), dict) else None,
            examples=ExamplesSpec.from_dict(data["examples"]) if isinstance(data.get("examples"), dict) else None,
        )


@dataclass
class Condition:
    field: str = ""
    op: str = ""
    value: Any = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "op": self.op}
        if self.value is not None:
            out["value"] = self.value
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Condition":
        return cls(field=str(data.get("field", "")), op=str(data.get("op", "")), value=data.get("value"))


@dataclass
class OrderSpec:
    by: str = ""
    desc: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"by": self.by, "desc": bool(self.desc)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OrderSpec":
        return cls(by=str(data.get("by", "")), desc=bool(data.get("desc", False)))


@dataclass
class OnlyNewSpec:
    retry_failed: bool = False
    check_children: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"retry_failed": bool(self.retry_failed),
                **({} if self.check_children else {"check_children": False})}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OnlyNewSpec":
        return cls(retry_failed=bool(data.get("retry_failed", False)), check_children=data.get("check_children", True))


@dataclass
class PickSpec:
    mode: PickMode = "all"
    match: MatchMode = "all"
    where: list[Condition] = field(default_factory=list)
    order: OrderSpec | None = None
    limit: int | None = None
    only_new: OnlyNewSpec | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"mode": self.mode}
        if self.where:
            out["match"] = self.match
            out["where"] = [c.to_dict() for c in self.where]
        elif self.mode == "rules":
            out["match"] = self.match
            out["where"] = []
        if self.order is not None:
            out["order"] = self.order.to_dict()
        if self.limit is not None:
            out["limit"] = self.limit
        if self.only_new is not None:
            out["only_new"] = self.only_new.to_dict()
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PickSpec":
        order_raw = data.get("order")
        only_new_raw = data.get("only_new")
        return cls(
            mode=data.get("mode") or "all",
            match=data.get("match") or "all",
            where=[Condition.from_dict(c) for c in (data.get("where") or [])],
            order=OrderSpec.from_dict(order_raw) if isinstance(order_raw, dict) else None,
            limit=data.get("limit"),
            only_new=OnlyNewSpec.from_dict(only_new_raw) if isinstance(only_new_raw, dict) else None,
        )


@dataclass
class OpenAction:
    field: str | None = None
    css: str | None = None
    then: Literal["same", "tab", "none"] = "tab"
    find: dict[str, Any] | None = None      # 工具產生：示範的按鈕長什麼樣。有它就照它找，不看 css 的位置

    def to_dict(self) -> dict[str, Any]:
        return {"open": _clean_dict({"field": self.field, "css": self.css, "then": self.then, "find": self.find})}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OpenAction":
        return cls(field=data.get("field"), css=data.get("css"), then=data.get("then") or "tab", find=data.get("find"))


@dataclass
class ReadAction:
    fields: dict[str, FieldSpec] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"read": {k: v.to_dict() for k, v in self.fields.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReadAction":
        return cls(fields={k: FieldSpec.from_dict(v) for k, v in data.items()})


@dataclass
class DownloadAction:
    css: str | None = None
    field: str | None = None
    filename: str | None = None
    then: Literal["download", "same", "tab", "none"] = "download"
    all: bool = False
    empty: str = "fail"
    folder: str | None = None
    optional: bool = False
    find: dict[str, Any] | None = None      # 同 OpenAction.find

    def to_dict(self) -> dict[str, Any]:
        return {"download": _clean_dict({
            "find": self.find,
            "css": self.css,
            "field": self.field,
            "filename": self.filename,
            "optional": self.optional or None,
            "folder": self.folder,
            "all": self.all or None,
            "empty": self.empty if self.empty == "ok" else None,
            "then": self.then,
        })}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DownloadAction":
        return cls(
            css=data.get("css"),
            field=data.get("field"),
            filename=data.get("filename"),
            folder=data.get("folder"), optional=data.get("optional", False), find=data.get("find"),
            all=data.get("all", False),
            empty=data.get("empty", "fail"),
            then=data.get("then") or "download",
        )


@dataclass
class PageStep:
    kind: str
    css: str = ""
    frame: str | None = None
    text: str | None = None
    label: str | None = None
    value: str | None = None
    then: str | None = None
    query: bool = False
    no_data: str | None = None
    message: str | None = None
    title: str | None = None
    optional: bool = False
    state: str | None = None        # 勾選框按完要是 on 還是 off；已經是了就不按
    like: str | None = None         # 選擇器失效時（選單項目的 id 每次不同），同一種、寫著同樣的字而且只有一個才算

    chooses: bool = False           # 從建議清單點一個：認 text（可以有 {欄位}），之後欄位的內容照它換成的
    submits: str | None = None      # key：按 Enter 會送出的那個按鈕寫什麼。像會改資料的要有 query

    def to_dict(self):
        return {self.kind: {k: v for k, v in vars(self).items()
                            if k != "kind" and v is not None and v is not False and (k != "css" or v)}}

    @classmethod
    def from_dict(cls, entry):
        kind, props = next(iter(entry.items()))
        return cls(kind, **props)


@dataclass(kw_only=True)
class Level:
    """清單與每筆動作共用的遞迴節點。明細表是只收集、不操作的子層。"""
    name: str = ""
    items: ItemsSpec = field(default_factory=ItemsSpec)
    pick: PickSpec = field(default_factory=PickSpec)
    enter: list[PageStep] = field(default_factory=list)
    each: list[EachAction] = field(default_factory=list)

    optional: bool = False
    empty: str = "ok"

    def to_dict(self):
        if self.each:
            return {"for_each": _clean_dict({
                "name": self.name, "items": self.items.to_dict(), "pick": self.pick.to_dict(),
                "each": [step.to_dict() for step in self.each],
                "enter": [step.to_dict() for step in self.enter],
                "empty": self.empty if self.empty != "ok" else None,
            })}
        data = self.items.to_dict()
        if self.optional:
            data["optional"] = True
        data.pop("from")
        return {"read_table": {"name": self.name, **data}}


@dataclass
class When:
    condition: dict[str, Any]
    steps: list[EachAction]
    otherwise: list[EachAction]

    def to_dict(self):
        return _clean_dict({"when": self.condition, "steps": [s.to_dict() for s in self.steps],
                            "else": [s.to_dict() for s in self.otherwise]})


EachAction = OpenAction | ReadAction | DownloadAction | PageStep | Level | When


def walk_actions(actions, *, nested=False):
    for action in actions:
        if isinstance(action, When):
            yield from walk_actions(action.steps, nested=nested)
            yield from walk_actions(action.otherwise, nested=nested)
        else:
            yield action
            if nested and isinstance(action, Level):
                yield from walk_actions(action.each, nested=True)


def parse_actions(actions):
    each: list[EachAction] = []
    for entry in actions:
        if not isinstance(entry, dict):
            continue
        if "open" in entry:
            each.append(OpenAction.from_dict(entry["open"]))
        elif "read" in entry:
            each.append(ReadAction.from_dict(entry["read"]))
        elif "download" in entry:
            each.append(DownloadAction.from_dict(entry["download"]))
        elif "read_table" in entry:
            table = entry["read_table"]
            each.append(Level(name=table["name"], items=ItemsSpec.from_dict(table),
                              optional=table.get("optional", False)))
        elif "for_each" in entry:
            level = entry["for_each"]
            each.append(Level(name=level["name"], items=ItemsSpec.from_dict(level["items"]),
                              pick=PickSpec.from_dict(level.get("pick", {})),
                              enter=[PageStep.from_dict(e) for e in level.get("enter", [])],
                              each=parse_actions(level["each"]), empty=level.get("empty", "ok")))
        elif "when" in entry:
            each.append(When(entry["when"], parse_actions(entry["steps"]),
                             parse_actions(entry.get("else", []))))
        else:
            each.append(PageStep.from_dict(entry))
    return each


@dataclass
class SheetSpec:
    source: str
    sheet: str
    columns: list[str]


@dataclass
class TableOutputSpec:
    file: str = ""
    columns: list[str] | dict[str, str] = field(default_factory=list)
    template: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "columns": list(self.columns) if isinstance(self.columns, list) else dict(self.columns),
            "template": self.template,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableOutputSpec":
        cols = data.get("columns")
        if isinstance(cols, dict):
            columns: list[str] | dict[str, str] = {str(k): str(v) for k, v in cols.items()}
        else:
            columns = [str(c) for c in (cols or [])]
        return cls(file=str(data.get("file", "")), columns=columns, template=data.get("template"))


@dataclass
class OutputSpec:
    table: TableOutputSpec | None = None
    tables: list[SheetSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out = {"table": self.table.to_dict()} if self.table is not None else {}
        if self.tables:
            out["tables"] = [{"from": t.source, "sheet": t.sheet, "columns": t.columns} for t in self.tables]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OutputSpec":
        table_raw = data.get("table")
        return cls(table=TableOutputSpec.from_dict(table_raw) if isinstance(table_raw, dict) else None,
                   tables=[SheetSpec(t["from"], t["sheet"], t["columns"]) for t in data.get("tables", [])])


@dataclass
class RunSpec:
    trial: int = 3
    trial_inner: int = 2
    confirm_above: int = 500
    stop_after_failures: int = 3
    delay_ms: int = 0
    between_items: str = "reload"

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial": int(self.trial),
            "trial_inner": self.trial_inner,
            "confirm_above": self.confirm_above,
            "stop_after_failures": int(self.stop_after_failures),
            "delay_ms": int(self.delay_ms),
            **({"between_items": "stay"} if self.between_items == "stay" else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunSpec":
        return cls(
            trial_inner=data.get("trial_inner", 2), confirm_above=data.get("confirm_above", 500),
            trial=3 if data.get("trial") is None else int(data["trial"]),
            stop_after_failures=3 if data.get("stop_after_failures") is None else int(data["stop_after_failures"]),
            between_items=data.get("between_items", "reload"),
            delay_ms=0 if data.get("delay_ms") is None else int(data["delay_ms"]),
        )


@dataclass
class BatchFlow(Level):
    """新版批次抓資料流程（flow.yaml）。沒有 name 欄位，顯示名稱取自資料夾名稱。"""
    webrelay: int = 1
    id: str = ""
    description: str | None = None
    system: Literal["web"] = "web"
    start: StartSpec | None = None
    inputs: dict[str, dict[str, str]] = field(default_factory=dict)
    output: OutputSpec | None = None
    run: RunSpec = field(default_factory=RunSpec)

    def all_field_names(self) -> list[str]:
        """清單與 read 階段定義的所有欄位名稱（保持順序、不重複）。"""
        names: list[str] = []
        seen: set[str] = set()
        for k in self.items.fields:
            if k not in seen:
                seen.add(k)
                names.append(k)
        for k in self.items.key:
            if k and k not in seen:
                seen.add(k)
                names.append(k)
        for action in walk_actions(self.each):
            if isinstance(action, ReadAction):
                for k in action.fields:
                    if k not in seen:
                        seen.add(k)
                        names.append(k)
        return names

    def field_types(self) -> dict[str, FieldType]:
        types: dict[str, FieldType] = {k: v.type for k, v in self.items.fields.items()}
        for action in walk_actions(self.each):
            if isinstance(action, ReadAction):
                for k, v in action.fields.items():
                    types[k] = v.type
        return types

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"webrelay": self.webrelay, "id": self.id}
        if self.description:
            out["description"] = self.description
        out["system"] = self.system
        if self.start is not None and self.start.url:
            out["start"] = self.start.to_dict()
        if self.inputs:
            out["inputs"] = self.inputs
        if self.enter:
            out["enter"] = [step.to_dict() for step in self.enter]
        out["items"] = self.items.to_dict()
        out["pick"] = self.pick.to_dict()
        out["each"] = [a.to_dict() for a in self.each]
        if self.output and (self.output.table or self.output.tables):
            out["output"] = self.output.to_dict()
        out["run"] = self.run.to_dict()
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BatchFlow":
        each = parse_actions(data.get("each") or [])
        start_raw = data.get("start")
        output_raw = data.get("output")
        return cls(
            webrelay=int(data.get("webrelay", 1)),
            id=str(data.get("id", "")),
            description=data.get("description"),
            system=data.get("system") or "web",
            start=StartSpec.from_dict(start_raw) if isinstance(start_raw, dict) else None,
            items=ItemsSpec.from_dict(data.get("items") or {}),
            pick=PickSpec.from_dict(data.get("pick") or {}),
            inputs=data.get("inputs", {}),
            enter=[PageStep.from_dict(step) for step in data.get("enter", [])],
            each=each,
            output=OutputSpec.from_dict(output_raw) if isinstance(output_raw, dict) else None,
            run=RunSpec.from_dict(data.get("run") or {}),
        )


@dataclass
class Item:
    """從清單收集到的一筆項目（或貼上/Excel 清單的一列）。"""
    index: int
    raw: dict[str, str] = field(default_factory=dict)
    key: str = ""
    key_values: list[str] = field(default_factory=list)
    page_url: str | None = None
    row_ref: int | None = None
    page: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "raw": dict(self.raw),
            "key": self.key,
            "key_values": list(self.key_values),
            "page_url": self.page_url,
            "row_ref": self.row_ref,
            "page": self.page,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Item":
        return cls(
            index=int(data.get("index", 0)),
            raw={str(k): str(v) for k, v in (data.get("raw") or {}).items()},
            key=str(data.get("key", "")),
            key_values=[str(v) for v in (data.get("key_values") or [])],
            page_url=data.get("page_url"),
            row_ref=data.get("row_ref"),
            page=int(data.get("page", 1)),
        )


@dataclass
class ItemResult:
    """單筆項目的執行狀態與結果，寫入 items.jsonl 與結果表。"""
    index: int
    key: str = ""
    key_values: list[str] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    levels: list[str] = field(default_factory=list)
    status: ItemStatus = "pending"
    reason: str | None = None
    values: dict[str, Any] = field(default_factory=dict)
    raw_values: dict[str, str] = field(default_factory=dict)
    flagged: dict[str, str] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    downloads: dict[int, str] = field(default_factory=dict)
    children: dict[str, list[ItemResult]] = field(default_factory=dict)
    prints: dict[str, str] = field(default_factory=dict)   # 內容摘要（page、files、read），比對各筆是否一樣
    started_at: str | None = None
    ended_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "index": self.index,
            "key": self.key,
            "key_values": list(self.key_values),
            "status": self.status,
        }
        if self.path:
            out.update(path=self.path, levels=self.levels)
        if self.reason:
            out["reason"] = self.reason
        if self.values:
            out["values"] = {
                k: (v.isoformat() if hasattr(v, "isoformat") and not isinstance(v, str) else v)
                for k, v in self.values.items()
            }
            dates = [k for k, v in self.values.items() if isinstance(v, date)]
            if dates:
                out["date_fields"] = dates
        if self.raw_values:
            out["raw_values"] = dict(self.raw_values)
        if self.flagged:
            out["flagged"] = dict(self.flagged)
        if self.files:
            out["files"] = list(self.files)
        if self.downloads:
            out["downloads"] = dict(self.downloads)
        if self.children:
            out["children"] = {k: [r.to_dict() for r in rows] for k, rows in self.children.items()}
        if self.notes:
            out["notes"] = list(self.notes)
        if self.prints:
            out["prints"] = dict(self.prints)
        if self.started_at:
            out["started_at"] = self.started_at
        if self.ended_at:
            out["ended_at"] = self.ended_at
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ItemResult":
        return cls(
            index=int(data.get("index", 0)),
            key=str(data.get("key", "")),
            key_values=[str(v) for v in (data.get("key_values") or [])],
            path=data.get("path", []), levels=data.get("levels", []),
            status=data.get("status") or "pending",
            reason=data.get("reason"),
            values={k: date.fromisoformat(v) if k in data.get("date_fields", []) else v
                    for k, v in (data.get("values") or {}).items()},
            raw_values={str(k): str(v) for k, v in (data.get("raw_values") or {}).items()},
            flagged={str(k): str(v) for k, v in (data.get("flagged") or {}).items()},
            files=[str(f) for f in (data.get("files") or [])],
            downloads={int(k): v for k, v in (data.get("downloads") or {}).items()},
            children={k: [cls.from_dict(r) for r in rows] for k, rows in data.get("children", {}).items()},
            notes=[str(n) for n in (data.get("notes") or [])],
            prints={str(k): str(v) for k, v in (data.get("prints") or {}).items()},
            started_at=data.get("started_at"),
            ended_at=data.get("ended_at"),
        )


@dataclass
class InferredList:
    """從使用者點的 1–2 個範例推論出的清單結構。"""
    row: str
    fields: dict[str, FieldSpec]
    frame: str | None = None
    count: int = 0
    sample_rows: list[dict[str, str]] = field(default_factory=list)
    key_suggestion: list[str] = field(default_factory=list)
    group: GroupSpec | None = None


@dataclass
class ItemSet:
    """§2.1 的一種可能組合。用 items() 與 where 收集，得到的就是 count 筆。"""
    row: str
    fields: dict[str, FieldSpec]
    count: int
    where: list[Condition] = field(default_factory=list)
    group: GroupSpec | None = None
    group_name: str | None = None      # 只要這一組時的組名
    reach: str = "page"                # page｜group
    kind: str = "all"                  # all｜class｜ext｜label
    value: str | None = None
    unit: str = ""
    frame: str | None = None
    key: list[str] = field(default_factory=list)
    sample: list[str] = field(default_factory=list)
    act: dict[str, Any] | None = None  # 每一列裡要按的是哪一個（只有一步一步的流程用），None 代表整列
    mixed: bool = False                # 混了 class 不太一樣的列，要讓使用者確認
    unclear: int = 0                   # 網頁上有、但分不出是不是同一筆的，不會被處理
    probability: float = 0.0           # 只供排序與判斷要不要預選，不顯示給使用者

    def items(self, wanted: list[str] | None = None, unwanted: list[str] | None = None) -> ItemsSpec:
        chosen = {"unit": self.unit, "reach": self.reach, "kind": self.kind}
        return ItemsSpec(row=self.row, frame=self.frame, fields=dict(self.fields), group=self.group, key=list(self.key),
                         examples=ExamplesSpec(list(wanted or []), list(unwanted or []), chosen))

    def pick(self) -> PickSpec:
        return PickSpec(mode="rules", where=list(self.where)) if self.where else PickSpec()

    def saved(self, wanted: list[str] | None = None, unwanted: list[str] | None = None) -> dict[str, Any]:
        """一步一步的流程存在迴圈 args["set"] 的內容。"""
        return {"items": self.items(wanted, unwanted).to_dict(), "where": [c.to_dict() for c in self.where], "act": self.act}


@dataclass
class CollectedBatch:
    """collect() 每次回傳最多 500 筆。"""
    rows: list[dict[str, str]]
    page: int = 1
    page_url: str | None = None
    title: str | None = None
    limit_reached: str | None = None


@dataclass
class FetchResult:
    """直接以瀏覽器 Cookie 下載 URL 的結果。"""
    ok: bool
    status: int = 0
    content_type: str = ""
    retry_after: float | None = None
    suggested_filename: str | None = None
    size: int = 0
    is_html: bool = False
    path: Path | None = None
    error: str | None = None


@dataclass
class ListSnapshot:
    """用來偵測不換頁 AJAX 搜尋後清單是否已更新（A16b）。"""
    keys: list[str]
    text_hash: str


@dataclass
class QueryScope:
    """同一框架內，操作後要觀察的資料與查無資料標記。fields 只看第一個，rows 與 links 看全部。"""
    fields: list[FieldSpec] = field(default_factory=list)
    rows: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    no_data: list[str] = field(default_factory=list)
    allow_empty: bool = False
    optional_only: bool = True
    conditions: list[str] = field(default_factory=list)


@runtime_checkable
class BatchDriver(Protocol):
    """批次執行器（engine/batch_run.py）依賴的抽象驅動介面，不包含任何網頁專屬細節。"""

    def open_url(self, url: str, timeout: float = 30) -> None: ...

    def page_step(self, step: PageStep, *, item: Item | None = None,
                  targets: dict[str | None, QueryScope] | None = None,
                  note: Callable[[str], None] | None = None) -> str:
        """targets 是後面要讀的區塊，等查詢結果出現才回傳。讀到的內容和查詢前一樣時，用 note 說明。"""
        ...

    def exists(self, css: str, *, item: Item | None = None, frame: str | None = None,
               timeout: float = 0) -> bool: ...

    def inner_list(self, spec: ItemsSpec, *, item: Item | None = None,
                   on_timeout: Callable[[str], str] | None = None): ...

    def collect_detail(self, spec: ItemsSpec, *, item: Item | None = None,
                       on_timeout: Callable[[str], str] | None = None) -> Iterator[CollectedBatch]: ...

    def collect(self, spec: ItemsSpec) -> Iterator[CollectedBatch]: ...

    def infer_row(self, examples: list[Any]) -> InferredList: ...

    def rank_items(self, yes: list[str], no: list[str] | None = None, *,
                   frame: str | None = None) -> list[ItemSet]:
        """列出包含 yes、不含 no 的所有可能組合，最可能的在前面。"""
        ...

    def opened_address(self) -> str | None:
        """目前開啟的這一筆的網址；和清單同一個網址（在原頁展開）時回 None。"""
        ...

    def page_snapshot(self, frame: str | None = None) -> dict[str, str]:
        """清單頁的結構（text、page、shape），不含使用者填的內容。"""
        ...

    def open_item(self, item: Item, action: OpenAction, *, direct_url: str | None = None,
                  timeout: float = 30) -> str:
        """開啟單筆明細。回傳實際使用的 mode（'same' | 'tab' | 'none'）。"""
        ...

    def close_item(self, then: str) -> None: ...

    def read_fields(self, fields: dict[str, FieldSpec], *, on_detail: bool = False,
                    item: Item | None = None, timeout: float = 10) -> dict[str, str]: ...

    def download_item(self, action: DownloadAction, folder: Path, filename: str, *,
                      on_detail: bool = False, item: Item | None = None, timeout: float = 120,
                      attachment: tuple[Item | None, int] | None = None,
                      name_resolver: Callable[[str | None], str] | None = None) -> Path: ...

    def fetch_url(self, url: str, dest: Path, *, timeout: float = 60,
                  expect_non_html: bool = True) -> FetchResult: ...

    def list_snapshot(self, spec: ItemsSpec) -> ListSnapshot: ...

    def wait_list_change(self, spec: ItemsSpec, previous: ListSnapshot, *,
                         quiet_ms: int = 300, timeout_s: float = 5.0) -> bool: ...

    def login_needed(self) -> bool: ...

    def wait_for_login(self, url: str | None = None, timeout: float = 30) -> None: ...

    def close(self) -> None: ...
