"""v0.5.0 流程資料夾、分享／匯入、輸出目錄與本機執行歷史（docs/specs/README.md §4）。

- 一個流程 = 一個資料夾（內含 `flow.yaml`、可選 `files/`、`previous/`、`draft.yaml`）。
- 沒有 `flow.yaml` 的資料夾是分組（最多兩層深）。
- 顯示名稱取自資料夾名稱；`flow.yaml` 不含 `name`。
- `state/<flow id>/history.jsonl` 與 `settings.json` 的 `known_flows` 只留本機，不隨分享帶走。
- 刪除流程只搬到 `workspace/trash/`，不動 `workspace/output/`。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import secrets
import stat
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..contracts.batch import BatchFlow, Level, Problem, walk_actions
from ..contracts.errors import UserError
from ..filenames import BAD_CHARS, RESERVED, clean_filename
from ..logs import log
from ..rules import dump_yaml, key_hash, parse_yaml_with_lines, validate
from .snapshots import PageSnapshots

BASE32_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
MAX_GROUP_DEPTH = 2
MAX_FOLDER_NAME = 60
MAX_PREVIOUS = 10
MAX_IMPORT_ENTRIES = 200
MAX_IMPORT_BYTES = 100 * 1024 * 1024
HISTORY_COMPACT_LINES = 100_000

_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_ID_LINE_RE = re.compile(r"^(\s*id\s*:\s*)([\"']?[A-Za-z0-9_-]*[\"']?)(\s*(?:#.*)?)$", re.MULTILINE)
_SKIP_DIR_NAMES = {"previous", "files"}


def new_batch_id() -> str:
    """產生 12 碼小寫 base32 隨機流程代號。"""
    return "".join(secrets.choice(BASE32_ALPHABET) for _ in range(12))


def clean_folder_name(raw: str, default: str = "未命名流程") -> str:
    """Windows 安全資料夾名稱：取代禁止字元、避開保留名稱、去除結尾點與空白、最多 60 字。"""
    name = clean_filename(raw, default=default, limit=MAX_FOLDER_NAME)
    name = name.rstrip(". ")
    if not name:
        name = default
    if name.split(".")[0].strip().lower() in RESERVED:
        name = ("_" + name)[:MAX_FOLDER_NAME]
    return name


def clean_group_path(group: str) -> str:
    """清理分組路徑（最多兩層）。"""
    if not group or not group.strip():
        return ""
    parts = [clean_folder_name(p, default="") for p in re.split(r"[/\\]+", group.strip())]
    parts = [p for p in parts if p and p not in (".", "..")]
    if len(parts) > MAX_GROUP_DEPTH:
        raise UserError(f"分組最多只能有 {MAX_GROUP_DEPTH} 層")
    return "/".join(parts)


def safe_subpath(root: Path, rel: str) -> Path:
    """確認相對路徑解析後仍在 root 底下；拒絕 ..、絕對路徑、磁碟機代號與連出資料夾的連結。"""
    if not isinstance(rel, str) or not rel.strip():
        raise UserError("檔案路徑不能是空白")
    raw = rel.strip()
    if raw.startswith(("/", "\\")) or _DRIVE_RE.match(raw) or "\x00" in raw:
        raise UserError("檔案路徑必須在流程資料夾之內")
    parts = re.split(r"[/\\]+", raw)
    if any(p == ".." for p in parts):
        raise UserError("檔案路徑不能跳出流程資料夾")
    base = root.resolve()
    target = (base / Path(*parts)).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise UserError("檔案路徑不能跳出流程資料夾") from None
    return target


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix or ".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".bin")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace_yaml_id(text: str, new_id: str) -> str:
    if _ID_LINE_RE.search(text):
        return _ID_LINE_RE.sub(rf"\g<1>{new_id}\g<3>", text, count=1)
    return f"id: {new_id}\n{text}"


def _extract_raw_id(text: str) -> str | None:
    m = _ID_LINE_RE.search(text)
    if not m:
        return None
    val = m.group(2).strip().strip("\"'")
    return val or None


def _collect_fixed_values(flow: BatchFlow | None) -> list[dict[str, Any]]:
    """收集分享預覽要提醒使用者的固定值（start URL、URL 樣板、篩選固定值）。"""
    if flow is None:
        return []
    out: list[dict[str, Any]] = []
    if flow.items.url:
        out.append({"label": "網址樣板", "value": flow.items.url})
    for level in [flow, *(a for a in walk_actions(flow.each, nested=True) if isinstance(a, Level))]:
        for cond in level.pick.where:
            if cond.value is not None and cond.value != "":
                out.append({"label": f"條件：{cond.field}（{cond.op}）", "value": cond.value})
        examples = level.items.examples
        for label, texts in (("示範的項目", examples.wanted), ("不要的項目", examples.unwanted)) if examples else ():
            if texts:
                out.append({"label": label, "value": "、".join(texts)})
    return out


def _validate_zip_member_name(name: str) -> tuple[str, ...]:
    if not name or len(name) > 4096 or "\x00" in name:
        raise UserError("匯入檔裡有不安全的路徑")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_RE.match(normalized):
        raise UserError("匯入檔裡有絕對路徑，已拒絕匯入")
    parts = [p for p in normalized.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise UserError("匯入檔裡有越界路徑（..），已拒絕匯入")
    for part in parts:
        stem = unicodedata.normalize("NFKC", part.split(".")[0]).rstrip().casefold()
        if (BAD_CHARS.search(part) or part.endswith((".", " ")) or len(part.encode("utf-16-le")) > 510
                or stem in RESERVED or stem in {"conin$", "conout$"}):
            raise UserError("匯入檔裡有 Windows 不能使用的檔名")
    return tuple(parts)


@dataclass
class FlowEntry:
    id: str
    name: str
    group: str
    folder: Path
    rel_path: str
    flow: BatchFlow | None = None
    yaml_text: str = ""
    broken: bool = False
    error: str | None = None
    problems: list[Problem] = field(default_factory=list)
    draft: bool = False
    updated_at: str | None = None
    files: list[str] = field(default_factory=list)

    @property
    def has_draft(self) -> bool:
        # 草稿的變更不會更新快取所依據的 flow.yaml 時間。
        return (self.folder / "draft.yaml").is_file()

    def to_summary(self, last_run: dict[str, Any] | None = None) -> dict[str, Any]:
        steps = len(self.flow.each) if self.flow else 0
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "kind": "collect",
            "system": "web",
            "steps": steps,
            "description": self.flow.description if self.flow else None,
            "broken": self.broken,
            "error": self.error,
            "problems": [p.to_dict() for p in self.problems],
            "draft": self.draft,
            "has_draft": self.has_draft,
            "updated_at": self.updated_at,
            "updated_by": None,
            "last_run": last_run,
        }

    def to_detail(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "yaml": self.yaml_text,
            "flow": self.flow.to_dict() if self.flow else None,
            "broken": self.broken,
            "error": self.error,
            "problems": [p.to_dict() for p in self.problems],
            "draft": self.draft,
            "has_draft": self.has_draft,
            "files": list(self.files),
        }


class FlowFolderStore:
    """掃描、讀寫、分享、匯入與刪除 v0.5.0 流程資料夾。"""

    def __init__(self, flows_dir: Path, state_dir: Path, trash_dir: Path,
                 settings_path: Path, output_dir: Path):
        self.flows_dir = Path(flows_dir)
        self.state_dir = Path(state_dir)
        self.trash_dir = Path(trash_dir)
        self.settings_path = Path(settings_path)
        self.output_dir = Path(output_dir)
        # (path_str) -> (mtime_ns, size, FlowEntry-snapshot)
        self._cache: dict[str, tuple[int, int, FlowEntry]] = {}

    # ---------- settings.json（保留其他欄位，例如 browser / recent_hosts） ----------

    def _read_settings(self) -> dict[str, Any]:
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _write_settings(self, data: dict[str, Any]) -> None:
        _atomic_write_text(self.settings_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def _known_flows(self) -> dict[str, str]:
        raw = self._read_settings().get("known_flows")
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}

    def _save_known_flows(self, mapping: dict[str, str]) -> None:
        data = self._read_settings()
        if data.get("known_flows") == mapping:
            return
        data["known_flows"] = dict(sorted(mapping.items()))
        self._write_settings(data)

    # ---------- 掃描（含快取與重複 id 處理） ----------

    def _iter_flow_dirs(self) -> list[tuple[Path, str, bool]]:
        """回傳 `(folder, group_rel, has_flow_yaml)`，分組最多兩層。"""
        if not self.flows_dir.is_dir():
            return []
        found: list[tuple[Path, str, bool]] = []

        def walk(current: Path, depth: int, group_parts: list[str]) -> None:
            try:
                children = sorted(os.scandir(current), key=lambda e: e.name.lower())
            except OSError:
                return
            for entry in children:
                name = entry.name
                if name.startswith(".") or name in _SKIP_DIR_NAMES:
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
                folder = Path(entry.path)
                flow_file = folder / "flow.yaml"
                draft_file = folder / "draft.yaml"
                has_flow = flow_file.is_file()
                has_draft = draft_file.is_file()
                if has_flow or has_draft:
                    found.append((folder, "/".join(group_parts), has_flow))
                elif depth < MAX_GROUP_DEPTH:
                    walk(folder, depth + 1, [*group_parts, name])

        walk(self.flows_dir, 0, [])
        return found

    def _load_entry(self, folder: Path, group: str, has_flow: bool) -> FlowEntry:
        yaml_path = folder / ("flow.yaml" if has_flow else "draft.yaml")
        rel_path = folder.relative_to(self.flows_dir).as_posix()
        st = yaml_path.stat()
        key = str(yaml_path)
        cached = self._cache.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            entry = cached[2]
            if entry.folder == folder and entry.group == group and entry.draft == (not has_flow):
                return entry

        yaml_text = yaml_path.read_text(encoding="utf-8", errors="replace")
        files_dir = folder / "files"
        files = sorted(
            p.relative_to(files_dir).as_posix()
            for p in files_dir.rglob("*")
            if p.is_file() and not p.is_symlink()
        ) if files_dir.is_dir() else []
        updated_at = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")  # noqa: DTZ006

        result = validate(yaml_text)
        if isinstance(result, BatchFlow):
            entry = FlowEntry(
                id=result.id,
                name=folder.name,
                group=group,
                folder=folder,
                rel_path=rel_path,
                flow=result,
                yaml_text=yaml_text,
                broken=False,
                draft=not has_flow,
                updated_at=updated_at,
                files=files,
            )
        else:
            digest = hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:12]
            raw_id = _extract_raw_id(yaml_text) or f"broken-{digest}"
            entry = FlowEntry(
                id=raw_id,
                name=folder.name,
                group=group,
                folder=folder,
                rel_path=rel_path,
                flow=None,
                yaml_text=yaml_text,
                broken=has_flow,
                error="這個流程檔有問題" if has_flow else None,
                problems=result,
                draft=not has_flow,
                updated_at=updated_at,
                files=files,
            )
        self._cache[key] = (st.st_mtime_ns, st.st_size, entry)
        return entry

    def scan(self) -> list[FlowEntry]:
        """掃描所有流程資料夾，自動處理在檔案總管複製造成的重複 id。"""
        discovered = self._iter_flow_dirs()
        entries: list[FlowEntry] = []
        active_keys: set[str] = set()
        for folder, group, has_flow in discovered:
            yaml_path = folder / ("flow.yaml" if has_flow else "draft.yaml")
            active_keys.add(str(yaml_path))
            try:
                entries.append(self._load_entry(folder, group, has_flow))
            except OSError:
                continue

        # 清掉已刪除項目的快取
        if len(self._cache) > len(active_keys):
            for k in list(self._cache):
                if k not in active_keys:
                    del self._cache[k]

        known = self._known_flows()
        by_id: dict[str, list[FlowEntry]] = {}
        for entry in entries:
            if not entry.broken:
                by_id.setdefault(entry.id, []).append(entry)

        changed_known = False
        new_known = dict(known)
        for fid, group_entries in by_id.items():
            if len(group_entries) == 1:
                e = group_entries[0]
                if new_known.get(fid) != e.rel_path:
                    new_known[fid] = e.rel_path
                    changed_known = True
                continue
            # 重複 id：先讓 settings.json known_flows 記錄的路徑保留；否則最舊的 flow.yaml 保留
            recorded_rel = known.get(fid)
            keeper = next((e for e in group_entries if e.rel_path == recorded_rel), None)
            if keeper is None:
                keeper = min(group_entries, key=lambda e: (e.folder / ("draft.yaml" if e.draft else "flow.yaml")).stat().st_mtime_ns)
            new_known[fid] = keeper.rel_path
            changed_known = True
            for dup in group_entries:
                if dup is keeper:
                    continue
                fresh_id = new_batch_id()
                while fresh_id in new_known or fresh_id in by_id:
                    fresh_id = new_batch_id()
                target_file = dup.folder / ("draft.yaml" if dup.draft else "flow.yaml")
                updated_yaml = _replace_yaml_id(dup.yaml_text, fresh_id)
                _atomic_write_text(target_file, updated_yaml)
                dup.id = fresh_id
                dup.yaml_text = updated_yaml
                if dup.flow is not None:
                    dup.flow.id = fresh_id
                st = target_file.stat()
                self._cache[str(target_file)] = (st.st_mtime_ns, st.st_size, dup)
                new_known[fresh_id] = dup.rel_path
                log.info("偵測到複製流程，已重新配發代號 new_id=%s", fresh_id)

        # 移除已經不存在的 known_flows（讓刪掉的 id 不留垃圾）
        present_ids = {e.id for e in entries if not e.broken}
        for old_id in list(new_known):
            if old_id not in present_ids:
                del new_known[old_id]
                changed_known = True

        if changed_known:
            self._save_known_flows(new_known)

        entries.sort(key=lambda e: (e.group.lower(), e.name.lower(), e.id))
        return entries

    def get(self, flow_id: str) -> FlowEntry:
        matches = [entry for entry in self.scan() if entry.id == flow_id]
        if not matches:
            raise KeyError(flow_id)
        for entry in matches:
            if not entry.broken:
                return entry
        return matches[0]

    def _check_name_available(self, group: str, name: str, *, exclude_folder: Path | None = None) -> None:
        parent = self.flows_dir / group if group else self.flows_dir
        if not parent.is_dir():
            return
        lower = name.casefold()
        for child in parent.iterdir():
            if not child.is_dir():
                continue
            if exclude_folder is not None and child.resolve() == exclude_folder.resolve():
                continue
            if child.name.casefold() == lower:
                raise UserError("同一個分組裡已經有相同名稱的流程，請換一個名稱")

    def _backup_previous(self, folder: Path) -> None:
        flow_file = folder / "flow.yaml"
        if not flow_file.is_file():
            return
        prev_dir = folder / "previous"
        prev_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")  # noqa: DTZ005
        backup = prev_dir / f"flow-{stamp}.yaml"
        n = 2
        while backup.exists():
            backup = prev_dir / f"flow-{stamp}-{n}.yaml"
            n += 1
        shutil.copy2(flow_file, backup)
        backups = sorted(prev_dir.glob("flow-*.yaml"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for old in backups[MAX_PREVIOUS:]:
            try:
                old.unlink()
            except OSError:
                pass

    def save(self, yaml_text: str, *, name: str, group: str = "", flow_id: str | None = None) -> FlowEntry:
        """驗證並原子儲存流程資料夾，覆蓋前備份至 previous/（最多留 10 份）。"""
        safe_group = clean_group_path(group)
        safe_name = clean_folder_name(name)
        existing: FlowEntry | None = None
        if flow_id:
            try:
                existing = self.get(flow_id)
            except KeyError:
                existing = None

        text_to_check = yaml_text
        if existing is not None and not _extract_raw_id(text_to_check):
            text_to_check = _replace_yaml_id(text_to_check, existing.id)
        elif existing is None and not _extract_raw_id(text_to_check):
            text_to_check = _replace_yaml_id(text_to_check, new_batch_id())

        checked = validate(text_to_check)
        if not isinstance(checked, BatchFlow):
            raise _ValidationFailed(checked)

        if existing is not None and existing.id != checked.id:
            raise UserError("流程代號不能修改")

        target_parent = self.flows_dir / safe_group if safe_group else self.flows_dir
        target_folder = target_parent / safe_name

        if existing is not None and existing.folder.resolve() != target_folder.resolve():
            self._check_name_available(safe_group, safe_name, exclude_folder=existing.folder)
            target_parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(existing.folder), str(target_folder))
        elif existing is None:
            self._check_name_available(safe_group, safe_name)
            target_folder.mkdir(parents=True, exist_ok=True)

        self._backup_previous(target_folder)
        flow_file = target_folder / "flow.yaml"
        _atomic_write_text(flow_file, text_to_check)
        draft_file = target_folder / "draft.yaml"
        if draft_file.is_file():
            try:
                draft_file.unlink()
            except OSError:
                pass

        rel = target_folder.relative_to(self.flows_dir).as_posix()
        known = self._known_flows()
        known[checked.id] = rel
        self._save_known_flows(known)
        self._cache.pop(str(flow_file), None)
        log.info("存新版流程 id=%s", checked.id)
        return self._load_entry(target_folder, safe_group, has_flow=True)

    def save_draft(self, yaml_text: str, *, name: str, group: str = "") -> FlowEntry:
        safe_group = clean_group_path(group)
        safe_name = clean_folder_name(name, default="草稿流程")
        target_parent = self.flows_dir / safe_group if safe_group else self.flows_dir
        folder = target_parent / safe_name
        folder.mkdir(parents=True, exist_ok=True)
        if not _extract_raw_id(yaml_text):
            yaml_text = _replace_yaml_id(yaml_text, new_batch_id())
        draft_file = folder / "draft.yaml"
        _atomic_write_text(draft_file, yaml_text)
        self._cache.pop(str(draft_file), None)
        return self._load_entry(folder, safe_group, has_flow=False)

    def delete(self, flow_id: str) -> Path:
        """把流程資料夾搬到 workspace/trash/，絕對不刪 workspace/output/。"""
        entry = self.get(flow_id)
        PageSnapshots(entry.folder).clear()         # 網頁紀錄不進回收區，真的刪掉
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")  # noqa: DTZ005
        dest = self.trash_dir / f"{entry.name}_{stamp}"
        n = 2
        while dest.exists():
            dest = self.trash_dir / f"{entry.name}_{stamp} ({n})"
            n += 1
        shutil.move(str(entry.folder), str(dest))
        known = self._known_flows()
        if known.pop(flow_id, None) is not None:
            self._save_known_flows(known)
        self._cache.pop(str(entry.folder / "flow.yaml"), None)
        self._cache.pop(str(entry.folder / "draft.yaml"), None)
        log.info("移至回收區 id=%s", flow_id)
        return dest

    def save_snapshot(self, flow_id: str, snapshot: dict[str, str], trial: bool) -> None:
        """試跑每次都存；正式執行只在結構和上次不同時存。"""
        PageSnapshots(self.get(flow_id).folder).save(snapshot, only_if_changed=not trial)

    def clear_snapshots(self, flow_id: str) -> None:
        """清除網頁紀錄，流程本身不動。"""
        PageSnapshots(self.get(flow_id).folder).clear()

    def output_dir_for(self, group: str, flow_name: str, now: datetime | None = None) -> Path:
        """`output/<group>/<flow name>/<YYYY-MM-DD_HHMMSS>/`，同名時加 ` (2)`。"""
        now = now or datetime.now()  # noqa: DTZ005
        safe_group = clean_group_path(group)
        safe_name = clean_folder_name(flow_name)
        stamp = now.strftime("%Y-%m-%d_%H%M%S")
        parent = (self.output_dir / safe_group / safe_name) if safe_group else (self.output_dir / safe_name)
        candidate = parent / stamp
        n = 2
        while candidate.exists():
            candidate = parent / f"{stamp} ({n})"
            n += 1
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate

    # ---------- 分享與匯入 ----------

    def share_preview(self, flow_id: str) -> dict[str, Any]:
        entry = self.get(flow_id)
        if entry.broken:
            raise UserError("這個流程檔有問題，請先修正再分享")
        files_dir = entry.folder / "files"
        live_files = sorted(p.relative_to(files_dir).as_posix() for p in files_dir.rglob("*") if p.is_file() and not p.is_symlink()) \
            if files_dir.is_dir() else []
        entry.files = live_files
        items = ["flow.yaml"] + [f"files/{f}" for f in live_files]
        return {
            "id": entry.id,
            "name": entry.name,
            "group": entry.group,
            "files": items,
            "start_url": entry.flow.start.url if (entry.flow and entry.flow.start) else None,
            "fixed_values": _collect_fixed_values(entry.flow),
        }

    def share_zip(self, flow_id: str) -> tuple[str, bytes]:
        """打包 ZIP：只含 flow.yaml 與 files/，絕對不含 previous/、state/ 或 Cookie。"""
        entry = self.get(flow_id)
        if entry.broken:
            raise UserError("這個流程檔有問題，請先修正再分享")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{entry.name}/flow.yaml", entry.yaml_text.encode("utf-8"))
            files_dir = entry.folder / "files"
            if files_dir.is_dir():
                for file_path in sorted(files_dir.rglob("*")):
                    if not file_path.is_file() or file_path.is_symlink():
                        continue
                    rel = file_path.relative_to(files_dir).as_posix()
                    zf.write(file_path, f"{entry.name}/files/{rel}")
        log.info("分享流程 id=%s files=%d", entry.id, len(entry.files) + 1)
        return f"{entry.name}.zip", buf.getvalue()

    def _pick_unique_name(self, group: str, base_name: str) -> str:
        safe = clean_folder_name(base_name)
        parent = self.flows_dir / group if group else self.flows_dir
        if not parent.is_dir():
            return safe
        taken = {p.name.casefold() for p in parent.iterdir() if p.is_dir()}
        if safe.casefold() not in taken:
            return safe
        for n in range(2, 1000):
            suffix = f" ({n})"
            cand = clean_folder_name(safe[:MAX_FOLDER_NAME - len(suffix)].rstrip(". ") + suffix)
            if cand.casefold() not in taken:
                return cand
        raise UserError("同名流程太多，請先指定新的名稱")

    def import_zip(self, data: bytes, *, group: str = "", name: str | None = None) -> FlowEntry:
        """匯入 ZIP：驗證路徑越界、symlink、最多 200 個檔案、解壓後最多 100 MB，重新指派 id。"""
        if len(data) > MAX_IMPORT_BYTES:
            raise UserError("匯入檔太大（上限 100 MB）")
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise UserError("匯入檔不是有效的 ZIP 檔") from None

        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_IMPORT_ENTRIES:
                raise UserError(f"匯入檔裡有超過 {MAX_IMPORT_ENTRIES} 個項目，已拒絕匯入")

            extracted: dict[str, bytes] = {}
            total_bytes = 0
            root_names: set[str] = set()
            raw_members: list[tuple[tuple[str, ...], zipfile.ZipInfo]] = []

            files, directories = set(), set()
            for info in infos:
                # 拒絕 symlink（POSIX external_attr）
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise UserError("匯入檔裡包含連結檔，已拒絕匯入")
                parts = _validate_zip_member_name(info.orig_filename)
                key = tuple(part.casefold() for part in parts)
                parents = {key[:i] for i in range(1, len(key))}
                directory = info.is_dir() or stat.S_ISDIR(mode)
                if key in files or parents & files or (not directory and key in directories):
                    raise UserError("匯入檔裡有重複或衝突的路徑")
                directories.update(parents)
                if directory:
                    directories.add(key)
                    continue
                files.add(key)
                if not parts:
                    continue
                raw_members.append((parts, info))
                root_names.add(parts[0])

            strip_root = (
                len(root_names) == 1
                and all(len(p) >= 2 for p, _ in raw_members)
                and any(p[1] == "flow.yaml" for p, _ in raw_members)
            )
            inferred_name = next(iter(root_names)) if strip_root else "匯入的流程"

            for parts, info in raw_members:
                rel_parts = parts[1:] if strip_root else parts
                rel = "/".join(rel_parts)
                if rel != "flow.yaml" and not rel.startswith("files/"):
                    continue
                with zf.open(info) as member:
                    chunks = []
                    while True:
                        chunk = member.read(65536)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > MAX_IMPORT_BYTES:
                            raise UserError("解壓後超過 100 MB 上限，已拒絕匯入")
                        chunks.append(chunk)
                    extracted[rel] = b"".join(chunks)

        if "flow.yaml" not in extracted:
            raise UserError("匯入檔裡找不到 flow.yaml")

        yaml_text = extracted["flow.yaml"].decode("utf-8", errors="replace")
        fresh_id = new_batch_id()
        yaml_text = _replace_yaml_id(yaml_text, fresh_id)
        checked = validate(yaml_text)
        if not isinstance(checked, BatchFlow):
            raise _ValidationFailed(checked)

        safe_group = clean_group_path(group)
        folder_name = self._pick_unique_name(safe_group, name or inferred_name)
        target_folder = (self.flows_dir / safe_group / folder_name) if safe_group else (self.flows_dir / folder_name)
        target_folder.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target_folder.parent, prefix=".import-") as tmp:
            staging = Path(tmp)
            _atomic_write_text(staging / "flow.yaml", yaml_text)
            for rel, content in extracted.items():
                if rel.startswith("files/"):
                    _atomic_write_bytes(safe_subpath(staging, rel), content)
            if target_folder.exists():
                raise UserError("同名流程資料夾已存在")
            staging.rename(target_folder)

        rel_folder = target_folder.relative_to(self.flows_dir).as_posix()
        known = self._known_flows()
        known[checked.id] = rel_folder
        self._save_known_flows(known)
        log.info("匯入流程 id=%s files=%d", checked.id, len(extracted))
        return self._load_entry(target_folder, safe_group, has_flow=True)

    def import_folder(self, src: Path, *, group: str = "", name: str | None = None) -> FlowEntry:
        """匯入資料夾：同樣檢查 symlink、數量與大小上限，並重新指派 id。"""
        src = Path(src)
        if not src.is_dir():
            raise UserError("找不到要匯入的資料夾")
        flow_src = src / "flow.yaml"
        if not flow_src.is_file() or flow_src.is_symlink():
            raise UserError("資料夾裡找不到有效的 flow.yaml")
        base = src.resolve()
        buf = io.BytesIO()
        count = 0
        total_bytes = 0
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(src.rglob("*")):
                if item.is_symlink():
                    raise UserError("匯入資料夾裡包含連結檔，已拒絕匯入")
                if not item.is_file():
                    continue
                rel = item.relative_to(src).as_posix()
                if rel != "flow.yaml" and not rel.startswith("files/"):
                    continue
                item.resolve().relative_to(base)
                count += 1
                total_bytes += item.stat().st_size
                if count > MAX_IMPORT_ENTRIES:
                    raise UserError(f"匯入資料夾超過 {MAX_IMPORT_ENTRIES} 個檔案")
                if total_bytes > MAX_IMPORT_BYTES:
                    raise UserError("匯入資料夾超過 100 MB 上限")
                zf.write(item, f"{src.name}/{rel}")
        return self.import_zip(buf.getvalue(), group=group, name=name or src.name)


class _ValidationFailed(UserError):
    def __init__(self, problems: list[Problem]):
        self.problems = problems
        summary = "；".join(p.message for p in problems[:3])
        super().__init__(summary or "流程檔驗證未通過")


class HistoryStore:
    """`workspace/state/<flow id>/history.jsonl`：僅存鍵雜湊、時間與狀態。"""

    def __init__(self, state_dir: Path, *, compact_threshold: int = HISTORY_COMPACT_LINES):
        self.state_dir = Path(state_dir)
        self.compact_threshold = compact_threshold

    def _path(self, flow_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9_-]{1,64}", flow_id or ""):
            raise UserError("流程代號不正確")
        return self.state_dir / flow_id / "history.jsonl"

    def load(self, flow_id: str) -> dict[str, str]:
        path = self._path(flow_id)
        if not path.is_file():
            return {}
        out: dict[str, str] = {}
        try:
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    h = rec.get("k")
                    status = rec.get("s")
                    if isinstance(h, str) and status in ("ok", "failed"):
                        out[h] = status
        except OSError:
            return {}
        return out

    def count(self, flow_id: str) -> int:
        path = self._path(flow_id)
        if not path.is_file():
            return 0
        with path.open("rb") as fh:
            return sum(1 for _ in fh)

    def record(self, flow_id: str, key_text: str, status: str) -> None:
        if status not in ("ok", "failed"):
            return
        path = self._path(flow_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "k": key_hash(key_text),
            "t": datetime.now().isoformat(timespec="seconds"),  # noqa: DTZ005
            "s": status,
        }
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        if self.count(flow_id) > self.compact_threshold:
            self.compact(flow_id)

    def compact(self, flow_id: str) -> int:
        """保留每個 key 最新的狀態，原子覆寫。"""
        path = self._path(flow_id)
        if not path.is_file():
            return 0
        latest: dict[str, dict[str, Any]] = {}
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec.get("k"), str) and rec.get("s") in ("ok", "failed"):
                    latest[rec["k"]] = rec
        payload = "".join(json.dumps(v, ensure_ascii=False, separators=(",", ":")) + "\n" for v in latest.values())
        _atomic_write_text(path, payload)
        return len(latest)

    def clear(self, flow_id: str) -> None:
        path = self._path(flow_id)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        log.info("清除流程歷史 id=%s", flow_id)
