"""做一個步驟的動作：定位元素、畫標記、輸入／點／按鍵／讀值／下載／複製表格／等待／專屬動作，
以及步驟做完後的檢查點。建立精靈的「當場做一次」和執行都用這裡。

值只出現在使用者自己看的畫面（標記的標籤、檢查點訊息），不寫日誌。
"""
from __future__ import annotations

from pathlib import Path

from ..contracts.driver import Ambiguous, DriverError, Match, NotFound, Table, Unsupported
from ..contracts.model import Cues, Element, ITEM, Output, Step, Value
from ..logs import log
from . import checks
from . import text as T
from .util import Stopped, expand


def _filter_cues(cues: Cues, allowed: list[str] | None) -> Cues:
    if not allowed:
        return cues
    keep = {k: getattr(cues, k) for k in ("id", "label", "type", "role", "text", "css", "near") if k in allowed}
    return Cues(**keep)


class ActionsMixin:
    # 子類要有：flow、saved、outputs、overrides、drifts、driver、engine
    def element_of(self, name: str) -> Element:
        dictionary = self.engine.store.dictionary()
        if name not in dictionary:
            raise DriverError("字典裡沒有這個元素")
        return dictionary[name]

    def locate(self, name: str, timeout: float = 10, allowed_cues: list[str] | None = None,
               min_confidence: float | None = None) -> Match:
        element = self.element_of(name)
        cues = _filter_cues(self.overrides.get(name) or element.cues, allowed_cues)
        try:
            match = self.driver.locate(cues, element.context, timeout=timeout)
        except NotFound:
            if not self._login(self.flow.start, missing_target=True):
                raise
            match = self.driver.locate(cues, element.context, timeout=timeout)
        if min_confidence is not None and match.confidence < float(min_confidence):
            raise NotFound(f"找到的「{name}」信心度不足")
        return match

    def locate_item_anchor(self, name: str, timeout: float = 10):
        try:
            return self.locate(name, timeout=timeout).element
        except Ambiguous as exc:
            if exc.candidates:
                return exc.candidates[0]
            raise

    def value_of(self, value: Value | None, values: dict) -> str:
        if value is None:
            return ""
        if value.kind == "fixed":
            return expand(value.value, values)
        if value.kind == "var":
            return str(values.get(value.name, ""))
        if value.kind == "column":
            return str(values.get(value.column, ""))
        if value.kind == "saved":
            return str(self.saved.get(value.name, values.get(value.name, "")))
        if value.kind == "item":
            cur = getattr(self, "current_item", None)
            if cur and value.column:
                if cur.fields is None:
                    cur, _ = self.driver.item_target(cur.ref, cur.ref)
                if value.column not in cur.fields:
                    raise NotFound("找不到項目的欄位")
                return cur.fields[value.column]
            if cur and value.name == "text":
                return cur.cues.text or ""
            return str(cur.label or "") if cur is not None else ""
        return ""

    def all_values(self, values: dict) -> dict:
        return {**values, **self.saved}

    def _find_table_slot(self, step: Step, values: dict) -> Match | None:
        table = step.table
        assert table is not None
        args = step.args or {}
        element = self.element_of(step.element)
        cues = _filter_cues(self.overrides.get(step.element) or element.cues, args.get("cues"))
        k = getattr(self, "_table_row_index", 0)
        btn_done = getattr(self, "table_btn_done", None)
        if table.every > 0 and k > 0 and k % table.every == 0 and table.button:
            key = (k, table.button)
            if btn_done is None or key not in btn_done:
                self.driver.click(self.locate(table.button).element.ref)
                if btn_done is not None:
                    btn_done.add(key)
        while True:
            offset = getattr(self, "table_offset", 0)
            row_idx = table.start_row + k - offset
            slot = self.driver.table_slot(cues, row_idx)
            if slot is not None:
                return Match(element=slot, used="id", confidence=1.0)
            if table.overflow == "scroll":
                step_rows = max(1, row_idx - table.start_row)
                self.driver.scroll_table(cues, step_rows)
                self.table_offset = offset + step_rows
                slot = self.driver.table_slot(cues, table.start_row + k - self.table_offset)
                if slot is not None:
                    return Match(element=slot, used="id", confidence=1.0)
                raise NotFound("表格捲動後還是找不到下一列")
            if table.overflow == "button" and table.button:
                self.driver.click(self.locate(table.button).element.ref)
                slot = self.driver.table_slot(cues, row_idx)
                if slot is not None:
                    return Match(element=slot, used="id", confidence=1.0)
                alt = self.driver.table_slot(cues, table.start_row)
                if alt is not None:
                    self.table_offset = k
                    return Match(element=alt, used="id", confidence=1.0)
                raise NotFound("按了新增列按鈕後還是找不到下一列")
            if table.overflow == "none":
                reply = self.choose(T.TABLE_OVERFLOW_ASK, T.TABLE_OVERFLOW_OPTIONS, step=step.id)
                if reply == T.STOP:
                    raise Stopped()
                if reply == T.SKIP:
                    return None
                continue
            raise NotFound("表格已經沒有可以填的列")

    def _item_strip(self) -> list[str]:
        """這一筆專屬的文字。比對按鈕時要先去掉，才不會記成示範的那一筆。"""
        label = getattr(getattr(self, "current_item", None), "label", "") or ""
        return [label] if len(label) >= 2 else []

    def find(self, step: Step, mode: str, values: dict) -> Match | None:
        """找這一步的元素並畫標記；線索變了時依跑法處理（auto 記下、step 當場問）。"""
        if step.element == ITEM:
            el = getattr(self, "current_item", None)
            if el is None:
                raise NotFound("目前沒有對應的迴圈項目")
            if step.args.get("item_text"):
                key = el.cues.text if step.args.get("use_text") else el.label
                el = self.driver.locate(Cues(text=key.join(step.args["item_text"]))).element
            if step.args.get("detail_path"):
                el = self.driver.resolve_item(None, step.args["detail_path"], self._item_strip(),
                                              float(step.args.get("find_timeout", 10)))
            if step.args.get("item_path"):
                el = self.driver.resolve_item(el.ref, step.args["item_path"])
            item_name = el.label or "目前這一個項目"
            text = f"{item_name} ← {self.value_of(step.value, values)}" if step.action == "input" else item_name
            self._highlight(el, True)
            self.mark_element(el, text=text)
            return Match(element=el, used="id", confidence=1.0)
        label = step.element
        if step.action == "input":
            label = f"{step.element} ← {self.value_of(step.value, values)}"
        if step.action == "input" and step.table is not None:
            match = self._find_table_slot(step, values)
            if match is None:
                return None
            self._highlight(match.element, True)
            self.mark_element(match.element, text=label)
            return match
        args = step.args or {}
        timeout = float(args.get("timeout", 10))
        match = self.locate(step.element, timeout=timeout, allowed_cues=args.get("cues"),
                            min_confidence=args.get("min_confidence"))
        self._highlight(match.element, True)
        self.mark_element(match.element, text=label)
        if match.confidence < 1 and match.drift is not None and mode != "build":
            match = self._handle_drift(step, match, mode)
        return match

    def _handle_drift(self, step: Step, match: Match, mode: str) -> Match:
        name = step.element
        if mode != "step":
            if all(d[0] != name for d in self.drifts):
                self.drifts.append((name, match.drift, step.id))
            return match
        reply = self.choose(T.ASK_DRIFT_ONE.format(name=name), T.DRIFT_OPTIONS, step=step.id)
        if reply == T.YES:
            self.engine.store.propose(name, match.drift, self.flow.id, step.id)
            self.overrides[name] = match.drift
            self.say(T.PROPOSED.format(name=name), step=step.id)
            return match
        el = self.pick_element("any", step=step.id)
        if el is None or isinstance(el, str):
            return match
        self.overrides[name] = el.cues
        self.engine.store.propose(name, el.cues, self.flow.id, step.id)
        self.say(T.PROPOSED.format(name=name), step=step.id)
        return Match(element=el, used="id")

    # ---------- 動作 ----------
    def do_action(self, step: Step, match: Match | None, values: dict, mode: str) -> str:
        """做動作。回傳 "done" 或 "skipped"。驅動或輸出出錯直接往外丟。"""
        driver = self.driver
        ref = match.element.ref if match else None
        allv = self.all_values(values)
        action = step.action
        args = step.args or {}
        outcome = "done"
        if action == "open":
            self.open_start()
        elif action == "input":
            driver.input(ref, self.value_of(step.value, values))
        elif action == "click":
            result = getattr(driver, "act", driver.click)(ref)
            self._click_file = None
            if getattr(result, "kind", None) == "download" and getattr(self.engine, "downloads", None):
                self._click_file = self.engine.downloads.wait_pending(result.download)
        elif action == "key":
            driver.key(str(args.get("key", "Enter")))
        elif action == "read":
            self.saved[step.into or step.element] = driver.read(ref)
        elif action == "wait":
            if not match:
                driver.wait_ready(timeout=float(args.get("timeout", 30)))
        elif action == "download":
            name = expand(args.get("filename") or f"{self.flow.name}_{{date}}", allv)
            dl_timeout = float(args.get("timeout", 120))
            detail = args.get("detail_path") or {}
            refs = [ref]
            if any(c.get("by") == "all" for c in detail.get("choose") or []):
                refs = [e.ref for e in driver.resolve_items(None, detail, self._item_strip(), 10)]
            for one in refs:
                self.check_stop()
                path = driver.download(one, self.engine.output_dir, name, timeout=dl_timeout)
                self._check_file(path)
        elif action == "copy_table":
            outcome = self._copy_table(step, ref, allv, mode)
        elif action == "special":
            s_args = {k: v for k, v in args.items() if k != "name"}
            if "filename" in s_args:
                s_args["filename"] = expand(s_args["filename"], allv)
                s_args["folder"] = self.engine.output_dir
            result = driver.special(args.get("name", ""), ref=ref, **s_args)
            if isinstance(result, (str, Path)) and "filename" in s_args:
                self._check_file(Path(result))
        elif action in ("check", "manual", "loop"):
            pass
        if outcome == "done" and args.get("wait_ready") and action not in ("wait", "check", "manual", "loop"):
            driver.wait_ready(timeout=float(args.get("timeout", 30)))
        if action != "open" and hasattr(driver, "step_finished"):
            driver.step_finished()
        return outcome

    def open_start(self) -> None:
        """開到起點。SAP 開新連線時會等使用者登入：先提醒，並給比較長的逾時。"""
        start = self.flow.start
        if self.flow.system == "sap":
            if start.connection:
                self.say(T.SAP_LOGIN)
            self.driver.open(start, timeout=180)
        else:
            self.driver.open(start)
        self.driver.wait_ready()
        self._login(start)

    def reset_start(self, start):
        self.driver.reset(start)
        self._login(start)

    def _login(self, start, *, missing_target=False):
        needed = getattr(self.driver, "login_needed", None)
        if not needed:
            return False
        confirmed = False
        while True:
            try:
                if not confirmed:
                    if not needed(start, missing_target=missing_target):
                        return False
                    choice = self.choose("看起來要先登入。請在瀏覽器登入，好了按「繼續」。",
                                         [T.opt("continue", "繼續"), T.opt("stop", "停止")])
                    if choice == "stop":
                        raise Stopped()
                    confirmed = True
                self.driver.resume_login(start)
                return True
            except DriverError as exc:
                if self.choose(str(exc), [T.opt("retry", "再試一次"), T.opt("stop", "停止")]) == "stop":
                    raise Stopped()

    def _check_file(self, path) -> None:
        path = Path(path)
        if not path.exists():
            raise DriverError(T.NO_FILE)
        if path.stat().st_size <= 0:
            raise DriverError(T.EMPTY_FILE)
        self.last_file = path
        if path.name not in self.outputs:
            self.outputs.append(path.name)

    def read_table(self, ref: str, columns: list[str] | None = None) -> Table:
        if self.flow.system == "sap":
            try:
                table = self.driver.special("alv_read", ref=ref, columns=columns)
                if isinstance(table, Table):
                    return table
            except Unsupported:
                pass
        return self.driver.read_table(ref, columns=columns or None)

    def _copy_table(self, step: Step, ref: str, allv: dict, mode: str) -> str:
        output = step.output
        if output is None or output.kind == "new_file":
            table = self.read_table(ref, step.args.get("columns"))
            out = output or Output(kind="new_file", filename=f"{self.flow.name}_{{date}}.xlsx")
            path = self.engine.outputs.write_new(table, out, self.engine.output_dir,
                                                 {k: str(v) for k, v in allv.items()})
            self._check_file(path)
            return "done"
        if output.kind == "sap_export":
            name = expand(output.filename or f"{self.flow.name}_{{date}}.xlsx", allv)
            result = self.driver.special("alv_export", ref=ref, folder=self.engine.output_dir, filename=name)
            path = Path(result) if isinstance(result, (str, Path)) else self.engine.output_dir / name
            self._check_file(path)
            return "done"
        # 開著的 Excel
        output = Output.from_dict(output.to_dict())     # 不改到流程本身
        if output.write == "clear" and output.confirm_clear:
            ask_every_time = mode != "auto"
            if not ask_every_time and step.id in self.clear_confirmed:
                output.sheet = self.clear_confirmed[step.id] or output.sheet
            else:
                plan = self.engine.outputs.plan_clear(output)
                if plan.range:
                    reply = self.choose(T.ASK_CLEAR.format(book=plan.workbook, sheet=plan.sheet, range=plan.range),
                                        T.CLEAR_OPTIONS, step=step.id)
                    if reply != T.YES:
                        return "skipped"
                if plan.sheet:
                    output.sheet = plan.sheet    # 寫到剛才確認的那張工作表
                self.clear_confirmed[step.id] = output.sheet
        table = self.read_table(ref, step.args.get("columns"))
        self.engine.outputs.write_open(table, output)
        return "done"

    # ---------- 檢查點 ----------
    def _reader(self) -> checks.Reader:
        def table(name):
            return self.read_table(self.locate(name).element.ref)

        def value(name):
            return self.driver.read(self.locate(name).element.ref)

        def exists(name):
            try:
                self.locate(name, timeout=3)
                return True
            except DriverError:
                return False

        def is_table(name):
            try:
                return self.element_of(name).kind == "table"
            except DriverError:
                return False

        def file_columns():
            last = getattr(self, "last_file", None)
            return checks.csv_columns(last) if last else None
        return checks.Reader(table=table, value=value, exists=exists, is_table=is_table,
                             file_columns=file_columns)

    def run_check(self, step: Step, values: dict) -> bool:
        """跑這一步的檢查點，發 check 訊息。回傳是不是全部通過。"""
        check = step.check
        if not check or not check.rules:
            return True
        allv = self.all_values(values)
        reader = self._reader()
        results = []
        for rule in check.rules:
            rule = type(rule).from_dict(rule.to_dict())
            rule.value = expand(rule.value, allv) if rule.value is not None else None
            results.append(checks.evaluate(rule, reader))
        shown = []
        for name in check.show:
            try:
                if reader.is_table(name):
                    shown.append([f"{name} 筆數", str(len(reader.table(name).rows))])
                else:
                    shown.append([name, reader.value(name)])
            except Exception:
                shown.append([name, "讀不到"])
        ok = all(r.ok for r in results)
        payload = {"rules": [{"label": r.label, "ok": r.ok, "actual": r.actual} for r in results], "ok": ok}
        if shown:
            payload["table"] = {"columns": ["項目", "值"], "rows": shown}
        self.post("check", T.CHECK_TITLE.format(title=step.title), step=step.id, payload=payload)
        log.info("檢查點 session=%s step=%s rules=%d ok=%s", self.id, step.id, len(results), ok)
        return ok
