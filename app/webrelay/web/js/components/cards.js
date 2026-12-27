// 0.5.0 建立引導的卡片（docs/contracts.md 第 5.1 節）。卡片是對話裡的一則訊息：內容在這裡，按鈕固定在底部回答區。
// 這裡只畫 payload.data、把改過的欄位送回引擎；數量、預覽、能不能按、下一張是什麼都由引擎決定。

import { h, useState, useEffect, useRef, useLayoutEffect } from "../h.js";
import { store, useStore, useDraft } from "../store.js";
import { sendAnswer } from "./answer.js";
import { Btn, Badge, TextField, SelectField, TextArea, CheckBox, Seg, MiniTable, Notice } from "./ui.js";
import { Icon } from "./icon.js";

const TITLES = {
  where: "資料在哪裡", before: "先做的操作", steps: "先做的操作", list: "清單", adjust: "進階調整", pick: "要哪幾筆",
  actions: "每一筆要做的事", value: "抓一個值", output: "交出什麼", trial: "試做",
};

/** 一則卡片訊息。等回答時展開；答完收成一行，可以按「修改」打開。 */
export function CardMessage({ message, pending }) {
  if (pending) return h(OpenCard, { message });
  return message.payload && message.payload.replaced ? null : h(CardLine, { message });
}

/** 換到這張卡片時，原本的按鈕已經不在了：把焦點接到標題，鍵盤與報讀才不用從頭找。 */
function useTakeFocus(id) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const at = document.activeElement;
    if (!at || at === document.body || at.closest(".answer")) ref.current?.focus({ preventScroll: true });
  }, [id]);
  return ref;
}

function OpenCard({ message }) {
  const p = message.payload || {};
  const id = message.id;
  const { values: draft, error: unsent } = useDraft(id);
  const [yaml, setYaml] = useState(false);
  const [error, setError] = useState("");
  const title = useTakeFocus(id);
  useEffect(() => () => store.composing(id, false), [id]);      // 組字到一半卡片被收起來，不會有「組完了」
  const Body = BODIES[p.card];
  const props = {
    id, data: { ...(p.data || {}), ...draft },
    set: (patch) => store.draft(id, patch),
    act: async (option, values) => {
      if (store.get().sending) return;
      if (await store.flushDraft(id) && !store.get().sending) sendAnswer({ message: id, option, values, rev: store.nextRev() }, setError);     // 編輯沒存進去就先不做
    },
  };
  return h("section", {
    className: "c-card", "data-card": p.card, "data-message": id, "aria-label": message.text, "aria-live": "off",
    onCompositionStart: () => store.composing(id, true), onCompositionEnd: () => store.composing(id, false),
    onBlur: () => setTimeout(() => store.settle(id), 0),
  },
    h("div", { className: "c-card__head" },
      h("div", { className: "c-card__titles" },
        p.n ? h("span", { className: "c-card__step" }, `第 ${p.n}／${p.total} 步`) : null,
        h("h3", { className: "c-card__title", ref: title, tabIndex: -1 }, message.text)),
      p.stale ? h(Badge, { tone: "warning" }, "需要再確認") : null,
      p.yaml != null ? h(Btn, { size: "small", variant: "ghost", icon: "rules", "aria-expanded": yaml, onClick: () => setYaml(!yaml) }, "規則") : null),
    p.stale && p.why ? h("p", { className: "c-note" }, p.why) : null,
    yaml && p.yaml != null ? h(RuleBox, { text: draft.yaml ?? p.yaml, problem: p.yaml_error, onChange: (text) => props.set({ yaml: text }) }) : null,
    Body ? h(Body, props) : null,
    unsent || error ? h(Notice, null, unsent ? `剛才改的還沒存進去：${unsent}` : error) : null);
}

function CardLine({ message }) {
  const p = message.payload || {};
  const { ended, sending } = useStore();
  const [error, setError] = useState("");
  const name = p.title || TITLES[p.card];
  const later = !message.answered && !ended;       // 正在改前面的卡片，這張等一下再回來
  const reopen = async () => {
    if (store.get().sending) return;
    const saved = await store.flushAll();
    if (store.get().sending) return;
    if (saved) sendAnswer({ message: message.id, reopen: true, rev: store.nextRev() }, setError);
    else setError("正在改的那張還沒存進去，請先看看它。");
  };
  return h("div", { className: "c-line", "data-stale": p.stale || undefined, "data-later": later || undefined },
    h("span", { className: "c-line__mark", "aria-hidden": true }, h(Icon, { name: p.stale || !message.answered ? "clock" : "check", size: 12, stroke: 2 })),
    h("span", { className: "c-line__title", title: name }, name),
    h("span", { className: "c-line__value", title: p.summary }, p.stale ? "需要再確認" : later ? "改好後再回來" : p.summary),
    message.answered && !ended ? h(Btn, { size: "small", variant: "ghost", disabled: !!sending, onClick: reopen, "aria-label": `修改「${name}」` }, "修改") : null,
    error || (message.answered && p.error) ? h(Notice, null, error || p.error) : null);
}

/** 在「哪一層」：公司 › 報告 › 附件。最後一個是現在這層。 */
export function LevelBar({ level }) {
  if (!level || level.length < 2) return null;
  return h("nav", { className: "level-bar", "aria-label": "目前在哪一層" },
    h("ol", null, level.map((name, i) => h("li", { key: name, "aria-current": i === level.length - 1 ? "step" : undefined },
      i ? h(Icon, { name: "chevron-right", size: 11 }) : null, name))));
}

function RuleBox({ text, problem, onChange }) {
  const lines = (text || "").split("\n");
  return h("div", { className: "rules" },
    h("div", { className: "rules__box", "data-bad": problem ? "" : undefined },
      h("div", { className: "rules__nums", "aria-hidden": true },
        lines.map((_, i) => h("span", { key: i, "data-bad": problem && problem.line === i + 1 ? "" : undefined }, i + 1))),
      h("textarea", { className: "rules__text", "aria-label": "這張卡片的規則", rows: lines.length, value: text, spellCheck: false,
        onChange: (event) => onChange(event.target.value) })),
    problem ? h("p", { className: "field-msg", "data-tone": "danger", role: "alert" }, `第 ${problem.line} 行：${problem.message}`)
      : h("p", { className: "field-msg" }, "和卡片是同一份規則，改哪邊都可以。註解不會保留。"));
}

/** 一組單選，每個佔一列：標題、說明、數量。 */
function Pick({ label, options, value, onChange }) {
  const refs = useRef([]);
  const at = Math.max(0, options.findIndex((o) => o.id === value));
  const move = (event, i) => {
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = (i + step + options.length) % options.length;
    onChange(options[next].id);
    refs.current[next]?.focus();
  };
  return h("div", { className: "c-list", role: "radiogroup", "aria-label": label },
    options.map((o, i) => h("button", {
      key: o.id, type: "button", role: "radio", "aria-checked": o.id === value, className: "c-pick", tabIndex: i === at ? 0 : -1,
      ref: (node) => { refs.current[i] = node; }, onClick: () => onChange(o.id), onKeyDown: (event) => move(event, i),
    },
      h("span", { className: "c-pick__dot", "aria-hidden": true }),
      h("span", { className: "c-pick__text" }, h("span", { className: "c-pick__label" }, o.label), o.hint ? h("span", { className: "c-pick__hint" }, o.hint) : null),
      o.count != null ? h("span", { className: "c-pick__count" }, `${o.count} 筆`) : null)));
}

const Label = ({ children }) => h("p", { className: "c-label" }, children);
const without = (list, id) => list.filter((x) => x.id !== id);
const changed = (list, id, patch) => list.map((x) => (x.id === id ? { ...x, ...patch } : x));
const moved = (list, i, by) => {
  const out = list.slice();
  [out[i], out[i + by]] = [out[i + by], out[i]];
  return out;
};

function Mover({ name, list, i, onChange }) {
  return h("span", { className: "c-tools" },
    h(Btn, { size: "small", variant: "ghost", icon: "arrow-up", label: `「${name}」上移`, disabled: i === 0, onClick: () => onChange(moved(list, i, -1)) }),
    h(Btn, { size: "small", variant: "ghost", icon: "arrow-down", label: `「${name}」下移`, disabled: i === list.length - 1, onClick: () => onChange(moved(list, i, 1)) }));
}

// ---------- 1 要抓的東西在哪裡 ----------

function WhereCard({ id, data, set }) {
  const examples = data.examples || ["", ""];
  const kinds = [
    { id: "page", label: "在一個網頁上", hint: "網頁上有清單、表格或一排檔案" },
    { id: "list", label: "有一份代碼或網址清單", hint: "照清單一筆一筆查，例如基金代碼" }].filter((o) => !data.sources || data.sources.includes(o.id));
  const start = h("div", { className: "c-body" },
    h(SelectField, { id: `${id}-tab`, label: "從哪個分頁開始", value: data.tab, onChange: (tab) => set({ tab }),
      options: [...(data.tabs || []).map((t) => ({ value: t.id, label: `${t.title}（${t.host}）` })), { value: "url", label: "貼上網址…" }] }),
    data.tab === "url" ? h(TextField, { id: `${id}-url`, label: "網址", value: data.url, onChange: (url) => set({ url }) }) : null);
  return h("div", { className: "c-body" },
    kinds.length > 1 ? h(Pick, { label: "要抓的東西在哪裡", value: data.from, onChange: (from) => set({ from }), options: kinds }) : null,
    data.from === "page" ? start : null,
    data.from === "list" ? h("div", { className: "c-body" },
      h(TextArea, { id: `${id}-text`, label: "從 Excel 複製後貼在這裡", rows: 4, value: data.text, onChange: (text) => set({ text }),
        hint: data.count ? `讀到 ${data.count} 筆：${data.first.join("、")}${data.count > data.first.length ? "…" : ""}` : "第一列可以是欄位名稱" }),
      (data.note || "").split("\n").filter(Boolean).map((line) => h("p", { key: line, className: "c-note" }, line)),
      data.whole ? h("p", { className: "c-note" }, "貼的就是網址，會直接打開每一個。") : null,
      data.whole && (data.hosts || []).length ? h("div", { className: "c-soft" },
        h(Label, null, `會打開這 ${data.hosts.length} 個網站，請確認都是你要的`),
        data.hosts.map((host) => h("p", { key: host, className: "c-code" }, host))) : null,
      data.count && !data.whole ? h("div", { className: "c-body" },
        h(Label, null, data.hows && data.hows.length < 2 ? "每筆有自己的網址。請貼其中兩筆的，我會找出哪一段不一樣。" : "怎麼到每一筆的網頁？"),
        data.hows && data.hows.length < 2 ? null : h(Seg, { label: "怎麼到每一筆的網頁", value: data.how, onChange: (how) => set({ how }), options: [
          { value: "url", label: "每筆有自己的網址" }, { value: "type", label: "在網頁上輸入" }] }),
        data.how === "url" ? h("div", { className: "c-body" },
          examples.map((url, i) => h(TextField, { key: i, id: `${id}-ex${i}`, label: `第 ${i + 1} 個例子的網址`, value: url,
            onChange: (v) => set({ examples: examples.map((x, k) => (k === i ? v : x)) }) })),
          data.template ? h("div", { className: "c-soft" },
            h("p", { className: "c-code" }, data.template),
            data.previews.map((u) => h("p", { key: u, className: "c-note" }, u))) : null)
          : h("div", { className: "c-body" }, start, h("p", { className: "c-note" }, "下一步請你操作一次給我看，我會記住代碼填在哪裡。"))) : null) : null);
}

// ---------- 2 操作一次 ----------

const SOURCES = [{ value: "fixed", label: "每次都一樣" }, { value: "ask", label: "每次執行時問我" }];

function StepsCard({ id, data, set, act }) {
  const steps = data.steps || [];
  const split = (data.columns || []).length > 0;
  const each = steps.filter((s) => s.where === "each");
  const row = (s) => h("li", { key: s.id, className: "c-step" },
    h("div", { className: "c-row" },
      h("span", { className: "c-step__n" }, steps.indexOf(s) + 1),
      h("span", { className: "c-row__main" }, s.text, s.optional ? h("span", { className: "c-note" }, "有時候沒有，沒有就跳過") : null),
      data.recording ? null : h(More, { label: `「${s.text}」的其他選項`, items: [
        { label: "重新指一次", onPick: () => act("point", { id: s.id }) },
        { label: s.optional ? "每次都會有" : "有時候沒有這一步", onPick: () => set({ steps: changed(steps, s.id, { optional: !s.optional }) }) },
        { label: "刪除", danger: true, onPick: () => set({ steps: without(steps, s.id) }) }] })),
    !data.recording && s.value != null ? h("div", { className: "c-step__value" },
      h(SelectField, { id: `${id}-${s.id}`, label: `「${s.value}」下次從哪裡來`, value: s.source === "column" ? `col:${s.column}` : s.source,
        options: [...(data.columns || []).map((c) => ({ value: `col:${c}`, label: `清單的「${c}」` })), ...SOURCES],
        onChange: (v) => set({ steps: changed(steps, s.id, v.startsWith("col:") ? { source: "column", column: v.slice(4) } : { source: v }) }) })) : null);
  const boundary = (by) => {
    const at = steps.length - each.length + by;
    set({ steps: steps.map((s, i) => ({ ...s, where: i >= at ? "each" : "once" })) });
  };
  if (data.recording) {
    return h("div", { className: "c-body" },
      h("p", { className: "c-live" }, h("span", { className: "pulse", "aria-hidden": true }), data.hint || "正在看你操作。網頁照常使用，看到資料後按「到了」。"),
      data.note ? h("p", { className: "c-soft" }, data.note) : null,
      steps.length ? h("ol", { className: "c-list", "aria-label": "記下的步驟" }, steps.map(row)) : h("p", { className: "c-note" }, "還沒有操作。"));
  }
  return h("div", { className: "c-body" },
    data.note ? h("p", { className: "c-soft" }, data.note) : null,
    split ? h("div", { className: "c-body" },
      h(Label, null, "先做一次"),
      h("ol", { className: "c-list", "aria-label": "先做一次" }, steps.filter((s) => s.where !== "each").map(row)),
      h("div", { className: "c-between" }, h(Label, null, "每一筆都做"),
        h("span", { className: "c-tools" },
          h(Btn, { size: "small", variant: "ghost", icon: "arrow-up", label: "從上一步開始就每一筆都做", disabled: each.length === steps.length, onClick: () => boundary(-1) }),
          h(Btn, { size: "small", variant: "ghost", icon: "arrow-down", label: "少一步每一筆都做", disabled: each.length <= 1, onClick: () => boundary(1) }))),
      h("ol", { className: "c-list", "aria-label": "每一筆都做" }, each.map(row)))
      : h("ol", { className: "c-list", "aria-label": "記下的步驟" }, steps.map(row)),
    data.dropped ? h("p", { className: "c-note" }, `另外有 ${data.dropped} 個沒有作用的動作（捲動、點空白處）沒有記。`) : null);
}

/** 「…」選單：少用的動作。 */
function More({ label, items }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const close = () => { setOpen(false); box.current?.querySelector("[role=button]")?.focus(); };
  return h("span", { className: "c-more", ref: box,
    onBlur: (event) => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); },
    onKeyDown: (event) => {
      if (!open) return;
      if (event.key === "Escape") { event.preventDefault(); close(); return; }
      const all = [...box.current.querySelectorAll("[role=menuitem]")];
      const at = all.indexOf(document.activeElement);
      const to = { ArrowDown: (at + 1) % all.length, ArrowUp: (at - 1 + all.length) % all.length, Home: 0, End: all.length - 1 }[event.key];
      if (to != null) { event.preventDefault(); all[to].focus(); }
    } },
    h(Btn, { size: "small", variant: "ghost", icon: "more", label, "aria-expanded": open, "aria-haspopup": "menu", onClick: () => setOpen(!open) }),
    open ? h("span", { className: "c-menu", role: "menu" }, items.map((item, i) => h("button", {
      key: item.label, type: "button", role: "menuitem", className: "c-menu__item", "data-danger": item.danger || undefined, autoFocus: i === 0,
      onClick: () => { close(); item.onPick(); } }, item.label))) : null);
}

// ---------- 3 清單 ----------

function ListCard({ id, data, set }) {
  const chosen = (data.choices || []).find((c) => c.id === data.chosen);
  return h("div", { className: "c-body" },
    h("p", { className: "c-note" }, "網頁上已經框起來了。不對的話，選別種或再點一個。"),
    h(Pick, { label: "哪一種清單", options: data.choices || [], value: data.chosen, onChange: (id) => set({ chosen: id }) }),
    chosen && chosen.sample ? h("p", { className: "c-sample" }, chosen.sample.join("、"), chosen.count > chosen.sample.length ? "…" : "") : null,
    data.pages ? h(SelectField, { id: `${id}-pages`, label: "這份清單有幾頁", value: data.pages.value, options: data.pages.options,
      onChange: (value) => set({ pages: { ...data.pages, value } }) }) : null);
}

const STATES = { same: null, added: ["多了", "success"], removed: ["少了", "neutral"] };

function AdjustCard({ id, data, set }) {
  return h("div", { className: "c-body" },
    h("p", { className: "c-note" }, `這是 ${data.taken} 的網頁，不用開網站就能調整。`),
    h(SelectField, { id: `${id}-c`, label: "從哪一種開始", value: data.chosen, onChange: (chosen) => set({ chosen }),
      options: (data.choices || []).map((c) => ({ value: c.id, label: `${c.label}（${c.count} 筆）` })) }),
    h("div", { className: "c-grid" }, (data.rules || []).map((r) => h(SelectField, { key: r.id, id: `${id}-${r.id}`, label: r.label, value: r.value, options: r.options,
      onChange: (value) => set({ rules: changed(data.rules, r.id, { value }) }) }))),
    h("div", { className: "c-between" }, h(Label, null, `這樣會有 ${data.count} 筆`)),
    h("ul", { className: "c-list c-list--scroll", "aria-label": "會處理的項目" }, (data.items || []).map((it) => h("li", { key: it.id, className: "c-row", "data-state": it.state },
      h("span", { className: "c-row__main" }, it.text), STATES[it.state] ? h(Badge, { tone: STATES[it.state][1] }, STATES[it.state][0]) : null))));
}

// ---------- 4 要哪幾筆 ----------

const PICK_TABS = [["in", "要做"], ["out", "不做"], ["unknown", "無法判斷"]];

function PickCard({ id, data, set, act }) {
  const [clearing, setClearing] = useState(false);
  const [tab, setTab] = useState("in");
  const counts = data.counts || {};
  const fields = data.fields || [];
  const items = data.items || [];
  const ask = data.mode === "ask";
  const shown = ask ? items : items.filter((it) => it.state === tab);
  const opsOf = (name) => (fields.find((f) => f.name === name) || { ops: [] }).ops;
  return h("div", { className: "c-body" },
    data.partial ? h("p", { className: "c-note" }, data.partial) : null,
    h(Seg, { label: "要哪幾筆", value: data.mode, onChange: (mode) => set({ mode }), options: [
      { value: "all", label: "全部" }, { value: "where", label: "照條件" }, { value: "ask", label: "我自己勾" }].filter((o) => !data.modes || data.modes.includes(o.value)) }),
    data.mode === "where" ? h("div", { className: "c-body" },
      (data.where || []).map((c, i) => h("div", { key: c.id, className: "c-cond", role: "group", "aria-label": `條件 ${i + 1}` },
        h(SelectField, { id: `${id}-f${c.id}`, value: c.field, options: fields.map((f) => f.name), label: i ? null : "欄位", ariaLabel: "欄位",
          onChange: (field) => set({ where: changed(data.where, c.id, { field, op: (opsOf(field)[0] || {}).value, value: "" }) }) }),
        h(SelectField, { id: `${id}-o${c.id}`, value: c.op, options: opsOf(c.field), label: i ? null : "條件", ariaLabel: "條件",
          onChange: (op) => set({ where: changed(data.where, c.id, { op }) }) }),
        h(TextField, { id: `${id}-v${c.id}`, value: c.value, label: i ? null : "內容", ariaLabel: "內容",
          onChange: (value) => set({ where: changed(data.where, c.id, { value }) }) }),
        h(Btn, { size: "small", variant: "ghost", icon: "close", label: `刪除條件 ${i + 1}`, onClick: () => set({ where: without(data.where, c.id) }) }))),
      !fields.length ? null : h("div", null, h(Btn, { size: "small", variant: "ghost", icon: "plus", onClick: () => set({
        where: [...(data.where || []), { id: `w${Date.now()}`, field: fields[0].name, op: (fields[0].ops[0] || {}).value, value: "" }] }) }, "加一個條件"))) : null,
    data.only_new != null ? h(CheckBox, { id: `${id}-new`, label: "只做上次之後新增的", hint: data.note, checked: data.only_new, onChange: (only_new) => set({ only_new }) }) : null,
    data.only_new && data.identify ? h("div", { className: "c-body" },
      h(SelectField, { id: `${id}-key`, label: "用什麼分辨是不是新的", value: data.identify.value, options: data.identify.options, hint: data.identify.note,
        onChange: (value) => set({ identify: { ...data.identify, value } }) }),
      data.history ? h("div", { className: "c-between" }, h("span", { className: "c-note" }, `已經做過 ${data.history} 筆`),
        clearing ? h("span", { className: "c-tools" },
          h(Btn, { size: "small", variant: "danger", onClick: () => { setClearing(false); act("clear_history"); } }, `清除 ${data.history} 筆紀錄`),
          h(Btn, { size: "small", variant: "ghost", onClick: () => setClearing(false) }, "不要清除"))
          : h(Btn, { size: "small", variant: "ghost", onClick: () => setClearing(true) }, "清除紀錄…")) : null) : null,
    data.only_new ? h(CheckBox, { id: `${id}-retry`, label: "上次失敗的再試一次", checked: data.retry_failed, onChange: (retry_failed) => set({ retry_failed }) }) : null,
    ask ? null : h(Seg, { label: "看哪些項目", value: tab, onChange: setTab, options: PICK_TABS.map(([value, label]) => ({ value, label: `${label} ${counts[value] || 0}` })) }),
    shown.length ? h("ul", { className: "c-list c-list--scroll", "aria-label": ask ? "勾選要做的項目" : PICK_TABS.find((t) => t[0] === tab)[1] },
      shown.map((it) => h("li", { key: it.id, className: "c-row" },
        ask ? h(CheckBox, { id: `${id}-i${it.id}`, label: it.text, hint: it.meta, checked: it.checked, onChange: (checked) => set({ items: changed(items, it.id, { checked }) }) })
          : h("span", { className: "c-row__main" }, it.text, it.meta ? h("span", { className: "c-note" }, it.meta) : null))))
      : h("p", { className: "c-note" }, "沒有項目。"));
}

// ---------- 5 每一筆要做什麼 ----------

const KIND_ICON = { open: "external", download: "download", read: "text", table: "table", inner: "loop", steps: "cursor", when: "branch", demo: "cursor" };

function ActionsCard({ data, set, act }) {
  const [more, setMore] = useState(false);
  const actions = data.actions || [];
  return h("div", { className: "c-body" },
    data.item ? h("p", { className: "c-note" }, `用「${data.item}」示範，其他的會照做。`) : null,
    actions.length ? h("ol", { className: "c-list", "aria-label": "會做的事" }, actions.map((a) => h("li", { key: a.id, className: "c-row" },
      h("span", { className: "c-row__icon", "aria-hidden": true }, h(Icon, { name: KIND_ICON[a.kind] || "cursor", size: 13 })),
      h("span", { className: "c-row__main" }, a.title,
        [a.detail, a.when, a.optional ? "有時候沒有，沒有就跳過" : null].filter(Boolean).map((t) => h("span", { key: t, className: "c-note" }, t))),
      a.inner || a.kind === "read" ? h(Btn, { size: "small", variant: "ghost", onClick: () => act("open", { id: a.id }), "aria-label": `打開「${a.title}」` }, "打開") : null,
      h(More, { label: `「${a.title}」的其他選項`, items: [
        ...(a.inner ? [] : [{ label: "重新指一次", onPick: () => act("point", { id: a.id }) }]),
        ...(a.always ? [] : [{ label: a.optional ? "每一筆都會有" : "有些筆沒有", onPick: () => set({ actions: changed(actions, a.id, { optional: !a.optional }) }) }]),
        { label: "刪除", danger: true, onPick: () => act("remove", { id: a.id }) }] })))) : null,
    data.suggest ? h("div", { className: "c-soft c-between" },
      h("span", null, data.suggest.text),
      h(Btn, { size: "small", onClick: () => act("suggest", { id: data.suggest.id }) }, data.suggest.yes || "要")) : null,
    h("div", { className: "c-body" },
      h(Label, null, actions.length ? "還要做什麼？" : "點進去之後要做什麼？"),
      h("div", { className: "c-adds" },
        (data.add || []).map((o) => h(Btn, { key: o.id, size: "small", icon: KIND_ICON[o.id], onClick: () => act("add", { kind: o.id }) }, o.label)),
        (data.more || []).length ? h(Btn, { size: "small", variant: "ghost", "aria-expanded": more, onClick: () => setMore(!more) }, "其他…") : null),
      more ? h("div", { className: "c-list" }, (data.more || []).map((o) => h("button", { key: o.id, type: "button", className: "c-pick", onClick: () => act("add", { kind: o.id }) },
        h("span", { className: "c-row__icon", "aria-hidden": true }, h(Icon, { name: KIND_ICON[o.id] || "cursor", size: 13 })),
        h("span", { className: "c-pick__text" }, h("span", { className: "c-pick__label" }, o.label), h("span", { className: "c-pick__hint" }, o.hint))))) : null));
}

function ValueCard({ id, data, set }) {
  const clean = data.clean || [];
  const add = (op) => {
    const found = (data.ops || []).find((o) => o.value === op);
    if (found) set({ clean: [...clean, { id: `n${Date.now()}`, op, label: found.label, ...(found.arg != null ? { arg: found.arg } : {}) }] });
  };
  return h("div", { className: "c-body" },
    h(TextField, { id: `${id}-name`, label: "欄位名稱", value: data.name, onChange: (name) => set({ name }) }),
    h(MiniTable, { caption: "整理前後", columns: ["項目", "網頁上寫的", "會存成"], rows: data.preview || [] }),
    h(Label, null, "整理方式"),
    clean.length ? h("ol", { className: "c-list", "aria-label": "整理方式" }, clean.map((s, i) => h("li", { key: s.id, className: "c-row" },
      h("span", { className: "c-row__main" }, s.label, s.arg != null ? h(TextField, { id: `${id}-${s.id}`, ariaLabel: `「${s.label}」的字`, value: s.arg,
        onChange: (arg) => set({ clean: changed(clean, s.id, { arg }) }) }) : null),
      h(Mover, { name: s.label, list: clean, i, onChange: (next) => set({ clean: next }) }),
      h(Btn, { size: "small", variant: "ghost", icon: "close", label: `刪除「${s.label}」`, onClick: () => set({ clean: without(clean, s.id) }) })))) : null,
    h(SelectField, { id: `${id}-add`, ariaLabel: "加一種整理方式", value: "", onChange: add, options: [{ value: "", label: "加一種整理方式…" }, ...(data.ops || [])] }));
}

// ---------- 6 要交出什麼 ----------

function OutputCard({ id, data, set }) {
  const [other, setOther] = useState(false);
  const sheets = data.sheets || [];
  const setSheet = (sid, patch) => set({ sheets: changed(sheets, sid, patch) });
  return h("div", { className: "c-body" },
    data.filename != null ? h("div", { className: "c-body" },
      h(TextField, { id: `${id}-file`, label: "下載的檔案叫什麼", value: data.filename, hint: `例如 ${data.filename_preview}`, onChange: (filename) => set({ filename }) }),
      h("div", { className: "c-adds", role: "group", "aria-label": "加進檔名" }, (data.vars || []).map((v) =>
        h(Btn, { key: v, size: "small", onClick: () => set({ filename: `${data.filename}${v}` }) }, v)))) : null,
    h(Label, null, "Excel 裡要有"),
    sheets.map((s) => h("div", { key: s.id, className: "c-list" },
      h("div", { className: "c-row" }, h(CheckBox, { id: `${id}-${s.id}`, label: `工作表「${s.name}」`, checked: s.on, onChange: (on) => setSheet(s.id, { on }) })),
      s.on ? h("ol", { className: "c-cols", "aria-label": `「${s.name}」的欄位` }, s.columns.map((c, i) => h("li", { key: c.id, className: "c-row" },
        h(CheckBox, { id: `${id}-${s.id}-${c.id}`, label: c.name, hint: c.from, checked: c.on,
          onChange: (on) => setSheet(s.id, { columns: changed(s.columns, c.id, { on }) }) }),
        h(Mover, { name: c.name, list: s.columns, i, onChange: (columns) => setSheet(s.id, { columns }) })))) : null)),
    data.template != null ? h("div", null, h(Btn, { size: "small", variant: "ghost", "aria-expanded": other, onClick: () => setOther(!other) }, "其他…")) : null,
    other ? h(TextField, { id: `${id}-tpl`, label: "用我的樣板", value: data.template, placeholder: "樣板.xlsx",
      hint: "把樣板放進這個流程的資料夾，填檔名就好", onChange: (template) => set({ template }) }) : null);
}

// ---------- 7 試做 ----------

const TRIAL = { ok: ["完成", "success"], partial: ["部分完成", "warning"], failed: ["失敗", "danger"], skipped: ["沒有", "neutral"], running: ["進行中", "accent"] };

function TrialCard({ data }) {
  return h("div", { className: "c-body" },
    h("ul", { className: "c-list", "aria-label": "試做結果" }, (data.rows || []).map((r, i) => {
      const [label, tone] = TRIAL[r.status] || TRIAL.ok;
      return h("li", { key: i, className: "c-row", style: { paddingLeft: `${10 + (r.depth || 0) * 14}px` } },
        h("span", { className: "c-row__main" }, r.text, r.detail ? h("span", { className: "c-note" }, r.detail) : null),
        h(Badge, { tone }, label));
    })),
    (data.notes || []).map((t) => h("p", { key: t, className: "c-soft" }, t)),
    data.estimate ? h("p", { className: "c-note" }, data.estimate) : null);
}

const BODIES = {
  where: WhereCard, steps: StepsCard, list: ListCard, adjust: AdjustCard, pick: PickCard, actions: ActionsCard,
  value: ValueCard, output: OutputCard, trial: TrialCard,
};

/** 浮動對話框裡的卡片：只有問題與摘要；要編輯內容時回側邊欄。 */
export function CardBrief({ message }) {
  const p = message.payload || {};
  const title = useTakeFocus(message.id);
  return h("div", { className: "msg-stack" },
    p.level && p.level.length > 1 ? h("span", { className: "c-note" }, p.level.join(" › ")) : null,
    h("span", { className: "msg-text", ref: title, tabIndex: -1 }, message.text),
    p.summary ? h("span", { className: "c-note", "aria-live": "polite" }, p.summary) : null);
}
