// v0.5.0 網頁抓資料建立引導（6 張卡片草稿，docs/specs/0.5.0.md §3）。
// 目前為 PR 5 畫面草稿：使用假資料呈現 400px（與 720px）完整互動流程，待負責人確認截圖後在 PR 6 接上後端引擎。

import { h, useState, useEffect, cx } from "../h.js";
import { tabs as tabsApi } from "../api.js";
import { Btn, Badge, TextField, SelectField, CheckBox, MiniTable, Notice } from "./ui.js";
import { Icon } from "./icon.js";

const SAMPLE_ROWS = [
  { 名稱: "A_數學講義_01", 日期: "2026-12-01", 金額: "NT$ 1,250", 連結: "https://example.com/doc/1", status: "selected", reason: "" },
  { 名稱: "A_英文講義_02", 日期: "2026-11-18", 金額: "NT$ 890", 連結: "https://example.com/doc/2", status: "selected", reason: "" },
  { 名稱: "A_化學講義_03", 日期: "2026-10-22", 金額: "NT$ 3,400", 連結: "https://example.com/doc/3", status: "selected", reason: "" },
  { 名稱: "B_物理講義_04", 日期: "2026-12-10", 金額: "NT$ 520", 連結: "https://example.com/doc/4", status: "excluded", reason: "不符合開頭是 A" },
  { 名稱: "A_補充資料_05", 日期: "03/04/2026", 金額: "NT$ 640", 連結: "https://example.com/doc/5", status: "undecided", reason: "日期格式有歧義（無法判斷）" },
  { 名稱: "A_舊期講義_06", 日期: "2025-05-01", 金額: "NT$ 410", 連結: "https://example.com/doc/6", status: "excluded", reason: "超過 3 個月" },
];

const DEFAULT_CLEAN = [
  { id: "c1", op: "after", arg: "NT$", label: "取「NT$」之後" },
  { id: "c2", op: "digits", arg: "", label: "只留數字" },
];

const DEFAULT_COLS = [
  { name: "名稱", on: true },
  { name: "日期", on: true },
  { name: "金額", on: true },
  { name: "連結", on: false },
];

const TRIAL_RESULTS = [
  ["A_數學講義_01", "成功", "doc-01_20261219160405.pdf"],
  ["A_英文講義_02", "成功", "doc-02_20261219160405.pdf"],
  ["A_化學講義_03", "成功", "doc-03_20261219160405.pdf"],
];

const FALLBACK_TABS = [
  { id: "tab1", title: "課程下載中心", host: "example.com" },
  { id: "tab2", title: "部門報表查詢", host: "reports.example.com" },
];

const VARS = ["{原檔名}", "{日期}", "{日期時間}", "{序號:3}", "{名稱}"];

function cleanPreview(raw, steps) {
  let out = raw || "";
  for (const s of steps) {
    if (s.op === "trim") out = out.trim();
    else if (s.op === "digits") out = (out.match(/\d+/g) || []).join("");
    else if (s.op === "after") {
      const idx = out.indexOf(s.arg || "");
      out = idx >= 0 ? out.slice(idx + (s.arg || "").length) : "";
    } else if (s.op === "before") {
      const idx = out.indexOf(s.arg || "");
      out = idx >= 0 ? out.slice(0, idx) : "";
    }
  }
  return out;
}

function previewFilename(tmpl) {
  return (tmpl || "{原檔名}")
    .replaceAll("{原檔名}", "doc-01")
    .replaceAll("{日期}", "20261219")
    .replaceAll("{日期時間}", "20261219160405")
    .replaceAll("{序號:3}", "001")
    .replaceAll("{名稱}", "A_數學講義_01") + ".pdf";
}

function yamlForCard(cardNo, state) {
  if (cardNo === 1) {
    if (state.startMode === "list") {
      return `items:\n  from: list\n  source: {kind: paste}\n  url: "https://example.com/item?code={代碼}"\n  key: [代碼]`;
    }
    return `start:\n  url: "${state.url || "https://example.com/course/101"}"`;
  }
  if (cardNo === 2) {
    const more = state.moreMode === "next"
      ? `\n  more: {next: "a.next", max_pages: 50}`
      : state.moreMode === "scroll" ? `\n  more: {scroll: true, max_items: 5000}` : "";
    return `items:\n  from: page\n  row: "table#files tbody tr"\n  fields:\n    名稱: {css: "td:nth-of-type(2) a"}\n    日期: {css: "td:nth-of-type(3)", type: date}\n    連結: {css: "td:nth-of-type(2) a", attr: href}${more}\n  key: [${state.keyField}]`;
  }
  if (cardNo === 3) {
    const onlyNew = state.onlyNew ? `\n  only_new: {retry_failed: ${state.retryFailed ? "true" : "false"}}` : "";
    const where = state.conditions.map((c) => {
      const val = c.value === "3 個月" ? "3 months" : c.value;
      return `    - {field: ${c.field}, op: ${c.op}, value: "${val}"}`;
    }).join("\n");
    return `pick:\n  mode: ${state.pickMode}\n  match: ${state.matchMode}${where ? `\n  where:\n${where}` : ""}${onlyNew}`;
  }
  if (cardNo === 4) {
    const clean = state.cleanSteps.map((s) => (s.arg ? `{${s.op}: "${s.arg}"}` : s.op)).join(", ");
    const lines = ["each:"];
    if (state.doOpen) lines.push(`  - open: {field: 連結, then: tab}`);
    if (state.doRead) lines.push(`  - read:\n      金額: {css: "#total", clean: [${clean}], type: number}`);
    if (state.doDownload) lines.push(`  - download: {css: "a.pdf", filename: "${state.filename}", then: download}`);
    return lines.join("\n");
  }
  if (cardNo === 5) {
    const cols = state.columns.filter((c) => c.on).map((c) => c.name).join(", ");
    const tmpl = state.templateName ? `"files/${state.templateName}"` : "null";
    return `output:\n  table:\n    file: "課程檔案_{日期}.xlsx"\n    columns: [${cols}]\n    template: ${tmpl}`;
  }
  return `run:\n  trial: 3\n  stop_after_failures: 3\n  delay_ms: 0`;
}

function YamlPanel({ text, onChange }) {
  const lines = (text || "").split("\n");
  return h("div", { className: "yaml-box" },
    h("p", { className: "yaml-box__note" }, "這裡和卡片改的是同一份規則；YAML 註解不會保留。"),
    h("div", { className: "yaml-box__editor" },
      h("div", { className: "yaml-box__nums", "aria-hidden": true },
        lines.map((_, i) => h("span", { key: i }, String(i + 1)))),
      h("textarea", {
        className: "yaml-box__input",
        "aria-label": "YAML 規則",
        rows: Math.min(12, Math.max(4, lines.length)),
        value: text,
        spellCheck: false,
        onChange: (e) => onChange?.(e.target.value),
      })));
}

function CardShell({ num, title, summary, active, done, onOpen, yamlOpen, onToggleYaml, yamlText, onYamlChange, children }) {
  if (!active && done) {
    return h("section", { className: "c-card c-card--done" },
      h("button", { type: "button", className: "c-card__summary", onClick: onOpen },
        h("span", { className: "c-card__check", "aria-hidden": true }, h(Icon, { name: "check", size: 12, stroke: 2 })),
        h("span", { className: "c-card__num" }, `${num}.`),
        h("span", { className: "c-card__stitle" }, title),
        h("span", { className: "c-card__sval" }, summary),
        h("span", { className: "c-card__edit" }, "修改")));
  }
  if (!active) return null;
  return h("section", { className: "c-card c-card--active", "aria-label": title },
    h("div", { className: "c-card__head" },
      h("div", { className: "c-card__title-wrap" },
        h("span", { className: "c-card__step" }, `步驟 ${num} / 6`),
        h("h3", { className: "c-card__title" }, title)),
      h(Btn, {
        size: "small", variant: yamlOpen ? "secondary" : "ghost", icon: "code",
        "aria-expanded": yamlOpen, onClick: onToggleYaml,
      }, "規則")),
    yamlOpen ? h(YamlPanel, { text: yamlText, onChange: onYamlChange }) : null,
    h("div", { className: "c-card__body" }, children));
}

export function CollectBuilder({ initialCard = 1, onBack }) {
  const startAt = Math.min(6, Math.max(1, Number(initialCard) || 1));
  const [activeCard, setActiveCard] = useState(startAt);
  const [maxDone, setMaxDone] = useState(startAt - 1);
  const [yamlOpenCard, setYamlOpenCard] = useState(null);
  const [yamlOverrides, setYamlOverrides] = useState({});
  const [openTabs, setOpenTabs] = useState(FALLBACK_TABS);
  const [showOther, setShowOther] = useState({});
  const [saveOpen, setSaveOpen] = useState(false);
  const [savedNotice, setSavedNotice] = useState("");
  const [historyCleared, setHistoryCleared] = useState(false);

  const [state, setState] = useState({
    startMode: "tab",
    tabId: "tab1",
    url: "https://example.com/course/101",
    listUrl: "https://example.com/item?code={代碼}",
    moreMode: "none",
    keyField: "連結",
    pickMode: "rules",
    matchMode: "all",
    pickFilter: "all",
    conditions: [
      { id: "r1", field: "名稱", op: "starts_with", value: "A" },
      { id: "r2", field: "日期", op: "within", value: "3 個月" },
    ],
    onlyNew: true,
    retryFailed: true,
    checkedRows: { 0: true, 1: true, 2: true, 4: false },
    doDownload: true,
    doRead: true,
    doOpen: true,
    cleanSteps: DEFAULT_CLEAN,
    filename: "{原檔名}_{日期時間}",
    columns: DEFAULT_COLS,
    templateName: "",
    flowName: "課程下載中心",
    flowGroup: "",
  });

  useEffect(() => {
    let alive = true;
    tabsApi().then((list) => {
      if (alive && Array.isArray(list) && list.length) setOpenTabs(list);
    }).catch(() => {});
    return () => { alive = false; };
  }, []);

  const patch = (p) => setState((prev) => ({ ...prev, ...p }));
  const toggleOther = (key) => setShowOther((prev) => ({ ...prev, [key]: !prev[key] }));
  const advance = (fromCard) => {
    setMaxDone((prev) => Math.max(prev, fromCard));
    setActiveCard(Math.min(6, fromCard + 1));
    setYamlOpenCard(null);
  };
  const getYaml = (num) => yamlOverrides[num] ?? yamlForCard(num, state);

  const selectedCount = state.pickMode === "all" ? 42 : state.pickMode === "ask"
    ? Object.values(state.checkedRows).filter(Boolean).length : 8;
  const visibleRows = SAMPLE_ROWS.filter((r) => {
    if (state.pickFilter === "all") return true;
    return r.status === state.pickFilter;
  });

  const moveItem = (arr, idx, dir) => {
    const next = arr.slice();
    const target = idx + dir;
    if (target < 0 || target >= next.length) return next;
    [next[idx], next[target]] = [next[target], next[idx]];
    return next;
  };

  const summaries = {
    1: state.startMode === "list" ? "用清單裡的網址" : state.startMode === "paste" ? state.url : (openTabs.find((t) => t.id === state.tabId)?.title || "課程下載中心"),
    2: "找到 42 筆",
    3: `42 筆中選了 ${selectedCount} 筆`,
    4: [state.doOpen && "先點進去", state.doRead && "抓金額", state.doDownload && "下載檔案"].filter(Boolean).join("、") || "未設定",
    5: `${state.columns.filter((c) => c.on).length} 欄 · ${previewFilename(state.filename)}`,
    6: "試做 3 筆成功",
  };

  const cardProps = (num, title) => ({
    num, title, summary: summaries[num],
    active: activeCard === num, done: num <= maxDone || num < activeCard,
    onOpen: () => setActiveCard(num),
    yamlOpen: yamlOpenCard === num,
    onToggleYaml: () => setYamlOpenCard(yamlOpenCard === num ? null : num),
    yamlText: getYaml(num),
    onYamlChange: (val) => setYamlOverrides((prev) => ({ ...prev, [num]: val })),
  });

  const isOnlyPrimary = (n) => activeCard === n;

  return h("div", { className: "collect" },
    h("div", { className: "collect__head" },
      h(Btn, { size: "small", variant: "ghost", icon: "chevron-right", className: "collect__back", label: "回到流程清單", onClick: onBack }),
      h("div", { className: "collect__meta" },
        h("h2", { className: "collect__title" }, "網頁抓資料"),
        h("span", { className: "collect__sub" }, "畫面草稿（假資料）")),
      h(Badge, { tone: "neutral" }, "草稿")),

    savedNotice ? h(Notice, { tone: "neutral" }, savedNotice) : null,

    h("div", { className: "collect__stack" },
      // 卡片 1：從哪裡開始？
      h(CardShell, cardProps(1, "從哪裡開始？"),
        h("div", { className: "collect__choices", role: "group", "aria-label": "選擇起點" },
          h(Btn, { variant: state.startMode === "tab" ? "secondary" : "ghost", "aria-pressed": state.startMode === "tab", className: cx("collect__choice", state.startMode === "tab" && "is-picked"), onClick: () => patch({ startMode: "tab" }) }, "選正在開的分頁"),
          h(Btn, { variant: state.startMode === "paste" ? "secondary" : "ghost", "aria-pressed": state.startMode === "paste", className: cx("collect__choice", state.startMode === "paste" && "is-picked"), onClick: () => patch({ startMode: "paste" }) }, "貼上網址"),
          h(Btn, { variant: state.startMode === "list" ? "secondary" : "ghost", "aria-pressed": state.startMode === "list", className: cx("collect__choice", state.startMode === "list" && "is-picked"), onClick: () => patch({ startMode: "list" }) }, "用清單裡的網址")),
        state.startMode === "tab" ? h(SelectField, {
          id: "c1-tab", label: "已開啟的分頁", value: state.tabId,
          options: openTabs.map((t) => ({ value: t.id, label: `${t.title}（${t.host}）` })),
          onChange: (tabId) => patch({ tabId }),
        }) : state.startMode === "paste" ? h(TextField, {
          id: "c1-url", label: "網址", value: state.url,
          placeholder: "https://example.com/list",
          onChange: (url) => patch({ url }),
        }) : h("div", { className: "collect__group" },
          h(TextField, {
            id: "c1-list-url", label: "網址樣板", value: state.listUrl,
            hint: "把變動的代碼寫成 {代碼}；主機名稱不能放變數。",
            onChange: (listUrl) => patch({ listUrl }),
          })),
        h("div", { className: "collect__foot" },
          h(Btn, { variant: isOnlyPrimary(1) ? "primary" : "secondary", onClick: () => advance(1) }, "下一步"))),

      // 卡片 2：找到 42 筆，對嗎？
      h(CardShell, cardProps(2, "找到 42 筆，對嗎？"),
        h("p", { className: "collect__hint" }, "已在頁面圈出同類項目，以下是前 3 筆預覽。"),
        h(MiniTable, {
          caption: "偵測到的清單預覽",
          columns: ["名稱", "日期", "金額"],
          rows: SAMPLE_ROWS.slice(0, 3).map((r) => [r.名稱, r.日期, r.金額]),
        }),
        h("div", { className: "collect__actions" },
          h(Btn, { variant: isOnlyPrimary(2) ? "primary" : "secondary", onClick: () => advance(2) }, "對"),
          h(Btn, { onClick: () => {} }, "再點一筆"),
          h(Btn, { variant: "ghost", "aria-expanded": !!showOther[2], onClick: () => toggleOther(2) }, "其他…")),
        showOther[2] ? h("div", { className: "collect__more" },
          h(CheckBox, { id: "c2-next", label: "還有下一頁", checked: state.moreMode === "next", onChange: (on) => patch({ moreMode: on ? "next" : "none" }) }),
          h(CheckBox, { id: "c2-scroll", label: "往下捲會載入更多", checked: state.moreMode === "scroll", onChange: (on) => patch({ moreMode: on ? "scroll" : "none" }) }),
          h(TextField, { id: "c2-key", label: "改欄位名稱／辨認欄", value: state.keyField, onChange: (keyField) => patch({ keyField }) })) : null),

      // 卡片 3：要哪幾筆？
      h(CardShell, cardProps(3, "要哪幾筆？"),
        h("div", { className: "collect__choices", role: "group", "aria-label": "篩選模式" },
          h(Btn, { variant: state.pickMode === "all" ? "secondary" : "ghost", "aria-pressed": state.pickMode === "all", className: cx("collect__choice", state.pickMode === "all" && "is-picked"), onClick: () => patch({ pickMode: "all" }) }, "全部"),
          h(Btn, { variant: state.pickMode === "rules" ? "secondary" : "ghost", "aria-pressed": state.pickMode === "rules", className: cx("collect__choice", state.pickMode === "rules" && "is-picked"), onClick: () => patch({ pickMode: "rules" }) }, "照條件"),
          h(Btn, { variant: state.pickMode === "ask" ? "secondary" : "ghost", "aria-pressed": state.pickMode === "ask", className: cx("collect__choice", state.pickMode === "ask" && "is-picked"), onClick: () => patch({ pickMode: "ask" }) }, "我自己勾")),
        h("div", { className: "collect__count-bar" },
          h("span", { className: "collect__count" }, `42 筆中選了 ${selectedCount} 筆`),
          state.pickMode === "rules" && SAMPLE_ROWS.some((r) => r.status === "undecided")
            ? h(Badge, { tone: "warning" }, `無法判斷 ${SAMPLE_ROWS.filter((r) => r.status === "undecided").length} 筆`)
            : null),
        state.pickMode === "rules" ? h("div", { className: "collect__conds" },
          state.conditions.map((c, idx) => h("div", { key: c.id, className: "cond-row" },
            h(SelectField, {
              id: `cond-f-${idx}`, ariaLabel: "欄位", value: c.field,
              options: ["名稱", "日期", "金額"],
              onChange: (field) => {
                const defaults = field === "日期"
                  ? { op: "within", value: "3 個月" }
                  : field === "金額"
                    ? { op: "gt", value: "1000" }
                    : { op: "starts_with", value: "A" };
                patch({ conditions: state.conditions.map((x) => (x.id === c.id ? { ...x, field, ...defaults } : x)) });
              },
            }),
            h(SelectField, {
              id: `cond-o-${idx}`, ariaLabel: "條件", value: c.op,
              options: c.field === "日期"
                ? [{ value: "within", label: "最近" }, { value: "this_month", label: "本月" }, { value: "after", label: "晚於" }]
                : c.field === "金額"
                  ? [{ value: "gt", label: "大於" }, { value: "lt", label: "小於" }, { value: "between", label: "介於" }]
                  : [{ value: "starts_with", label: "開頭是" }, { value: "contains", label: "包含" }, { value: "is", label: "是" }],
              onChange: (op) => patch({ conditions: state.conditions.map((x) => (x.id === c.id ? { ...x, op } : x)) }),
            }),
            h(TextField, {
              id: `cond-v-${idx}`, ariaLabel: "條件值", value: c.value,
              onChange: (value) => patch({ conditions: state.conditions.map((x) => (x.id === c.id ? { ...x, value } : x)) }),
            }))),
          h(Btn, { size: "small", variant: "ghost", icon: "plus", onClick: () => patch({
            conditions: [...state.conditions, { id: `r${Date.now()}`, field: "名稱", op: "contains", value: "" }],
          }) }, "新增條件")) : null,
        h("div", { className: "collect__more" },
          h(CheckBox, {
            id: "c3-new", label: "只抓上次之後新增的", checked: state.onlyNew,
            hint: "辨認欄「連結」：重複 1 筆、空白 0 筆",
            onChange: (onlyNew) => patch({ onlyNew }),
          }),
          state.onlyNew ? h("div", { className: "collect__subrow" },
            h(CheckBox, { id: "c3-retry", label: "失敗的下次重試", checked: state.retryFailed, onChange: (retryFailed) => patch({ retryFailed }) }),
            h(Btn, { size: "small", variant: "ghost", onClick: () => setHistoryCleared(true) }, historyCleared ? "已清除紀錄" : "清除紀錄")) : null),
        h("div", { className: "collect__filter-tabs", role: "group", "aria-label": "檢視項目" },
          [["all", "全部"], ["selected", "已選"], ["excluded", "已排除"], ["undecided", "無法判斷"]].map(([val, label]) =>
            h(Btn, { key: val, size: "small", variant: state.pickFilter === val ? "secondary" : "ghost", "aria-pressed": state.pickFilter === val, onClick: () => patch({ pickFilter: val }) }, label))),
        h("ul", { className: "collect__preview-list" },
          visibleRows.map((r, i) => h("li", { key: r.名稱, className: "collect__preview-row" },
            state.pickMode === "ask"
              ? h(CheckBox, { id: `row-${i}`, label: r.名稱, checked: !!state.checkedRows[i], onChange: (on) => patch({ checkedRows: { ...state.checkedRows, [i]: on } }) })
              : h("div", { className: "collect__preview-main" },
                h("span", { className: "collect__preview-name" }, r.名稱),
                h("span", { className: "collect__preview-meta" }, `${r.日期}${r.reason ? ` · ${r.reason}` : ""}`)),
            h(Badge, { tone: r.status === "selected" ? "success" : r.status === "undecided" ? "warning" : "neutral" },
              r.status === "selected" ? "已選" : r.status === "undecided" ? "無法判斷" : "排除")))),
        h("div", { className: "collect__foot" },
          h(Btn, { variant: isOnlyPrimary(3) ? "primary" : "secondary", onClick: () => advance(3) }, "下一步"))),

      // 卡片 4：每一筆要做什麼？
      h(CardShell, cardProps(4, "每一筆要做什麼？"),
        h("div", { className: "collect__choices", role: "group", "aria-label": "每筆動作" },
          h(Btn, { variant: state.doDownload ? "secondary" : "ghost", "aria-pressed": state.doDownload, className: cx("collect__choice", state.doDownload && "is-picked"), onClick: () => patch({ doDownload: !state.doDownload }) }, "下載檔案"),
          h(Btn, { variant: state.doRead ? "secondary" : "ghost", "aria-pressed": state.doRead, className: cx("collect__choice", state.doRead && "is-picked"), onClick: () => patch({ doRead: !state.doRead }) }, "抓幾個值"),
          h(Btn, { variant: state.doOpen ? "secondary" : "ghost", "aria-pressed": state.doOpen, className: cx("collect__choice", state.doOpen && "is-picked"), onClick: () => patch({ doOpen: !state.doOpen }) }, "先點進去")),
        state.doRead ? h("div", { className: "collect__group" },
          h("p", { className: "collect__label" }, "清理步驟（依序執行）"),
          h("ul", { className: "clean-list" },
            state.cleanSteps.map((s, idx) => h("li", { key: s.id, className: "clean-row" },
              h("span", { className: "clean-row__label" }, s.label),
              h("div", { className: "clean-row__btns" },
                h(Btn, { size: "small", variant: "ghost", icon: "arrow-up", label: "上移", disabled: idx === 0, onClick: () => patch({ cleanSteps: moveItem(state.cleanSteps, idx, -1) }) }),
                h(Btn, { size: "small", variant: "ghost", icon: "arrow-down", label: "下移", disabled: idx === state.cleanSteps.length - 1, onClick: () => patch({ cleanSteps: moveItem(state.cleanSteps, idx, 1) }) }),
                h(Btn, { size: "small", variant: "ghost", icon: "close", label: "移除", onClick: () => patch({ cleanSteps: state.cleanSteps.filter((x) => x.id !== s.id) }) }))))),
          h("div", { className: "collect__actions" },
            h(Btn, {
              size: "small", variant: "ghost", icon: "plus",
              onClick: () => patch({ cleanSteps: [...state.cleanSteps, { id: `c${Date.now()}`, op: "trim", arg: "", label: "去除前後空白" }] }),
            }, "新增清理")),
          h(MiniTable, {
            caption: "清理前後預覽（前 3 筆）",
            columns: ["原本（金額）", "結果"],
            rows: SAMPLE_ROWS.slice(0, 3).map((r) => [r.金額, cleanPreview(r.金額, state.cleanSteps)]),
          })) : null,
        h("div", { className: "collect__foot" },
          h(Btn, { variant: isOnlyPrimary(4) ? "primary" : "secondary", onClick: () => advance(4) }, "下一步"))),

      // 卡片 5：要交出什麼？
      h(CardShell, cardProps(5, "要交出什麼？"),
        h(TextField, {
          id: "c5-file", label: "下載檔名", value: state.filename,
          hint: `預覽：${previewFilename(state.filename)}`,
          onChange: (filename) => patch({ filename }),
        }),
        h("div", { className: "var-chips", "aria-label": "插入變數" },
          VARS.map((v) => h(Btn, { key: v, size: "small", variant: "tertiary", onClick: () => patch({ filename: state.filename + v }) }, v))),
        h("div", { className: "collect__group" },
          h("p", { className: "collect__label" }, "Excel 欄位與順序"),
          h("ul", { className: "clean-list" },
            state.columns.map((col, idx) => h("li", { key: col.name, className: "clean-row" },
              h(CheckBox, {
                id: `col-${col.name}`, label: col.name, checked: col.on,
                onChange: (on) => patch({ columns: state.columns.map((x) => (x.name === col.name ? { ...x, on } : x)) }),
              }),
              h("div", { className: "clean-row__btns" },
                h(Btn, { size: "small", variant: "ghost", icon: "arrow-up", label: `「${col.name}」上移`, disabled: idx === 0, onClick: () => patch({ columns: moveItem(state.columns, idx, -1) }) }),
                h(Btn, { size: "small", variant: "ghost", icon: "arrow-down", label: `「${col.name}」下移`, disabled: idx === state.columns.length - 1, onClick: () => patch({ columns: moveItem(state.columns, idx, 1) }) })))))),
        h("div", { className: "collect__actions" },
          h(Btn, { variant: isOnlyPrimary(5) ? "primary" : "secondary", onClick: () => advance(5) }, "下一步：先試 3 筆"),
          h(Btn, { variant: "ghost", "aria-expanded": !!showOther[5], onClick: () => toggleOther(5) }, "其他…")),
        showOther[5] ? h("div", { className: "collect__more" },
          h(TextField, {
            id: "c5-tmpl", label: "用我的樣板（.xlsx）", value: state.templateName,
            placeholder: "例如 template.xlsx（放在 files/ 底下）",
            onChange: (templateName) => patch({ templateName }),
          })) : null),

      // 卡片 6：先試 3 筆
      h(CardShell, cardProps(6, "先試 3 筆"),
        h("p", { className: "collect__hint" }, "已用前 3 筆試跑完成，明細頁會用新分頁開啟並在結束後關閉。"),
        h(MiniTable, {
          caption: "試跑結果",
          columns: ["項目", "狀態", "產出檔名"],
          rows: TRIAL_RESULTS,
        }),
        saveOpen ? h("div", { className: "collect__more" },
          h(TextField, { id: "c6-name", label: "流程名稱", value: state.flowName, onChange: (flowName) => patch({ flowName }) }),
          h(TextField, { id: "c6-group", label: "分組（可留空）", value: state.flowGroup, placeholder: "例如：財務", onChange: (flowGroup) => patch({ flowGroup }) }),
          h("div", { className: "collect__actions" },
            h(Btn, { variant: "secondary", onClick: () => { setSaveOpen(false); setSavedNotice(`已存草稿示範：「${state.flowName}」（PR 6 接上後端存檔）`); } }, "儲存流程"),
            h(Btn, { variant: "ghost", onClick: () => setSaveOpen(false) }, "取消"))) : null,
        h("div", { className: "collect__actions" },
          h(Btn, { variant: isOnlyPrimary(6) ? "primary" : "secondary", onClick: () => setSavedNotice("PR 6 接上後端後會立即執行全部 8 筆。") }, "全部執行"),
          h(Btn, { onClick: () => setActiveCard(3) }, "修改"),
          h(Btn, { variant: "ghost", onClick: () => setSaveOpen(!saveOpen) }, "存起來")))));
}
