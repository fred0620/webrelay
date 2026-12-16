// Studio 主視窗。畫面用 hash 路由：
//   #/flows               流程清單
//   #/flows/<id>          流程圖檢視
//   #/flows/<id>/run      執行前表單
//   #/live/<session>      建立或執行中：問答卡片 + 即時流程圖（引導層同時開在目標系統旁邊）
//   #/dictionary          元素字典管理
import { $, api, h, keepAlive, openRelay, stepMeta, systemTag, toast } from "./core.js";
import { Chat } from "./chat.js";
import { legend, renderFlowchart } from "./flowchart.js";

const view = $("#view");
let stopLive = null;

function page(title, { sub, actions, back } = {}) {
  return h("div", { class: "page-head" },
    h("div", {},
      back ? h("a", { class: "crumb", href: back[0] }, `← ${back[1]}`) : null,
      h("h1", {}, title),
      sub ? h("div", { class: "sub" }, sub) : null),
    actions ? h("div", { class: "actions" }, actions) : null);
}

function when(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

async function startBuild() {
  try {
    const session = await api("/api/sessions", { method: "POST", body: { kind: "build" } });
    openRelay(session.id, "sidebar");
    location.hash = `#/live/${session.id}`;
  } catch (error) {
    toast(error.message, true);
  }
}

/* ---------- 流程清單 ---------- */
async function flowsView() {
  const { flows } = await api("/api/flows");
  const table = h("table", { class: "list" },
    h("thead", {}, h("tr", {}, ["流程", "系統", "步驟", "最後執行", "最後修改人", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, flows.map((flow) => {
      const run = flow.last_run;
      return h("tr", { class: "link", onclick: () => { location.hash = `#/flows/${flow.id}`; } },
        h("td", {}, h("strong", {}, flow.name)),
        h("td", {}, systemTag(flow.system)),
        h("td", {}, `${flow.steps} 步`),
        h("td", {}, run ? h("span", { class: `tag ${run.status === "ok" ? "ok" : "bad"}` }, run.status === "ok" ? "成功" : "失敗") : "—",
          " ", h("span", { class: "help" }, when(run?.at))),
        h("td", {}, flow.updated_by || "—"),
        h("td", {}, h("a", { class: "btn", href: `#/flows/${flow.id}/run`, onclick: (e) => e.stopPropagation() }, "執行")));
    })));
  view.replaceChildren(
    page("流程", { sub: "從 SAP 或網頁系統下載、查詢資料的流程。會改資料的最後一步由你自己按。",
      actions: h("button", { class: "btn primary", type: "button", onclick: startBuild }, "建立新流程") }),
    flows.length ? h("div", { class: "card" }, table) : h("div", { class: "card empty" }, "還沒有流程，按「建立新流程」開始。"));
}

/* ---------- 流程圖檢視 ---------- */
async function flowView(id) {
  const { flow, variables } = await api(`/api/flows/${id}`);
  const chart = h("div", {});
  renderFlowchart(chart, flow);
  const start = flow.start?.tcode ? `交易代碼 ${flow.start.tcode}` : flow.start?.url || "—";
  view.replaceChildren(
    page(flow.name, {
      back: ["#/flows", "流程"],
      sub: [systemTag(flow.system), h("span", {}, start), h("span", {}, `${flow.steps.length} 步`)],
      actions: h("a", { class: "btn primary", href: `#/flows/${id}/run` }, "執行"),
    }),
    h("div", { class: "split" },
      h("div", { class: "card panel" }, h("h2", {}, "流程圖"), legend(), h("div", { style: { marginTop: "12px" } }, chart)),
      h("div", { class: "card panel" },
        h("h2", {}, "執行前要填的值"),
        variables.length ? h("dl", { class: "kv" }, variables.flatMap((v) => [
          h("dt", {}, h("span", { class: "tag var" }, `{${v.name}}`)),
          h("dd", {}, v.label || v.name, v.source === "excel" ? h("span", { class: "help" }, `（Excel：${v.column}）`) : null,
            v.default ? h("span", { class: "help" }, `（預設 ${v.default}）`) : null)])) : h("p", { class: "help" }, "這個流程不需要輸入。"),
        h("h2", { style: { marginTop: "20px" } }, "步驟"),
        h("dl", { class: "kv" }, flow.steps.flatMap((step, index) => {
          const meta = stepMeta(step);
          return [h("dt", {}, index + 1), h("dd", {}, step.label, " ", h("span", { class: `tag ${meta.modeClass}` }, meta.modeLabel),
            step.element ? h("span", { class: "help" }, ` 元素：${step.element}`) : null)];
        })))));
}

/* ---------- 執行前表單 ---------- */
async function runView(id) {
  const { flow, variables } = await api(`/api/flows/${id}`);
  const fields = variables.map((v) => {
    const input = h("input", { name: v.name, value: v.default || "", placeholder: v.source === "excel" ? `Excel 欄位：${v.column}` : "" });
    if (v.options) input.setAttribute("list", `opt-${v.name}`);
    const node = h("label", { class: "field" }, v.label || v.name, input,
      v.options ? h("datalist", { id: `opt-${v.name}` }, v.options.map((o) => h("option", { value: o }))) : null,
      v.pattern ? h("span", { class: "help" }, formatHint(v.pattern)) : null);
    input.addEventListener("input", () => validate(input, v));
    return { v, input, node };
  });
  const paste = h("textarea", { placeholder: "從 Excel 複製一整列貼在這裡，會依序填入上面的欄位", "aria-label": "貼上 Excel" });
  paste.addEventListener("input", () => {
    const rows = paste.value.trim().split(/\r?\n/).filter(Boolean);
    if (!rows.length) return;
    rows[0].split("\t").forEach((cell, index) => { if (fields[index]) { fields[index].input.value = cell.trim(); validate(fields[index].input, fields[index].v); } });
    if (rows.length > 1) toast(`貼上了 ${rows.length} 列。第一版先執行第一列，批次執行之後加入。`);
  });
  const radios = (name, options) => h("div", { class: "radio-row", role: "radiogroup" }, options.map(([value, label, desc], index) =>
    h("label", {}, h("input", { type: "radio", name, value, checked: index === 0 }), h("span", {}, label, h("div", { class: "desc" }, desc)))));
  const form = h("form", { class: "form", onsubmit: async (event) => {
    event.preventDefault();
    if (!fields.every(({ input, v }) => validate(input, v))) { toast("有欄位格式不正確", true); return; }
    const inputs = Object.fromEntries(fields.map(({ v, input }) => [v.name, input.value.trim()]));
    const data = new FormData(form);
    try {
      const session = await api("/api/sessions", { method: "POST", body: { kind: "run", flow_id: id, inputs, mode: data.get("mode") } });
      openRelay(session.id, data.get("display"));
      location.hash = `#/live/${session.id}`;
    } catch (error) {
      toast(error.message, true);
    }
  } },
    fields.length ? fields.map((f) => f.node) : h("p", { class: "help" }, "這個流程不需要輸入。"),
    fields.length ? h("div", { class: "paste" }, paste) : null,
    h("div", { class: "field" }, h("span", { class: "help" }, "跑法"),
      radios("mode", [["auto", "全自動", "需要你的時候才停"], ["step", "逐步確認", "每一步都先問你"]])),
    h("div", { class: "field" }, h("span", { class: "help" }, "引導顯示在"),
      radios("display", [["sidebar", "側邊欄", "貼在畫面右邊"], ["overlay", "覆蓋對話", "疊在原本的畫面上"]])),
    h("div", {}, h("button", { class: "btn primary", type: "submit" }, "開始執行")));
  view.replaceChildren(page(`執行：${flow.name}`, { back: [`#/flows/${id}`, flow.name], sub: [systemTag(flow.system)] }), form);
}

function formatHint(pattern) {
  if (pattern.includes("\\d{4}-\\d{2}-\\d{2}")) return "格式：2026-12-31";
  if (pattern.includes("\\d{4}-\\d{2}$")) return "格式：2026-12";
  if (pattern.includes("\\d{4,10}")) return "4 到 10 位數字";
  return "";
}

function validate(input, variable) {
  const value = input.value.trim();
  const ok = Boolean(value) && (!variable.pattern || new RegExp(variable.pattern).test(value));
  input.setAttribute("aria-invalid", String(!ok));
  return ok;
}

/* ---------- 建立或執行中 ---------- */
async function liveView(sessionId) {
  const chatBox = h("div", { class: "chat" });
  const chart = h("div", {});
  const chat = new Chat(chatBox, async (body) => {
    try { await api(`/api/sessions/${sessionId}/reply`, { method: "POST", body }); } catch (error) { toast(error.message, true); }
  });
  const title = h("h1", {}, "建立新流程");
  view.replaceChildren(
    h("div", { class: "page-head" }, h("div", {}, h("a", { class: "crumb", href: "#/flows" }, "← 流程"), title)),
    h("div", { class: "notice" }, h("span", { class: "grow" }, "引導已經開在目標系統旁邊。要在畫面上指元素時請到引導視窗操作；其他問題在這裡回答也可以。"),
      h("button", { class: "btn", type: "button", onclick: () => openRelay(sessionId, "sidebar") }, "重新開啟側邊欄"),
      h("button", { class: "btn", type: "button", onclick: () => openRelay(sessionId, "overlay") }, "改用覆蓋對話")),
    h("div", { class: "live" }, chatBox, h("div", { class: "card panel chart-panel" }, h("h2", {}, "流程圖（即時更新）"), legend(), h("div", { style: { marginTop: "12px" } }, chart))));
  let flow = null;
  let alive = true;
  let signature = "";
  stopLive = () => { alive = false; };
  const tick = async () => {
    if (!alive) return;
    try {
      const state = await api(`/api/sessions/${sessionId}?since=${chat.lastSeq}`);
      chat.update(state);
      if (state.kind === "run" && !flow) flow = (await api(`/api/flows/${state.flow.id}`)).flow;
      title.textContent = state.kind === "run" ? `執行：${state.flow.name}` : (state.flow.name || "建立新流程");
      const shown = state.kind === "run" ? flow : state.flow;
      const options = state.kind === "run" ? { statuses: state.steps.map((s) => s.status), current: state.current } : {};
      const next = JSON.stringify([shown?.steps, options]);
      if (next !== signature) { signature = next; renderFlowchart(chart, shown, options); }
      if (["done", "stopped", "failed"].includes(state.status)) return;
    } catch (error) {
      toast(error.message, true);
      return;
    }
    setTimeout(tick, 800);
  };
  tick();
}

/* ---------- 元素字典 ---------- */
async function dictionaryView() {
  const { elements, usage } = await api("/api/dictionary");
  const rows = Object.entries(elements);
  view.replaceChildren(
    page("元素字典", { sub: "介面改版時只要改這裡一筆，所有用到的流程一起修好。「指給我看」產生的新線索會先標成待審核。" }),
    h("div", { class: "card" }, h("table", { class: "list" },
      h("thead", {}, h("tr", {}, ["元素", "系統", "線索", "使用的流程", "狀態"].map((t) => h("th", {}, t)))),
      h("tbody", {}, rows.map(([name, entry]) => h("tr", {},
        h("td", {}, h("strong", {}, name), h("div", { class: "help" }, entry.label ? `標籤：${entry.label}` : "")),
        h("td", {}, systemTag(entry.system), " ", h("span", { class: "help" }, entry.tcode || "")),
        h("td", {}, h("div", { class: "clue" }, entry.id || "—"), h("div", { class: "help" }, entry.type || "")),
        h("td", {}, (usage[name] || []).join("、") || h("span", { class: "help" }, "沒有流程使用")),
        h("td", {}, entry.pending ? h("span", { class: "tag human" }, "有待審核的更新") : h("span", { class: "tag" }, "正常"))))))));
}

/* ---------- 路由 ---------- */
async function route() {
  stopLive?.();
  stopLive = null;
  const parts = (location.hash.replace(/^#\/?/, "") || "flows").split("/");
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("current", a.dataset.nav === (parts[0] === "dictionary" ? "dictionary" : "flows")));
  try {
    if (parts[0] === "dictionary") await dictionaryView();
    else if (parts[0] === "live" && parts[1]) await liveView(parts[1]);
    else if (parts[0] === "flows" && parts[1] && parts[2] === "run") await runView(parts[1]);
    else if (parts[0] === "flows" && parts[1]) await flowView(parts[1]);
    else await flowsView();
  } catch (error) {
    view.replaceChildren(h("div", { class: "card empty" }, error.message));
  }
  view.focus({ preventScroll: true });
}

async function main() {
  keepAlive();
  window.addEventListener("hashchange", route);
  route();
  try {
    const status = await api("/api/status");
    $("#version").textContent = status.version ? `v${status.version}` : "";
  } catch (error) {
    toast(error.message, true);
  }
}
main();
