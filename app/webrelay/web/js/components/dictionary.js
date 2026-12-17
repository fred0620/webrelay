// 字典分頁：上方「待審核的更新」（舊線索 → 新線索、來自哪個流程哪一步、核准／退回），
// 下方每個元素一列（名稱、系統、種類、所在交易代碼或網址、用到的流程數），按一下展開看全部線索。

import { h, S, useState, useEffect, useCallback } from "../h.js";
import { dictionary as dictApi, flows as flowsApi } from "../api.js";
import { SYSTEMS, ELEMENT_KINDS, CUE_LABELS, cueText, when } from "../format.js";
import { Btn, Notice } from "./ui.js";
import { Icon, SystemIcon } from "./icon.js";

const CUE_ORDER = ["label", "text", "role", "type", "id", "css", "near"];

export function DictionaryPanel() {
  const [data, setData] = useState(null);
  const [names, setNames] = useState({});   // 流程 id → {name, steps: {step id: "第 N 步「標題」"}}
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(null);
  const [open, setOpen] = useState(() => new Set());

  const load = useCallback(async () => {
    try {
      const result = await dictApi.get();
      setData(result);
      setError("");
      setNames(await describeFlows(result.pending || []));
    } catch (err) {
      setError(err.message);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const decide = async (update, approve) => {
    setBusy(update.id);
    try {
      await dictApi.decide(update.id, approve);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  if (!data) return error ? h(Notice, null, error) : h("div", { className: "empty" }, h("p", { className: "empty__text" }, "讀取字典…"));
  const elements = Object.entries(data.elements || {}).sort((a, b) => a[0].localeCompare(b[0], "zh-Hant"));
  const pending = (data.pending || []).filter((u) => !u.status || u.status === "pending");
  const usage = data.usage || {};

  const toggle = (name) => setOpen((prev) => {
    const next = new Set(prev);
    if (next.has(name)) next.delete(name); else next.add(name);
    return next;
  });

  return h("div", { className: "dict" },
    error ? h(Notice, null, error) : null,
    pending.length ? h("section", { className: "section", "aria-labelledby": "pending-title" },
      h("h2", { className: "section__title", id: "pending-title" }, "待審核的更新", h("span", { className: "section__count" }, pending.length)),
      pending.map((u) => h(PendingCard, { key: u.id, update: u, where: names[u.flow], busy: busy === u.id, onDecide: decide }))) : null,
    h("section", { className: "section", "aria-labelledby": "elements-title" },
      h("h2", { className: "section__title", id: "elements-title" }, "元素", h("span", { className: "section__count" }, elements.length)),
      elements.length ? h("ul", { className: "list" }, elements.map(([name, el]) => h(ElementRow, {
        key: name, name, element: el, flows: (usage[name] || []).length, open: open.has(name), onToggle: () => toggle(name),
      }))) : h("p", { className: "empty__text" }, "字典裡還沒有元素。建立流程時指給工具看的元素會記在這裡。")));
}

async function describeFlows(pending) {
  const ids = [...new Set(pending.map((u) => u.flow).filter(Boolean))];
  const out = {};
  await Promise.all(ids.map(async (id) => {
    try {
      const detail = await flowsApi.get(id);
      const steps = {};
      const walk = (list) => list.forEach((s) => { steps[s.id] = s.title; walk(s.steps || []); });
      walk((detail.flow && detail.flow.steps) || []);
      const order = ((detail.chart && detail.chart.nodes) || []).map((n) => n.id);
      out[id] = { name: (detail.flow && detail.flow.name) || "", steps, order };
    } catch (_error) {
      out[id] = null;
    }
  }));
  return out;
}

function PendingCard({ update, where, busy, onDecide }) {
  const keys = CUE_ORDER.filter((k) => cueText(k, update.old && update.old[k]) || cueText(k, update.new && update.new[k]));
  const changed = keys.filter((k) => cueText(k, update.old && update.old[k]) !== cueText(k, update.new && update.new[k]));
  let source = "";
  if (where) {
    const index = where.order.indexOf(update.step);
    const title = where.steps[update.step];
    source = `${where.name}${title ? ` · ${index >= 0 ? `第 ${index + 1} 步` : ""}「${title}」` : ""}`;
  }
  return h(S.Card, { pad: "small", gap: 10, className: "pending", role: "group", "aria-label": `「${update.element}」的線索更新` },
    h("div", { className: "pending__head" },
      h("span", { className: "pending__name" }, update.element),
      h("span", { className: "pending__meta" }, [source, update.created_by, when(update.created_at)].filter(Boolean).join(" · "))),
    h("table", { className: "diff" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "線索"), h("th", { scope: "col" }, "原本"), h("th", { scope: "col", className: "diff__arrow" }, h("span", { className: "sr-only" }, "改成")), h("th", { scope: "col" }, "改成"))),
      h("tbody", null, changed.map((k) => h("tr", { key: k },
        h("th", { scope: "row" }, CUE_LABELS[k] || k),
        h("td", { className: "diff__old" }, cueText(k, update.old && update.old[k]) || "（沒有）"),
        h("td", { className: "diff__arrow", "aria-hidden": true }, h(Icon, { name: "arrow", size: 12 })),
        h("td", { className: "diff__new" }, cueText(k, update.new && update.new[k]) || "（沒有）"))))),
    keys.length > changed.length ? h("p", { className: "pending__same" }, `其他 ${keys.length - changed.length} 個線索不變`) : null,
    h("div", { className: "pending__actions" },
      h(Btn, { size: "small", disabled: busy, onClick: () => onDecide(update, false), "aria-label": `退回「${update.element}」的更新` }, "退回"),
      h(Btn, { size: "small", variant: "primary", disabled: busy, onClick: () => onDecide(update, true), "aria-label": `核准「${update.element}」的更新` }, "核准")));
}

function ElementRow({ name, element, flows, open, onToggle }) {
  const ctx = element.context || {};
  const where = ctx.tcode ? `交易代碼 ${ctx.tcode}` : ctx.url || "";
  const cues = element.cues || {};
  const id = `el-${encodeURIComponent(name).replace(/%/g, "")}`;
  return h("li", { className: "el", "data-open": open ? "" : undefined },
    h("button", { type: "button", className: "el__row", "aria-expanded": open, "aria-controls": id, onClick: onToggle },
      h("span", { className: "el__icon" }, h(SystemIcon, { system: element.system, size: 13 })),
      h("span", { className: "el__body" },
        h("span", { className: "el__name" }, name),
        h("span", { className: "el__sub" }, [SYSTEMS[element.system] || "", ELEMENT_KINDS[element.kind] || "", where].filter(Boolean).join(" · "))),
      h("span", { className: "el__meta" }, flows ? `${flows} 個流程` : "沒有流程用到"),
      h("span", { className: "el__chev", "aria-hidden": true }, h(Icon, { name: open ? "chevron-down" : "chevron-right", size: 12 }))),
    open ? h("dl", { className: "cues", id },
      CUE_ORDER.filter((k) => cueText(k, cues[k])).map((k) => [
        h("dt", { key: `${k}-t` }, CUE_LABELS[k]),
        h("dd", { key: `${k}-d` }, cueText(k, cues[k])),
      ]),
      element.updated_at ? [h("dt", { key: "u-t" }, "更新"), h("dd", { key: "u-d" }, [element.updated_by, when(element.updated_at)].filter(Boolean).join(" · "))] : null) : null);
}

