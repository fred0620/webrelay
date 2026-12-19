// 首頁（沒有進行中的 session）：依分組顯示流程清單與搜尋，支援草稿／舊版／損毀提示。
// 「建立新流程」展開「網頁抓資料」（v0.5.0 新流程）與「其他（舊版）」（0.3 流程）。

import { h, useState, useEffect } from "../h.js";
import { flows as flowsApi, flows2, openOutput, session } from "../api.js";
import { SYSTEMS, LAST_RUN, when } from "../format.js";
import { Btn, Badge, Notice, TextField } from "./ui.js";
import { BrowserPanel } from "./browser.js";
import { SystemIcon } from "./icon.js";

export function HomePanel({ onRun, onEdit, onCollect }) {
  const [list, setList] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteId, setDeleteId] = useState(null);
  const [menuId, setMenuId] = useState(null);
  const [expandedBroken, setExpandedBroken] = useState({});
  const [shareNote, setShareNote] = useState("");

  useEffect(() => {
    let alive = true;
    flowsApi.list().then((items) => { if (alive) setList(Array.isArray(items) ? items : []); })
      .catch((err) => { if (alive) { setError(err.message); setList([]); } });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!createOpen && !menuId && !deleteId) return undefined;
    const onKey = (e) => {
      if (e.key === "Escape") {
        setCreateOpen(false);
        setMenuId(null);
        setDeleteId(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [createOpen, menuId, deleteId]);

  const buildLegacy = async (flowId) => {
    setBusy(true);
    setError("");
    setCreateOpen(false);
    try {
      await session.build(flowId);
    } catch (err) {
      setError(err.status === 409 ? "已經有進行中的工作，請先把它完成或停止。" : err.message);
    } finally {
      setBusy(false);
    }
  };

  const shareFlow = async (flow) => {
    setMenuId(null);
    setError("");
    try {
      const info = await flows2.share(flow.id, true);
      const fixedCount = Array.isArray(info.fixed_values) ? info.fixed_values.length : 0;
      const fixedNote = fixedCount > 0 ? `，含 ${fixedCount} 個條件固定值` : "";
      setShareNote(`「${flow.name}」可分享：包含 ${(info.files || []).join("、")}${info.start_url ? `，起點 ${info.start_url}` : ""}${fixedNote}（不含執行歷史與登入資料）。`);
    } catch (err) {
      setError(err.message);
    }
  };

  const deleteFlow = async (flow) => {
    setMenuId(null);
    setError("");
    try {
      setBusy(true);
      await flows2.del(flow.id);
      setList((prev) => (prev || []).filter((item) => item.id !== flow.id));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      setDeleteId(null);
    }
  };

  const q = query.trim().toLowerCase();
  const filtered = (list || []).filter((f) => {
    if (!q) return true;
    return `${f.group || ""} ${f.name || ""} ${f.description || ""}`.toLowerCase().includes(q);
  });

  // 依分組整理；未分組放在最前面
  const groups = [];
  const byName = new Map();
  for (const flow of filtered) {
    const key = flow.group || "";
    if (!byName.has(key)) {
      const bucket = { key, label: key || "常用流程", items: [] };
      byName.set(key, bucket);
      groups.push(bucket);
    }
    byName.get(key).items.push(flow);
  }
  groups.sort((a, b) => {
    if (a.key === b.key) return 0;
    if (!a.key) return -1;
    if (!b.key) return 1;
    return a.key.localeCompare(b.key, "zh-Hant");
  });

  return h("div", { className: "home" },
    h("div", { className: "home__top" },
      h("div", null,
        h("h2", { className: "home__title" }, "流程"),
        h("p", { className: "home__sub" }, list && list.length ? `${list.length} 個流程，存在這台電腦` : "存在這台電腦")),
      h(Btn, {
        variant: "primary", icon: "plus", disabled: busy,
        "aria-expanded": createOpen,
        onClick: () => setCreateOpen((open) => !open),
      }, "建立新流程")),

    createOpen ? h("div", { className: "create-menu", role: "region", "aria-label": "選擇流程類型" },
      h("button", {
        type: "button", className: "create-menu__item",
        onClick: () => { setCreateOpen(false); onCollect?.(); },
      },
      h("span", { className: "create-menu__title" }, "網頁抓資料"),
      h("span", { className: "create-menu__desc" }, "批次下載檔案、抓欄位彙整成 Excel（新版）")),
      h("button", {
        type: "button", className: "create-menu__item",
        onClick: () => buildLegacy(null),
      },
      h("span", { className: "create-menu__title" }, "其他（舊版）"),
      h("span", { className: "create-menu__desc" }, "SAP、填寫表單與原本的逐步對話流程"))) : null,

    h(BrowserPanel),
    list && list.length > 0 ? h(TextField, {
      id: "flow-search", ariaLabel: "搜尋流程", value: query,
      placeholder: "搜尋流程…", onChange: setQuery,
    }) : null,
    shareNote ? h(Notice, { tone: "neutral" }, shareNote) : null,
    error ? h(Notice, null, error) : null,

    list == null ? h("p", { className: "empty__text" }, "讀取流程…")
      : groups.length ? h("div", { className: "flow-groups" },
        groups.map((grp) => h("section", { key: grp.key || "__root", className: "flow-group", "aria-label": grp.label },
          groups.length > 1 || grp.key ? h("h3", { className: "flow-group__title" }, grp.label) : null,
          h("ul", { className: "flow-list", "aria-label": grp.key ? `${grp.label}流程清單` : "流程清單" },
            grp.items.map((flow) => h(FlowRow, {
              key: flow.id, flow, busy,
              menuOpen: menuId === flow.id,
              onToggleMenu: () => { setDeleteId(null); setMenuId(menuId === flow.id ? null : flow.id); },
              brokenOpen: !!expandedBroken[flow.id],
              onToggleBroken: () => setExpandedBroken((prev) => ({ ...prev, [flow.id]: !prev[flow.id] })),
              onRun: () => (flow.kind === "collect" ? onCollect?.() : onRun(flow)),
              onEdit: () => (flow.kind === "collect" ? onCollect?.() : (onEdit ? onEdit(flow) : buildLegacy(flow.id))),
              onShare: () => shareFlow(flow),
              onOpenFolder: () => {
                setMenuId(null);
                setError("");
                const opening = flow.kind === "collect" ? flows2.openOutput(flow.id) : openOutput();
                opening.catch((err) => setError(err.message));
              },
              confirming: deleteId === flow.id,
              onRequestDelete: () => { setMenuId(null); setDeleteId(flow.id); },
              onCancel: () => setDeleteId(null),
              onDelete: () => deleteFlow(flow),
            }))))))
        : h("div", { className: "empty" },
          h("p", { className: "empty__title" }, query ? "找不到符合的流程" : "還沒有流程"),
          h("p", { className: "empty__text" }, query ? "換個關鍵字試試，或清空搜尋欄。" : "按「建立新流程」，我會一步一步問你要做什麼。")));
}

function FlowRow({ flow, busy, menuOpen, onToggleMenu, brokenOpen, onToggleBroken, onRun, onEdit, onShare, onOpenFolder,
                   confirming, onRequestDelete, onCancel, onDelete }) {
  if (confirming) {
    return h("li", { className: "flow" },
      h("div", { className: "flow__confirm", role: "group", "aria-label": "確認刪除流程" },
        h("p", null, `要刪除「${flow.name}」嗎？`),
        h("p", { className: "flow__sub" }, "流程會移到回收區，已產出的檔案會保留。"),
        h("div", { className: "flow__confirm-actions" },
          h(Btn, { size: "small", disabled: busy, onClick: onCancel, autoFocus: true }, "取消"),
          h(Btn, { size: "small", disabled: busy, variant: "danger", onClick: onDelete }, "確認刪除"))));
  }
  const last = flow.last_run;
  const [label, tone] = last ? LAST_RUN[last.status] || ["執行過", "neutral"] : [null, null];
  const legacy = flow.kind === "legacy" || (!flow.kind && flow.id !== undefined);
  const parts = [SYSTEMS[flow.system] || "網頁"];
  if (!flow.broken) parts.push(`${flow.steps || 0} 步`);
  if (flow.updated_by) parts.push(`${flow.updated_by} 修改`);
  return h("li", { className: "flow" },
    h("span", { className: "flow__icon", "aria-hidden": true }, h(SystemIcon, { system: flow.system, size: 15 })),
    h("div", { className: "flow__body" },
      h("div", { className: "flow__name-row" },
        h("span", { className: "flow__name" }, flow.name),
        flow.draft ? h(Badge, { tone: "neutral" }, "草稿")
          : flow.has_draft ? h(Badge, { tone: "warning" }, "有未完成的修改") : null,
        legacy ? h(Badge, { tone: "neutral" }, "舊版") : null),
      flow.broken
        ? h("div", { className: "flow__broken" },
          h("button", { type: "button", className: "flow__broken-btn", "aria-expanded": brokenOpen, onClick: onToggleBroken },
            h(Badge, { tone: "danger", dot: true }, flow.error || "這個流程檔有問題"),
            h("span", { className: "flow__broken-toggle" }, brokenOpen ? "收合原因" : "查看原因")),
          brokenOpen ? h("ul", { className: "flow__problems" },
            (flow.problems || []).map((p, i) => h("li", { key: i },
              `${p.line ? `第 ${p.line} 行：` : ""}${p.message}`))) : null)
        : h("div", null,
          h("span", { className: "flow__sub" }, parts.join(" · ")),
          h("span", { className: "flow__last" },
            last ? h(Badge, { tone, dot: true }, label) : h("span", { className: "flow__never" }, "還沒執行過"),
            last && last.ended_at ? h("span", { className: "flow__when" }, when(last.ended_at)) : null))),
    h("div", { className: "flow__actions" },
      !flow.broken ? h(Btn, { size: "small", icon: "play", className: "flow__run", disabled: busy, onClick: onRun, "aria-label": `執行「${flow.name}」` }, "執行") : null,
      h(Btn, { size: "small", variant: "ghost", disabled: busy, onClick: onEdit, "aria-label": `修改「${flow.name}」` }, "修改"),
      h(Btn, { size: "small", variant: "ghost", icon: "more", label: `「${flow.name}」的更多操作`, "aria-expanded": menuOpen, onClick: onToggleMenu }),
      menuOpen ? h("div", { className: "row-menu", role: "menu" },
        !legacy && !flow.broken ? h("button", { type: "button", role: "menuitem", className: "row-menu__item", onClick: onShare }, "分享") : null,
        h("button", { type: "button", role: "menuitem", className: "row-menu__item", onClick: onOpenFolder }, "開啟資料夾"),
        !legacy ? h("button", { type: "button", role: "menuitem", className: "row-menu__item row-menu__item--danger", onClick: onRequestDelete }, "刪除") : null) : null));
}
