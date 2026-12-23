// 對話：用 Stageshow 的 Thread（chat 樣式）＋Bubble。引擎說的話在左、使用者的回答在右。
// check 顯示規則與實際值；error 顯示截圖縮圖（點開看大圖）；done 列出產出檔案與「開啟資料夾」。

import { h, S, useState, useEffect, useRef } from "../h.js";
import { clock, ROW_STATUS } from "../format.js";
import { openDownload, openOutput } from "../api.js";
import { Btn, Badge, MiniTable } from "./ui.js";
import { Icon } from "./icon.js";
import { CardMessage, CardBrief } from "./cards.js";

const GAP_MS = 5 * 60 * 1000;

export function MessageList({ messages, pendingId, liveId }) {
  const items = [];
  let lastAt = null;
  for (const m of messages) {
    if (m.payload && m.payload.replaced && m.id !== pendingId) continue;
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
    case "card": return compact ? h(CardBrief, { message: m }) : h(CardMessage, { message: m, pending });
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
    default: {
      const shot = m.payload && m.payload.screenshot;
      if (shot) {
        return h("div", { className: "msg-stack" },
          h("span", { className: "msg-text" }, m.text),
          h(ShotWithBox, { src: shot, box: m.payload.box, label: "點選前的畫面" }));
      }
      return h("span", { className: "msg-text" }, m.text);
    }
  }
}

function boxPercentStyle(box, natural) {
  if (!natural || !natural.w || !natural.h || !Array.isArray(box) || box.length !== 4) return null;
  const [x, y, w, h] = box;
  if (w <= 0 || h <= 0) return null;
  return {
    left: `${(x / natural.w) * 100}%`,
    top: `${(y / natural.h) * 100}%`,
    width: `${(w / natural.w) * 100}%`,
    height: `${(h / natural.h) * 100}%`,
  };
}

function ShotWithBox({ src, box, label = "點選前的畫面" }) {
  const [open, setOpen] = useState(false);
  const [natural, setNatural] = useState(null);
  const style = boxPercentStyle(box, natural);
  return h("div", { className: "msg-shot" },
    h("button", {
      type: "button", className: "shot-thumb shot-thumb--boxed", onClick: () => setOpen(true),
      "aria-label": `放大${label}`,
    },
      h("span", { className: "shot-frame" },
        h("img", {
          src, alt: label,
          onLoad: (event) => setNatural({ w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight }),
        }),
        style ? h("span", { className: "shot-box", style, "aria-hidden": true }) : null),
      h("span", { className: "shot-thumb__hint" }, "點一下看大圖")),
    open ? h(Lightbox, { src, box, label, onClose: () => setOpen(false) }) : null);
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

function Lightbox({ src, box, label = "出錯當下的畫面", onClose }) {
  const closeRef = useRef(null);
  const [natural, setNatural] = useState(null);
  const style = boxPercentStyle(box, natural);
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
  return h("div", { className: "lightbox", role: "dialog", "aria-modal": true, "aria-label": label, onClick: onClose },
    h("div", { className: "lightbox__frame", onClick: (event) => event.stopPropagation() },
      h("img", {
        src, alt: label,
        onLoad: (event) => setNatural({ w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight }),
      }),
      style ? h("span", { className: "shot-box", style, "aria-hidden": true }) : null),
    h("button", { type: "button", ref: closeRef, className: "lightbox__close", onClick: onClose, "aria-label": "關閉大圖" },
      h(Icon, { name: "close", size: 14 })));
}

export function Download({ file, compact }) {
  const [error, setError] = useState("");
  const open = (folder) => openDownload(file.id, folder).catch(err => setError(err.message));
  return h("div", { className: "download", role: "status" },
    h("div", { className: "download__info" },
      h("div", { className: "download__name", title: file.name }, "已下載：" + file.name),
      file.manual && !compact ? h("small", null, "你自己下載的") : null),
    file.can_open ? h(Btn, { size: "small", onClick: () => open(false) }, "開啟檔案") : null,
    h(Btn, { size: "small", onClick: () => open(true) }, "開啟資料夾"),
    error ? h("span", { role: "alert" }, error) : null);
}

function DoneBody({ message }) {
  const files = message.payload?.files || [];
  const outputs = (message.payload?.outputs || []).filter(name => !files.some(f => f.name === name));
  const rows = (message.payload && Array.isArray(message.payload.rows)) ? message.payload.rows : [];
  const showRows = rows.length > 1 || rows.some((r) => r.status && r.status !== "done");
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
    showRows ? h("ul", { className: "row-results", "aria-label": "各列執行結果" }, rows.map((r, i) => {
      const [label, tone] = ROW_STATUS[r.status] || ["完成", "success"];
      return h("li", { key: r.row ?? i, className: "row-result" },
        h("span", { className: "row-result__label" }, `第 ${r.row ?? i + 1} 筆`),
        h(Badge, { tone }, label));
    })) : null,
    files.map(file => h(Download, { key: file.id, file })),
    outputs.length ? h("ul", { className: "file-list", "aria-label": "產出的檔案" }, outputs.map((name) =>
      h("li", { key: name, className: "file" }, h(Icon, { name: "file", size: 13 }), h("span", { className: "file__name" }, name)))) : null,
    outputs.length ? h("div", { className: "msg-card__actions" },
      h(Btn, { size: "small", icon: "folder", onClick: open }, "開啟資料夾")) : null,
    error ? h("p", { className: "field-msg", "data-tone": "danger", role: "alert" }, error) : null);
}
