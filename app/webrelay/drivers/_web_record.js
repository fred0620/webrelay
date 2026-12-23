// 錄製使用者在網頁上的操作（錄製、「指給我看」）。
// WebDriver 用 add_init_script 注入，只在這次 browser context 有效，不是網站自己的腳本，
// 所以網站的 CSP 再嚴格也能用。前面由 WebDriver 接上 _web_scan.js，名稱是 __webrelayScan。
// 回報經 expose_binding 的 window.__webrelayReport；驅動沒在等的時候，回報直接被丟掉。
// 不回報密碼欄位的內容，一般打字也不回報（只回報 Enter、Esc、F1–F12 與 Ctrl／Alt 組合鍵）。
if (window.__webrelayRecordInstalled) return;
window.__webrelayRecordInstalled = true;

const send = (payload) => {
  try {
    const fn = window.__webrelayReport;
    if (typeof fn === "function") Promise.resolve(fn(payload)).catch(() => {});
  } catch (e) { /* 回報失敗不影響網站本身 */ }
};

const mark = (target) => {
  const token = Math.random().toString(36).slice(2, 12);
  const info = __webrelayScan({ mode: "describe", target, token, exact: !!window.__webrelayExact });
  const list = window.__webrelayList;
  const relative = list && __webrelayScan({ mode: "recordPath", target, ref: list[0], wide: list[1], set: list[2] });
  return info ? { token, relative, item: info.item, metrics: info.metrics, url: location.href } : null;
};

// 指元素（point）時攔下點擊：在 capture 階段 preventDefault＋stopImmediatePropagation，頁面不會換頁，
// 之後由工具自己點一次（試做）。手動錄製時不攔。驅動用 window.__webrelayIntercept 切換。
const blockIfPointing = (event) => {
  if (window.__webrelayWatching === false || !window.__webrelayIntercept) return false;
  event.preventDefault();
  event.stopImmediatePropagation();
  return true;
};
for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "dblclick", "auxclick", "submit"]) {
  window.addEventListener(type, (event) => { blockIfPointing(event); }, true);
}

window.addEventListener("click", (event) => {
  if (window.__webrelayWatching === false || event.target?.type === "password") return;
  const intercepted = blockIfPointing(event);
  const info = mark(event.target);
  if (info) send({ kind: "click", intercepted, ...info });
}, true);

document.addEventListener("change", (event) => {
  if (window.__webrelayWatching === false || event.target?.type === "password") return;
  const info = mark(event.target);
  if (info) send({ kind: "input", value: info.item.value, ...info });
}, true);

const keyName = (event) => {
  const k = event.key || "";
  const special = /^(F([1-9]|1[0-2])|Enter|Escape)$/.test(k);
  const combo = (event.ctrlKey || event.altKey || event.metaKey) && k.length === 1;
  if (!special && !combo) return null;
  const parts = [];
  if (event.ctrlKey) parts.push("Ctrl");
  if (event.altKey) parts.push("Alt");
  if (event.shiftKey && combo) parts.push("Shift");
  if (event.metaKey) parts.push("Meta");
  parts.push(k.length === 1 ? k.toUpperCase() : k);
  return parts.join("+");
};

document.addEventListener("keydown", (event) => {
  if (window.__webrelayWatching === false || event.target?.type === "password") return;
  const name = keyName(event);
  if (!name) return;
  const info = mark(event.target);
  send({ kind: "key", value: name, ...(info || {}) });
}, true);
