// 共用：呼叫本機 API、提示訊息、與本機程式保持連線（頁面全部關閉後程式自動結束）。
export const $ = (selector, root = document) => root.querySelector(selector);

export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "style" && typeof value === "object") Object.assign(node.style, value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function toast(message, bad = false) {
  let node = $("#toast");
  if (!node) {
    node = h("div", { id: "toast", class: "toast", role: "alert" });
    document.body.append(node);
  }
  node.textContent = message;
  node.classList.toggle("bad", bad);
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 5000);
}

export async function api(path, options = {}) {
  const init = { ...options, headers: { "Content-Type": "application/json", ...(options.headers || {}) } };
  if (init.body && typeof init.body !== "string") init.body = JSON.stringify(init.body);
  const response = await fetch(path, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "請求失敗");
  return data;
}

/* ---------- 與本機程式的連線 ---------- */
const clientId = window.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`.replace(/\./g, "");
let heartbeatFailures = 0;
let liveSource = null;

async function heartbeat() {
  try {
    const response = await fetch(`/api/heartbeat?client=${encodeURIComponent(clientId)}`, { method: "POST" });
    if (!response.ok) throw new Error();
    heartbeatFailures = 0;
  } catch (_error) {
    heartbeatFailures += 1;
    if (heartbeatFailures === 2) toast("工具已經關閉。請重新執行 run.bat，再重新整理這個頁面。", true);
  }
}

function openLive() {
  if (!window.EventSource || liveSource) return;
  liveSource = new EventSource(`/api/live?client=${encodeURIComponent(clientId)}`);
}

export function keepAlive() {
  openLive();
  heartbeat();
  setInterval(heartbeat, 15000);
  window.addEventListener("pagehide", () => {
    liveSource?.close();
    liveSource = null;
    navigator.sendBeacon(`/api/bye?client=${encodeURIComponent(clientId)}`);
  });
  window.addEventListener("pageshow", (event) => { if (event.persisted) { openLive(); heartbeat(); } });
}

/* 開啟引導層。桌面外殼（pywebview）會攔截成置頂的側邊欄／覆蓋視窗；在瀏覽器裡開新視窗。 */
export function openRelay(sessionId, mode = "sidebar") {
  const url = `/relay?session=${encodeURIComponent(sessionId)}&mode=${mode}`;
  if (window.pywebview?.api?.open_relay) {
    window.pywebview.api.open_relay(url, mode);
    return;
  }
  const opened = window.open(url, `relay-${sessionId}`, "width=1360,height=860");
  if (!opened) location.href = url;
}

export const systemTag = (system) => h("span", { class: `tag ${system === "SAP" ? "sap" : "web"}` }, system || "未定");

export function stepMeta(step) {
  const human = step.mode === "manual" || step.action === "final";
  return {
    human,
    modeLabel: human ? "人" : step.mode === "confirm" ? "要確認" : "自動",
    modeClass: human || step.mode === "confirm" ? "human" : "auto",
    actionLabel: { open: "開啟", input: "輸入", click: "點擊", read: "讀值", check: "檢查點", manual: "手動", final: "由人按", export: "匯出" }[step.action] || step.action,
  };
}
