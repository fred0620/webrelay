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
  if (window.__webrelaySteps || window.__webrelayWatching === false || event.target?.type === "password") return;
  const intercepted = blockIfPointing(event);
  const info = mark(event.target);
  if (info) send({ kind: "click", intercepted, ...info });
}, true);

document.addEventListener("change", (event) => {
  if (window.__webrelaySteps || window.__webrelayWatching === false || event.target?.type === "password") return;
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
  if (window.__webrelaySteps || window.__webrelayWatching === false || event.target?.type === "password") return;
  const name = keyName(event);
  if (!name) return;
  const info = mark(event.target);
  send({ kind: "key", value: name, ...(info || {}) });
}, true);

// ---------- 0.5.0「先操作幾步」：window.__webrelaySteps ----------
// 記的是能重做的步驟，不是每個事件：欄位記最後的內容，沒有作用的點擊只算數量，登入那一塊完全不回報。
const TEXTUAL = "input:not([type=button]):not([type=submit]):not([type=reset]):not([type=image]):not([type=checkbox]):not([type=radio])"
  + ":not([type=file]):not([type=hidden]):not([type=password]):not([type=range]):not([type=color]), textarea";
const TOGGLE = "input[type=checkbox], input[type=radio]";
const steps = () => !!window.__webrelaySteps && window.__webrelayWatching !== false;
const shown = (el) => {
  const box = el.isConnected && el.getBoundingClientRect();
  return !!box && box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== "hidden";
};
const fields = new Map();            // 使用者碰過的欄位 → {value: 上次回報的內容, typed: 自己打過字}
let clicked = [];                    // 上次改欄位之後點過的元素，由舊到新
let entered = 0;                     // 剛按了 Enter：瀏覽器會自己替送出鈕補一次點擊，那一次不算
let through = null;                  // 剛點了標籤：它會再替勾選框補一次點擊，那一次不算

// 密碼欄位：現在是，或曾經是（按了「顯示密碼」會變成一般欄位，有些網站還會換一個新的）。
const secrets = new WeakSet();
const secretNames = new Set();
const learnSecrets = () => {
  for (const el of document.querySelectorAll('input[type=password], input[autocomplete="current-password"], input[autocomplete="new-password"]')) {
    if (secrets.has(el)) continue;
    secrets.add(el);
    for (const name of [el.id, el.name]) if (name) secretNames.add(name);
  }
};
const SECRET = /passw|pwd|passcode|密碼|密码|口令|通行碼/i;
const isSecret = (el) => el.matches?.("input") && !["checkbox", "radio", "button", "submit"].includes(el.type) && (el.type === "password" || secrets.has(el) || secretNames.has(el.id) || secretNames.has(el.name)
  || [el.id, el.name, el.placeholder, el.getAttribute("aria-label"), ...Array.from(el.labels || [], (l) => l.innerText)].some((t) => SECRET.test(t || "")));
for (const type of ["pointerdown", "keydown", "focusin", "beforeinput"]) window.addEventListener(type, learnSecrets, true);
const PRESS = "button, input[type=submit], input[type=button], input[type=image], a, [role=button]";
// 登入那一塊：帳號、密碼、登入鈕。整頁常駐登入框的網站，其他地方照常記。
const inLogin = (el) => {
  learnSecrets();
  if (isSecret(el)) return true;
  const inputs = [...document.querySelectorAll("input")].filter(shown);
  return inputs.filter(isSecret).some((password) => {
    let box = password.parentElement;
    const text = () => [...box.querySelectorAll(TEXTUAL)].filter((x) => !isSecret(x));
    while (box && box !== document.body && !(text().length && box.querySelector(PRESS))) box = box.parentElement;
    if (!box) return false;
    if (text().length <= 1) return box.contains(el);
    // 沒有自己一塊：密碼前面那一格是帳號，後面第一個按鈕是登入
    const before = (a, b) => !!(a.compareDocumentPosition(b) & 4);
    const account = text().filter((x) => before(x, password)).pop();
    const button = [...box.querySelectorAll(PRESS)].filter(shown).find((x) => before(password, x));
    return !!(account && (account === el || account.labels?.[0]?.contains(el)) || button && button.contains(el));
  });
};
let toldLogin = false;
const login = (el) => { if (!toldLogin) { toldLogin = true; send({ kind: "click", step: { cannot: "login" } }); } };

// 按鈕上看得到或讀得到的字，圖示的說明也算
const wordsOf = (op) => [op.innerText, op.value, op.getAttribute("aria-label"), op.title, op.getAttribute("alt"), ...Array.from(op.labels || [], (label) => label.innerText),
  ...Array.from(op.querySelectorAll("[alt], [title], [aria-label], svg title"), (x) => x.getAttribute("alt") || x.getAttribute("title") || x.getAttribute("aria-label") || x.textContent)];
const report = (kind, el, extra) => {
  const info = mark(el);
  if (!info) return;
  const op = el.closest("input, select, textarea, button, a[href], [role], [onclick]") || el;
  const role = op.getAttribute("role");
  send({ kind, ...info, step: {
    title: (op.title || "").slice(0, 80), like: op.tagName.toLowerCase() + (role ? `[role="${role}"]` : ""),
    clues: wordsOf(op).filter(Boolean).map((t) => String(t).slice(0, 200)),
    ...extra } });
};
const cannot = (el, why) => report("click", el, { cannot: why });
const label = (el) => (el.selectedOptions && el.selectedOptions[0] ? (el.selectedOptions[0].label || el.selectedOptions[0].text).trim() : "");

// 欄位的內容和上次回報的不一樣就回報。不是自己打的，是從跳出來的選單（日曆）選的：記內容，不記剛才在選單裡的點擊。
// 打了字再從建議清單點一個：欄位會換成別的字。那一下點擊要記住「它會換掉欄位的內容」：before 是上一下，now 是正要記的這一下。
const same = (a, b) => a.replace(/[^\p{L}\p{N}]/gu, "").toLowerCase() === b.replace(/[^\p{L}\p{N}]/gu, "").toLowerCase();
const flush = (pressing = false) => {
  if (!steps()) return false;
  let chose = false;
  for (const [el, state] of [...fields]) {
    if (!el.isConnected) { fields.delete(el); continue; }
    if (el.value === state.value) continue;
    if (state.typed && !state.sent && state.text !== undefined && state.text !== el.value && (clicked.length || pressing)) {      // 還沒離開欄位就點了建議
      state.sent = true;
      report("input", el, { value: state.text, drop: 0 });
      state.value = state.text;
    }
    if (state.typed && state.sent) {
      if (!same(state.value, el.value)) {
        if (state.keys && !clicked.length) cannot(el, "keys");
        else if (clicked.length || pressing) chose = clicked.length ? "before" : "now";
      }
      state.value = el.value;
      continue;
    }
    state.value = el.value;
    let drop = 0;
    if (!state.typed) {
      for (let i = clicked.length - 1; i >= 0 && !shown(clicked[i]); i--) drop++;
      if (!drop) continue;                                                    // 按「本月」這種按鈕帶出來的：那一下已經記了，日期不能固定
      if (!state.touched && !/^\d{2,4}\D\d{1,2}(\D\d{1,2}\D?)?$/.test(el.value)) continue;
    }
    if (el.readOnly) { clicked = []; cannot(el, "readonly"); continue; }
    clicked = [];
    state.sent = state.typed;
    report("input", el, { value: el.value, drop });
  }
  return chose;
};
window.__webrelayFlush = flush;
// 剛換到這一頁：不等工具下一次輪詢，先問現在是不是在錄步驟，換頁後馬上做的第一下才不會記錯
try {
  if (window.__webrelaySteps === undefined && typeof window.__webrelayReport === "function")
    Promise.resolve(window.__webrelayReport({ kind: "hello" })).then((on) => { if (on === true && window.__webrelaySteps === undefined) window.__webrelaySteps = true; }).catch(() => {});
} catch (e) { /* 問不到就等輪詢 */ }

const touch = (el, touched = true) => {
  if (!fields.has(el)) fields.set(el, { value: el.value, typed: false, sent: false, touched });
  else if (touched) fields.get(el).touched = true;
};
window.addEventListener("focusin", (event) => { if (steps() && event.target.matches?.(TEXTUAL) && !inLogin(event.target)) touch(event.target); }, true);
window.addEventListener("beforeinput", (event) => { if (steps() && event.target.matches?.(TEXTUAL) && !inLogin(event.target)) touch(event.target); }, true);
window.addEventListener("input", (event) => {
  if (!steps() || !event.isTrusted) return;
  const el = event.composedPath()[0];
  if (el !== event.target) { cannot(event.target, "shadow"); return; }
  if (inLogin(el)) return;
  if (el.isContentEditable) { if (!el.dataset.webrelayTold) { el.dataset.webrelayTold = "1"; cannot(el, "editor"); } return; }
  if (!el.matches(TEXTUAL)) return;
  touch(el);
  Object.assign(fields.get(el), { typed: true, sent: false, text: el.value, keys: false });
  clicked = [];
}, true);

window.addEventListener("change", (event) => {
  const el = event.target;
  if (!steps() || !el.matches || inLogin(el)) return;
  if (el.type === "file" || el.type === "range" || el.type === "color") { if (event.isTrusted) cannot(el, el.type); return; }
  if (el.matches("select")) {
    if (!event.isTrusted) return;                     // 網站自己改的（選單套件），使用者的點擊已經記了
    if (el.multiple) { cannot(el, "multiple"); return; }
    flush();
    clicked = [];
    report("input", el, { value: label(el), drop: 0, select: true });
  } else if (el.matches(TEXTUAL)) flush();
}, true);

window.addEventListener("click", (event) => {
  if (!steps() || !event.isTrusted) return;
  let el = event.composedPath()[0];
  if (el?.nodeType !== 1) return;
  if (el !== event.target) { cannot(event.target, "shadow"); return; }
  if (el === through) { through = null; return; }
  if (event.detail === 0 && performance.now() - entered < 200) return;
  through = null;
  if (inLogin(el)) { if (el.closest(PRESS) && !el.matches("input:not([type=submit]):not([type=button])")) login(el); return; }
  const pressed = el;
  const chose = flush(true);
  if (chose === "before") send({ kind: "click", step: { chose: true } });
  const chooses = chose === "now";
  const tag = el.closest("label");
  let toggle = el.matches(TOGGLE) ? el : null;
  let state = toggle && (toggle.checked ? "on" : "off");
  if (!toggle && tag && tag.control && !el.closest("a, button")) {
    if (!tag.control.matches(TOGGLE)) return;         // 點欄位的名稱，只是把游標移過去
    toggle = tag.control;
    state = toggle.type === "radio" || !toggle.checked ? "on" : "off";
    through = toggle;
    setTimeout(() => { through = null; }, 0);
    el = shown(toggle) ? toggle : tag;
  }
  if (el.closest(`select, option, ${TEXTUAL}`)) return;                       // 點欄位只是要輸入，內容另外記
  if (el.isContentEditable) return;
  const works = toggle || el.closest("a, button, input, summary, [role], [onclick], [tabindex]") || getComputedStyle(el).cursor === "pointer";
  [...document.querySelectorAll(TEXTUAL)].slice(0, 200).forEach((field) => { if (shown(field) && !inLogin(field)) touch(field, false); });
  clicked.push(pressed);
  report("click", el, { idle: !works && !chooses, ...(state ? { state, radio: toggle.type === "radio" } : {}), ...(chooses ? { chooses } : {}) });
  setTimeout(() => { if (flush()) send({ kind: "click", step: { chose: true } }); }, 700);
}, true);

window.addEventListener("keydown", (event) => {
  if (steps() && event.isTrusted && ["ArrowDown", "ArrowUp"].includes(event.key) && event.target.matches?.(TEXTUAL) && ["text", "search", ""].includes(event.target.type) && fields.has(event.target))
    fields.get(event.target).keys = true;
  if (!steps() || !event.isTrusted || event.isComposing || !["Enter", "Escape"].includes(event.key) || event.ctrlKey || event.altKey || event.metaKey) return;
  const el = event.composedPath()[0];
  if (el !== event.target || !el.matches?.(TEXTUAL) || el.matches("textarea")) return;
  if (inLogin(el)) { if (event.key === "Enter") login(el); return; }
  flush();
  if (event.key !== "Enter") return;
  const state = fields.get(el);
  if (state?.keys) { cannot(el, "keys"); return; }             // 用上下鍵從建議清單選的，重做時選不到同一個
  entered = performance.now();
  // Enter 等於按表單的送出鈕；沒有表單就看旁邊的按鈕。要用它的字問會不會改資料
  let box = el.form || el.parentElement;
  while (box && box !== document.body && !box.querySelector(PRESS)) box = box.parentElement;
  const submit = el.form && [...el.form.elements].find((x) => ["submit", "image"].includes(x.type));
  const buttons = submit ? [submit] : box ? [...box.querySelectorAll("button, input[type=submit], input[type=button], [role=button]")].slice(0, 5) : [];
  report("key", el, { value: "Enter", submits: buttons.flatMap(wordsOf).filter(Boolean).map((t) => String(t).trim().slice(0, 40)).filter(Boolean).slice(0, 8) });
  if (state) { state.keys = true; setTimeout(() => { flush(); state.keys = false; }, 700); }
}, true);
