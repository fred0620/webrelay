"""流程倉庫：把流程、元素字典、待審更新、執行紀錄存成本機 JSON（實作 contracts.ports.FlowStore）。

- 流程：flows_dir/<flow id>.json，一個流程一個檔。
- 元素字典：dictionary_path，{名稱: Element}。
- 待審更新：pending_path，全部更新（含已核准、退回的）的清單；pending() 只回待審的。
- 執行紀錄：runs_dir/<run id>/run.json，一次執行一個資料夾；prune_runs 只留最近的幾次。

寫檔都是 UTF-8、縮排 2、不轉義中文，先寫暫存檔再 os.replace，寫到一半斷電也不會留下半個檔。
檔案壞掉時不會當掉：記日誌（只記數量），略過那個檔。
路徑一律由代號組出來，代號不合格式時不碰檔案。
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from ..contracts.model import Cues, Element, Flow, ITEM, PendingUpdate, RunRecord
from ..logs import clean, log
from .ids import FLOW_ID, is_reserved, walk_steps
from .validate import validate
from ..contracts.errors import UserError

RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def write_json(path: Path, data: Any) -> None:
    """原子寫入 JSON：同資料夾的暫存檔寫完後 os.replace。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8-sig") as fh:
        return json.load(fh)


def _flow_id_ok(flow_id: str) -> bool:
    return isinstance(flow_id, str) and bool(FLOW_ID.match(flow_id)) and not is_reserved(flow_id)


class FileStore:
    def __init__(self, flows_dir: Path, dictionary_path: Path, pending_path: Path, runs_dir: Path):
        self.flows_dir = Path(flows_dir)
        self.dictionary_path = Path(dictionary_path)
        self.pending_path = Path(pending_path)
        self.runs_dir = Path(runs_dir)

    # ---------- 流程 ----------

    def _flow_path(self, flow_id: str) -> Path:
        return self.flows_dir / f"{flow_id}.json"

    def list_flows(self) -> list[Flow]:
        flows: list[Flow] = []
        bad = 0
        if self.flows_dir.is_dir():
            for path in sorted(self.flows_dir.glob("*.json")):
                if path.name.startswith(".tmp-"):
                    continue
                try:
                    flows.append(Flow.from_dict(read_json(path)))
                except Exception:  # noqa: BLE001 - 壞檔一律略過
                    bad += 1
        if bad:
            log.warning("略過無法讀取的流程檔 count=%d", bad)
        flows.sort(key=lambda f: (f.name, f.id))
        return flows

    def get_flow(self, flow_id: str) -> Flow:
        if not _flow_id_ok(flow_id):
            raise KeyError(flow_id)
        path = self._flow_path(flow_id)
        if not path.is_file():
            raise KeyError(flow_id)
        try:
            return Flow.from_dict(read_json(path))
        except Exception as exc:  # noqa: BLE001
            log.warning("流程檔無法讀取 flow=%s", flow_id)
            raise KeyError(flow_id) from exc

    def save_flow(self, flow: Flow) -> Flow:
        errors = validate(flow, self.dictionary())
        if errors:
            log.info("流程驗證沒過 errors=%d", len(errors))
            raise UserError("；".join(errors))
        flow.updated_at = _now()
        write_json(self._flow_path(flow.id), flow.to_dict())
        log.info("存流程 flow=%s steps=%d", flow.id, sum(1 for _ in walk_steps(flow.steps)))
        return flow

    def delete_flow(self, flow_id: str) -> None:
        if not _flow_id_ok(flow_id):
            return
        try:
            self._flow_path(flow_id).unlink()
            log.info("刪流程 flow=%s", flow_id)
        except FileNotFoundError:
            pass

    # ---------- 元素字典 ----------

    def dictionary(self) -> dict[str, Element]:
        if not self.dictionary_path.is_file():
            return {}
        try:
            data = read_json(self.dictionary_path)
            if not isinstance(data, dict):
                raise UserError("字典不是物件")
        except Exception:  # noqa: BLE001
            log.warning("元素字典無法讀取，當作空字典")
            return {}
        out: dict[str, Element] = {}
        bad = 0
        for name, raw in data.items():
            try:
                out[name] = Element.from_dict(raw)
            except Exception:  # noqa: BLE001
                bad += 1
        if bad:
            log.warning("略過無法讀取的字典元素 count=%d", bad)
        return out

    def _write_dictionary(self, elements: dict[str, Element]) -> None:
        write_json(self.dictionary_path, {k: v.to_dict() for k, v in elements.items()})

    def save_element(self, name: str, element: Element) -> None:
        if not name or not name.strip():
            raise UserError("元素要有名稱")
        elements = self.dictionary()
        element = copy.deepcopy(element)
        element.updated_at = _now()
        elements[name] = element
        self._write_dictionary(elements)
        log.info("存字典元素 elements=%d", len(elements))

    # ---------- 待審更新 ----------

    def _all_updates(self) -> list[PendingUpdate]:
        if not self.pending_path.is_file():
            return []
        try:
            data = read_json(self.pending_path)
            if not isinstance(data, list):
                raise UserError("待審更新不是清單")
        except Exception:  # noqa: BLE001
            log.warning("待審更新檔無法讀取，當作沒有")
            return []
        out: list[PendingUpdate] = []
        for raw in data:
            try:
                out.append(PendingUpdate.from_dict(raw))
            except Exception:  # noqa: BLE001
                log.warning("略過無法讀取的待審更新 count=1")
        return out

    def pending(self) -> list[PendingUpdate]:
        return [u for u in self._all_updates() if u.status == "pending"]

    def propose(self, element: str, new: Cues, flow: str | None, step: str | None) -> PendingUpdate:
        updates = self._all_updates()
        numbers = [int(u.id[1:]) for u in updates if re.fullmatch(r"u\d+", u.id)]
        current = self.dictionary().get(element)
        update = PendingUpdate(id=f"u{max(numbers, default=0) + 1}", element=element,
                               old=copy.deepcopy(current.cues) if current else None,
                               new=copy.deepcopy(new), flow=flow, step=step, created_at=_now())
        updates.append(update)
        write_json(self.pending_path, [u.to_dict() for u in updates])
        log.info("送審字典更新 update=%s flow=%s step=%s", update.id, clean(flow), clean(step))
        return update

    def decide(self, update_id: str, approve: bool) -> None:
        updates = self._all_updates()
        target = next((u for u in updates if u.id == update_id), None)
        if target is None:
            raise KeyError(update_id)
        if target.status != "pending":
            raise UserError("這筆更新已經處理過了")
        target.status = "approved" if approve else "rejected"
        if approve:
            elements = self.dictionary()
            current = elements.get(target.element)
            if current is None:
                log.warning("核准的更新對應的元素已不在字典 update=%s", clean(update_id))
            else:
                current.cues = copy.deepcopy(target.new)
                current.updated_at = _now()
                self._write_dictionary(elements)
        write_json(self.pending_path, [u.to_dict() for u in updates])
        log.info("審核字典更新 update=%s approve=%s", clean(update_id), approve)

    def usage(self) -> dict[str, list[str]]:
        """元素名稱 → 用到它的流程 id（步驟元素、迴圈代表項目／起點元素、表格新增按鈕、檢查規則與要顯示的元素）。"""
        out: dict[str, set[str]] = {}
        for flow in self.list_flows():
            for step in walk_steps(flow.steps):
                names = [step.element, step.item,
                         step.anchor.marker if step.anchor else None,
                         step.table.button if step.table else None]
                if step.check is not None:
                    names += [r.element for r in step.check.rules] + list(step.check.show)
                for name in names:
                    if name and name != ITEM:
                        out.setdefault(name, set()).add(flow.id)
        return {k: sorted(v) for k, v in sorted(out.items())}

    # ---------- 執行紀錄 ----------

    def _run_dirs(self) -> list[Path]:
        if not self.runs_dir.is_dir():
            return []
        return [p for p in self.runs_dir.iterdir() if p.is_dir() and RUN_ID.match(p.name)]

    def runs(self, flow_id: str | None = None, limit: int = 20) -> list[RunRecord]:
        records: list[RunRecord] = []
        bad = 0
        for folder in self._run_dirs():
            path = folder / "run.json"
            if not path.is_file():
                continue
            try:
                record = RunRecord.from_dict(read_json(path))
            except Exception:  # noqa: BLE001
                bad += 1
                continue
            if flow_id is None or record.flow == flow_id:
                records.append(record)
        if bad:
            log.warning("略過無法讀取的執行紀錄 count=%d", bad)
        records.sort(key=lambda r: (r.started_at, r.id), reverse=True)
        return records[:max(limit, 0)]

    def save_run(self, record: RunRecord) -> None:
        if not RUN_ID.match(record.id or ""):
            raise UserError("執行紀錄的代號格式不對")
        write_json(self.runs_dir / record.id / "run.json", record.to_dict())
        log.info("存執行紀錄 run=%s status=%s rows=%d", record.id, record.status, record.rows)

    def prune_runs(self, keep: int = 50) -> int:
        """只留最近 keep 次的執行資料夾（依開始時間，讀不到就依資料夾名稱），回傳刪掉幾個。"""
        def sort_key(folder: Path) -> tuple[str, str]:
            try:
                started = str(read_json(folder / "run.json").get("started_at") or "")
            except Exception:  # noqa: BLE001
                started = ""
            return (started, folder.name)

        folders = sorted(self._run_dirs(), key=sort_key, reverse=True)
        removed = 0
        for folder in folders[max(keep, 0):]:
            try:
                shutil.rmtree(folder)
                removed += 1
            except OSError:
                log.warning("刪不掉舊的執行資料夾 count=1")
        if removed:
            log.info("清除舊的執行紀錄 count=%d", removed)
        return removed
