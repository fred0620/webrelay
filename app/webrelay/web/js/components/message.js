// 對話：用 Stageshow 的 Thread（chat 樣式）＋Bubble。引擎說的話在左、使用者的回答在右。
// check 顯示規則與實際值；error 顯示截圖縮圖（點開看大圖）；done 列出產出檔案與「開啟資料夾」。

import { h, S, useState, useEffect, useRef } from "../h.js";
import { clock } from "../format.js";
import { openOutput } from "../api.js";
import { Btn, MiniTable } from "./ui.js";
import { Icon } from "./icon.js";

const GAP_MS = 5 * 60 * 1000;

export function MessageList({ messages, pendingId, liveId }) {
  const items = [];
  let lastAt = null;
  for (const m of messages) {
    const at = m.at ? new Date(m.at).getTime() : null;
    if (at && (lastAt == null || at - lastAt >= GAP_MS)) {
      items.push(h("div", { key: `t-${m.id}`, className: "chat-time" }, clock(m.at)));
      lastAt = at;
    }
    items.push(h(S.Bubble, { key: m.id, from: m.role === "user" ? "me" : "them", "data-kind": m.kind },
      h(MessageBody, { message: m, pending: m.id === pendingId, live: m.id === liveId })));
  }
  return h(S.Thread, { app: "chat", className: "chat" }, items);
}

/** pending：這則正在等回答；live：這則是最新的進度（顯示轉圈）。 */
export function MessageBody({ message, pending, live, compact }) {
  const m = message;
  if (m.role === "user") return h("span", { className: "msg-text" }, m.text);
  switch (m.kind) {
    case "check": return h(CheckBody, { message: m, compact });
    case "error": return h(ErrorBody, { message: m });
    case "done": return h(DoneBody, { message: m });
    case "progress":
      return h("span", { className: "msg-progress" },
        live ? h(S.Spinner, { size: 12 }) : h("span", { className: "msg-progress__dot", "aria-hidden": true }), h("span", null, m.text));
    case "point":
      return h("div", { className: "msg-stack" },
        h("span", { className: "msg-text" }, m.text),
        pending ? h("span", { className: "msg-point" }, h("span", { className: "pulse", "aria-hidden": true }), "等你在畫面上點選") : null);
    default: return h("span", { className: "msg-text" }, m.text);
  }
}

function CheckBody({ message, compact }) {
  const rules = (message.payload && message.payload.rules) || [];
  const table = message.payload && message.payload.table;
  const allOk = rules.every((r) => r.ok);
  return h("div", { className: "msg-card", "data-tone": allOk ? "success" : "danger" },
    h("div", { className: "msg-card__head" },
      h("span", { className: "msg-card__icon" }, h(Icon, { name: allOk ? "check" : "close", size: 12, stroke: 2 })),
      h("span", { className: "msg-card__title" }, message.text)),
    rules.length ? h("ul", { className: "rule-list" }, rules.map((r, i) => h("li", { key: i, className: "rule", "data-ok": r.ok ? "" : undefined },
      h("span", { className: "rule__mark" }, r.ok ? "通過" : "沒過"),
      h("span", { className: "rule__label" }, r.label || "檢查"),
      r.actual != null ? h("span", { className: "rule__actual" }, `實際 ${r.actual}`) : null))) : null,
    !compact && table && table.columns ? h(MiniTable, { columns: table.columns, rows: table.rows || [], caption: "檢查時讀到的值" }) : null);
}

function ErrorBody({ message }) {
  const [open, setOpen] = useState(false);
  const shot = message.payload && message.payload.screenshot;
  return h("div", { className: "msg-card", "data-tone": "danger" },
    h("div", { className: "msg-card__head" },
      h("span", { className: "msg-card__icon" }, h(Icon, { name: "close", size: 12, stroke: 2 })),
      h("span", { className: "msg-card__title" }, message.text)),
    shot ? h("button", { type: "button", className: "shot-thumb", onClick: () => setOpen(true), "aria-label": "放大出錯當下的畫面" },
      h("img", { src: shot, alt: "出錯當下的畫面" }),
      h("span", { className: "shot-thumb__hint" }, "點一下看大圖")) : null,
    open ? h(Lightbox, { src: shot, onClose: () => setOpen(false) }) : null);
}

function Lightbox({ src, onClose }) {
  const closeRef = useRef(null);
  useEffect(() => {
    const opener = document.activeElement;
    closeRef.current?.focus();
    const onKey = (event) => {
      if (event.key === "Escape") {
        event.preventDefault(); // 不算進「連按兩下 Esc 停止」
        onClose();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      opener?.focus?.();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return h("div", { className: "lightbox", role: "dialog", "aria-modal": true, "aria-label": "出錯當下的畫面", onClick: onClose },
    h("img", { src, alt: "出錯當下的畫面", onClick: (event) => event.stopPropagation() }),
    h("button", { type: "button", ref: closeRef, className: "lightbox__close", onClick: onClose, "aria-label": "關閉大圖" },
      h(Icon, { name: "close", size: 14 })));
}

function DoneBody({ message }) {
  const outputs = (message.payload && message.payload.outputs) || [];
  const [error, setError] = useState("");
  const open = async () => {
    setError("");
    try {
      await openOutput();
    } catch (err) {
      setError(err.message);
    }
  };
  return h("div", { className: "msg-card", "data-tone": "success" },
    h("div", { className: "msg-card__head" },
      h("span", { className: "msg-card__icon" }, h(Icon, { name: "check", size: 12, stroke: 2 })),
      h("span", { className: "msg-card__title" }, message.text)),
    outputs.length ? h("ul", { className: "file-list", "aria-label": "產出的檔案" }, outputs.map((name) =>
      h("li", { key: name, className: "file" }, h(Icon, { name: "file", size: 13 }), h("span", { className: "file__name" }, name)))) : null,
    outputs.length ? h("div", { className: "msg-card__actions" },
      h(Btn, { size: "small", icon: "folder", onClick: open }, "開啟資料夾")) : null,
    error ? h("p", { className: "field-msg", "data-tone": "danger", role: "alert" }, error) : null);
}
