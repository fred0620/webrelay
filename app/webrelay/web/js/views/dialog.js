// 覆蓋模式的浮動對話框（?view=dialog，視窗 420×220，自動執行中縮成 340×44 一條）：流程名、進度（第 n／N 步、第 r／R 列、Meter）、
// 最後一則訊息與回答區、停止、「展開成側邊欄」。沒有外殼的瀏覽器裡，側邊欄用同一個 DialogPanel 當浮動卡片。

import { h, S } from "../h.js";
import { useStore, pendingMessage, lastRelayMessage, progress } from "../store.js";
import { sessionBadge } from "../format.js";
import { session as sessionApi } from "../api.js";
import { Btn, Badge } from "../components/ui.js";
import { Download, MessageBody } from "../components/message.js";
import { AnswerArea } from "../components/answer.js";

export function DialogView() {
  const s = useStore();
  return h("main", { className: "dialog-page" }, h(DialogPanel, { s, live: true, bar: true }));
}

/** 自動執行中只留一條，不擋畫面；需要使用者回答時外殼把視窗放大，換成完整的 DialogPanel。 */
function DialogBar({ st, p, file }) {
  if (file) return h("div", { className: "dialog dialog--bar dialog--download" },
    h(Download, { file, compact: true }),
    h(Btn, { size: "small", label: "停止", icon: "stop", onClick: () => sessionApi.stop().catch(() => {}) }));
  const where = [p.step && p.total ? `第 ${p.step}／${p.total} 步` : "", p.rows ? `第 ${p.row || 1}／${p.rows} 列` : ""].filter(Boolean).join(" · ");
  return h("div", { className: "dialog dialog--bar", "data-status": st.status },
    h("span", { className: "dialog__name", title: st.flow_name || "" }, st.flow_name || "流程"),
    h("span", { className: "dialog__steps", role: "status" }, where || "準備中…"),
    h("div", { className: "dialog__tools" },
      h(ExpandButton),
      h(Btn, { size: "small", icon: "stop", onClick: () => sessionApi.stop().catch(() => {}), "aria-label": "停止（連按兩下 Esc 也可以）" }, "停止")));
}

/** live：是否負責 aria-live（同一頁只放一個）。bar：自動執行中縮成一條（只有浮動視窗用）。 */
export function DialogPanel({ s, live, note, bar }) {
  const st = s.session;
  if (!st) {
    return h("div", { className: "dialog" },
      h("div", { className: "dialog__head" },
        h("span", { className: "dialog__name" }, "WebRelay"),
        h("div", { className: "dialog__tools" }, h(ExpandButton))),
      h("p", { className: "dialog__msg dialog__msg--idle" }, s.connected ? "目前沒有進行中的工作。" : "正在連線到工具…"));
  }
  const badge = sessionBadge(st);
  const pending = pendingMessage(s);
  const last = pending || lastRelayMessage(s);
  const p = progress(s);
  if (bar && !pending && !s.ended) return h(DialogBar, { st, p, file: s.download });
  const parts = [];
  if (p.step && p.total) parts.push(`第 ${p.step}／${p.total} 步`);
  if (p.rows) parts.push(`第 ${p.row || 1}／${p.rows} 列`);
  return h("div", { className: "dialog", "data-status": st.status },
    h("div", { className: "dialog__head" },
      h("span", { className: "dialog__name", title: st.flow_name || "" }, st.flow_name || (st.kind === "build" ? "建立新流程" : "流程")),
      badge ? h(Badge, { tone: badge[1], dot: true }, badge[0]) : null,
      h("div", { className: "dialog__tools" },
        h(ExpandButton),
        s.ended ? null : h(Btn, { size: "small", icon: "stop", onClick: () => sessionApi.stop().catch(() => {}), "aria-label": "停止（連按兩下 Esc 也可以）" }, "停止"))),
    parts.length ? h("div", { className: "dialog__progress" },
      h("span", { className: "dialog__steps" }, parts.join(" · ")),
      h(S.Meter, { value: p.fraction, tone: st.status === "failed" ? "danger" : st.status === "done" ? "success" : "accent", className: "dialog__meter", role: "progressbar", "aria-label": "進度", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": Math.round(p.fraction * 100) })) : null,
    s.download && !s.ended ? h(Download, { file: s.download }) : null,
    note ? h("p", { className: "dialog__note" }, note) : null,
    h("div", { className: "dialog__msg", "aria-live": live ? "polite" : undefined },
      last ? h(MessageBody, { message: last, pending: !!pending && last.id === pending.id, live: st.status === "running", compact: true }) : h("span", { className: "msg-text" }, "準備中…")),
    h(AnswerArea, { message: pending, sending: s.sending, compact: true }));
}

function ExpandButton() {
  return h(Btn, {
    variant: "ghost", size: "small", icon: "sidebar", label: "展開成側邊欄",
    onClick: () => sessionApi.view("sidebar").catch(() => {}),
  });
}
