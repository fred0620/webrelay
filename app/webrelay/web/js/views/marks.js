// 覆蓋模式的標記層（?view=marks）：全螢幕、背景完全透明、不接收滑鼠。依 marks 事件畫：
// box（accent 外框＋柔光、圓角、框上方的標籤）、cursor（Stageshow 的 Cursor，從上一個位置平滑移過去）、label；
// toast 事件用 Stageshow 的 Toast 顯示在螢幕下方置中。
// 座標：驅動給螢幕實體像素，用 /api/shell 的 scale 與 screen 換算：css = (px - screen.x) / scale。

import { h, S, useState, useEffect, useRef } from "../h.js";
import { useStore } from "../store.js";
import { shell as shellApi } from "../api.js";

const TOAST_MS = 2600;

export function MarksView() {
  const s = useStore();
  const [geo, setGeo] = useState({ scale: 1, x: 0, y: 0 });
  useEffect(() => {
    shellApi().then((info) => {
      const screen = Array.isArray(info && info.screen) ? info.screen : [0, 0];
      const scale = Number(info && info.scale) > 0 ? Number(info.scale) : 1;
      setGeo({ scale, x: Number(screen[0]) || 0, y: Number(screen[1]) || 0 });
    }).catch(() => {});
  }, []);
  const toCss = (box) => {
    const [x, y, w = 0, hgt = 0] = box;
    return { left: (x - geo.x) / geo.scale, top: (y - geo.y) / geo.scale, width: w / geo.scale, height: hgt / geo.scale };
  };
  const marks = s.ended ? [] : s.marks.filter((m) => Array.isArray(m.box));
  const cursor = marks.find((m) => m.kind === "cursor");
  return h("div", { className: "marks", "aria-hidden": true },
    marks.filter((m) => m.kind !== "cursor").map((m) => (m.kind === "label"
      ? h(LabelMark, { key: m.id, mark: m, rect: toCss(m.box) })
      : h(BoxMark, { key: m.id, mark: m, rect: toCss(m.box) }))),
    cursor ? h(MovingCursor, { at: toCss(cursor.box) }) : null,
    h(ScreenToast, { toast: s.toast }));
}

function BoxMark({ mark, rect }) {
  return h("div", { className: "mark-box", "data-tone": mark.tone || "accent", "data-mark": mark.id, style: rect },
    mark.text ? h("span", { className: "mark-box__label" }, mark.text) : null);
}

function LabelMark({ mark, rect }) {
  return h("div", { className: "mark-label", "data-tone": mark.tone || "accent", "data-mark": mark.id, style: { left: rect.left, top: rect.top } }, mark.text);
}

const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/**
 * 游標：形狀是 Stageshow 的 Cursor（pointer），移動照 Stageshow Stage 的 move：
 * 時間 260＋距離×0.9 ms（夾在 300–650）、easeInOutCubic、路徑稍微往側邊彎（最多 24px）。
 */
function MovingCursor({ at }) {
  const ref = useRef(null);
  const pos = useRef(null);
  const frame = useRef(0);
  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    const target = { x: at.left + at.width / 2, y: at.top + at.height / 2 };
    const place = (p) => {
      node.style.transform = `translate(${p.x}px, ${p.y}px)`;
      pos.current = p;
    };
    const from = pos.current;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!from || reduce) { place(target); return undefined; }
    const dist = Math.hypot(target.x - from.x, target.y - from.y);
    if (dist < 0.5) return undefined;
    const duration = clamp(260 + dist * 0.9, 300, 650);
    const arc = Math.min(dist * 0.08, 24);
    const nx = -(target.y - from.y) / dist;
    const ny = (target.x - from.x) / dist;
    const t0 = performance.now();
    cancelAnimationFrame(frame.current);
    const tick = (now) => {
      const t = Math.min(1, (now - t0) / duration);
      const e = ease(t);
      const bend = Math.sin(Math.PI * e) * arc;
      place({ x: from.x + (target.x - from.x) * e + nx * bend, y: from.y + (target.y - from.y) * e + ny * bend });
      if (t < 1) frame.current = requestAnimationFrame(tick);
      else node.setAttribute("data-at", `${Math.round(target.x)},${Math.round(target.y)}`);
    };
    frame.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame.current);
  }, [at.left, at.top, at.width, at.height]);
  return h("div", { className: "mark-cursor", ref }, h(S.Cursor, { kind: "pointer" }));
}

/** 螢幕下方置中的 Toast：同一個元素保持掛著，用 show 淡入淡出（Stageshow 的做法）。 */
export function ScreenToast({ toast, className }) {
  const [shown, setShown] = useState(null);
  useEffect(() => {
    if (!toast) return undefined;
    setShown({ ...toast, on: true });
    const timer = setTimeout(() => setShown((prev) => (prev ? { ...prev, on: false } : prev)), TOAST_MS);
    return () => clearTimeout(timer);
  }, [toast && toast.seq]);
  return h("div", { className: className || "screen-toast" },
    h(S.Toast, { show: !!(shown && shown.on), "data-tone": shown ? shown.tone : undefined, icon: shown && shown.tone === "success" ? h(S.Icon, { name: "check", size: 13, stroke: 2 }) : undefined },
      shown ? shown.text : ""));
}
