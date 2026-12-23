// 圖示：優先用 Stageshow 的 Icon（lucide 線條、同一粗細）；它沒有的幾個（停止、資料夾、視窗、側邊欄、展開、
// 覆蓋、重跑）用同樣 24 單位、1.5 線寬的路徑自己畫，外觀一致。

import { h, S } from "../h.js";

const STAGESHOW = new Set([
  "check", "plus", "close", "chevron-right", "chevron-down", "search", "globe", "external", "clock", "archive",
  "trash", "more", "arrow", "file", "user", "bell", "card", "bolt", "lock", "play", "pause", "home", "gear", "grip",
]);

const OWN = {
  stop: [["rect", { x: 6, y: 6, width: 12, height: 12, rx: 2 }]],
  folder: [["path", { d: "M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h9A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z" }]],
  window: [["rect", { x: 3, y: 4, width: 18, height: 16, rx: 2 }], ["path", { d: "M3 9h18" }], ["path", { d: "M7 6.5h.01M10 6.5h.01" }]],
  sidebar: [["rect", { x: 3, y: 4, width: 18, height: 16, rx: 2 }], ["path", { d: "M15 4v16" }]],
  overlay: [["rect", { x: 3, y: 4, width: 18, height: 16, rx: 2 }], ["rect", { x: 7, y: 7, width: 10, height: 5, rx: 1 }]],
  expand: [["path", { d: "M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" }]],
  collapse: [["path", { d: "M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7" }]],
  rerun: [["path", { d: "M3 12a9 9 0 1 0 3-6.7L3 8" }], ["path", { d: "M3 3v5h5" }]],
  "arrow-up": [["path", { d: "M12 19V5M6 11l6-6 6 6" }]],
  "arrow-down": [["path", { d: "M12 5v14M6 13l6 6 6-6" }]],
  download: [["path", { d: "M12 4v11M7 11l5 5 5-5M5 20h14" }]],
  table: [["rect", { x: 3, y: 5, width: 18, height: 14, rx: 2 }], ["path", { d: "M3 10h18M9 10v9" }]],
  text: [["path", { d: "M5 6h14M5 12h14M5 18h8" }]],
  branch: [["path", { d: "M6 4v16M6 9h7a4 4 0 0 1 4 4v1" }], ["path", { d: "M14 12l3 3 3-3" }]],
  rules: [["path", { d: "M9 8l-4 4 4 4M15 8l4 4-4 4" }]],
  cursor: [["path", { d: "M4 4l7 17 2.5-7.5L21 11z" }]],
  loop: [["path", { d: "M17 2l4 4-4 4" }], ["path", { d: "M3 11v-1a4 4 0 0 1 4-4h14" }], ["path", { d: "M7 22l-4-4 4-4" }], ["path", { d: "M21 13v1a4 4 0 0 1-4 4H3" }]],
};

/** <Icon name size />：裝飾用，aria-hidden；按鈕的名稱另外給。 */
export function Icon({ name, size = 14, stroke = 1.5, className }) {
  if (STAGESHOW.has(name)) return h(S.Icon, { name, size, stroke, className });
  const parts = OWN[name] || OWN.window;
  return h("svg", {
    className: className ? `ss-icon ${className}` : "ss-icon", width: size, height: size, viewBox: "0 0 24 24",
    fill: "none", stroke: "currentColor", strokeWidth: (stroke * 24) / size, strokeLinecap: "round",
    strokeLinejoin: "round", "aria-hidden": true,
  }, parts.map(([tag, props], i) => h(tag, { key: i, ...props })));
}

/** 系統圖示：網頁是地球，SAP 是應用程式視窗。 */
export function SystemIcon({ system, size = 14 }) {
  return h(Icon, { name: system === "sap" ? "window" : "globe", size });
}
