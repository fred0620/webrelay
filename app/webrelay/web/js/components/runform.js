// 執行前表單：變數欄位（預設值、下拉、即時格式檢查）、貼 Excel 多列的大貼上區（送 /parse，顯示預覽、
// 「共 N 列」與錯誤）、跑法（全自動／逐步確認）、「開始」→ POST /api/session。

import { h, useState, useEffect, useRef } from "../h.js";
import { flows as flowsApi, session } from "../api.js";
import { Btn, Seg, TextArea, MiniTable, Notice } from "./ui.js";
import { FieldInput, fieldError } from "./answer.js";

const MODES = [{ value: "auto", label: "全自動" }, { value: "step", label: "逐步確認" }];
const PREVIEW_ROWS = 6;

export function RunForm({ flow, onBack }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [values, setValues] = useState({});
  const [touched, setTouched] = useState(false);
  const [paste, setPaste] = useState("");
  const [parsed, setParsed] = useState(null);    // {columns, rows: [{欄: 值}], errors}
  const [parsing, setParsing] = useState(false);
  const [mode, setMode] = useState("auto");
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);

  useEffect(() => {
    let alive = true;
    flowsApi.get(flow.id).then((d) => {
      if (!alive) return;
      setDetail(d);
      const fields = (d.form && d.form.fields) || [];
      setValues(Object.fromEntries(fields.map((f) => [f.name, f.type === "checkbox" ? f.value === "true" : f.value ?? ""])));
    }).catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; clearTimeout(timer.current); };
  }, [flow.id]);

  const onPasteChange = (text) => {
    setPaste(text);
    clearTimeout(timer.current);
    if (!text.trim()) { setParsed(null); return; }
    setParsing(true);
    timer.current = setTimeout(async () => {
      try {
        setParsed(normalize(await flowsApi.parse(flow.id, text)));
        setError("");
      } catch (err) {
        setError(err.message);
        setParsed(null);
      } finally {
        setParsing(false);
      }
    }, 250);
  };

  if (!detail) {
    return h("div", { className: "runform" }, h(FormHead, { flow, onBack }),
      error ? h(Notice, null, error) : h("p", { className: "empty__text" }, "讀取表單…"));
  }
  const form = detail.form || {};
  const pasteCols = new Set(parsed && parsed.rows.length ? parsed.columns : []);
  const fields = (form.fields || []);
  const fromPaste = (f) => pasteCols.has(f.name);
  const errors = Object.fromEntries(fields.map((f) => [f.name, fromPaste(f) ? "" : fieldError(f, values[f.name])]));
  const pasteErrors = (parsed && parsed.errors) || [];
  const invalid = Object.values(errors).some(Boolean) || pasteErrors.length > 0 || parsing;

  const start = async () => {
    setTouched(true);
    if (invalid || busy) return;
    const rows = parsed && parsed.rows.length ? parsed.rows.map((r) => ({ ...stringify(values), ...r })) : [stringify(values)];
    setBusy(true);
    setError("");
    try {
      await session.run(flow.id, rows, mode);
    } catch (err) {
      setError(err.status === 409 ? "已經有進行中的工作，請先把它完成或停止。" : err.message);
      setBusy(false);
    }
  };

  return h("div", { className: "runform" },
    h(FormHead, { flow, onBack }),
    fields.length ? h("div", { className: "runform__fields" }, fields.map((f) => fromPaste(f)
      ? h("div", { key: f.name, className: "field-from-paste" }, h("span", { className: "ss-field__label" }, f.label || f.name), h("span", { className: "field-msg" }, "用貼上清單的每一列"))
      : h(FieldInput, {
        key: f.name, field: f, id: `run-${f.name}`, value: values[f.name],
        error: touched || (values[f.name] !== "" && values[f.name] != null) ? errors[f.name] : "",
        onChange: (v) => setValues((prev) => ({ ...prev, [f.name]: v })),
      }))) : null,
    form.paste ? h("div", { className: "runform__paste" },
      h(TextArea, {
        id: "run-paste", label: "貼上清單", value: paste, onChange: onPasteChange, rows: 4,
        placeholder: (form.paste.columns || []).join("\t") || "從 Excel 複製後貼在這裡",
        hint: `從 Excel 複製多列貼上，第一列是標題${form.paste.columns && form.paste.columns.length ? `（${form.paste.columns.join("、")}）` : ""}。每一列跑一次。`,
      }),
      parsed ? h(PastePreview, { parsed }) : null) : null,
    h("div", { className: "runform__mode" },
      h("span", { className: "ss-field__label", id: "mode-label" }, "跑法"),
      h(Seg, { label: "跑法", options: MODES, value: mode, onChange: setMode }),
      h("p", { className: "field-msg" }, mode === "auto" ? "一路做到完，遇到要你決定的事才停下來。" : "每一步先框給你看，按「做這一步」才做。")),
    error ? h(Notice, null, error) : null,
    h("div", { className: "runform__go" },
      h("span", { className: "runform__count" }, parsed && parsed.rows.length ? `共 ${parsed.rows.length} 列` : "跑 1 次"),
      h(Btn, { variant: "primary", icon: "play", disabled: busy || (touched && invalid), onClick: start }, "開始")));
}

function FormHead({ flow, onBack }) {
  return h("div", { className: "runform__head" },
    h(Btn, { variant: "ghost", size: "small", icon: "chevron-right", className: "back-btn", label: "回到流程清單", onClick: onBack }),
    h("div", null,
      h("p", { className: "runform__eyebrow" }, "執行前確認"),
      h("h2", { className: "runform__title" }, flow.name)));
}

function PastePreview({ parsed }) {
  const rows = parsed.rows.map((r) => parsed.columns.map((c) => (r[c] == null ? "" : String(r[c]))));
  return h("div", { className: "paste-preview", "aria-live": "polite" },
    h("div", { className: "paste-preview__head" },
      h("span", { className: "paste-preview__count" }, `共 ${parsed.rows.length} 列`),
      parsed.rows.length > PREVIEW_ROWS ? h("span", { className: "field-msg" }, `只顯示前 ${PREVIEW_ROWS} 列`) : null),
    rows.length ? h(MiniTable, { columns: parsed.columns, rows, max: PREVIEW_ROWS, caption: "貼上的清單" }) : null,
    parsed.errors.length ? h("ul", { className: "paste-errors", role: "alert" }, parsed.errors.map((e, i) =>
      h("li", { key: i }, `第 ${e.row} 列${e.column ? `「${e.column}」` : ""}：${e.message}`))) : null);
}

/** parse 的 rows 可能是物件或陣列；一律轉成 {欄名: 值}。 */
function normalize(result) {
  const columns = (result && result.columns) || [];
  const rows = ((result && result.rows) || []).map((row) => (Array.isArray(row)
    ? Object.fromEntries(columns.map((c, i) => [c, row[i] ?? ""])) : row));
  return { columns, rows, errors: (result && result.errors) || [] };
}

function stringify(values) {
  return Object.fromEntries(Object.entries(values).map(([k, v]) => [k, typeof v === "boolean" ? String(v) : v ?? ""]));
}
