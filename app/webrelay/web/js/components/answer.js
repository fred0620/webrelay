// 底部回答區：永遠對應「目前等回答的那一則訊息」，依種類變化：
// choices／confirm／error 是按鈕、multi 是勾選＋確定、text 是文字框、form 是表單、point 是「請在畫面上點」＋訊息自帶的選項。
// 送出 POST /api/session/answer；送出中按鈕停用，直到引擎把那則訊息更新成 answered。

import { h, useState, useEffect, useRef } from "../h.js";
import { session } from "../api.js";
import { store, useDraft } from "../store.js";
import { Btn, TextField, SelectField, TextArea, CheckBox, Notice } from "./ui.js";

const VARIANT = { primary: "primary", danger: "danger", default: "secondary" };
const DEFAULT_CONFIRM = [{ id: "yes", label: "確定", tone: "primary" }, { id: "no", label: "取消", tone: "default" }];

export async function sendAnswer(answer, setError) {
  setError?.("");
  store.setSending(answer.message, answer.rev ? answer.rev.n : 0);
  try {
    await session.answer(answer);
  } catch (err) {
    store.setSending(null);
    setError?.(err.message);
  }
}

/** 快速連點兩下：第二下常常落在下一題的按鈕上，不算。 */
const once = (run) => (event) => { if (!(event && event.detail > 1)) run(); };

/**
 * message：等回答的訊息；sending：送出中的訊息 id；compact：覆蓋對話框（較矮）；
 * onPickStep：error 訊息額外的「重跑到別的步驟」（側邊欄切到步驟分頁）。
 */
export function AnswerArea({ message, sending, compact, onPickStep }) {
  const [error, setError] = useState("");
  useEffect(() => setError(""), [message && message.id]);
  if (!message) return null;
  const busy = sending === message.id;
  const answer = (patch) => sendAnswer({ message: message.id, ...patch }, setError);
  let body;
  switch (message.kind) {
    case "multi": body = h(MultiAnswer, { key: message.id, message, busy, answer }); break;
    case "text": body = h(TextAnswer, { key: message.id, message, busy, answer }); break;
    case "form": body = h(FormAnswer, { key: message.id, message, busy, answer }); break;
    case "point": body = h(PointAnswer, { message, busy, answer }); break;
    case "confirm": body = h(Options, { options: message.options?.length ? message.options : DEFAULT_CONFIRM, busy, answer }); break;
    case "error": {
      // 引擎的「重跑到別的步驟」（rerun_to）要指定步驟：側邊欄切到步驟分頁讓人選；覆蓋對話框先展開成側邊欄
      const pick = onPickStep || (() => session.view("sidebar").catch(() => {}));
      const options = (message.options || []).map((o) => (o.id === "rerun_to" ? { ...o, onPick: pick } : o));
      body = h(Options, { options, busy, answer });
      break;
    }
    case "card": body = h(CardAnswer, { message, busy, answer, compact }); break;
    default: body = h(Options, { options: message.options || [], busy, answer }); break;
  }
  return h("div", { className: "answer", "data-kind": message.kind, "data-compact": compact || undefined, "aria-busy": busy || undefined },
    body,
    error ? h(Notice, null, error) : null);
}

function Options({ options, busy, answer, extra }) {
  return h("div", { className: "answer-options", role: "group", "aria-label": "選一個回答" },
    options.map((opt) => h(Btn, {
      key: opt.id, variant: VARIANT[opt.tone] || "secondary", disabled: busy, title: opt.hint || undefined,
      onClick: once(() => (opt.onPick ? opt.onPick() : answer({ option: opt.id }))),
    }, opt.label)),
    extra);
}

/** 卡片的按鈕。送出時一起帶上還沒送的編輯；浮動對話框放不下的卡片，請使用者回側邊欄改。 */
function CardAnswer({ message, busy, answer, compact }) {
  const { blocked, edit, error } = message.payload || {};
  const { values } = useDraft(message.id);
  const why = error || blocked;
  const id = `why-${message.id}`;
  return h("div", { className: "answer" },
    h("p", { className: "answer__why", id, role: "status", "data-tone": error ? "danger" : undefined }, why || ""),
    h("div", { className: "answer-options", role: "group", "aria-label": "選一個回答" },
      (message.options || []).map((o) => h(Btn, {
        key: o.id, variant: VARIANT[o.tone] || "secondary", title: o.hint || (o.label.length > 20 ? o.label : undefined),
        // 還不能按的按鈕也 Tab 得到，才聽得到為什麼
        disabled: busy || (!!blocked && o.tone === "primary"), reachable: !busy, "aria-describedby": why && o.tone === "primary" ? id : undefined,
        onClick: once(() => answer({ option: o.id, values, rev: store.nextRev() })) }, o.label)),
      compact && edit ? h(Btn, { variant: "ghost", icon: "sidebar", disabled: busy, onClick: () => session.view("sidebar").catch(() => {}) }, "在側邊欄編輯") : null));
}

function MultiAnswer({ message, busy, answer }) {
  const items = (message.payload && Array.isArray(message.payload.items) && message.payload.items.length)
    ? message.payload.items
    : (message.options || []);
  const preset = new Set((message.payload && (message.payload.selected || message.payload.defaults)) || []);
  const [checked, setChecked] = useState(() => Object.fromEntries(items.map((o) => [o.id, preset.has(o.id)])));
  const selectedCount = items.filter((o) => checked[o.id]).length;
  const setAll = (on) => setChecked(Object.fromEntries(items.map((o) => [o.id, on])));
  const submit = () => {
    const values = {};
    for (const [id, on] of Object.entries(checked)) if (on) values[id] = true;
    answer({ values });
  };
  return h("div", { className: "answer-multi" },
    items.length > 1 ? h("div", { className: "answer-multi__bar" },
      h("span", { className: "answer-multi__count" }, `已選 ${selectedCount}／${items.length}`),
      h("div", { className: "answer-multi__tools" },
        h(Btn, { size: "small", variant: "ghost", disabled: busy, onClick: () => setAll(true) }, "全選"),
        h(Btn, { size: "small", variant: "ghost", disabled: busy, onClick: () => setAll(false) }, "全不選"))) : null,
    h("div", { className: "answer-checks", role: "group", "aria-label": message.text },
      items.map((opt) => h(CheckBox, {
        key: opt.id, id: `multi-${message.id}-${opt.id}`, label: opt.label, hint: opt.hint, checked: checked[opt.id],
        onChange: (on) => setChecked((prev) => ({ ...prev, [opt.id]: on })),
      }))),
    h("div", { className: "answer-row" },
      h(Btn, { variant: "primary", disabled: busy, onClick: submit }, "確定")));
}

function TextAnswer({ message, busy, answer }) {
  const [text, setText] = useState((message.payload && (message.payload.value || message.payload.default)) || "");
  const ref = useRef(null);
  useEffect(() => { ref.current?.focus(); }, []);
  const submit = () => {
    if (!text.trim() || busy) return;
    answer({ text: text.trim() });
  };
  return h("div", { className: "answer-text" },
    h(TextField, {
      id: `text-${message.id}`, ariaLabel: message.text, value: text, onChange: setText, inputRef: ref,
      placeholder: "輸入後按 Enter", disabled: busy,
      onKeyDown: (event) => { if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); submit(); } },
    }),
    h(Btn, { variant: "primary", icon: "send", label: "送出", disabled: busy || !text.trim(), onClick: submit }));
}

/** 表單欄位的格式檢查：必填與整串 pattern（Gemini #13）。回傳錯誤文字或空字串。 */
export function fieldError(field, value) {
  const text = value == null ? "" : String(value);
  if (field.type === "checkbox") return "";
  if (!text.trim()) return field.required ? "這一格必填" : "";
  if (field.type === "number") {
    const cleaned = text.trim().replace(/[,，]/g, "");
    if (!cleaned || Number.isNaN(Number(cleaned))) return "請填數字";
  }
  if (field.pattern) {
    let re = null;
    try { re = new RegExp(`^(?:${field.pattern})$`); } catch (_error) { re = null; }
    if (re && !re.test(text)) return field.hint ? `格式不對：${field.hint}` : "格式不對";
  }
  return "";
}

export function FieldInput({ field, id, value, onChange, error }) {
  const common = { id, label: field.label || field.name, value, onChange, error, required: field.required, hint: field.hint };
  switch (field.type) {
    case "choice": return h(SelectField, { ...common, options: field.options || [] });
    case "textarea": return h(TextArea, { ...common, rows: 3 });
    case "checkbox": return h(CheckBox, { id, label: field.label || field.name, checked: value === true || value === "true", onChange });
    case "number": return h(TextField, { ...common, type: "text", placeholder: field.hint || "" });
    case "date": return h(TextField, { ...common, type: "date" });
    default: return h(TextField, common);
  }
}

function FormAnswer({ message, busy, answer }) {
  const fields = message.fields || [];
  const [values, setValues] = useState(() => Object.fromEntries(fields.map((f) =>
    [f.name, f.type === "checkbox" ? f.value === "true" || f.value === true : f.value ?? ""])));
  const [touched, setTouched] = useState(false);
  const errors = Object.fromEntries(fields.map((f) => [f.name, fieldError(f, values[f.name])]));
  const invalid = Object.values(errors).some(Boolean);
  const submit = (event) => {
    event?.preventDefault();
    setTouched(true);
    if (invalid || busy) return;
    answer({ values });
  };
  const onKeyDown = (event) => {
    if (event.key === "Enter" && !event.isComposing && event.target.tagName === "INPUT") submit(event);
  };
  return h("form", { className: "answer-form", onSubmit: submit, onKeyDown, noValidate: true },
    fields.map((f) => h(FieldInput, {
      key: f.name, field: f, id: `form-${message.id}-${f.name}`, value: values[f.name],
      error: touched || values[f.name] ? errors[f.name] : "",
      onChange: (v) => setValues((prev) => ({ ...prev, [f.name]: v })),
    })),
    h("div", { className: "answer-row" },
      h(Btn, { variant: "primary", disabled: busy, onClick: submit }, "送出")));
}

function PointAnswer({ message, busy, answer }) {
  return h("div", { className: "answer-point" },
    h("p", { className: "answer-point__hint" },
      h("span", { className: "pulse", "aria-hidden": true }),
      "請到目標畫面上點一下，我會框起來給你確認"),
    message.options?.length ? h(Options, { options: message.options, busy, answer }) : null);
}
