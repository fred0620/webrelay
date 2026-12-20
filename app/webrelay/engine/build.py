"""建立精靈（spec 第 4 節）：有腳本的問答，一步一步把流程建起來。

順序：流程名稱 → 系統 → 網址或 SAP 連線＋交易代碼（開啟，成為安全點）→ 反覆問「下一步要怎麼做？」
（自動／手動／安全點／重複／檢查點／修改前面的步驟／完成）→ 存檔或先跑一次。
每加、改、刪一步都 emit steps。自動步驟建好後當場做一次，可以重做或刪掉。
中途停止會問要不要存成草稿。修改既有流程時先列出步驟，再問在哪一步之後加、改哪一步、刪哪一步。
"""
from __future__ import annotations

from ..contracts.driver import DriverError, UserAction
from ..contracts.messages import FormField, Mark
from ..contracts.model import Anchor, Check, Flow, ITEM, Output, Rule, Source, Start, Step, TableFill, Value, Variable
from ..logs import log
from . import text as T
from .run import RECOVERABLE, human_detail
from .util import (Stopped, anchor_matches, complete_steps, find_step, looks_like_save, make_flow_id, next_step_id,
                   normalize_url, parse_tsv, uses_source, walk)

ACTION_KEY = {"click": T.CLICK, "input": T.INPUT, "key": T.KEY, "read": T.READ, "download": T.DOWNLOAD,
              "copy_table": T.COPY, "wait": T.WAIT, "check": T.CHECK}
OPS = [">=", "<=", "==", "!=", ">", "<"]


class BuildMixin:
    # ---------- 入口 ----------
    def main_build(self, flow_id: str | None, step_id: str | None = None) -> None:
        store = self.engine.store
        self.flow = store.get_flow(flow_id) if flow_id else Flow(updated_by=self.engine.user or None)
        self.saved, self.outputs, self.overrides, self.drifts = {}, [], {}, []
        self.clear_confirmed, self.status, self.try_values = {}, {}, {}
        self.insert_at = None
        self.pending_safe = False
        self.active_loop: Step | None = None
        self.active_item = None
        self.current_item = None
        self.table_offset = 0
        self.table_btn_done: set[tuple[int, str]] = set()
        self._table_row_index = 0
        self._last_point_before = False
        self._original = self.flow.to_dict() if flow_id else None   # 修改既有流程：沒改就不存草稿
        self.set_state(kind="build", flow=flow_id, flow_name=self.flow.name or None, mode="step")
        self.emit_steps()
        log.info("開始建立 session=%s flow=%s step=%s", self.id, flow_id or "-", step_id or "-")
        try:
            if flow_id and step_id:
                self._repoint_step(step_id)
                self.set_state(status="done")
                return
            if flow_id:
                self._start_edit()
            else:
                self._start_new()
            result = self._main_loop()
        except Stopped:
            self._stop.clear()
            self._ask_draft()
            raise
        if result == T.TRY:
            rows = self._try_rows()
            self.main_run(self.flow, rows, "step")
        else:
            self.set_state(status="done")

    def _repoint_step(self, step_id: str) -> None:
        """v0.3「重新指定」入口（POST /api/session {kind:"build", flow, step}）。"""
        hit = find_step(self.flow.steps, step_id)
        if hit is None:
            self.say("找不到要重新指定的步驟。")
            return
        target, idx = hit
        step = target[idx]
        self.driver = self.make_driver(self.flow.system)
        self.say(T.REPOINT_INTRO.format(title=step.title), step=step.id)
        try:
            self.open_start()
        except (DriverError, ValueError) as exc:
            self.say(T.OPEN_FAILED.format(reason=str(exc) or "沒有回應"))
        word = "table" if step.action == "copy_table" else ("field" if step.action == "input" else "any")
        el = self.pick_element(word, step=step.id)
        self.set_marks([])
        if el is None or isinstance(el, str):
            self.say(T.REPOINT_CANCELLED, step=step.id)
            return
        name = self.name_element(el, step=step.id)
        if step.action == "loop" and step.loop == "elements":
            step.item = name
            if step.anchor is not None:
                step.anchor.marker = name
        else:
            step.element = name
        self.status[step.id] = "done"
        self.emit_steps()
        if self._save(self.flow):
            self.say(T.REPOINT_SAVED.format(title=step.title, name=name), step=step.id)

    # ---------- 開頭 ----------
    def _start_new(self) -> None:
        self.say(T.INTRO)
        name = self.ask_text(T.ASK_NAME)
        self.flow.name = name
        self.flow.id = make_flow_id(name, [f.id for f in self.engine.store.list_flows()])
        self.set_state(flow=self.flow.id, flow_name=name)
        system = self.choose(T.ASK_SYSTEM, T.SYSTEM_OPTIONS)
        self.flow.system = system
        self.driver = self.make_driver(system)
        while True:
            start = Start(system=system)
            if system == T.WEB:
                tabs = getattr(self.driver, "list_tabs", lambda: [])()
                key = "paste"
                if tabs:
                    options = [T.opt(t["id"], t["title"] or t["host"], hint=t["host"]) for t in tabs]
                    key = self.choose("要從哪個分頁開始？", options + [T.opt("paste", "貼上網址")],
                                      payload={"tab_picker": True})
                if key != "paste":
                    try:
                        start.url = self.driver.select_tab(key)
                        self.flow.start = start
                        self._login(start)
                        title = "開啟網頁"
                        break
                    except DriverError as exc:
                        self.say(str(exc))
                        continue
                start.url = self.ask_text(T.ASK_URL)
                title = "開啟網頁"
            else:
                start.connection = self._ask_connection()
                start.tcode = self.ask_text(T.ASK_TCODE)
                title = f"進入 {start.tcode}"
            self.flow.start = start
            try:
                self.open_start()
                break
            except (DriverError, ValueError) as exc:    # 網址或交易代碼不對：說明後重新輸入
                log.info("開啟失敗 session=%s err=%s", self.id, type(exc).__name__)
                self.say(T.OPEN_FAILED.format(reason=str(exc) or "沒有回應"))
        step = Step(id="s1", title=title, action="open", safe_point=True)
        self.flow.steps.append(step)
        self.status[step.id] = "done"
        self.emit_steps()
        self.say(T.OPENED, step=step.id)

    def _ask_connection(self) -> str | None:
        try:
            found = self.driver.special("list_connections") or []
        except DriverError:
            found = []
        names = [c if isinstance(c, str) else (c.get("name") or c.get("description") or "") for c in found]
        names = [n for n in names if n]
        options = [T.opt(f"c{i}", n, "primary" if i == 1 else "default") for i, n in enumerate(names, start=1)]
        options.append(T.opt(T.CURRENT, T.CURRENT_SAP))
        picked = self.choose(T.ASK_CONNECTION, options)
        return None if picked == T.CURRENT else names[int(picked[1:]) - 1]

    def _start_edit(self) -> None:
        self.driver = self.make_driver(self.flow.system)
        self.say(T.INTRO_EDIT.format(name=self.flow.name) + "\n" + self._lines())
        try:
            self.open_start()
        except (DriverError, ValueError) as exc:
            self.say(T.OPEN_FAILED.format(reason=str(exc) or "沒有回應"))
        self._edit_menu()

    def _lines(self) -> str:
        return "\n".join(f"{'　' * d}{n}. {s.title}" for n, (s, d) in enumerate(walk(self.flow.steps), start=1))

    # ---------- 主迴圈 ----------
    def _main_loop(self) -> str:
        while True:
            total = sum(1 for _ in walk(self.flow.steps))
            if self.active_loop is not None:
                options = list(T.LOOP_NEXT_OPTIONS)
                if total > 1:
                    options.append(T.EDIT_OPTION)
            else:
                options = list(T.NEXT_OPTIONS)
                if total > 1:
                    options.append(T.EDIT_OPTION)
                options.append(T.FINISH_OPTION)
            choice = self.choose(T.ASK_NEXT, options, step=next_step_id(self.flow))
            if choice == T.AUTO:
                self._auto_step()
            elif choice == T.MANUAL:
                self._manual()
            elif choice == T.SAFE:
                self.pending_safe = True
                self.say(T.SAFE_MARKED)
            elif choice == T.LOOP_ROWS:
                self._start_rows_loop()
            elif choice == T.LOOP_ELEMENTS:
                self._start_elements_loop()
            elif choice == T.END_LOOP:
                self._end_loop()
            elif choice == T.CHECK:
                self._auto_step(T.CHECK)
            elif choice == T.EDIT:
                self._edit_menu()
            elif choice == T.FINISH:
                result = self._finish()
                if result:
                    return result

    def _add(self, step: Step) -> Step:
        step.id = next_step_id(self.flow)
        if self.pending_safe:
            step.safe_point = True
            self.pending_safe = False
        if self.insert_at:
            target, index = self.insert_at
            target.insert(index, step)
            self.insert_at = (target, index + 1)
        elif self.active_loop is not None:
            self.active_loop.steps.append(step)
        else:
            self.flow.steps.append(step)
        self.emit_steps()
        return step

    # ---------- 自動步驟 ----------
    def _action_options(self) -> list:
        keys = [T.CLICK, T.INPUT, T.KEY, T.READ, T.DOWNLOAD, T.COPY, T.WAIT, T.CHECK]
        if self.flow.system == "sap":
            keys.append(T.ALV_EXPORT)
        keys.append(T.SAVES)
        return [T.opt(k, T.ACTION_LABELS[k]) for k in keys]

    def _auto_step(self, action: str | None = None) -> None:
        if action is None:
            action = self.choose(T.ASK_ACTION, self._action_options())
        self._last_point_before = False
        step = self._define(action)
        if step is None:
            return
        self._add(step)
        if self._last_point_before:
            self.status[step.id] = "done"
            self.emit_steps()
            self.say(T.SAP_ALREADY_DONE.format(title=step.title), step=step.id)
            return
        if self.active_loop is not None and self.active_loop.loop == "elements":
            self.current_item = self.active_item
        self._try(step)

    def _looks_like_table_cell(self, name: str) -> bool:
        try:
            el = self.element_of(name)
            return self.driver.table_slot(el.cues, 0) is not None
        except Exception:
            return False

    def _define(self, action: str) -> Step | None:
        """問清楚一個自動步驟要做什麼。使用者取消時回 None。"""
        if action == T.KEY:
            key = self.choose(T.ASK_KEY, [T.opt(k, k) for k in T.KEYS])
            return Step(title=f"按 {key}", action="key", args={"key": key})
        in_elements = self.active_loop is not None and self.active_loop.loop == "elements"
        if action == T.WAIT:
            how = self.choose(T.ASK_WAIT, T.WAIT_OPTIONS)
            name = None
            if how == T.WAIT_ELEMENT:
                name = self._pick_and_name("any", allow_item=in_elements)
                if name is None:
                    return None
            seconds = self.ask_text(T.ASK_WAIT_SECONDS, default="30", validate=_positive_number)
            label = "目前這一個項目" if name == ITEM else name
            title = f"等「{label}」出現" if label else "等畫面就緒"
            return Step(title=title, action="wait", element=name, args={"timeout": float(seconds)})
        word = {T.INPUT: "field", T.READ: "any", T.COPY: "table", T.ALV_EXPORT: "table", T.CHECK: "any"}.get(
            action, "button")
        can_use_item = in_elements and action in (T.CLICK, T.INPUT, T.READ, T.DOWNLOAD, T.SAVES)
        name = self._pick_and_name(word, allow_item=can_use_item)
        if name is None:
            return None
        display = "目前這一個項目" if name == ITEM else name
        if action in (T.CLICK, T.SAVES):
            element = None if name == ITEM else self.engine.store.dictionary().get(name)
            saves = action == T.SAVES or (element is not None and looks_like_save(element.cues.label,
                                                                                   element.cues.text, name))
            if saves and action != T.SAVES:
                self.say(T.SAVES_DETECTED)
            return Step(title=f"按「{display}」", action="click", element=name, saves_data=saves)
        if action == T.INPUT:
            val = self._ask_value(display)
            table_fill = None
            if (self.active_loop is not None and self.active_loop.loop == "rows"
                    and name != ITEM and self._looks_like_table_cell(name)):
                if self.choose(T.ASK_TABLE_FILL, T.YES_NO_OPTIONS) == T.YES:
                    table_fill = TableFill(start_row=0, overflow="scroll")
            return Step(title=f"輸入{display}", action="input", element=name, value=val, table=table_fill)
        if action == T.READ:
            into = self.ask_text(T.ASK_INTO, default="項目值" if name == ITEM else name)
            return Step(title=f"讀取{display}", action="read", element=name, into=into)
        if action == T.DOWNLOAD:
            filename = self.ask_text(T.ASK_FILENAME, default=f"{self.flow.name}_{{date}}")
            return Step(title="下載檔案", action="download", element=name, args={"filename": filename})
        if action == T.ALV_EXPORT:
            filename = self.ask_text(T.ASK_FILENAME, default=f"{self.flow.name}_{{date}}.xlsx")
            return Step(title="ALV 匯出", action="special", element=name,
                        args={"name": "alv_export", "filename": filename})
        if action == T.COPY:
            return self._define_copy(name)
        if action == T.CHECK:
            return self._define_check(name)
        return None

    def _pick_and_name(self, word: str, *, allow_item: bool = False) -> str | None:
        el = self.pick_element(word, step=next_step_id(self.flow), allow_item=allow_item)
        if el is None:
            self.set_marks([])
            return None
        if el == ITEM:
            self.set_marks([])
            return ITEM
        name = self.name_element(el)
        self.set_marks([])
        return name

    def _ask_value(self, name: str) -> Value:
        reads = {s.into for s, _ in walk(self.flow.steps) if s.action == "read" and s.into}
        in_elements = self.active_loop is not None and self.active_loop.loop == "elements"
        in_rows = self.active_loop is not None and self.active_loop.loop == "rows"
        kind_options = list(T.VALUE_OPTIONS_BASE) + (["項目的文字"] if in_elements else [])
        default_kind = "清單的某一欄" if in_rows else "執行前填寫"
        default_source = (self.active_loop.over or "清單") if in_rows else "清單"
        fields = [
            FormField(name="kind", label="來源", type="choice", value=default_kind,
                      options=kind_options, required=True),
            FormField(name="value", label="固定值", hint="來源是固定值時填"),
            FormField(name="name", label="變數名稱", value=name, hint="執行前填寫或前面讀到的值時用"),
            FormField(name="default", label="預設值", hint="執行前填寫時的預設"),
            FormField(name="pattern", label="格式（正規表示式）", hint="例如 ^C\\d{3}$，可以不填"),
            FormField(name="options", label="下拉選項", hint="用逗號分開，可以不填"),
            FormField(name="source", label="清單名稱", value=default_source, hint="清單欄位時用"),
            FormField(name="column", label="欄名", value=name, hint="清單欄位時用"),
        ]

        def check(ans):
            v = ans.values
            kind = T.VALUE_KINDS.get(v.get("kind"))
            if kind == "fixed" and not v.get("value"):
                return T.BAD_REQUIRED.format(label="固定值")
            if kind in ("var", "saved") and not v.get("name"):
                return T.BAD_REQUIRED.format(label="變數名稱")
            if kind == "saved" and v.get("name") not in reads:
                return "前面還沒有讀過叫「" + v.get("name") + "」的值。"
            if kind == "column" and not (v.get("source") and v.get("column")):
                return T.BAD_REQUIRED.format(label="清單名稱與欄名")
            return None
        v = self.ask_form(T.ASK_VALUE, fields, validate=check)
        kind = T.VALUE_KINDS[v["kind"]]
        if kind == "fixed":
            return Value(kind="fixed", value=v["value"])
        if kind == "item":
            return Value(kind="item")
        if kind == "saved":
            return Value(kind="saved", name=v["name"])
        if kind == "column":
            if all(s.name != v["source"] for s in self.flow.sources):
                self.flow.sources.append(Source(name=v["source"], kind="paste"))
            return Value(kind="column", source=v["source"], column=v["column"])
        options = [o.strip() for o in (v.get("options") or "").split(",") if o.strip()]
        if all(x.name != v["name"] for x in self.flow.variables):
            self.flow.variables.append(Variable(name=v["name"], label=v["name"], default=v.get("default") or None,
                                                pattern=v.get("pattern") or None, options=options,
                                                type="choice" if options else "text"))
        return Value(kind="var", name=v["name"])

    def _define_copy(self, name: str) -> Step:
        columns: list[str] = []
        try:
            columns = self.read_table(self.locate(name).element.ref).columns
        except RECOVERABLE:
            columns = []
        args = {}
        if columns:
            options = [T.opt(f"c{i}", c) for i, c in enumerate(columns, start=1)]
            chosen = self.ask_multi(T.ASK_COLUMNS, options, payload={"defaults": [o.id for o in options]})
            picked = [columns[int(c[1:]) - 1] for c in chosen]
            if picked and len(picked) < len(columns):
                args["columns"] = picked
        where_options = [T.opt(T.NEW_FILE, "新檔案", "primary")]
        if self.flow.system == "sap":
            where_options.append(T.opt(T.SAP_EXPORT, "用 SAP 自己的匯出"))
        where_options.append(T.opt(T.OPEN_BOOK, "貼到開著的 Excel"))
        while True:
            where = self.choose(T.ASK_WHERE, where_options)
            if where == T.NEW_FILE or where == T.SAP_EXPORT:
                filename = self.ask_text(T.ASK_FILENAME, default=f"{self.flow.name}_{{date}}.xlsx")
                output = Output(kind="new_file" if where == T.NEW_FILE else "sap_export", filename=filename)
                break
            books = self.engine.outputs.open_workbooks()
            if not books:
                self.say(T.NO_BOOKS)
                continue
            v = self.ask_form(T.ASK_BOOK, [
                FormField(name="workbook", label="活頁簿", type="choice", value=books[0], options=books, required=True),
                FormField(name="sheet", label="工作表", value="Sheet1", required=True),
                FormField(name="cell", label="從哪格開始", value="A1", required=True, pattern=r"[A-Za-z]{1,3}\d{1,7}"),
            ])
            write = self.choose(T.ASK_WRITE, T.WRITE_OPTIONS)
            output = Output(kind="open_workbook", workbook=v["workbook"], sheet=v["sheet"],
                            cell=v["cell"].upper(), write=write)
            break
        return Step(title=f"複製「{name}」到 Excel", action="copy_table", element=name, output=output, args=args)

    def _define_check(self, name: str) -> Step:
        options = [T.opt(k, T.RULE_LABELS[k]) for k in T.RULE_KINDS]
        kinds = self.ask_multi(T.ASK_CHECK_KINDS, options,
                               validate=lambda a: None if any((a.values or {}).values()) else T.BAD_OPTION)
        columns: list[str] = []
        if "sum" in kinds:
            try:
                columns = self.read_table(self.locate(name).element.ref).columns
            except RECOVERABLE:
                columns = []
        fields = []
        if "count" in kinds:
            fields += [FormField(name="count_op", label="筆數比較", type="choice", value=">=", options=OPS),
                       FormField(name="count_value", label="筆數", value="1", required=True)]
        if "sum" in kinds:
            fields += [FormField(name="sum_column", label="合計哪一欄", type="choice" if columns else "text",
                                 options=columns, value=columns[-1] if columns else None, required=True),
                       FormField(name="sum_op", label="合計比較", type="choice", value=">=", options=OPS),
                       FormField(name="sum_value", label="合計", value="0", required=True)]
        if "equals" in kinds:
            fields += [FormField(name="equals_value", label="要等於", required=True, hint="可以用 {變數}")]
        v = self.ask_form(T.ASK_CHECK_RULES, fields) if fields else {}
        rules = []
        for kind in kinds:
            rule = Rule(kind=kind, element=name)
            if kind == "count":
                rule.op, rule.value = v["count_op"], v["count_value"]
            elif kind == "sum":
                rule.column, rule.op, rule.value = v["sum_column"], v["sum_op"], v["sum_value"]
            elif kind == "equals":
                rule.op, rule.value = "==", v["equals_value"]
            rules.append(rule)
        used = [s.element for s, _ in walk(self.flow.steps) if s.element and s.element != ITEM]
        show_names = list(dict.fromkeys([name, *used]))
        show_opts = [T.opt(f"v{i}", n) for i, n in enumerate(show_names, start=1)]
        shown = self.ask_multi(T.ASK_CHECK_SHOW, show_opts)
        show = [show_names[int(x[1:]) - 1] for x in shown]
        return Step(title=f"檢查「{name}」", action="check", check=Check(rules=rules, show=show))

    # ---------- 當場做一次 ----------
    def _try_values(self, step: Step) -> dict:
        needed = []
        if step.value and step.value.kind == "var":
            needed.append(step.value.name)
        if step.value and step.value.kind == "column":
            needed.append(step.value.column)
        for name in needed:
            if name in self.try_values:
                continue
            var = next((x for x in self.flow.variables if x.name == name), None)
            if var and var.default:
                self.try_values[name] = var.default
            else:
                self.try_values[name] = self.ask_text(T.TRY_VALUE.format(name=name), step=step.id)
        return dict(self.try_values)

    def _try(self, step: Step) -> None:
        while True:
            if step.saves_data:
                self.say(T.SAVES_NOT_DONE, step=step.id)
                self.status[step.id] = "done"
                self.emit_steps()
                return
            self.status[step.id] = "running"
            self.emit_steps()
            text = T.TRIED.format(title=step.title)
            try:
                values = self._try_values(step)
                match = self.find(step, "build", values) if step.element and step.action != "check" else None
                outcome = self.do_action(step, match, values, "build")
                self.unlight()
                if outcome == "done" and step.check:
                    self.run_check(step, values)
                self.status[step.id] = outcome
            except RECOVERABLE as exc:
                log.info("試做失敗 session=%s step=%s err=%s", self.id, step.id, type(exc).__name__)
                self.status[step.id] = "failed"
                text = T.TRY_FAILED.format(reason=human_detail(exc))
            self.emit_steps()
            reply = self.choose(text, T.TRIED_OPTIONS, step=step.id)
            self.set_marks([])
            if reply == T.YES:
                return
            if reply == T.DELETE:
                self._remove(step.id)
                return
            self._last_point_before = False
            new = self._define(self._action_key(step))
            if new is None:
                return
            self._replace(step, new)
            step = new
            if self._last_point_before:
                self.status[step.id] = "done"
                self.emit_steps()
                self.say(T.SAP_ALREADY_DONE.format(title=step.title), step=step.id)
                return

    def _action_key(self, step: Step) -> str:
        if step.action == "click" and step.saves_data:
            return T.SAVES
        if step.action == "special" and step.args.get("name") == "alv_export":
            return T.ALV_EXPORT
        return ACTION_KEY.get(step.action, T.CLICK)

    def _replace(self, old: Step, new: Step) -> None:
        target, index = find_step(self.flow.steps, old.id)
        new.id, new.safe_point = old.id, old.safe_point or new.safe_point
        target[index] = new
        self.emit_steps()

    def _remove(self, step_id: str) -> None:
        hit = find_step(self.flow.steps, step_id)
        if not hit:
            return
        target, index = hit
        removed = target.pop(index)
        if removed.action == "loop":
            target[index:index] = removed.steps
        if self.active_loop is not None and removed.id == self.active_loop.id:
            self.active_loop = None
            self.active_item = None
            self.current_item = None
        self.status.pop(step_id, None)
        self.emit_steps()
        self.say(T.REMOVED.format(title=removed.title))

    # ---------- 手動步驟 ----------
    def _manual(self) -> None:
        _, actions = self.ask_point(T.ASK_MANUAL, options=T.MANUAL_OPTIONS, record=True,
                                    step=next_step_id(self.flow))
        actions = [a for a in actions if a.element is not None or (a.kind == "key" and a.value)]
        actions = [a for a in actions if not self._password(a)]
        chosen: list[str] = []
        if actions:
            options = [T.opt(f"a{i}", _describe(a)) for i, a in enumerate(actions, start=1)]
            chosen = self.ask_multi(T.ASK_TO_AUTO, options)
        manual_text = None
        if len(chosen) < len(actions) or not actions:
            manual_text = self.ask_text(T.ASK_MANUAL_TEXT, default="依畫面操作")
        manual_added = False
        for i, action in enumerate(actions, start=1):
            if f"a{i}" in chosen:
                step = self._from_action(action)
            elif not manual_added:
                step, manual_added = self._manual_step(manual_text), True
            else:
                continue
            self._add(step)
            self.status[step.id] = "done"
        if not actions:
            step = self._add(self._manual_step(manual_text))
            self.status[step.id] = "done"
        self.emit_steps()

    def _manual_step(self, text: str) -> Step:
        return Step(title=f"人工：{text}"[:40], action="manual", mode="manual", text=text)

    @staticmethod
    def _password(action):
        return action.element and (action.element.cues.type or "").lower() in ("password", "guipasswordfield")

    def _from_action(self, action: UserAction) -> Step | None:
        if self._password(action):
            return None
        if action.kind == "key":
            return Step(title=f"按 {action.value}", action="key", args={"key": action.value})
        name = self.name_element(action.element)
        if action.kind == "input":
            return Step(title=f"輸入{name}", action="input", element=name,
                        value=Value(kind="fixed", value=action.value or ""))
        saves = looks_like_save(action.element.label, action.element.cues.text)
        return Step(title=f"按「{name}」", action="click", element=name, saves_data=saves)

    # ---------- 迴圈（在開始的地方標記，spec 12.2）----------
    def _current_anchor(self, marker: str | None = None) -> Anchor:
        sig = {}
        try:
            sig = self.driver.page_signature() or {}
        except Exception:
            sig = {}
        url = sig.get("url")
        if isinstance(url, str) and url:
            url = normalize_url(url)
        return Anchor(url=url or None, tcode=sig.get("tcode") or None,
                      title=sig.get("title") or None, marker=marker)

    def _at_build_anchor(self, anchor: Anchor | None) -> bool:
        if anchor is None:
            return True
        try:
            sig = self.driver.page_signature()
        except Exception:
            return False
        if not anchor_matches(anchor, sig):
            return False
        if anchor.marker:
            try:
                self.locate_item_anchor(anchor.marker, timeout=2)
            except DriverError:
                return False
        return True

    def _start_rows_loop(self) -> None:
        kind = self.choose(T.ASK_SOURCE, T.SOURCE_OPTIONS)
        name = self.ask_text(T.ASK_SOURCE_NAME, default="清單")
        source = Source(name=name, kind="paste")
        if kind == T.EXCEL:
            v = self.ask_form(T.ASK_EXCEL, [FormField(name="path", label="檔案（workspace 裡的位置）", required=True),
                                            FormField(name="sheet", label="工作表", value="Sheet1")])
            source = Source(name=name, kind="excel", path=v["path"], sheet=v["sheet"] or None)
        self.flow.sources = [s for s in self.flow.sources if s.name != name] + [source]
        loop = Step(title=f"對「{name}」每一列重複", action="loop", loop="rows", over=name,
                    anchor=self._current_anchor())
        self._add(loop)
        self.active_loop = loop
        self.status[loop.id] = "running"
        self.insert_at = None
        self.emit_steps()
        self.say(T.LOOP_ROWS_STARTED.format(source=name), step=loop.id)

    def _similar_page(self, el) -> list:
        finder = getattr(self.driver, "similar_page", None)
        if not el.ref or not callable(finder):
            return []
        try:
            return finder(el.ref)
        except DriverError:
            return []

    def _start_elements_loop(self) -> None:
        el = None
        items = []
        while True:
            if el is None:
                got = self.ask_point(T.ASK_POINT_ITEM, step=next_step_id(self.flow))
                if isinstance(got, UserAction):
                    el = got.element
                elif got.option == T.LIST:
                    el = self.choose_from_scan()
                    if el is None:
                        continue
                else:
                    return
            if not el.ref:
                found = self._refind(el)
                if found is not None:
                    el = found
            try:
                items = self.driver.similar(el.ref) if el.ref else [el]
            except DriverError:
                items = [el]
            if not items:
                items = [el]
            wider = self._similar_page(el)
            marks = [Mark(id=f"i{idx}", kind="box", box=tuple(item.box), text=str(idx), tone="accent")
                     for idx, item in enumerate(items, start=1) if item.box]
            self.set_marks(marks)
            preview = "\n".join(f"{idx}. {it.label or it.cues.text or it.kind}"
                                for idx, it in enumerate(items[:20], start=1))
            if len(items) > 20:
                preview += f"\n…共 {len(items)} 個"
            options = list(T.SIMILAR_OPTIONS)
            if wider:
                options.insert(1, T.opt(T.PAGE, T.SIMILAR_PAGE.format(n=len(wider))))
            reply = self.choose(T.SIMILAR_FOUND.format(n=len(items), items=preview), options)
            self.set_marks([])
            if reply in (T.YES, T.PAGE):
                whole_page = reply == T.PAGE
                break
            if reply == T.LIST:
                el = self.choose_from_scan()
            else:
                el = None
        item_name = self.name_element(el)
        pick = self.choose(T.ASK_PICK_MODE, T.PICK_OPTIONS)
        loop = Step(title=f"對「{item_name}」同一排重複", action="loop", loop="elements", item=item_name,
                    pick=pick, back="auto", anchor=self._current_anchor(marker=item_name))
        if whole_page:
            loop.args = {**(loop.args or {}), "scope": "page"}
        self._add(loop)
        self.active_loop = loop
        self.active_item = el
        self.status[loop.id] = "running"
        self.insert_at = None
        self.emit_steps()
        self.say(T.LOOP_ELEMENTS_STARTED.format(item=item_name), step=loop.id)

    def _end_loop(self) -> None:
        loop = self.active_loop
        if loop is None:
            return
        if not loop.steps:
            if self.choose(T.LOOP_EMPTY, T.YES_NO_OPTIONS, step=loop.id) == T.YES:
                self._remove(loop.id)
                self.active_loop = None
                self.active_item = None
                self.current_item = None
            return
        if loop.loop == "elements":
            if self._at_build_anchor(loop.anchor):
                self.say(T.BACK_ALREADY, step=loop.id)
            else:
                try:
                    closed = self.driver.close_popup()
                    ok = closed and self._at_build_anchor(loop.anchor)
                    if not ok:
                        self.driver.back()
                        ok = self._at_build_anchor(loop.anchor)
                except DriverError:
                    ok = False
                if ok:
                    self.say(T.BACK_TEST_OK, step=loop.id)
                else:
                    loop.back = self.choose(T.BACK_TEST_FAILED, T.BACK_HOW_OPTIONS, step=loop.id)
        self.status[loop.id] = "done"
        self.active_loop = None
        self.active_item = None
        self.current_item = None
        self.emit_steps()
        self.say(T.LOOP_ENDED, step=loop.id)

    # ---------- 修改前面的步驟 ----------
    def _edit_menu(self) -> None:
        while True:
            choice = self.choose(T.ASK_EDIT, T.EDIT_OPTIONS)
            if choice == T.BACK:
                self.insert_at = None
                return
            steps = [s for s, _ in walk(self.flow.steps)]
            if choice != T.AFTER:
                steps = [s for s in steps if s.action != "open"]
            if not steps:
                self.say(T.NO_STEPS)
                continue
            options = [T.opt(s.id, s.title) for s in steps] + [T.opt(T.CANCEL, "取消")]
            picked = self.choose(T.ASK_WHICH, options)
            if picked == T.CANCEL:
                continue
            target, index = find_step(self.flow.steps, picked)
            step = target[index]
            if choice == T.AFTER:
                self.insert_at = (target, index + 1)
                self.choose(T.READY_AFTER.format(title=step.title), T.READY_OPTIONS)
                return
            if choice == T.REMOVE:
                self._remove(picked)
                continue
            if step.action == "manual":
                step.text = self.ask_text(T.ASK_MANUAL_TEXT, default=step.text)
                step.title = f"人工：{step.text}"[:40]
                self.emit_steps()
                continue
            if step.action == "loop":
                self.say(T.NO_STEPS)
                continue
            self._last_point_before = False
            new = self._define(self._action_key(step))
            if new is not None:
                self._replace(step, new)
                if self._last_point_before:
                    self.status[new.id] = "done"
                    self.emit_steps()
                    self.say(T.SAP_ALREADY_DONE.format(title=new.title), step=new.id)
                else:
                    self._try(new)

    # ---------- 完成 ----------
    def _finish(self) -> str | None:
        n = sum(1 for _ in walk(self.flow.steps))
        choice = self.choose(T.FLOW_READY.format(n=n, lines=self._lines()), T.READY_OPTIONS_FINAL)
        if choice == T.MORE:
            return None
        if not self._save(self.flow):
            return None
        self.say(T.SAVED_FLOW.format(name=self.flow.name))
        return choice

    def _save(self, flow: Flow) -> bool:
        flow.updated_by = self.engine.user or None
        try:
            self.engine.store.save_flow(flow)
        except ValueError as exc:
            self.say(T.SAVE_FAILED.format(reason=exc))
            return False
        log.info("流程存檔 session=%s flow=%s steps=%d", self.id, flow.id, sum(1 for _ in walk(flow.steps)))
        return True

    def _ask_draft(self) -> None:
        if not self.flow.id or not self.flow.steps:
            return
        original = getattr(self, "_original", None)
        if original is not None and self.flow.to_dict() == original:
            return       # 修改既有流程但什麼都沒改（例如點進來看一眼就關掉）：不存草稿（Gemini #2）
        if not self.closing and self.choose(T.ASK_DRAFT, [T.opt(T.YES, "存成草稿", "primary"),
                                                          T.opt(T.NO, "不用")]) != T.YES:
            return
        draft = Flow.from_dict(self.flow.to_dict())
        if original is not None:
            # 草稿另存新 id，不覆蓋原本的正式流程（Gemini #2）
            taken = [f.id for f in self.engine.store.list_flows()]
            draft.id = make_flow_id(f"{original.get('id', 'flow')}-draft", taken)
        draft.steps = complete_steps(draft.steps)
        draft.sources = [s for s in draft.sources if uses_source(draft, s.name)]
        if not draft.name.endswith(T.DRAFT_SUFFIX):
            draft.name += T.DRAFT_SUFFIX
        draft.updated_by = self.engine.user or None
        try:
            self.engine.store.save_flow(draft)
        except ValueError as exc:
            self.say(T.DRAFT_FAILED.format(reason=exc))
            return
        log.info("草稿存檔 session=%s flow=%s steps=%d", self.id, draft.id, sum(1 for _ in walk(draft.steps)))
        self.say(T.DRAFT_SAVED.format(name=draft.name))

    def _try_rows(self) -> list[dict]:
        """「先跑一次看看」：需要的變數值與迴圈資料先問清楚。Excel 來源直接讀檔（Gemini #16）。"""
        values = {v.name: v.default or "" for v in self.flow.variables}
        missing = [v for v in self.flow.variables if not v.default]
        if missing:
            fields = [FormField(name=v.name, label=v.label or v.name, required=v.required, pattern=v.pattern,
                                type="choice" if v.options else "text", options=v.options) for v in missing]
            values.update(self.ask_form(T.ASK_TRY_VALUES, fields))
        loops = [s for s in self.flow.steps if s.action == "loop" and s.loop == "rows"]
        if not loops:
            return [values]
        source = next((s for s in self.flow.sources if s.name == loops[0].over), None)
        if source is not None and source.kind == "excel":
            reader = getattr(self.engine, "read_rows", None)
            try:
                rows = reader(source) if reader else []
            except ValueError as exc:
                self.say(T.TRY_EXCEL_FAILED.format(reason=exc))
                rows = []
            if rows:
                return [{**values, **r} for r in rows]
        text = self.ask_form(T.ASK_TRY_PASTE, [FormField(name="paste", label="貼上清單", type="textarea",
                                                         required=True)])["paste"]
        header, body = parse_tsv(text)
        if not body:
            return [values]
        return [{**values, **{h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(header)}}
                for r in body]


def _positive_number(ans) -> str | None:
    try:
        return None if float(ans.text) > 0 else "請填大於 0 的數字。"
    except (TypeError, ValueError):
        return "請填數字。"


def _describe(action: UserAction) -> str:
    label = action.element.label if action.element else ""
    if action.kind == "input":
        return f"在「{label}」輸入 {action.value or ''}"
    if action.kind == "key":
        return f"按 {action.value}"
    return f"點「{label}」"
