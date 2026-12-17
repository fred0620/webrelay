// 流程圖分頁：把 ChartSpec（/api/flows/<id> 的 chart）畫成垂直節點圖。
// 每個節點：系統圖示、標題、動作、手動／自動、值說明、徽章；迴圈的子步驟包在左邊有回頭線的框裡。
// 建立中還沒有存檔的流程，用目前 steps 事件的資料畫（chartFromSteps）。執行中節點顯示目前狀態。

import { h } from "../h.js";
import { ACTIONS, MODES, VALUE_KINDS, STEP_STATUS } from "../format.js";
import { SystemIcon, Icon } from "./icon.js";
import { StepBadges, StatusMark } from "./steps.js";

/** steps 事件 → ChartSpec 的形狀（沒有值說明）。 */
export function chartFromSteps(steps) {
  return {
    nodes: steps.map((st) => ({
      id: st.id, title: st.title, system: st.system, action: st.action, mode: st.mode,
      badges: st.badges || [], depth: st.depth || 0,
    })),
    edges: [],
  };
}

function groupNodes(nodes) {
  const out = [];
  for (const node of nodes) {
    const last = out[out.length - 1];
    if ((node.depth || 0) > 0 && last) {
      if (!last.children) last.children = [];
      last.children.push(node);
    } else {
      out.push({ node, children: null });
    }
  }
  return out;
}

export function FlowChart({ chart, statusById, loading, error }) {
  if (error) return h("div", { className: "empty" }, h("p", { className: "empty__text" }, error));
  if (loading) return h("div", { className: "empty" }, h("p", { className: "empty__text" }, "讀取流程圖…"));
  const nodes = (chart && chart.nodes) || [];
  if (!nodes.length) {
    return h("div", { className: "empty" },
      h("p", { className: "empty__title" }, "流程圖是空的"),
      h("p", { className: "empty__text" }, "加入第一步之後，這裡會畫出整個流程。"));
  }
  const loopEdges = ((chart && chart.edges) || []).filter((e) => e.kind === "loop");
  const groups = groupNodes(nodes);
  let number = 0;
  const numbered = (node) => { number += 1; return number; };
  return h("ol", { className: "chart", "aria-label": "流程圖" }, groups.map(({ node, children }) => h("li", { key: node.id, className: "chart__item" },
    h(ChartNode, { node, n: numbered(node), status: statusById[node.id] }),
    children ? h("div", { className: "chart-loop", "data-has-edge": loopEdges.length ? "" : undefined },
      h("div", { className: "chart-loop__rail", "aria-hidden": true },
        h("span", { className: "chart-loop__arrow" }, h(Icon, { name: "chevron-down", size: 10, stroke: 1.8 }))),
      h("span", { className: "chart-loop__label" }, h(Icon, { name: "loop", size: 11 }), loopRule(node, children, loopEdges)),
      h("ol", { className: "chart chart--inner" }, children.map((child) => h("li", { key: child.id, className: "chart__item" },
        h(ChartNode, { node: child, n: numbered(child), status: statusById[child.id] }))))) : null)));
}

function loopRule(node, children, loopEdges) {
  const firstId = children && children[0] && children[0].id;
  const edge = (loopEdges || []).find((e) => e.to === node.id || (firstId && e.to === firstId));
  if (edge && edge.label) return edge.label;
  if (node.value) return `對「${node.value}」的每一列重複`;
  return "對清單的每一列重複";
}

function ChartNode({ node, n, status }) {
  const manual = node.mode === "manual" || (node.badges || []).includes("manual");
  const badges = (node.badges || []).filter((b) => b !== "manual");
  const elementLabel = node.element === "@item" ? "目前這一個項目" : node.element;
  return h("div", { className: "node", "data-status": status || undefined, "data-mode": node.mode },
    h("span", { className: "node__icon" }, h(SystemIcon, { system: node.system, size: 14 })),
    h("div", { className: "node__body" },
      h("div", { className: "node__head" },
        h("span", { className: "node__title" }, h("span", { className: "node__num" }, `${n}`), node.title || ACTIONS[node.action] || "步驟"),
        h("span", { className: "node__mode", "data-manual": manual ? "" : undefined }, manual ? "手動" : MODES[node.mode] || "自動")),
      h("div", { className: "node__meta" },
        h("span", null, ACTIONS[node.action] || "動作"),
        elementLabel ? h("span", null, `「${elementLabel}」`) : null,
        valueText(node) ? h("span", { className: "node__value" }, valueText(node)) : null),
      badges.length ? h(StepBadges, { badges }) : null),
    status ? h("span", { className: "node__status", title: STEP_STATUS[status] },
      h(StatusMark, { status }), h("span", { className: "sr-only" }, STEP_STATUS[status])) : null);
}

function valueText(node) {
  if (node.action === "loop") return "";
  if (node.value_kind === "item") return VALUE_KINDS.item;
  const kind = node.value_kind && VALUE_KINDS[node.value_kind];
  if (kind && node.value && String(node.value).startsWith(kind)) return node.value;
  return kind && node.value != null ? `${kind}：${node.value}` : node.value;
}
