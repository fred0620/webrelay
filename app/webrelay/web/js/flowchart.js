// 流程圖：由流程模型自動畫出，不另外畫，所以永遠一致。
// 標示每一步的系統、動作、手動或自動、固定值或變數、迭代區段、檢查點、安全點。
import { stepMeta } from "./core.js";

const NS = "http://www.w3.org/2000/svg";
const NODE_W = 260;
const NODE_H = 54;
const GAP = 22;
const LEFT = 56;
const TOP = 24;

function el(tag, attrs = {}, text) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function valueKind(value) {
  if (value === undefined || value === "") return null;
  return /\{[^{}]+\}/.test(String(value)) ? "var" : "fixed";
}

/**
 * @param {HTMLElement} container
 * @param {object} flow 流程模型
 * @param {{statuses?: string[], current?: number, compact?: boolean}} options
 */
export function renderFlowchart(container, flow, options = {}) {
  const steps = flow?.steps || [];
  container.classList.add("flowchart");
  container.replaceChildren();
  if (!steps.length) {
    container.append(Object.assign(document.createElement("div"), { className: "empty", textContent: "還沒有步驟" }));
    return;
  }
  const width = LEFT + NODE_W + 24;
  const height = TOP + steps.length * (NODE_H + GAP);
  const svg = el("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": `${flow.name || "流程"}的流程圖` });

  // 迭代區段：連續帶同一個 loop 的步驟框在一起
  let start = null;
  steps.forEach((step, index) => {
    const next = steps[index + 1];
    if (step.loop && start === null) start = index;
    if (start !== null && (!next || next.loop !== step.loop)) {
      const y1 = TOP + start * (NODE_H + GAP) - 8;
      const y2 = TOP + index * (NODE_H + GAP) + NODE_H + 8;
      svg.append(el("rect", { class: "loop", x: LEFT - 14, y: y1, width: NODE_W + 28, height: y2 - y1, rx: 10 }));
      svg.append(el("text", { class: "loop-label", x: LEFT + NODE_W + 12, y: y1 - 5, "text-anchor": "end" }, `↻ ${step.loop}`));
      start = null;
    }
  });

  steps.forEach((step, index) => {
    const meta = stepMeta(step);
    const y = TOP + index * (NODE_H + GAP);
    const status = options.statuses?.[index];
    const classes = ["node", meta.human ? "human" : "", step.action === "check" ? "check" : "",
      index === options.current ? "current" : "", status || ""].filter(Boolean).join(" ");
    const group = el("g", { class: classes, "data-step": index + 1 });
    group.append(el("rect", { x: LEFT, y, width: NODE_W, height: NODE_H, rx: 8 }));
    group.append(el("text", { x: LEFT + 12, y: y + 21 }, `${index + 1}. ${step.label || meta.actionLabel}`));
    const parts = [flow.system || "", meta.actionLabel, meta.modeLabel];
    group.append(el("text", { class: "meta", x: LEFT + 12, y: y + 40 }, parts.filter(Boolean).join(" · ")));
    const kind = valueKind(step.value);
    if (kind && step.action === "input") {
      group.append(el("text", { class: kind === "var" ? "var" : "meta", x: LEFT + NODE_W - 12, y: y + 40, "text-anchor": "end" },
        kind === "var" ? step.value : `固定：${step.value}`));
    }
    if (step.safe_point) {
      group.append(el("circle", { class: "safe", cx: LEFT - 26, cy: y + NODE_H / 2, r: 5 }));
      group.append(el("text", { class: "meta", x: LEFT - 26, y: y + NODE_H / 2 + 20, "text-anchor": "middle" }, "安全點"));
    }
    svg.append(group);
    if (index < steps.length - 1) {
      const x = LEFT + NODE_W / 2;
      svg.append(el("path", { class: "edge", d: `M${x} ${y + NODE_H} L${x} ${y + NODE_H + GAP}` }));
    }
  });
  container.append(svg);
}

export function legend() {
  const node = document.createElement("div");
  node.className = "legend";
  node.innerHTML = `<span class="tag auto">自動</span><span class="tag human">人／要確認</span>
    <span class="tag var">{變數}</span><span class="tag">虛線框：檢查點</span><span class="tag">↻ 迭代</span><span class="tag">● 安全點</span>`;
  return node;
}
