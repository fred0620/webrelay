// 引導層：建立範本與執行時貼在目標系統旁邊（側邊欄）或疊在上面（覆蓋對話）。
import { $, api, h, keepAlive, toast } from "./core.js";
import { Chat } from "./chat.js";
import { renderFlowchart } from "./flowchart.js";
import { Screen } from "./screen.js";

const params = new URLSearchParams(location.search);
const sessionId = params.get("session") || "";
let mode = params.get("mode") === "overlay" ? "overlay" : "sidebar";
if (params.get("backdrop") === "0") document.body.classList.add("no-backdrop");

const POLL_MS = 600;
const RECENT = 3;
let state = null;
let chartSignature = "";

const chat = new Chat($("#chat"), reply);
const screen = new Screen($("#screen"), (box, element) => {
  if (chat.waiting?.kind !== "point") return;
  reply({ value: element?.name || "point", label: element ? `指了「${element.label}」` : "指了一個位置", box });
});

async function reply(body) {
  try {
    await api(`/api/sessions/${sessionId}/reply`, { method: "POST", body });
    poll(true);
  } catch (error) {
    toast(error.message, true);
  }
}

function setMode(next) {
  mode = next;
  document.body.classList.toggle("mode-overlay", mode === "overlay");
  document.body.classList.toggle("mode-sidebar", mode === "sidebar");
  $("#toggleMode").textContent = mode === "overlay" ? "側邊欄模式" : "覆蓋模式";
  $("#expand").hidden = mode !== "overlay";
  const url = new URL(location.href);
  url.searchParams.set("mode", mode);
  history.replaceState(null, "", url);
  window.pywebview?.api?.set_relay_mode?.(mode);
}

function selectTab(name) {
  document.querySelectorAll(".tab").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.tab === name)));
  document.querySelectorAll(".tab-body").forEach((body) => { body.hidden = body.dataset.body !== name; });
}

function renderSteps() {
  const list = $("#steps");
  const steps = state.steps || (state.flow?.steps || []).map((s) => ({ label: s.label, status: "done" }));
  list.replaceChildren(...steps.map((step, index) =>
    h("li", { class: step.status || "" },
      h("span", { class: "dot" }, step.status === "done" ? "✓" : index + 1),
      h("span", {}, step.label),
      step.mode && step.mode !== "auto" ? h("span", { class: "tag human" }, step.mode === "manual" ? "人" : "要確認") : null)));
}

function renderChart() {
  const flow = state.kind === "build" ? state.flow : null;
  const signature = JSON.stringify([flow?.steps, state.steps?.map((s) => s.status), state.current]);
  if (signature === chartSignature) return;
  chartSignature = signature;
  if (flow) renderFlowchart($("#chart"), flow);
  else if (window.__flow) {
    renderFlowchart($("#chart"), window.__flow, { statuses: state.steps.map((s) => s.status), current: state.current });
  }
}

function renderHeader() {
  const name = state.kind === "build" ? (state.flow?.name || "建立新流程") : state.flow?.name;
  $("#flowName").textContent = name || "WebRelay";
  document.title = `${name || "WebRelay"} · 引導`;
  const progress = $("#progress");
  if (state.steps) {
    const done = state.steps.filter((s) => s.status === "done").length;
    progress.textContent = `${Math.min(done + 1, state.steps.length)}/${state.steps.length}`;
  } else {
    progress.textContent = `${state.flow?.steps?.length || 0} 步`;
  }
  const labels = { running: ["執行中", "auto"], waiting: ["等你回覆", "human"], done: ["完成", "ok"], stopped: ["已停止", ""], failed: ["出錯", "bad"] };
  const [text, cls] = labels[state.status] || [state.status, ""];
  const status = $("#status");
  status.textContent = state.mode === "repair" && state.status === "waiting" ? "修復中" : text;
  status.className = `tag ${cls}`;
  $("#stop").disabled = ["done", "stopped", "failed"].includes(state.status);
}

function markRecent() {
  const nodes = [...$("#chat").children];
  nodes.forEach((node, index) => node.classList.toggle("recent", index >= nodes.length - RECENT || node.classList.contains("active")));
}

async function poll(once = false) {
  try {
    state = await api(`/api/sessions/${sessionId}?since=${chat.lastSeq}`);
    chat.update(state);
    markRecent();
    screen.update(state.screen, state.highlight, chat.waiting?.kind === "point");
    renderHeader();
    renderSteps();
    renderChart();
    const doneMessage = state.messages.find((m) => m.kind === "done" && m.flow_id);
    if (doneMessage) addDoneActions(doneMessage.flow_id);
  } catch (error) {
    toast(error.message, true);
    return;
  }
  if (!once && !["done", "stopped", "failed"].includes(state.status)) setTimeout(() => poll(), POLL_MS);
}

function addDoneActions(flowId) {
  const node = $("#chat").lastElementChild?.querySelector(".bubble");
  if (!node || node.querySelector(".choices")) return;
  node.append(h("div", { class: "choices" },
    h("a", { class: "btn primary", href: `/#/flows/${flowId}`, target: "studio" }, "看流程圖"),
    h("a", { class: "btn", href: `/#/flows/${flowId}/run`, target: "studio" }, "試跑")));
}

async function stop() {
  try {
    await api(`/api/sessions/${sessionId}/stop`, { method: "POST" });
    poll(true);
  } catch (error) {
    toast(error.message, true);
  }
}

let lastEscape = 0;
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.target.tagName === "INPUT") return;
  const now = Date.now();
  if (now - lastEscape < 1000) stop();  // 連按兩下 Esc 停止
  lastEscape = now;
});
$("#toggleMode").addEventListener("click", () => setMode(mode === "overlay" ? "sidebar" : "overlay"));
$("#expand").addEventListener("click", () => {
  document.body.classList.toggle("expanded");
  $("#expand").textContent = document.body.classList.contains("expanded") ? "收合對話" : "展開對話";
});
$("#stop").addEventListener("click", stop);
document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => selectTab(tab.dataset.tab)));

async function main() {
  keepAlive();
  setMode(mode);
  if (!sessionId) {
    $("#chat").append(h("div", { class: "empty" }, "沒有進行中的工作。請從 WebRelay 主視窗開始建立或執行流程。"));
    return;
  }
  const first = await api(`/api/sessions/${sessionId}?since=0`).catch((error) => { toast(error.message, true); return null; });
  if (first?.kind === "run") {
    window.__flow = (await api(`/api/flows/${first.flow.id}`)).flow;
  }
  poll();
}
main();
