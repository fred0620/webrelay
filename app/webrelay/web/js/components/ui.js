// 基本控制項。能當真實控制項的 Stageshow 元件直接用（Button、Badge、Segmented、Tabs、Check、Spinner、Meter）；
// Stageshow 的 Field 只會畫出打字動畫、不能真的輸入，所以欄位用同樣的 ss-field class 包住真正的 <input>。

import { h, S, cx, useRef, useLayoutEffect } from "../h.js";
import { Icon } from "./icon.js";

/**
 * Stageshow Button 是 <span role="button">：補上 Tab 可以到、Enter／空白鍵可以按、停用狀態。
 * icon 只有圖示時一定要給 label（螢幕報讀用的名稱）。
 */
export function Btn({ variant = "secondary", size = "medium", icon, label, children, onClick, disabled, reachable, className, title, ...rest }) {
  const iconOnly = children == null;
  const activate = (event) => {
    if (disabled) return;
    onClick?.(event);
  };
  return h(S.Button, {
    ...rest,
    variant,
    size,
    icon: icon ? h(Icon, { name: icon, size: size === "small" ? 12 : size === "large" ? 16 : 14 }) : undefined,
    className: cx(className, iconOnly && "btn-icon"),
    tabIndex: disabled && !reachable ? -1 : 0,
    "aria-disabled": disabled || undefined,
    "data-disabled": disabled || undefined,
    "aria-label": label ?? rest["aria-label"],
    title: title ?? (iconOnly ? label : undefined),
    onClick: activate,
    onKeyDown: (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        activate(event);
      }
      rest.onKeyDown?.(event);
    },
  }, children);
}

export function Badge({ tone = "neutral", dot, children }) {
  return h(S.Badge, { tone, dot }, children);
}

/** 欄位外框：標籤、內容、錯誤或說明。錯誤放在造成它的欄位上，改好就消失。 */
export function FieldShell({ id, label, required, error, hint, children, className, multiline }) {
  return h("div", { className: cx("ss-field", className), "data-status": error ? "error" : undefined },
    label && h("label", { className: "ss-field__label", htmlFor: id }, label, required ? h("span", { className: "field-req", "aria-hidden": true }, " *") : null),
    h("div", { className: cx("ss-field__box", multiline && "field-box-multi") }, children),
    error ? h("p", { className: "field-msg", "data-tone": "danger", id: `${id}-msg` }, error)
      : hint ? h("p", { className: "field-msg", id: `${id}-msg` }, hint) : null);
}

export function TextField({ id, label, ariaLabel, value, onChange, placeholder, error, hint, required, type = "text", inputRef, onKeyDown, autoFocus, disabled }) {
  return h(FieldShell, { id, label, required, error, hint },
    h("input", {
      id, ref: inputRef, className: "field-input", type, value: value ?? "", placeholder, autoFocus, disabled,
      "aria-label": ariaLabel,
      required: required || undefined, "aria-invalid": error ? true : undefined,
      "aria-describedby": error || hint ? `${id}-msg` : undefined, autoComplete: "off", spellCheck: false,
      onChange: (event) => onChange(event.target.value), onKeyDown,
    }));
}

export function SelectField({ id, label, ariaLabel, value, onChange, options, error, hint, required }) {
  const items = (options || []).map((opt) => (typeof opt === "object" && opt !== null
    ? { value: opt.value ?? "", label: opt.label ?? String(opt.value ?? "") }
    : { value: String(opt), label: String(opt) }));
  const hasEmpty = items.some((opt) => opt.value === "");
  const list = !value && !hasEmpty ? [{ value: "", label: "請選擇" }, ...items] : items;
  return h(FieldShell, { id, label, required, error, hint },
    h("select", {
      id, className: "field-input field-select", value: value ?? "", "aria-label": label ? undefined : ariaLabel, required: required || undefined,
      "aria-invalid": error ? true : undefined, onChange: (event) => onChange(event.target.value),
    }, list.map((opt, idx) => h("option", { key: `${opt.value}-${idx}`, value: opt.value }, opt.label))),
    h("span", { className: "field-chevron", "aria-hidden": true }, h(Icon, { name: "chevron-down", size: 12 })));
}

export function TextArea({ id, label, value, onChange, placeholder, error, hint, required, rows = 4, onPaste }) {
  return h(FieldShell, { id, label, required, error, hint, multiline: true },
    h("textarea", {
      id, className: "field-input field-textarea", value: value ?? "", placeholder, rows, spellCheck: false,
      "aria-invalid": error ? true : undefined, "aria-describedby": error || hint ? `${id}-msg` : undefined,
      onChange: (event) => onChange(event.target.value), onPaste,
    }));
}

/** 勾選框：真正的 checkbox 藏在畫面外，外觀用 token 畫。 */
export function CheckBox({ id, label, checked, onChange, hint }) {
  return h("label", { className: "checkbox", htmlFor: id },
    h("input", { id, type: "checkbox", className: "sr-only", checked: !!checked, onChange: (event) => onChange(event.target.checked) }),
    h("span", { className: "checkbox__box", "aria-hidden": true }, h(Icon, { name: "check", size: 11, stroke: 2 })),
    h("span", { className: "checkbox__text" }, label, hint ? h("span", { className: "checkbox__hint" }, hint) : null));
}

/** Stageshow Segmented：每一段放真正的 radio 按鈕，左右鍵切換。 */
export function Seg({ label, options, value, onChange }) {
  const index = Math.max(0, options.findIndex((opt) => opt.value === value));
  const refs = useRef([]);
  const move = (event, i) => {
    let next = null;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") next = (i + 1) % options.length;
    if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = (i - 1 + options.length) % options.length;
    if (next == null) return;
    event.preventDefault();
    onChange(options[next].value);
    refs.current[next]?.focus();
  };
  return h(S.Segmented, {
    role: "radiogroup", "aria-label": label, value: index,
    items: options.map((opt, i) => h("button", {
      key: opt.value, type: "button", role: "radio", className: "seg-btn", "aria-checked": i === index,
      tabIndex: i === index ? 0 : -1, ref: (node) => { refs.current[i] = node; },
      onClick: () => onChange(opt.value), onKeyDown: (event) => move(event, i),
    }, opt.label)),
  });
}

/** Stageshow Tabs：每個分頁放真正的 tab 按鈕；底線由 Stageshow 量寬度後滑過去。 */
export function TabBar({ label, tabs, value, onChange }) {
  const index = Math.max(0, tabs.findIndex((tab) => tab.value === value));
  const refs = useRef([]);
  const move = (event, i) => {
    let next = null;
    if (event.key === "ArrowRight") next = (i + 1) % tabs.length;
    if (event.key === "ArrowLeft") next = (i - 1 + tabs.length) % tabs.length;
    if (next == null) return;
    event.preventDefault();
    onChange(tabs[next].value);
    refs.current[next]?.focus();
  };
  return h(S.Tabs, {
    role: "tablist", "aria-label": label, value: index, className: "tabbar",
    items: tabs.map((tab, i) => h("button", {
      key: tab.value, type: "button", role: "tab", className: "tab-btn", id: `tab-${tab.value}`,
      "aria-selected": i === index, "aria-controls": "tabpanel", tabIndex: i === index ? 0 : -1,
      ref: (node) => { refs.current[i] = node; },
      onClick: () => onChange(tab.value), onKeyDown: (event) => move(event, i),
    }, tab.label, tab.count ? h("span", { className: "tab-count" }, tab.count) : null)),
  });
}

/** 依內容長度自動捲到底（對話區）。 */
export function useStickToBottom(ref, deps) {
  useLayoutEffect(() => {
    const node = ref.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, deps); // eslint-disable-line react-hooks/exhaustive-deps
}

/** 小表格：檢查點的值、貼上的預覽。 */
export function MiniTable({ columns, rows, caption, max = 0 }) {
  const shown = max ? rows.slice(0, max) : rows;
  return h("div", { className: "mini-table-wrap" },
    h("table", { className: "mini-table" },
      caption ? h("caption", { className: "sr-only" }, caption) : null,
      h("thead", null, h("tr", null, columns.map((col, i) => h("th", { key: i, scope: "col" }, col)))),
      h("tbody", null, shown.map((row, r) => h("tr", { key: r }, row.map((cell, c) => h("td", { key: c }, cell)))))));
}

export function Notice({ tone = "danger", children }) {
  return h("div", { className: "notice", "data-tone": tone, role: tone === "danger" ? "alert" : "status" }, children);
}
