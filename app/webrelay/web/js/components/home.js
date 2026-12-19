// 首頁（沒有進行中的 session）：流程清單。每列有名稱、系統、步驟數、上次執行狀態與時間、最後修改人，
// 以及「執行」「修改」；上方「建立新流程」。

import { h, useState, useEffect } from "../h.js";
import { flows as flowsApi, session } from "../api.js";
import { SYSTEMS, LAST_RUN, when } from "../format.js";
import { Btn, Badge, Notice } from "./ui.js";
import { BrowserPanel } from "./browser.js";
import { SystemIcon } from "./icon.js";

export function HomePanel({ onRun, onEdit }) {
  const [list, setList] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    flowsApi.list().then((items) => { if (alive) setList(Array.isArray(items) ? items : []); })
      .catch((err) => { if (alive) { setError(err.message); setList([]); } });
    return () => { alive = false; };
  }, []);

  const build = async (flowId) => {
    setBusy(true);
    setError("");
    try {
      await session.build(flowId);
    } catch (err) {
      setError(err.status === 409 ? "已經有進行中的工作，請先把它完成或停止。" : err.message);
    } finally {
      setBusy(false);
    }
  };

  return h("div", { className: "home" },
    h("div", { className: "home__top" },
      h("div", null,
        h("h2", { className: "home__title" }, "流程"),
        h("p", { className: "home__sub" }, list && list.length ? `${list.length} 個流程，存在這台電腦` : "存在這台電腦")),
      h(Btn, { variant: "primary", icon: "plus", disabled: busy, onClick: () => build(null) }, "建立新流程")),
    h(BrowserPanel),
    error ? h(Notice, null, error) : null,
    list == null ? h("p", { className: "empty__text" }, "讀取流程…")
      : list.length ? h("ul", { className: "flow-list", "aria-label": "流程清單" }, list.map((flow) =>
        h(FlowRow, { key: flow.id, flow, busy, onRun: () => onRun(flow), onEdit: () => (onEdit ? onEdit(flow) : build(flow.id)) })))
        : h("div", { className: "empty" },
          h("p", { className: "empty__title" }, "還沒有流程"),
          h("p", { className: "empty__text" }, "按「建立新流程」，我會一步一步問你要做什麼。")));
}

function FlowRow({ flow, busy, onRun, onEdit }) {
  const last = flow.last_run;
  const [label, tone] = last ? LAST_RUN[last.status] || ["執行過", "neutral"] : [null, null];
  const parts = [SYSTEMS[flow.system] || "網頁", `${flow.steps || 0} 步`];
  if (flow.updated_by) parts.push(`${flow.updated_by} 修改`);
  return h("li", { className: "flow" },
    h("span", { className: "flow__icon", "aria-hidden": true }, h(SystemIcon, { system: flow.system, size: 15 })),
    h("div", { className: "flow__body" },
      h("span", { className: "flow__name" }, flow.name),
      h("span", { className: "flow__sub" }, parts.join(" · ")),
      h("span", { className: "flow__last" },
        last ? h(Badge, { tone, dot: true }, label) : h("span", { className: "flow__never" }, "還沒執行過"),
        last && last.ended_at ? h("span", { className: "flow__when" }, when(last.ended_at)) : null)),
    h("div", { className: "flow__actions" },
      h(Btn, { size: "small", icon: "play", disabled: busy, onClick: onRun, "aria-label": `執行「${flow.name}」` }, "執行"),
      h(Btn, { size: "small", variant: "ghost", disabled: busy, onClick: onEdit, "aria-label": `修改「${flow.name}」` }, "修改")));
}
