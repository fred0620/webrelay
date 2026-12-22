"""多層計畫與結果。每列獨立落盤，索引只保留位移，讀取時再還原型別。"""
from __future__ import annotations

import json
import os
from dataclasses import replace

from ..contracts.batch import Item, ItemResult
from ..contracts.errors import UserError
from ..rules.conditions import PickResult, evaluate_item


def history_key(levels, path):
    # 保留原有單層歷史；兄弟清單即使有相同的鍵，也不會互相略過。
    return path[0] if not levels else json.dumps([levels, path], ensure_ascii=False)


def _index(levels, path):
    return tuple(levels), tuple(path)


def _write(stream, record):
    stream.write((json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode())


def _sync(stream):
    stream.flush()
    os.fsync(stream.fileno())


def _records(file):
    if file.exists():
        with file.open("rb+") as stream:
            while line := stream.readline():
                offset = stream.tell() - len(line)
                if not line.endswith(b"\n"):
                    stream.truncate(offset)
                    break
                yield offset, json.loads(line)


class LevelLog:
    def __init__(self, plan, items, restoring):
        self.plan, self.items = plan, items
        self.plans = {}
        self.results = {}
        self._branches = {}
        self.discovered = 0
        self.threshold = None
        if restoring:
            for offset, row in _records(plan):
                if "threshold" in row:
                    self.threshold = row["threshold"]
                elif row.get("forget"):
                    self.plans.pop(_index(row["levels"], row["path"]), None)
                elif "count" in row:
                    key = _index(row["levels"], row["path"])
                    self.plans[key] = row["offset"], row["count"]
            for offset, row in _records(items):
                if row.get("levels"):
                    self._index_result(row["levels"], row["path"], offset)
            self.discovered = sum(count for _, count in self.plans.values())

    def confirm(self, threshold):
        self.threshold = threshold
        with self.plan.open("ab") as stream:
            _write(stream, {"threshold": threshold})
            _sync(stream)

    def append(self, levels, parent, pick):
        # 最後才提交這份清單；寫到一半當機的清單尚未執行，可以重新收集。
        with self.plan.open("ab") as stream:
            offset = stream.tell()
            count = 0
            for group in (pick.selected, pick.undecided, pick.skipped_seen):
                for entry in group:
                    count += 1
                    _write(stream, dict(entry.item.to_dict(), position=count, levels=levels,
                                        path=[*parent, entry.item.key], status=entry.status, reason=entry.reason))
            _write(stream, dict(levels=levels, path=parent, count=count, offset=offset))
            _sync(stream)
        self.plans[_index(levels, parent)] = offset, count
        self.discovered += count

    def restore(self, levels, parent, level):
        key = _index(levels, parent)
        if key not in self.plans:
            return None
        offset, count = self.plans[key]
        pick = PickResult()
        with self.plan.open("rb") as stream:
            stream.seek(offset)
            for position in range(1, count + 1):
                row = json.loads(stream.readline())
                if row["position"] != position or row["path"][:-1] != parent or row["levels"] != levels:
                    raise UserError("內層執行計畫不完整")
                entry = evaluate_item(Item.from_dict(row), level)
                entry.status, entry.reason = row["status"], row["reason"]
                getattr(pick, entry.status).append(entry)
        return pick

    def forget(self, levels, path):
        """這一筆底下的清單是在錯的頁面收集的：續跑時重新收集。"""
        levels, path = _index(levels, path)
        gone = [k for k in self.plans if k[0][:len(levels)] == levels and k[1][:len(path)] == path]
        if not gone:
            return
        with self.plan.open("ab") as stream:
            for key in gone:
                self.discovered -= self.plans.pop(key)[1]
                _write(stream, dict(levels=key[0], path=key[1], forget=True))
            _sync(stream)

    def _index_result(self, levels, path, offset):
        key = _index(levels, path)
        if key not in self.results and levels:
            self._branches.setdefault(_index(levels[:-1], path[:-1]), []).append(key)
        self.results[key] = offset

    def save(self, result):
        # read_table 和 download.all 的明細沒有獨立執行計畫，隨該筆保存。
        embedded = {k: rows for k, rows in result.children.items() if not rows or not rows[0].levels}
        with self.items.open("ab") as stream:
            self._index_result(result.levels, result.path, stream.tell())
            _write(stream, replace(result, children=embedded).to_dict())
            _sync(stream)

    def load(self, levels, path):
        offset = self.results.get(_index(levels, path))
        if offset is None:
            return None
        with self.items.open("rb") as stream:
            stream.seek(offset)
            return ItemResult.from_dict(json.loads(stream.readline()))

    def hydrate(self, result):
        """沒有重跑的分支也要出現在結果與工作表。"""
        for levels, path in self._branches.get(_index(result.levels, result.path), []):
            child = self.load(levels, path)
            if child.status == "pending":       # 已作廢，等重新收集
                continue
            self.hydrate(child)
            result.children.setdefault(levels[-1], []).append(child)
        return result
