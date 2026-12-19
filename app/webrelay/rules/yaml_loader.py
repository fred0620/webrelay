"""安全的 YAML 載入與輸出（docs/specs/0.5.0.md §1）。

- 只接受安全子集：拒絕 anchor（&）、alias（*）、自訂或顯式 tag（!! / !）、重複鍵。
- 檔案上限 200 KB。
- 保留每個節點的 1-based 行號，供驗證器一次回報全部問題與正確行號。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from ..contracts.batch import BatchFlow, Problem

MAX_YAML_BYTES = 200 * 1024


@dataclass
class _YamlError(Exception):
    problems: list[Problem] = field(default_factory=list)


class _StrictSafeLoader(yaml.SafeLoader):
    """禁用 anchor、alias、顯式 tag；記錄行號與偵測重複鍵。"""

    def __init__(self, stream: str):
        super().__init__(stream)
        self.problems: list[Problem] = []
        self.lines: dict[str, int] = {}

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            event = self.get_event()
            self.problems.append(Problem(
                path="",
                line=event.start_mark.line + 1,
                message="流程檔不能使用 YAML 別名（*）",
                suggestion="請直接寫出內容，不要用 & / * 重複引用",
            ))
            return yaml.ScalarNode(tag="tag:yaml.org,2002:null", value="", start_mark=event.start_mark, end_mark=event.end_mark)
        event = self.peek_event()
        if getattr(event, "anchor", None):
            self.problems.append(Problem(
                path="",
                line=event.start_mark.line + 1,
                message="流程檔不能使用 YAML 錨點（&）",
                suggestion="請直接寫出內容，不要用 & / * 重複引用",
            ))
        if getattr(event, "tag", None):
            self.problems.append(Problem(
                path="",
                line=event.start_mark.line + 1,
                message="流程檔不能使用 YAML 標籤（! 或 !!）",
                suggestion="請移除型別標籤，改用一般字串、數字或清單",
            ))
        return super().compose_node(parent, index)


def _node_to_py(node: yaml.Node, path: str, loader: _StrictSafeLoader) -> Any:
    line = node.start_mark.line + 1
    loader.lines.setdefault(path, line)
    if isinstance(node, yaml.MappingNode):
        result: dict[Any, Any] = {}
        seen_keys: dict[Any, int] = {}
        for key_node, val_node in node.value:
            key = _node_to_py(key_node, f"{path}.__key__" if path else "__key__", loader)
            if not isinstance(key, (str, int, float, bool)) and key is not None:
                loader.problems.append(Problem(
                    path=path,
                    line=key_node.start_mark.line + 1,
                    message="YAML 的鍵只能是文字",
                ))
                continue
            key_str = str(key)
            child_path = f"{path}.{key_str}" if path else key_str
            key_line = key_node.start_mark.line + 1
            if key in seen_keys:
                loader.problems.append(Problem(
                    path=child_path,
                    line=key_line,
                    message=f"鍵「{key_str}」重複出現（第一次在第 {seen_keys[key]} 行）",
                    suggestion="請刪除重複的那一行，只保留一個",
                ))
            else:
                seen_keys[key] = key_line
            loader.lines[child_path] = key_line
            result[key] = _node_to_py(val_node, child_path, loader)
        return result
    if isinstance(node, yaml.SequenceNode):
        out = []
        for idx, item_node in enumerate(node.value):
            child_path = f"{path}[{idx}]"
            out.append(_node_to_py(item_node, child_path, loader))
        return out
    try:
        return loader.construct_object(node, deep=False)
    except yaml.YAMLError:
        return node.value if isinstance(node, yaml.ScalarNode) else None


def parse_yaml_with_lines(text: str) -> tuple[Any | None, dict[str, int], list[Problem]]:
    """安全解析 YAML，回傳 `(data, path_lines, problems)`。"""
    if not isinstance(text, str):
        return None, {}, [Problem(path="", line=1, message="流程檔內容必須是文字")]
    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > MAX_YAML_BYTES:
        return None, {}, [Problem(
            path="",
            line=1,
            message=f"流程檔太大（超過 {MAX_YAML_BYTES // 1024} KB 上限）",
            suggestion="請精簡規則或把清單改放進 files/ 的 Excel 檔",
        )]
    if not text.strip():
        return None, {}, [Problem(path="", line=1, message="流程檔是空白的")]

    loader = _StrictSafeLoader(text)
    try:
        try:
            node = loader.get_single_node()
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            line = (mark.line + 1) if mark is not None else 1
            loader.problems.append(Problem(
                path="",
                line=line,
                message="YAML 語法錯誤，請檢查縮排、冒號或引號",
            ))
            return None, loader.lines, loader.problems
        if node is None:
            return None, loader.lines, [Problem(path="", line=1, message="流程檔是空白的")]
        try:
            data = _node_to_py(node, "", loader)
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            line = (mark.line + 1) if mark is not None else 1
            loader.problems.append(Problem(
                path="",
                line=line,
                message="YAML 語法錯誤，請檢查縮排、冒號或引號",
            ))
            return None, loader.lines, loader.problems
        return data, loader.lines, loader.problems
    finally:
        loader.dispose()


class _CleanDumper(yaml.SafeDumper):
    pass


def dump_yaml(flow: BatchFlow | dict[str, Any]) -> str:
    """輸出乾淨的正體中文友善 YAML（UTF-8、不排序鍵、不轉義中文）。"""
    data = flow.to_dict() if isinstance(flow, BatchFlow) else flow
    return yaml.dump(
        data,
        Dumper=_CleanDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=120,
    )
