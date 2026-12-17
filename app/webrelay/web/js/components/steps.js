// 步驟分頁：每步一列（狀態、系統圖示、標題、手動／自動、徽章），迴圈裡的步驟縮排。
// 出錯時（有等回答的 error 訊息）每列多一個「重跑到這一步」：回答那則 error，option="rerun_to"、values.step。

import { h, S } from "../h.js";
import { STEP_STATUS, ACTIONS, MODES, BADGES } from "../format.js";
import { Btn, Badge } from "./ui.js";
import { SystemIcon } from "./icon.js";
import { sendAnswer } from "./answer.js";

export function StatusMark({ status }) {
  if (status === "done") return h(S.Check, { on: true, size: 16 });
  if (status === "running") return h(S.Check, { pending: true, size: 16 });
  return h("span", { className: "status-dot", "data-status": status, "aria-hidden": true });
}

export function StepBadges({ badges }) {
  if (!badges || !badges.length) return null;
  return h("span", { className: "badges" }, badges.map((b) => {
    const [label, tone] = BADGES[b] || [b, "neutral"];
    return h(Badge, { key: b, tone }, label);
  }));
}

export function StepsPanel({ steps, errorMessage, sending }) {
  if (!steps.length) {
    return h("div", { className: "empty" },
      h("p", { className: "empty__title" }, "還沒有步驟"),
      h("p", { className: "empty__text" }, "在對話裡回答問題，每做完一步就會出現在這裡。"));
  }
  const canRerun = !!errorMessage;
  return h("ol", { className: "step-list", "aria-label": "步驟" }, steps.map((st, i) => h("li", {
    key: st.id, className: "step", "data-status": st.status, "data-depth": st.depth || 0,
    style: { "--depth": st.depth || 0 },
  },
    h("span", { className: "step__lead" }, h(StatusMark, { status: st.status })),
    h("div", { className: "step__body" },
      h("div", { className: "step__head" },
        h("span", { className: "step__num" }, `${i + 1}.`),
        h("span", { className: "step__title" }, st.title || ACTIONS[st.action] || "步驟"),
        h("span", { className: "step__status", "data-status": st.status }, STEP_STATUS[st.status] || "")),
      h("div", { className: "step__meta" },
        h("span", { className: "step__sys" }, h(SystemIcon, { system: st.system, size: 12 })),
        h("span", null, `${ACTIONS[st.action] || "動作"} · ${MODES[st.mode] || "自動"}`),
        h(StepBadges, { badges: st.badges }),
        canRerun && st.action !== "loop" ? h(Btn, {
          size: "small", variant: st.status === "failed" ? "secondary" : "ghost", icon: "rerun", className: "step__rerun",
          disabled: sending === errorMessage.id,
          "aria-label": `重跑到第 ${i + 1} 步：${st.title}`,
          onClick: () => sendAnswer({ message: errorMessage.id, option: "rerun_to", values: { step: st.id } }),
        }, "重跑到這一步") : null)))));
}
