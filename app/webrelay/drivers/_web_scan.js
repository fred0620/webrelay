// 網頁驅動在頁面裡執行的輔助程式。WebDriver 讀這個檔案，經 Playwright 的 evaluate 傳進頁面執行，
// 不是頁面上的 inline script，所以不受網站 CSP 影響；錄製腳本（_web_record.js）也共用這一段。
// 整個檔案是一個函式運算式，參數 arg.mode 決定做什麼：
//   scan      列出看得見的可操作元素，替每個元素設 data-webrelay-ref（已經有的沿用）
//   describe  描述 arg.target（或它最近的可操作祖先）一個元素，不設 ref；有 arg.token 時標記它
//   pick      找到錄製時標記的元素（data-webrelay-pick），設 ref 並描述
//   metrics   視窗尺寸（換算螢幕座標用）
//   similar   arg.element 同一排的相似元素（同表格同欄、同清單同層、相同路徑樣式），設 ref
//   slot      arg.element 所在表格同一欄第 arg.row 個看得見的列
//   scroll    把 arg.element 所在表格的捲動區往下捲 arg.rows 列
//   wait_quiet  等 DOM 在 quietMs ms 內無增刪節點（上限 capMs ms），回傳 "quiet" 或 "cap"
//   fast_locate 直接用 id / data-testid / css 找單一可見元素，不掃描整個頁面
//   read / table / options   對 arg.element 這一個元素
(arg) => {
  const SELECTOR = [
    "input", "select", "textarea", "button", "a[href]", "table",
    "[role=button]", "[role=tab]", "[role=menuitem]", "[role=link]", "[role=checkbox]",
    "[role=radio]", "[role=combobox]", "[contenteditable]:not([contenteditable=false])",
  ].join(", ");
  const TEXT_TYPES = new Set(["", "text", "search", "email", "tel", "url", "number", "password", "date",
    "datetime-local", "month", "week", "time"]);
  const BUTTON_TYPES = new Set(["submit", "button", "reset", "image"]);

  const clean = (s, n = 80) => (s || "").replace(/\s+/g, " ").trim().slice(0, n);
  const trimLabel = (s) => clean(s).replace(/[\s:：*＊]+$/, "");
  const norm = (s) => trimLabel(s).toLowerCase();
  const tagOf = (el) => el.tagName.toLowerCase();
  const typeOf = (el) => (tagOf(el) === "input" ? (el.getAttribute("type") || "text").toLowerCase() : "");

  const metrics = () => ({
    screenX: window.screenX, screenY: window.screenY,
    outerWidth: window.outerWidth, outerHeight: window.outerHeight,
    innerWidth: window.innerWidth, innerHeight: window.innerHeight,
    dpr: window.devicePixelRatio || 1,
  });

  const rectOf = (el) => {
    const r = el.getBoundingClientRect();
    return [r.x, r.y, r.width, r.height];
  };

  const isVisible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    if (el.checkVisibility && !el.checkVisibility({ visibilityProperty: true })) return false;
    const s = getComputedStyle(el);
    return s.visibility !== "hidden" && s.display !== "none";
  };

  const implicitRole = (el, tag, type) => {
    if (tag === "a") return el.hasAttribute("href") ? "link" : "";
    if (tag === "button") return "button";
    if (tag === "select") return el.multiple || el.size > 1 ? "listbox" : "combobox";
    if (tag === "textarea") return "textbox";
    if (tag === "table") return "table";
    if (tag === "input") {
      if (type === "checkbox" || type === "radio") return type;
      if (BUTTON_TYPES.has(type)) return "button";
      if (type === "number") return "spinbutton";
      if (type === "range") return "slider";
      if (type === "search") return "searchbox";
      if (TEXT_TYPES.has(type)) return "textbox";
      return "";
    }
    if (el.isContentEditable) return "textbox";
    return "";
  };

  const isButtonLike = (tag, type, role) =>
    tag === "button" || tag === "a" || BUTTON_TYPES.has(type) ||
    ["button", "link", "tab", "menuitem", "checkbox", "radio"].includes(role) && tag !== "input";

  const fastText = (el) => {
    if (!el) return "";
    if (el.childElementCount === 0) return clean(el.textContent);
    return clean(el.innerText || el.textContent);
  };
  const ownText = (el) => fastText(el);

  const buildForLabels = () => {
    const map = new Map();
    for (const lab of document.querySelectorAll("label[for]")) {
      const id = lab.getAttribute("for");
      if (id && !map.has(id)) {
        const t = trimLabel(fastText(lab));
        if (t) map.set(id, t);
      }
    }
    return map;
  };

  // 同一列前面的文字：表格的前一格，或往前（最多往上三層）找到的第一段文字；中間隔著別的控制項就停。
  const prevText = (el) => {
    const cell = el.closest("td, th");
    if (cell && cell.previousElementSibling) {
      const t = trimLabel(fastText(cell.previousElementSibling));
      if (t) return t;
    }
    let node = el;
    for (let depth = 0; depth < 3 && node && node !== document.body; depth++) {
      for (let sib = node.previousSibling; sib; sib = sib.previousSibling) {
        if (sib.nodeType === 3) {
          const t = trimLabel(sib.textContent);
          if (t) return t.slice(0, 40);
        } else if (sib.nodeType === 1) {
          if (sib.matches(SELECTOR) || sib.querySelector(SELECTOR)) return "";
          const t = trimLabel(fastText(sib));
          if (t) return t.slice(0, 40);
        }
      }
      node = node.parentElement;
    }
    return "";
  };

  const labelOf = (el, tag, type, role, forLabels) => {
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const t = trimLabel(by.split(/\s+/).map((id) => document.getElementById(id))
        .filter(Boolean).map((n) => n.innerText || n.textContent).join(" "));
      if (t) return t;
    }
    const aria = trimLabel(el.getAttribute("aria-label"));
    if (aria) return aria;
    if (el.id) {
      if (forLabels) {
        const t = forLabels.get(el.id);
        if (t) return t;
      } else {
        const forLabel = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        const t = forLabel && trimLabel(forLabel.innerText);
        if (t) return t;
      }
    }
    const wrap = el.closest("label");
    if (wrap) {
      let t = wrap.innerText || "";
      const inner = tagOf(el) === "select" ? el.innerText : "";
      if (inner) t = t.replace(inner, "");
      t = trimLabel(t);
      if (t) return t;
    }
    if (isButtonLike(tag, type, role)) {
      const t = trimLabel(tag === "input" ? el.value : ownText(el));
      if (t) return t;
    }
    if (tag === "table" && el.caption) {
      const t = trimLabel(el.caption.innerText);
      if (t) return t;
    }
    const ph = trimLabel(el.getAttribute("placeholder"));
    if (ph) return ph;
    const title = trimLabel(el.getAttribute("title"));
    if (title) return title;
    return prevText(el);
  };

  const unique = (sel) => {
    try { return document.querySelectorAll(sel).length === 1; } catch (e) { return false; }
  };

  const childNthMap = (container) => {
    const children = container.children;
    const counts = new Map();
    for (let i = 0; i < children.length; i++) {
      const tag = children[i].tagName;
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
    const seen = new Map();
    const map = new Map();
    for (let i = 0; i < children.length; i++) {
      const child = children[i];
      const tag = child.tagName;
      const idx = (seen.get(tag) || 0) + 1;
      seen.set(tag, idx);
      const part = counts.get(tag) > 1 ? `${tag.toLowerCase()}:nth-of-type(${idx})` : tag.toLowerCase();
      map.set(child, part);
    }
    return map;
  };

  const cssPathFast = (el, ancestorCache, nthCache) => {
    if (el.id && unique(`#${CSS.escape(el.id)}`)) return `#${CSS.escape(el.id)}`;
    const tid = el.getAttribute("data-testid");
    if (tid && unique(`[data-testid="${CSS.escape(tid)}"]`)) return `[data-testid="${CSS.escape(tid)}"]`;
    const chain = [];
    const nodes = [];
    let node = el;
    let base = "";
    while (node && node.nodeType === 1 && node !== document.documentElement) {
      if (node !== el) {
        if (ancestorCache.has(node)) {
          base = ancestorCache.get(node);
          break;
        }
        if (node.id && unique(`#${CSS.escape(node.id)}`)) {
          const idSel = `#${CSS.escape(node.id)}`;
          ancestorCache.set(node, idSel);
          base = idSel;
          break;
        }
      }
      const parent = node.parentElement;
      let part = tagOf(node);
      if (parent) {
        let map = nthCache.get(parent);
        if (!map) {
          map = childNthMap(parent);
          nthCache.set(parent, map);
        }
        part = map.get(node) || part;
      }
      chain.unshift(part);
      if (node !== el) nodes.unshift(node);
      node = parent;
    }
    let prefix = base;
    for (let i = 0; i < nodes.length; i++) {
      prefix = prefix ? `${prefix} > ${chain[i]}` : chain[i];
      ancestorCache.set(nodes[i], prefix);
    }
    return base ? (chain.length ? `${base} > ${chain.join(" > ")}` : base) : chain.join(" > ");
  };

  const cssPath = (el) => {
    if (el.id && unique(`#${CSS.escape(el.id)}`)) return `#${CSS.escape(el.id)}`;
    const tid = el.getAttribute("data-testid");
    if (tid && unique(`[data-testid="${CSS.escape(tid)}"]`)) return `[data-testid="${CSS.escape(tid)}"]`;
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.documentElement) {
      if (node !== el && node.id && unique(`#${CSS.escape(node.id)}`)) {
        parts.unshift(`#${CSS.escape(node.id)}`);
        break;
      }
      let part = tagOf(node);
      const parent = node.parentElement;
      if (parent) {
        const same = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(node) + 1})`;
      }
      parts.unshift(part);
      node = parent;
    }
    return parts.join(" > ");
  };

  const valueOf = (el, tag, type) => {
    if (tag === "input") {
      if (type === "password") return null;          // 密碼不讀
      if (type === "checkbox" || type === "radio") return el.checked ? "true" : "false";
      if (BUTTON_TYPES.has(type) || type === "file") return null;
      return el.value;
    }
    if (tag === "textarea") return el.value;
    if (tag === "select") {
      const opt = el.selectedOptions && el.selectedOptions[0];
      return opt ? clean(opt.label || opt.text) : "";
    }
    if (el.isContentEditable) return clean(el.innerText, 1000);
    return null;
  };

  const describe = (el, opts) => {
    const o = opts || {};
    const tag = tagOf(el);
    const type = typeOf(el);
    const role = (el.getAttribute("role") || implicitRole(el, tag, type)).toLowerCase();
    const disabled = el.matches(":disabled") || el.getAttribute("aria-disabled") === "true";
    const textual = (tag === "input" && TEXT_TYPES.has(type)) || tag === "textarea";
    const editable = !disabled && ((textual && !el.readOnly) || tag === "select" ||
      (tag === "input" && (type === "checkbox" || type === "radio")) || el.isContentEditable);
    let text = "";
    if (tag === "input" && BUTTON_TYPES.has(type)) text = clean(el.value);
    else if (tag !== "table" && !textual && tag !== "select" && !el.isContentEditable) text = ownText(el);
    const visible = o.visible !== undefined ? o.visible : isVisible(el);
    const rect = o.rect !== undefined ? o.rect : rectOf(el);
    return {
      ref: el.getAttribute("data-webrelay-ref") || "",
      tag, type, role,
      id: el.id || "",
      testid: el.getAttribute("data-testid") || "",
      label: labelOf(el, tag, type, role, o.forLabels),
      text,
      css: o.css !== undefined ? o.css : cssPath(el),
      visible,
      rect,
      enabled: !disabled,
      editable,
      contenteditable: !!el.isContentEditable,
      value: valueOf(el, tag, type),
    };
  };

  const assign = (el, state) => {
    let ref = el.getAttribute("data-webrelay-ref");
    if (!ref || state.seen.has(ref)) {
      ref = `w${state.next++}`;
      el.setAttribute("data-webrelay-ref", ref);
    }
    state.seen.add(ref);
    return ref;
  };

  // ---------- 表格 ----------
  const TOTAL = [/共\s*([\d,]+)\s*(?:筆|列|項|件)/, /(?:總筆數|總計筆數|total rows?|records?)[\s:：]*([\d,]+)/i];
  const findTotal = (text) => {
    for (const re of TOTAL) {
      const m = re.exec(text || "");
      if (m) return parseInt(m[1].replace(/,/g, ""), 10);
    }
    return null;
  };
  const totalRows = (table) => {
    const attr = table.getAttribute("data-total-rows");
    if (attr && /^\d+$/.test(attr)) return parseInt(attr, 10);
    if (table.caption) {
      const t = findTotal(table.caption.innerText);
      if (t !== null) return t;
    }
    let node = table;
    for (let depth = 0; depth < 3 && node.parentElement; depth++) {
      const parent = node.parentElement;
      for (const sib of parent.children) {
        if (sib === node || sib.contains(table)) continue;
        const t = findTotal(sib.innerText);
        if (t !== null) return t;
      }
      node = parent;
    }
    return null;
  };
  const cellText = (c) => clean(c.innerText, 2000);
  const readTable = (el, maxRows) => {
    const table = tagOf(el) === "table" ? el : el.querySelector("table");
    let columns = [];
    const rows = [];
    let count = 0;
    if (table) {
      const all = Array.from(table.rows);
      const head = table.tHead ? Array.from(table.tHead.rows) : [];
      const foot = table.tFoot ? Array.from(table.tFoot.rows) : [];
      let body;
      if (head.length) {
        columns = Array.from(head[head.length - 1].cells).map(cellText);
        body = all.filter((r) => !head.includes(r) && !foot.includes(r));
      } else {
        columns = all.length ? Array.from(all[0].cells).map(cellText) : [];
        body = all.slice(1).filter((r) => !foot.includes(r));
      }
      count = body.length;
      for (const r of body) {
        if (rows.length >= maxRows) break;
        rows.push(Array.from(r.cells).map(cellText));
      }
      return { columns, rows, count, total: totalRows(table) };
    }
    const rowEls = Array.from(el.querySelectorAll("[role=row]"));
    const headRow = rowEls.find((r) => r.querySelector("[role=columnheader]"));
    if (headRow) columns = Array.from(headRow.querySelectorAll("[role=columnheader]")).map(cellText);
    const body = rowEls.filter((r) => r !== headRow);
    count = body.length;
    for (const r of body) {
      if (rows.length >= maxRows) break;
      rows.push(Array.from(r.querySelectorAll("[role=cell], [role=gridcell]")).map(cellText));
    }
    return { columns, rows, count, total: totalRows(el) };
  };

  // ---------- 相對位置的標籤 ----------
  const anchorsFor = (label) => {
    const want = norm(label);
    if (!want) return [];
    const out = [];
    const sel = "label, span, td, th, div, p, b, strong, legend, dt, dd, li, h1, h2, h3, h4, h5, h6";
    for (const el of document.querySelectorAll(sel)) {
      if (norm(el.innerText) !== want || !isVisible(el)) continue;
      if (Array.from(el.children).some((c) => norm(c.innerText) === want)) continue;   // 取最內層
      out.push(rectOf(el));
    }
    return out;
  };

  const mode = arg && arg.mode;
  if (mode === "metrics") return metrics();
  if (mode === "scan") {
    const state = { next: arg.next || 1, seen: new Set() };
    const forLabels = buildForLabels();
    const ancestorCache = new Map();
    const nthCache = new Map();
    let cssHits = null;
    if (arg.css) {
      try { cssHits = new Set(document.querySelectorAll(arg.css)); } catch (e) { cssHits = new Set(); }
    }
    const items = [];
    const pending = [];
    const seenEls = new Set();
    const push = (el) => {
      if (!el || seenEls.has(el)) return;
      seenEls.add(el);
      if (tagOf(el) === "input" && typeOf(el) === "hidden") return;
      if (!isVisible(el)) return;
      const item = describe(el, { forLabels, css: cssPathFast(el, ancestorCache, nthCache) });
      item.cssHit = cssHits ? cssHits.has(el) : false;
      items.push(item);
      pending.push({ el, item });
    };
    for (const el of document.querySelectorAll(SELECTOR)) push(el);
    if (arg.id) {
      push(document.getElementById(arg.id));
      try {
        for (const el of document.querySelectorAll(`[data-testid="${CSS.escape(arg.id)}"]`)) push(el);
      } catch (e) {}
    }
    if (cssHits) {
      for (const el of cssHits) push(el);
    }
    const m = metrics();
    const anchors = arg.near ? anchorsFor(arg.near) : [];
    for (const { el, item } of pending) {
      item.ref = assign(el, state);
    }
    const out = { items, next: state.next, metrics: m, anchors };
    return arg.asJson ? JSON.stringify(out) : out;
  }
  if (mode === "wait_quiet") {
    const quietMs = Math.max(0, Number(arg.quietMs ?? 300));
    const capMs = Math.max(0, Number(arg.capMs ?? 2000));
    const root = document.documentElement || document;
    if (capMs <= 0 || !root || typeof MutationObserver === "undefined") return "cap";
    return new Promise((resolve) => {
      let done = false;
      let quietTimer = null;
      let capTimer = null;
      const finish = (status) => {
        if (done) return;
        done = true;
        observer.disconnect();
        clearTimeout(quietTimer);
        clearTimeout(capTimer);
        resolve(status);
      };
      const bump = () => {
        clearTimeout(quietTimer);
        quietTimer = setTimeout(() => finish("quiet"), quietMs);
      };
      const observer = new MutationObserver((records) => {
        for (const r of records) {
          if (r.addedNodes.length || r.removedNodes.length) {
            bump();
            break;
          }
        }
      });
      observer.observe(root, { childList: true, subtree: true });
      bump();
      capTimer = setTimeout(() => finish("cap"), capMs);
    });
  }
  if (mode === "fast_locate") {
    const visibleMatches = (nodes) => {
      const out = [];
      const seen = new Set();
      for (const el of nodes) {
        if (!el || seen.has(el)) continue;
        seen.add(el);
        if (tagOf(el) === "input" && typeOf(el) === "hidden") continue;
        if (!isVisible(el)) continue;
        out.push(el);
      }
      return out;
    };
    const state = { next: arg.next || 1, seen: new Set() };
    let idEl = null;
    let idHit = null;
    let idCount = 0;
    if (arg.id) {
      let nodes = [];
      try {
        nodes = Array.from(document.querySelectorAll(`#${CSS.escape(arg.id)}`));
      } catch (e) {
        const byId = document.getElementById(arg.id);
        nodes = byId ? [byId] : [];
      }
      if (!nodes.length) {
        const byId = document.getElementById(arg.id);
        if (byId) nodes = [byId];
      }
      let vis = visibleMatches(nodes);
      if (vis.length === 0) {
        try {
          vis = visibleMatches(document.querySelectorAll(`[data-testid="${CSS.escape(arg.id)}"]`));
        } catch (e) {
          vis = [];
        }
      }
      idCount = vis.length;
      if (idCount === 1) {
        idEl = vis[0];
        idHit = describe(idEl);
      }
    }
    const verifyOk = (item) => {
      const wl = norm(arg.wantLabel);
      const wt = norm(arg.wantText);
      if (!wl && !wt) return true;
      if (wl && norm(item.label) === wl) return true;
      if (wt && norm(item.text) === wt) return true;
      return false;
    };
    let idVerified = false;
    if (idHit && verifyOk(idHit)) idVerified = true;
    let cssHit = null;
    let cssCount = 0;
    let cssSameAsId = false;
    let cssEl = null;
    if (arg.css && !idVerified) {
      let vis = [];
      try {
        vis = visibleMatches(document.querySelectorAll(arg.css));
      } catch (e) {
        vis = [];
      }
      cssCount = vis.length;
      if (cssCount === 1) {
        cssEl = vis[0];
        if (idEl && cssEl === idEl) {
          cssSameAsId = true;
        } else {
          cssHit = describe(cssEl);
        }
      }
    }
    const m = (idHit || cssHit) ? metrics() : null;
    if (idHit && idEl) idHit.ref = assign(idEl, state);
    if (cssHit && cssEl) cssHit.ref = assign(cssEl, state);
    return {
      idHit, idCount, cssHit, cssCount, cssSameAsId,
      next: state.next,
      metrics: m,
    };
  }
  if (mode === "describe") {
    let el = arg.target;
    if (el && el.nodeType !== 1) el = el.parentElement;
    if (!el) return null;
    if (!arg.exact) el = el.closest(SELECTOR) || el;
    if (arg.token) el.setAttribute("data-webrelay-pick", arg.token);   // 錄製時標記，之後用 pick 找回
    return { item: describe(el), metrics: metrics() };
  }
  if (mode === "says") {                     // 這個元素寫什麼、叫什麼名稱：和錄製時用同一種算法
    const el = document.querySelector(`[data-webrelay-says="${CSS.escape(arg.token || "")}"]`);
    if (!el) return null;
    el.removeAttribute("data-webrelay-says");
    const item = describe(el);
    return { text: item.text, label: item.label, value: el.value ?? "", all: el.innerText || "" };
  }
  if (mode === "pick") {
    const el = document.querySelector(`[data-webrelay-pick="${CSS.escape(arg.token || "")}"]`);
    if (!el) return null;
    el.removeAttribute("data-webrelay-pick");
    const state = { next: arg.next || 1, seen: new Set() };
    const item = describe(el);
    item.ref = assign(el, state);
    return { item, next: state.next, metrics: metrics() };
  }
  // ---------- 一排相似的元素（元素迴圈）----------
  const relPath = (from, to) => {            // from 到 to 的相對路徑（每層 tag 與同 tag 中的位置）
    const parts = [];
    let node = to;
    while (node && node !== from) {
      const parent = node.parentElement;
      if (!parent) return null;
      const same = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
      parts.unshift([node.tagName, same.indexOf(node)]);
      node = parent;
    }
    return node === from ? parts : null;
  };
  const follow = (from, parts) => {
    let node = from;
    for (const [tag, index] of parts) {
      const children = node.children;
      let seen = 0;
      let found = null;
      for (let i = 0; i < children.length; i++) {
        if (children[i].tagName === tag) {
          if (seen === index) { found = children[i]; break; }
          seen += 1;
        }
      }
      if (!found) return null;
      node = found;
    }
    return node;
  };
  const bodyRows = (table) => {
    const out = [];
    const bodies = table.tBodies;
    for (let b = 0; b < bodies.length; b++) {
      const rows = bodies[b].rows;
      for (let i = 0; i < rows.length; i++) {
        const r = rows[i];
        if (r.parentElement && r.parentElement.parentElement === table) out.push(r);
      }
    }
    if (!table.tHead && out.length && out[0].querySelector("th")) out.shift();
    return out;
  };
  const cssPathWithContainer = (el, rowNode, containerPrefix, rowPart) => {
    if (el.id && unique(`#${CSS.escape(el.id)}`)) return `#${CSS.escape(el.id)}`;
    const tid = el.getAttribute("data-testid");
    if (tid && unique(`[data-testid="${CSS.escape(tid)}"]`)) return `[data-testid="${CSS.escape(tid)}"]`;
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.documentElement) {
      if (node !== el && node.id && unique(`#${CSS.escape(node.id)}`)) {
        parts.unshift(`#${CSS.escape(node.id)}`);
        return parts.join(" > ");
      }
      if (node === rowNode && containerPrefix !== null && rowPart !== null) {
        parts.unshift(rowPart);
        return containerPrefix ? `${containerPrefix} > ${parts.join(" > ")}` : parts.join(" > ");
      }
      let part = tagOf(node);
      const parent = node.parentElement;
      if (parent) {
        const same = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(node) + 1})`;
      }
      parts.unshift(part);
      node = parent;
    }
    return parts.join(" > ");
  };
  const containerHidden = (el) => {
    if (!el) return true;
    const s = getComputedStyle(el);
    return s.display === "none" || s.visibility === "hidden";
  };
  const itemText = (el) => trimLabel(ownText(el) || el.value || el.getAttribute("aria-label") || el.title || "");
  // 同一種項目的 class 常混著每個項目自己的編號（Attachment_10374080）或狀態（active、已讀）。
  // 去掉含長數字的，剩下的至少一半相同才算同一種。
  const classCache = new Map();
  const stableClasses = (el) => {
    const raw = typeof el.className === "string" ? el.className : (el.getAttribute("class") || "");
    let out = classCache.get(raw);
    if (!out) {
      out = new Set(raw.split(/\s+/).filter((c) => c && !/\d{3,}/.test(c)));
      classCache.set(raw, out);
    }
    return out;
  };
  const likeClass = (a, b) => {
    if (a.className === b.className) return true;
    const x = stableClasses(a), y = stableClasses(b);
    let common = 0;
    for (const c of x) if (y.has(c)) common += 1;
    return common * 2 >= x.size + y.size - common;
  };
  // 項目分成好幾組時（例如每一週一個清單），找出整頁其他組裡同一種的項目。
  const pageWide = (row, path, el, m, checkHit) => {
    const mine = stableClasses(row);
    if (!mine.size) return [];
    const out = [];
    const groups = new Map();
    for (const r of document.querySelectorAll(tagOf(row))) {
      const box = r.parentElement;
      if (!box || !likeClass(r, row)) continue;
      let info = groups.get(box);
      if (!info) {
        info = { ok: box.tagName === row.parentElement.tagName && likeClass(box, row.parentElement) && !containerHidden(box),
          pastViewport: false, monotonic: false, prefix: null, nth: null };
        groups.set(box, info);
      }
      if (!info.ok) continue;
      const hit = follow(r, path);
      const vis = hit && hit.tagName === el.tagName && checkHit(hit, r, info);
      if (!vis) continue;
      if (info.prefix === null) { info.prefix = cssPath(box); info.nth = childNthMap(box); }
      out.push({ el: hit, rowNode: r, visible: vis.visible, rect: vis.rect,
        css: cssPathWithContainer(hit, r, info.prefix, info.nth.get(r) || null) });
    }
    return out;
  };
  const similarOf = (el, m, wide) => {
    const checkHit = (hit, rowNode, stateObj) => {
      const offVis = () => {
        if (hit.checkVisibility) return hit.checkVisibility({ visibilityProperty: true });
        return typeof hit.offsetWidth === "number" ? (hit.offsetWidth > 0 && hit.offsetHeight > 0) : true;
      };
      if (stateObj.pastViewport && (!rowNode || (rowNode.style.position !== "sticky" && rowNode.style.position !== "fixed"))) {
        if (!offVis()) return null;
        return { visible: true, rect: null };
      }
      const r = hit.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return null;
      if (r.top >= m.innerHeight && stateObj.monotonic) {
        stateObj.pastViewport = true;
        if (!offVis()) return null;
        return { visible: true, rect: null };
      }
      if (r.bottom > 0 && r.right > 0 && r.left < m.innerWidth && r.top < m.innerHeight) {
        if (!isVisible(hit)) return null;
        return { visible: true, rect: [r.x, r.y, r.width, r.height] };
      }
      if (!offVis()) return null;
      return { visible: true, rect: null };
    };
    const isMonotonic = (el) => {
      const s = getComputedStyle(el);
      return s.display === "table-row-group" || s.display === "block" || s.display === "list-item";
    };
    const contPast = (el, contRect) => {
      if (!contRect) return true;
      if (contRect.top >= m.innerHeight && isMonotonic(el)) return true;
      if (contRect.bottom <= 0) {
        const s = getComputedStyle(el);
        return s.overflowY !== "visible" && s.overflow !== "visible";
      }
      return false;
    };
    const cell = el.closest("td, th");
    const table = cell && cell.closest("table");
    if (cell && table && tagOf(cell) === "td") {           // 同一個表格、同一欄
      const row = cell.parentElement;
      const col = Array.from(row.cells).indexOf(cell);
      const path = relPath(cell, el);
      const rows = bodyRows(table);
      const out = [];
      if (path && !containerHidden(table)) {
        const parentCache = new Map();
        for (const r of rows) {
          const c = r.cells[col];
          const hit = c && follow(c, path);
          if (!hit) continue;
          const tb = r.parentElement;
          let info = parentCache.get(tb);
          if (!info) {
            const hidden = containerHidden(tb);
            const contRect = hidden ? null : tb.getBoundingClientRect();
            const monotonic = !hidden && isMonotonic(tb);
            const past = !contRect || contPast(tb, contRect);
            info = { hidden, prefix: cssPath(tb), nth: childNthMap(tb), pastViewport: past, monotonic };
            parentCache.set(tb, info);
          }
          if (info.hidden) continue;
          const vis = checkHit(hit, r, info);
          if (!vis) continue;
          out.push({
            el: hit,
            rowNode: r,
            visible: vis.visible,
            rect: vis.rect,
            css: cssPathWithContainer(hit, r, info.prefix, info.nth.get(r) || null),
          });
        }
      }
      if (out.length >= 2) {
        const columns = (table.tHead && table.tHead.rows.length)
          ? Array.from(table.tHead.rows[table.tHead.rows.length - 1].cells).map((x) => trimLabel(fastText(x)))
          : [];
        return { items: out, columns, isTable: true };
      }
    }
    let node = el;                                          // 同一個清單的同層項目
    for (let depth = 0; depth < 6 && node && node.parentElement && node !== document.body; depth++) {
      const parent = node.parentElement;
      const children = parent.children;
      const sibs = [];
      for (let i = 0; i < children.length; i++) {
        const c = children[i];
        if (c.tagName === node.tagName && likeClass(c, node)) sibs.push(c);
      }
      if (sibs.length >= 2) {
        const path = relPath(node, el);
        const out = [];
        if (path && !containerHidden(parent)) {
          const contRect = parent.getBoundingClientRect();
          const info = { pastViewport: contPast(parent, contRect), monotonic: isMonotonic(parent) };
          const prefix = cssPath(parent);
          const nth = childNthMap(parent);
          for (const sib of sibs) {
            const hit = follow(sib, path);
            if (!hit || hit.tagName !== el.tagName) continue;
            const vis = checkHit(hit, sib, info);
            if (!vis) continue;
            out.push({
              el: hit,
              rowNode: sib,
              visible: vis.visible,
              rect: vis.rect,
              css: cssPathWithContainer(hit, sib, prefix, nth.get(sib) || null),
            });
          }
        }
        if (out.length >= 2) {
          if (!wide) return { items: out, columns: [], isTable: false };
          const all = pageWide(node, path, el, m, checkHit);
          return { items: all.length > out.length ? all : [], columns: [], isTable: false };
        }
      }
      node = parent;
    }
    const pattern = cssPath(el).replace(/:nth-of-type\(\d+\)/g, "");   // 相同的 tag＋路徑樣式
    let hits = [];
    try { hits = Array.from(document.querySelectorAll(pattern)); } catch (e) { hits = []; }
    const out = [];
    for (const h of hits) {
      if (h.className !== el.className) continue;
      const r = h.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) continue;
      if (r.bottom > 0 && r.top < m.innerHeight && r.right > 0 && r.left < m.innerWidth) {
        if (!isVisible(h)) continue;
        out.push({ el: h, rowNode: null, visible: true, rect: [r.x, r.y, r.width, r.height], css: undefined });
      } else {
        if (h.style.visibility === "hidden") continue;
        out.push({ el: h, rowNode: null, visible: true, rect: null, css: undefined });
      }
    }
    if (!out.some((x) => x.el === el)) {
      const r = rectOf(el);
      out.length = 0;
      out.push({ el, rowNode: null, visible: isVisible(el), rect: r, css: undefined });
    }
    return { items: out, columns: [], isTable: false };
  };
  if (mode === "listAnchor") {
    const target = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`);
    if (!target) return null;
    const entries = similarOf(target, metrics(), false).items;
    const row = entries.find(x => x.el === target)?.rowNode || target;
    const parts = [cssPath(row.parentElement), tagOf(row)];
    let node = row;
    for (const [tag, index] of relPath(row, target)) {
      const same = Array.from(node.children).filter(x => x.tagName === tag);
      parts.push(tag.toLowerCase() + (same.length > 1 ? `:nth-of-type(${index + 1})` : ""));
      node = same[index];
    }
    return parts.join(" > ");
  }
  // ---------- 每一筆的同一個按鈕或連結 ----------
  // 不靠用字清單：先去掉每一筆不同的部分（項目名稱、檔名、大小、數字），剩下的固定文字、標籤與圖示都要相同；
  // 沒有文字時連自己的 class 也要相同。寧可說找不到，也不按不確定的。
  // 只保存固定文字、class，以及標籤與圖示的雜湊，不保存這一筆的名稱、編號與網址。
  const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();   // clean 會截斷，這裡要完整的文字
  const squash = (s) => flat(s).toLowerCase();
  const FILE_NAME = /[^\s/\\]+\.[a-z][a-z0-9]{1,4}(?=$|[^a-z0-9])/gi;
  const rawText = (el) => {
    const icon = el.querySelector("svg title,img[alt],[aria-label],[title]");
    return [el.innerText, BUTTON_TYPES.has(typeOf(el)) ? el.value : "", el.getAttribute("aria-label"), el.title,
      icon && (icon.textContent || icon.getAttribute("alt") || icon.getAttribute("aria-label") || icon.title)]
      .map(flat).find(Boolean) || "";
  };
  const isFile = (el) => {
    const link = el.closest("a[href]");
    const path = link && /^(https?|blob|file):/.test(link.href) ? link.pathname : "";
    return !!(link && link.hasAttribute("download")) || rawText(el).search(FILE_NAME) >= 0 ||
      (/\.[a-z][a-z0-9]{1,4}$/i.test(path) && !/\.(html?|php|aspx?|jspx?|do|action|cgi)$/i.test(path));
  };
  const cut = (text, strip) => {
    let out = squash(text);
    for (const part of strip) {
      const at = out.indexOf(part);
      if (part.length < 2 || at < 0) continue;
      // 留記號：名稱本身可能就是檔名。很長的名稱在別處被截斷過，後面剩下的也是名稱。
      out = part.length >= 60 ? out.slice(0, at) + "\u0001" + (out.slice(at).match(/\.[a-z][a-z0-9]{1,4}(?=$|[^a-z0-9])[^.]*$/)?.[0] || "")
        : out.split(part).join("\u0001");
    }
    return out;
  };
  // 「正式版：r1.pdf」「正式版（r1.pdf）」中間沒有空白，標點前面的字不是檔名；「講義（一）.pdf」的括號才是檔名的一部分。
  const beforeName = (token) => {
    let start = 0;
    const open = [];
    for (let i = 0; i < token.length; i++) {
      if (/[：:，,、；;。|｜「」『』【】《》〈〉→•·—–>＞=＝]/.test(token[i])) { start = i + 1; open.length = 0; }
      else if (/[（([]/.test(token[i])) open.push(i + 1);
      else if (/[）)\]]/.test(token[i])) { open.pop(); if (token[i + 1] !== ".") start = i + 1; }
    }
    return token.slice(0, Math.max(start, ...open)) + " ";
  };
  const fixedText = (text) => flat(text.replace(FILE_NAME, beforeName)
    .replace(/[\d.,]+\s*(bytes?|[kmgt]i?b)\b/gi, " ").replace(/[\d_\u0001]+/g, " ")
    .replace(/[()（）[\]【】「」『』《》〈〉:：;；、，,。.\-–—/／#$%~|｜→•·>＞=＝]+/g, " "));
  const digest = (text) => {                 // 只用來比對相同與否，流程檔裡看不到原文
    let a = 0xdeadbeef, b = 0x41c6ce57;
    for (let i = 0; i < text.length; i++) {
      const c = text.charCodeAt(i);
      a = Math.imul(a ^ c, 2654435761);
      b = Math.imul(b ^ c, 1597334677);
    }
    return (a >>> 0).toString(36) + (b >>> 0).toString(36);
  };
  const FILE_END = /\.([a-z][a-z0-9]{1,4})$/;
  const decoded = (text) => { try { return decodeURIComponent(text); } catch (e) { return text; } };
  let headings = null;
  // 檔名中間有空白時，光看文字分不出哪些字是檔名。頁面別處寫著完整檔名（下載名稱、網址、標題）才當成檔名去掉。
  const fileNames = (el) => {
    const link = el.closest("a[href]");
    headings = headings || [...document.querySelectorAll("h1,h2,h3,h4,h5,h6,[role=heading]")];
    return [link && link.getAttribute("download"), link && decoded(link.pathname).split("/").pop(),
      ...headings.filter((x) => !x.contains(el) && !el.contains(x)).map((x) => x.textContent)]
      .map(squash).filter((x) => FILE_END.test(x));
  };
  const fixedOf = (el, text, strip) => {
    let out = squash(text);
    if (out.search(FILE_NAME) >= 0) for (const name of fileNames(el)) out = out.split(name).join("\u0001");
    return fixedText(cut(out, strip));
  };
  // class 裡的檔案類型（icon-pdf、fa-file-word）和檔案一樣可以不同；狀態與長編號也去掉。
  const KINDS = { doc: "word", xls: "excel", ppt: "powerpoint", zip: "archive" };
  const FILE_WORDS = /^(pdf|docx?|word|xlsx?|excel|pptx?|powerpoint|csv|txt|text|zip|archive|image|img|jpe?g|png|video|audio|alt)$/;
  const classNames = (node, ext) => (node.getAttribute("class") || "").split(/\s+/)
    .filter((c) => c && !/^(active|selected|visited|disabled|hover|focus)$/i.test(c))
    .map((c) => c.replace(/\d{4,}/g, "#").split(/([-_])/).filter((w) => {
      const word = w.toLowerCase();
      if (ext === "*") return !FILE_WORDS.test(word);
      return !ext || !(word.length > 2 && (ext.startsWith(word) || word.startsWith(ext)) || word === KINDS[ext.slice(0, 3)]);
    }).join(""))
    .filter((c) => /[^-_]/.test(c)).sort();
  const drawing = (svg) => [...svg.querySelectorAll("*")].filter((x) => !/^(title|desc|metadata|style)$/i.test(x.tagName))
    .map((x) => x.tagName + ["d", "points", "x", "y", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2", "width", "height",
      "transform", "href", "xlink:href"].map((k) => x.getAttribute(k) || "").join(",")).join(";");
  // 文字以外看得出用途的東西：標籤、圖示、欄位種類。
  const signsOf = (el, text, ext, strip) => {
    const out = new Set();
    const inside = tagOf(el) === "table" ? [] : [...el.querySelectorAll("*")].filter((x) => !x.parentElement.closest("svg"));
    const label = (value) => {
      const fixed = fixedOf(el, value || "", strip);
      if (fixed && fixed !== text) out.add(`label ${fixed}`);
    };
    for (const node of [el, ...inside]) {
      for (const name of ["aria-label", "title", "alt", "placeholder"]) label(node.getAttribute(name));
      const image = node.style && node.style.backgroundImage;
      if (image && image.includes("url(")) out.add(`image ${image} ${node.style.backgroundPosition}`);
    }
    label((el.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean)
      .map((id) => document.getElementById(id)?.textContent || "").join(" "));
    if (text && (!ext || ext === "*")) {                          // 樣式畫出來的圖示。沒有文字時已經比 class；絕對定位的多半是提示框
      for (const part of ["::before", "::after"]) {
        const style = getComputedStyle(el, part);
        if (style.position !== "absolute" && !/^(none|normal|""|)$/.test(style.content)) out.add(`glyph ${part} ${style.content}`);
      }
    }
    for (const node of inside) {
      const tag = tagOf(node);
      if (tag === "svg") {
        label(node.querySelector("title")?.textContent);
        out.add(`svg ${classNames(node, ext)} ${drawing(node)}`);
      } else if (tag === "img") {
        out.add(`img ${classNames(node, ext)} ${node.getAttribute("src") || ""}`);
      } else if (!flat(node.textContent) && !node.childElementCount) {
        const names = classNames(node, ext);
        if (!names.length) continue;
        const style = getComputedStyle(node);    // 按下時的水波紋之類的裝飾不算圖示
        if (style.position !== "absolute" || style.pointerEvents !== "none") out.add(`icon ${names}`);
      }
    }
    if (el.matches("input,select,textarea")) {
      out.add(`field ${tagOf(el)} ${typeOf(el)}`);
      label(el.getAttribute("name"));
    }
    return [...out].map(digest).sort();
  };
  const features = (el, strip) => {
    const raw = rawText(el);
    const text = fixedOf(el, raw, strip);
    const file = isFile(el);
    const link = el.closest("a[href]");
    const ext = file ? [raw.match(FILE_NAME)?.pop(), link && link.getAttribute("download"), link && link.pathname]
      .map((x) => FILE_END.exec(squash(x))?.[1]).find(Boolean) || "" : "";
    // 標籤與圖示比較花時間，文字相同的才會用到。
    let signs = null, classes = null;
    return { tag: tagOf(el), text, words: text ? text.split(" ") : [], file,
      get signs() { return signs || (signs = signsOf(el, text, ext, strip)); },
      get classes() { return classes || (classes = classNames(el, ext)); } };
  };
  const headingOf = (el, root, strip) => {
    for (let node = el.parentElement; node && root.contains(node); node = node.parentElement) {
      const above = [...node.querySelectorAll("h1,h2,h3,h4,h5,h6,legend,dt,[role=heading]")]
        .filter((x) => !x.contains(el) && (x.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
      if (above.length) return fixedText(cut(above[above.length - 1].textContent, strip));
    }
    return "";
  };
  const nameOf = (el, strip) => cut([rawText(el), el.getAttribute("download") || ""].join(" "), strip);
  // 同一種的候選：want 是示範時的特徵。learned 表示已由兩筆示範歸納，只要求共同的字。
  const candidatesOf = (root, want, strip) => {
    const all = Array.from(root.querySelectorAll(`${SELECTOR},${want.tag}`)).filter(isVisible);
    const got = new Map(all.map((el) => [el, features(el, strip)]));
    const same = (a, b) => a.length === b.length && a.every((x) => b.includes(x));
    const has = (all, some) => some.every((x) => all.includes(x));
    const signs = want.signs || [];
    const ok = want.learned ? (g) =>
      (want.file === null || g.file === want.file) && (want.text === null || g.text === want.text) &&
        !!(want.text || want.words.length || want.file || signs.length || want.classes.length) &&
        has(g.words, want.words) && has(g.signs, signs) && has(g.classes, want.classes)
      : (g) => g.file === want.file && g.text === want.text && same(g.signs, signs) &&
        (!!want.text || same(g.classes, want.classes));
    const hits = all.filter((el) => ok(got.get(el)));
    // 包在一起的（連結裡的按鈕）只算一個，留下和示範同一種標籤的，否則留外層。
    return hits.filter((el) => !hits.some((o) => o !== el && (o.contains(el) || el.contains(o)) &&
      ((tagOf(o) === want.tag) !== (tagOf(el) === want.tag) ? tagOf(o) === want.tag : o.contains(el))));
  };
  // 按鈕上的字，數字留著：「第1季」和「第2季」不是同一個
  const exactText = (el, strip) => flat(cut(rawText(el).replace(FILE_NAME, beforeName).replace(/[\d.,]+\s*(bytes?|[kmgt]i?b)\b/gi, " "), strip).replace(/\u0001/g, " "));
  // 名稱中只有它有的字：去掉和其他候選相同的開頭與結尾。沒有可用的字就回空字串。
  const keyword = (el, others, strip) => {
    const words = (x) => nameOf(x, strip).replace(/\.[a-z][a-z0-9]{1,4}(?=$|[^a-z0-9])/gi, " ")
      .match(/[\u3400-\u9fff]+|[a-z]+/g) || [];
    const rest = others.map((o) => nameOf(o, strip));
    for (let word of words(el)) {
      if (rest.some((r) => r.includes(word))) continue;
      for (const other of others.flatMap(words)) {
        let i = 0, j = 0;
        while (i < word.length && word[i] === other[i]) i += 1;
        while (j < word.length - i && word[word.length - 1 - j] === other[other.length - 1 - j]) j += 1;
        const part = word.slice(i, word.length - j);
        if (/^[\u3400-\u9fff]{2,}$/.test(part) && !rest.some((r) => r.includes(part))) word = part;
      }
      if (word.length >= 2) return word;
    }
    return "";
  };
  const choicesOf = (root, el, hits, strip) => {
    if (hits.length < 2 || !hits.includes(el)) return [];
    const others = hits.filter((x) => x !== el);
    const out = [];
    const word = keyword(el, others, strip);
    if (word) out.push({ by: "name", text: word });
    const heading = headingOf(el, root, strip);
    if (heading && others.every((o) => headingOf(o, root, strip) !== heading)) out.push({ by: "heading", text: heading });
    out.push({ by: "nth", index: hits.indexOf(el) });
    return out;
  };
  const chosen = (root, hits, choose, strip) => {
    if (!choose || !choose.length) return hits;
    for (const rule of choose) {                 // 後面的是試做時補示範的，前面的找不到才用
      const out = rule.by === "all" || rule.by === "any" ? hits : rule.by === "exact" ? hits.filter((x) => exactText(x, strip) === rule.text) : rule.by === "nth" ? hits.slice(rule.index, rule.index + 1)
        : rule.by === "heading" ? hits.filter((x) => headingOf(x, root, strip) === rule.text)
        : hits.filter((x) => nameOf(x, strip).includes(squash(rule.text)));
      if (out.length) return out;
    }
    return [];
  };
  const pathFor = (root, target, wide, strip, peers = []) => {
    const want = features(target, strip);
    const hits = candidatesOf(root, want, strip);
    let choices = choicesOf(root, target, hits, strip);
    let count = hits.length;
    // 示範的這一列只有一個，別列卻有好幾個：現在就要決定怎麼選，否則別列會不知道要哪一個。
    for (const [row, rowStrip] of choices.length ? [] : peers) {
      const more = candidatesOf(row, want, rowStrip);
      if (more.length < 2) continue;
      count = Math.max(count, more.length);
      const mine = nameOf(target, strip);
      const same = more.find((x) => { const w = keyword(x, more.filter((o) => o !== x), rowStrip); return w && mine.includes(w); });
      const word = same && keyword(same, more.filter((o) => o !== same), rowStrip);
      choices = [...(word ? [{ by: "name", text: word }] : []), { by: "nth", index: 0 }];
      break;
    }
    return { parts: relPath(root, target), wide: !!wide, want, choose: choices.slice(0, 1), choices, count };
  };
  const stripList = (list) => (list || []).map(squash).filter((x) => x.length >= 2);
  // 項目自己的文字每一列都不同，才算「這一筆專屬」；每列都叫「下載」的不算。
  const rowStrips = (entries) => {
    const texts = entries.map((x) => squash(rawText(x.el)));
    const times = new Map();
    for (const t of texts) times.set(t, (times.get(t) || 0) + 1);
    return texts.map((t) => (times.get(t) === 1 ? stripList([t]) : []));
  };
  const rowPath = (entries, index, target, wide) => {
    const strips = rowStrips(entries);
    const rootOf = (x) => x.rowNode || x.el;
    const peers = entries.map((x, i) => [rootOf(x), strips[i]]).filter((_, i) => i !== index).slice(0, 200);
    return pathFor(rootOf(entries[index]), target, wide, strips[index], peers);
  };
  // ---------- 存好的組合（0.5.0 §2.1）：哪些列、每一列裡要按哪一個 ----------
  // 每一列必須剛好認得出一個；認不出就不列入並回報，絕不改按別的（可能是「刪除」）。
  const ACTIONS = "a[href], button, input[type=button], input[type=submit], [role=button], [role=link]";
  const grids = new Map();
  const columnsOf = (row) => {               // 考慮合併儲存格之後，這一列每一欄是哪一格；上面合併下來的是 null
    const body = row.parentElement;
    if (!grids.has(body)) {
      const grid = new Map();
      let held = [];
      for (const r of body.rows || body.children) {
        const line = [];
        const next = [];
        let col = 0;
        const skip = () => { while (held[col] > 0) { line[col] = null; next[col] = held[col] - 1; col += 1; } };
        for (const cell of r.cells || []) {
          skip();
          for (let k = 0; k < cell.colSpan; k++, col++) { line[col] = cell; next[col] = cell.rowSpan - 1; }
        }
        skip();
        grid.set(r, line);
        held = next;
      }
      grids.set(body, grid);
    }
    return grids.get(body).get(row) || [];
  };
  const cellOf = (row, col) => (col === null || col === undefined ? row : columnsOf(row)[col]);
  // 原則：先去掉這一列自己的名稱（「刪除 甲方」→「刪除」），再看整份清單，分出按鈕字和項目名稱。
  // 按鈕字認字；名稱認它在列裡的位置與這一列的組成。有一點不確定就不按，並回報。
  const SKIP_TEXT = /^(script|style|noscript|template|title)$/i;
  const leavesOf = (root) => {
    const out = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      const text = flat(node.data);
      if (text && !SKIP_TEXT.test(node.parentElement.tagName)) out.push({ node, text: squash(text), shown: clean(text) });
    }
    return out;
  };
  const contexts = new Map();
  const contextOf = (rows) => {              // 每一列的各段文字，以及每段文字出現在幾列
    if (!contexts.has(rows)) {
      const leaves = new Map(rows.map((r) => [r, leavesOf(r)]));
      const times = new Map();
      for (const list of leaves.values()) for (const t of new Set(list.map((x) => x.text))) times.set(t, (times.get(t) || 0) + 1);
      contexts.set(rows, { leaves, times, keys: new Map(), strips: new Map() });
    }
    return contexts.get(rows);
  };
  const stripOf = (el, row, ctx) => {        // 這一列別處寫著、而且只有這一列有的字：這一筆的名稱
    if (!ctx.strips.has(row)) ctx.strips.set(row, (ctx.leaves.get(row) || []).filter((x) => x.text.length >= 2 && ctx.times.get(x.text) < 2 && !DOING.test(x.text)));   // 狀態「取消」不能把「取消核准」變成「核准」
    return ctx.strips.get(row).filter((x) => !el.contains(x.node)).map((x) => x.text).sort((x, y) => y.length - x.length);
  };
  const NAME = "\u0002", ICON = "\u0003";
  const looseSigns = (el, text, row, ctx) => signsOf(el, text, "*", stripOf(el, row, ctx));
  // 這個按鈕是做什麼的。只剩這一筆的名稱時是 NAME；沒有字時用圖示。
  const keyOf = (el, row, ctx) => {
    if (!ctx.keys.has(el)) {
      const raw = squash(rawText(el));
      const text = raw && fixedOf(el, raw, stripOf(el, row, ctx));
      ctx.keys.set(el, text || (raw && /[a-z\u3400-\u9fff]/i.test(raw) ? NAME
        : ICON + [...looseSigns(el, "", row, ctx), ...classNames(el, "*")].join(" ")));
    }
    return ctx.keys.get(el);
  };
  const poolOf = (root, tag) => {            // 這一列（或這一格）裡能按的；示範的不是按鈕時，看同一種標籤
    const all = [...root.querySelectorAll(tag || ACTIONS)];
    return (root.matches(tag || ACTIONS) ? [root] : all).filter((el) => !all.some((o) => o !== el && o.contains(el)));
  };
  const before = (root, el) => leavesOf(root).filter((x) => !el.contains(x.node) &&
    (x.node.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)).length;
  const CHANGING = /^(active|selected|current|read|unread|visited|new|open|opened|closed|first|last|odd|even|disabled)$/i;
  const classesFit = (el, classes) => {
    const mine = [...stableClasses(el)];
    const x = mine.filter((c) => !CHANGING.test(c)), y = classes.filter((c) => !CHANGING.test(c));
    if ((mine.length && !x.length) || (classes.length && !y.length)) return true;      // 只剩「未讀」這類狀態
    const common = x.filter((c) => y.includes(c)).length;
    return common * 2 >= x.length + y.length - common;
  };
  // 同一列有好幾個「下載」時，用自己寫的（2024）、檔案類型的圖示、前面緊接的字（「PDF：」）分辨
  const HINTS = {
    said: (el) => squash(rawText(el)),
    file: (el) => [el, ...el.querySelectorAll("*")].flatMap((x) => `${x.getAttribute("class") || ""} ${x.getAttribute("src") || ""}`
      .toLowerCase().split(/[^a-z]+/)).filter((w) => w !== "text" && w !== "alt" && w !== "image" && w !== "img" && FILE_WORDS.test(w)).sort().join(" "),
    after: (el, row, ctx) => (ctx.leaves.get(row) || []).filter((x) => !el.contains(x.node) &&
      (x.node.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)).pop()?.text || "",
  };
  // 名稱的位置上寫著「上傳」「還原」：這一列還沒有東西，那是別的按鈕。
  // CHANGES 會改資料，後面接著名稱（「刪除丙方」）也算；LOOKS 只是看或拿，要整個字都是才算。
  const CHANGES = "重新上傳|補上傳|上傳|補登|補正|補件|上载|上传|刪除|删除|移除|撤回|撤銷|撤销|取消|還原|还原|復原|恢復|編輯|编辑|修改|退回|核准|駁回|驳回|作廢|作废|廢止|停用|" +
    "upload|delete|remove|undo|restore|recall|cancel|edit|modify|approve|reject|withdraw|revoke|void|discard|archive|disable";
  const LOOKS = "新增|新建|建立|加入|登入|送出|提交|申請|同意|簽核|審核|批准|否決|歸檔|封存|轉派|指派|列印|打印|匯出|导出|下載|下载|檢視|查看|瀏覽|預覽|開啟|複製|啟用|" +
    "確認|完成|結案|處理|再次購買|add|create|new|attach|login|log in|sign in|submit|accept|decline|assign|print|export|download|view|open|preview|copy|enable|confirm|close|reorder|details?";
  const DOING = new RegExp(`^(${CHANGES}|${LOOKS})\\s*(檔案|档案|文件|附件|資料|訂單|此筆|a |the )*\\s*(files?|documents?|attachments?|items?|orders?)?$`, "i");
  const FIRST_WORD = new RegExp(`^(${CHANGES})(?![a-z])`, "i");
  const LAST_WORD = /(刪除|删除|移除|撤回|撤銷|撤销|作廢|作废|還原|还原)$/;
  // 「＋ 上傳」「請上傳」「點此上傳」都是上傳
  const sayOf = (text) => squash(text || "").replace(/^[^a-z\d\u3400-\u9fff]+/i, "").replace(/^(請點此|點此|點我|請|click to |please )\s*/i, "").trim();
  const isDoing = (el) => DOING.test(sayOf(rawText(el)));
  const verbOf = (el) => {                   // 名稱裡帶著的動作：「刪除丙方」、「Delete Acme」
    for (const text of [rawText(el), el.getAttribute("aria-label"), el.getAttribute("title")]) {
      const word = sayOf(text);
      const hit = word.match(FIRST_WORD) || word.match(LAST_WORD);
      if (hit) return hit[0].toLowerCase();
    }
    return "";
  };
  // 這一筆是哪一種檔案：按鈕裡的圖示，或前面單獨寫著的「PDF：」。同一種只有一個代號（doc、docx、word）
  const KIND = [[/^docx?$|^word$/, "word"], [/^xlsx?$|^excel$/, "excel"], [/^pptx?$|^powerpoint$/, "powerpoint"]];
  const sameKind = (word) => KIND.find(([test]) => test.test(word))?.[1] || word;
  const kindOf = (el, row, ctx) => {
    const icons = HINTS.file(el);
    if (icons) return [...new Set(icons.split(" ").map(sameKind))].join(" ");
    const words = (ctx.leaves.get(row) || []).filter((x) => !el.contains(x.node) &&
      (x.node.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING))
      .map((x) => x.text.toLowerCase().replace(/[^a-z]+/g, " ").trim() === x.text.toLowerCase().replace(/[\s:：()（）[\]|.·・-]+/g, " ").trim()
        ? x.text.toLowerCase().replace(/[^a-z]+/g, " ").trim() : "").filter((w) => w !== "text" && w !== "alt" && FILE_WORDS.test(w));
    return words.length ? sameKind(words[words.length - 1]) : "";
  };
  const fileLike = (el) => FILE_END.test(squash(rawText(el)).match(FILE_NAME)?.pop() || "");
  const saves = (el) => !!el.closest("[download]");
  // 連結裡寫著的動作：/doc/3/delete、?action=purge、deleteDoc(3)。文字看不出來時靠它。
  // 只看動作字，網址其他地方不同（小考和講義、多一個參數）都不算。
  const LINK_DOES = /^(delete|del|remove|rm|purge|destroy|erase|upload|edit|modify|cancel|revoke|reject|approve|void|withdraw|restore|undo|recall|discard|archive|disable|deactivate)$/;
  const wordsIn = (name) => name.replace(/\.[a-z]+$/i, "").replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ").toLowerCase().split(" ");
  const linkOf = (el) => {                   // {does: 動作字, web: 是不是一般的網址}
    const link = el.closest("a[href]");
    const where = link ? link.getAttribute("href").trim() : "";
    // if (confirm("確定？")) deleteDoc(2)：每一個函式都看。void(0) 只是「什麼都不做」
    const calls = (code) => ((code || "").match(/[\w$]+(?=\s*\()/g) || []).filter((name) => name !== "void");
    let names = [...calls(/^javascript:/i.test(where) ? where.slice(11) : ""), ...calls(el.getAttribute("onclick")),
      ...(link && link !== el ? calls(link.getAttribute("onclick")) : [])], web = false;
    if (link && where && !/^(#(?![^?]*\/)|javascript:)/i.test(where)) {
      try {
        const url = new URL(link.href);
        web = /^https?:$/.test(url.protocol);
        if (web) {
          const params = (list) => { for (const [k, v] of list) names.push(k, /^(action|act|do|op|cmd|mode|method|task|func)$/i.test(k) ? v : ""); };
          const read = (path, query) => {
            for (const part of path.split("/")) {
              const [name, ...rest] = part.split(";");                      // /doc;lang=zh/2：分號後面是這一段的參數
              names.push(name);                                             // 有連字號的多半是文章名稱（cancel-policy），整段比對就不會誤認
              names.push(name.match(/^(delete|remove|purge|destroy)(?=-)/i)?.[0] || "");      // 只有刪除類的看開頭：/delete-order
              params(new URLSearchParams(rest.join("&")));
            }
            params(new URLSearchParams(query));
          };
          read(url.pathname, url.search);
          if (/^#[^?]*\//.test(url.hash)) read(...url.hash.slice(1).split(/\?(.*)/s));      // 單頁網站把網址寫在 # 後面
        }
      } catch { /* 不是網址 */ }
    }
    return { web, does: [...new Set(names.flatMap(wordsIn).filter((w) => LINK_DOES.test(w)))] };
  };
  // 示範的是一格時，按下去會碰到格子裡的連結
  const doesOf = (el) => [...new Set([el, ...(el.matches("td, th") ? el.querySelectorAll(ACTIONS) : [])].flatMap((x) => linkOf(x).does))];
  // 名稱：和示範在同一個位置，前面的文字段數、這一列能按的個數都要一樣。
  const slotOf = (row, act, ctx) => {
    const root = cellOf(row, act.col);
    if (!root || (act.col !== null && root.colSpan !== act.span)) return null;
    const other = (el) => {
      const link = linkOf(el), verb = verbOf(el);
      // 「取消訂單作業須知」連到一般的網址、裡面沒有動作：是名稱
      if (act.named && (isDoing(el) || (verb && !(act.verbs || []).includes(verb) && !(act.web && link.web)))) return true;
      return (act.file && !fileLike(el)) || (act.saves && !saves(el));
    };
    const pool = poolOf(root, act.pool).filter((el) => !act.not.includes(keyOf(el, row, ctx)));
    if (pool.length !== act.count) return null;
    const el = follow(root, act.parts);
    if (el && el.tagName === act.tag && pool.includes(el) && classesFit(el, act.classes) && before(root, el) === act.before) return other(el) ? null : el;
    // 前面多了徽章之類的字：靠 class 認，而且只能有一個
    const named = act.only
      ? pool.filter((x) => x.tagName === act.tag && stableClasses(x).size && classesFit(x, act.classes)) : [];
    return named.length === 1 && act.count === 1 && !other(named[0]) ? named[0] : null;
  };
  const pickAct = (row, act, ctx) => {
    const el = pickOne(row, act, ctx);
    // 不管用哪種方式認出來的，連結裡有示範時沒有的動作就不按：按鈕還是寫「檢視」，也可能已經連到刪除
    if (el && act?.does && doesOf(el).some((w) => !act.does.includes(w))) return null;
    if (!el || !act || !act.kind) return el;
    const kind = kindOf(el, row, ctx);         // 示範時每一列都是 PDF，這一列卻寫 Excel：不拿
    return kind && kind !== act.kind ? null : el;
  };
  const pickOne = (row, act, ctx) => {
    if (!act || act.by === "row") return row;
    const root = cellOf(row, act.col);
    if (!root) return null;
    if (act.by === "cell") return root.colSpan === act.span ? root : null;
    if (act.by === "name") return slotOf(row, act, ctx);
    const hits = poolOf(root, act.pool).filter((el) => act.texts.includes(keyOf(el, row, ctx)));
    if (act.by === "label") {
      const ok = act.texts[0].startsWith(ICON) ? hits
        : hits.filter((el) => { const x = looseSigns(el, act.texts[0], row, ctx); return x.length === act.signs.length && x.every((v) => act.signs.includes(v)); });
      if (act.hint) {
        const same = ok.filter((el) => HINTS[act.hint[0]](el, row, ctx) === act.hint[1]);
        return same.length === 1 ? same[0] : null;
      }
      return ok.length === act.total ? ok[act.nth] : null;
    }
    if (hits.length === 1) return hits[0];
    const slot = hits.length ? slotOf(row, act, ctx) : null;
    return hits.includes(slot) ? slot : null;
  };
  const actSpec = (all, clicked, more = [], asName = false) => {
    const found = chooseAct(all, clicked, more, asName);
    const pressed = [clicked, ...more].map((el) => el.closest(ACTIONS) || el);
    const act = found && { ...found, does: [...new Set(pressed.flatMap(doesOf))] };
    // 檔案種類只看按鈕（「PDF：下載」）。項目名稱不看：選了整排，下週的投影片也要；只要 PDF 有另外的選項
    if (!act || act.by !== "label" || act.hint) return act;
    const ctx = contextOf(all);
    const kinds = new Set();
    for (const row of all.slice(0, 400)) {
      const el = pickOne(row, act, ctx);
      if (el) kinds.add(kindOf(el, row, ctx));
    }
    return kinds.size === 1 && !kinds.has("") ? { ...act, kind: [...kinds][0] } : act;
  };
  const chooseAct = (all, clicked, more, asName) => {
    const target = clicked.closest(ACTIONS) || clicked;
    const rows = all.filter((r) => r.contains(target) || !all.some((o) => o !== r && r.contains(o)));
    const row = rows.filter((r) => r.contains(target)).pop();                // 巢狀時是最裡面那一列
    if (!row) return null;
    if (row === target && !target.matches(ACTIONS)) return { by: "row" };
    const ctx = contextOf(all);
    const cell = target.closest("td, th");
    const inTable = row.cells && cell && cell.parentElement === row;
    const col = inTable ? columnsOf(row).indexOf(cell) : null;
    const span = inTable ? cell.colSpan : 1;
    if (inTable && cell === target) return { by: "cell", col, span };
    const root = cellOf(row, col);
    const pool = target.matches(ACTIONS) ? null : tagOf(target);
    const mine = poolOf(root, pool);
    if (!mine.includes(target)) return null;
    const some = [row, ...rows.filter((r) => r !== row && !r.contains(row)).slice(0, 400)];
    const share = (test) => some.filter((r) => { const c = cellOf(r, col); return c && poolOf(c, pool).some((el) => test(keyOf(el, r, ctx))); }).length;
    const key = keyOf(target, row, ctx);
    const base = { pool, col, span, tag: target.tagName, classes: [...stableClasses(target)], parts: relPath(root, target), before: before(root, target) };
    const often = share((k) => k === key);
    // 使用者另外點的、也要的：同一種按鈕的另一種說法（下載、已下載）
    const also = more.map((el) => el.closest(ACTIONS) || el).map((el) => [el, rows.filter((r) => r.contains(el)).pop()])
      .filter(([, r]) => r).map(([el, r]) => keyOf(el, r, ctx)).filter((k) => k !== key && k !== NAME);
    // 「合約 1、合約 2、說明」是有編號的名稱，不是按鈕字；「甲方　附件 1」才是帶數字的按鈕字
    const says = some.flatMap((r) => { const c = cellOf(r, col); return c ? poolOf(c, pool).filter((el) => keyOf(el, r, ctx) === key)
      .map((el) => stripOf(el, r, ctx).reduce((text, name) => text.split(name).join(""), squash(rawText(el)))) : []; });
    const numbered = says.length > 1 && new Set(says).size * 2 > says.length && !key.startsWith(ICON) &&
      (mine.length === 1 || !stripOf(target, row, ctx).length);
    const asLabel = () => {
      const signs = key.startsWith(ICON) ? [] : looseSigns(target, key, row, ctx);
      const alike = (r) => { const c = cellOf(r, col); return !c ? [] : poolOf(c, pool).filter((el) => keyOf(el, r, ctx) === key &&
        (key.startsWith(ICON) || looseSigns(el, key, r, ctx).join() === signs.join())); };
      const hits = alike(row);
      let hint = null;
      if (hits.length > 1) {
        const rest = some.map((r) => [r, alike(r)]);
        for (const name of ["said", "file", "after"]) {
          const mark = HINTS[name](target, row, ctx);
          const has = ([r, els]) => els.filter((el) => HINTS[name](el, r, ctx) === mark).length === 1;
          if (mark && has([row, hits]) && rest.filter(has).length * 2 >= rest.length) { hint = [name, mark]; break; }
        }
      }
      return { by: "label", pool, col, texts: [key], signs, nth: hits.indexOf(target), total: hits.length, hint };
    };
    if (key !== NAME && !numbered && often >= 2 && often * 2 >= some.length && !also.length) return asLabel();
    // 同一個位置上，各列寫的是什麼：多半不重複是名稱；就那幾種說法（下載、已下載）是按鈕字
    const place = (r) => { const c = cellOf(r, col); const el = c && follow(c, base.parts); return el && el.tagName === base.tag ? el : null; };
    const said = some.map((r) => [r, place(r)]).filter(([, el]) => el).map(([r, el]) => keyOf(el, r, ctx));
    const times = (list) => list.reduce((m, k) => m.set(k, (m.get(k) || 0) + 1), new Map());
    const at = times(said);
    const main = [...at].find(([k, n]) => k !== NAME && n >= 2 && n * 2 >= said.length);
    const repeated = [...at].filter(([k, n]) => n >= 2 && k !== NAME).map(([k]) => k);
    // 「訂單甲　核准」「訂單乙　刪除」：前面已經有名稱，這裡寫的就是按鈕字，只認示範的那一種。
    // 「已下載」和「下載」是同一種的兩種說法。
    const plain = (k) => k.replace(/^(已經|已|重新|再次|re-?(?=[a-z]{4}))/i, "").replace(/ed$/i, "").replace(/e$/i, "");
    const titled = (ctx.leaves.get(row) || []).some((x) => /[a-z\u3400-\u9fff]/i.test(x.text) && x.text.length >= 2 && ctx.times.get(x.text) < 2 &&
      !target.contains(x.node) && (x.node.compareDocumentPosition(target) & Node.DOCUMENT_POSITION_FOLLOWING));
    // 示範的就是「核准」這種動作，或是名稱後面一顆寫著短字的按鈕：每一列都不同也只認這一種
    const raw = squash(rawText(target));
    const doing = DOING.test(key) || isDoing(target);
    // 名稱後面一顆寫著短字的按鈕，每一列都不同：可能是沒聽過的動作（會簽、催辦），也可能是客戶名稱。
    // 別列多半是動作就當動作；看不出來時兩種都列，讓使用者選
    const others = some.map(place).filter((el) => el && el !== target);
    const actions = others.filter(isDoing).length * 2 >= others.length && others.length > 0;
    const short = titled && target.matches("button,input,[role=button]") && !fileLike(target) && (/^[\u3400-\u9fff]{1,4}$/.test(raw) || /^[a-z]+$/i.test(raw));
    const maybe = short && !doing && !actions;
    if (key !== NAME && !numbered && !also.length && (doing || (titled && actions) || (maybe && !asName) || (titled && (at.size * 2 <= said.length || main))) &&
      !(main && plain(main[0]) === plain(key))) return { ...asLabel(), ...(maybe && at.size * 2 > said.length && !main ? { maybe: true } : {}) };
    const words = key === NAME || numbered ? [] : also.length && (often >= 2 || doing) ? [key, ...also]
      : main ? [...new Set([main[0], key])]                                 // 多數寫「下載」，示範的這一筆寫「已下載」
      : at.size * 2 <= said.length && repeated.includes(key) ? repeated : [];
    // 別的位置上重複出現的字，都是別的按鈕
    const elsewhere = times(some.flatMap((r) => {
      const c = cellOf(r, col), here = place(r);
      return c ? [...new Set(poolOf(c, pool).filter((el) => el !== here).map((el) => keyOf(el, r, ctx)))] : [];
    }));
    const not = [...elsewhere].filter(([k, n]) => n >= 2 && k !== NAME && k !== key && !words.includes(k)).map(([k]) => k).slice(0, 30);
    const count = mine.filter((el) => !not.includes(keyOf(el, row, ctx))).length;
    // 這個 class 在示範的列裡是不是只有它有：是的話，前面多了徽章也認得出來
    const steady = base.classes.filter((c) => !CHANGING.test(c));
    base.only = steady.length > 0 && mine.filter((el) => stableClasses(el).size && classesFit(el, base.classes)).length === 1 && mine.length > 1;
    base.named = !doing;
    base.web = linkOf(target).web;
    base.verbs = [target, ...more.map((el) => el.closest(ACTIONS) || el)].map(verbOf).filter(Boolean);
    const here = some.map(place).filter(Boolean);
    const most = (test) => test(target) && here.filter(test).length * 5 >= here.length * 3;
    base.file = most(fileLike) && here.every((el) => fileLike(el) || isDoing(el));
    base.saves = most(saves) && here.every((el) => saves(el) || isDoing(el));
    if (words.includes(key)) return { by: "words", ...base, texts: words, not, count };
    return { by: "name", ...base, not, count };
  };
  const setRows = (set) => window.__webrelayCollect.queryAllDeep(set.row).filter(window.__webrelayCollect.isDataRow);
  const setEntries = (set, m) => {
    const rows = setRows(set);
    const ctx = contextOf(rows);
    const parents = new Map();
    const owner = new Map();
    const out = { items: [], columns: [], isTable: false, missing: [], hidden: [] };
    const seen = (el) => el.checkVisibility({ visibilityProperty: true });
    for (const at of set.rows || rows.keys()) {
      const row = rows[at];
      if (!row) continue;
      if (!seen(row) && ![...row.children].some(seen)) { out.hidden.push(at); continue; }
      const el = pickAct(row, set.act, ctx);
      const r = el && seen(el) && el.getBoundingClientRect();
      if (!r || r.width <= 0 || r.height <= 0) { out.missing.push(at); continue; }
      const box = row.parentElement;
      if (box && !parents.has(box)) parents.set(box, [cssPath(box), childNthMap(box)]);
      const [prefix, nth] = parents.get(box) || [null, new Map()];
      // 巢狀的清單會讓裡外兩列都對到同一個按鈕：只算最裡面那一列
      if (owner.has(el)) {
        if (!owner.get(el).contains(row)) continue;
        out.items.splice(out.items.findIndex((x) => x.el === el), 1);
      }
      owner.set(el, row);
      const inView = r.bottom > 0 && r.right > 0 && r.left < m.innerWidth && r.top < m.innerHeight;
      out.items.push({ el, rowNode: row, at, visible: true, rect: inView ? [r.x, r.y, r.width, r.height] : null,
        css: cssPathWithContainer(el, row, prefix, nth.get(row) || null) });
    }
    return out;
  };
  const listOf = (el, m, wide, set) => (set ? setEntries(set, m) : similarOf(el, m, wide));
  if (mode === "setRows") return setRows(arg.set).length;
  if (mode === "setSummary") {               // 每一種組合真的會按到哪些：個數、前幾個的文字、是不是同一批
    const clicked = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`);
    const more = (arg.also || []).map((ref) => document.querySelector(`[data-webrelay-ref="${CSS.escape(ref)}"]`)).filter(Boolean);
    const order = new Map();
    const idOf = (el) => { if (!order.has(el)) order.set(el, order.size); return order.get(el); };
    const m = metrics();
    const summary = (set, act) => {
      const { items, missing } = setEntries({ ...set, act }, m);
      const texts = items.slice(0, 5).map((x) => flat(rawText(x.el)));
      const plain = texts.every(Boolean) && new Set(texts).size === texts.length;
      return { act, count: items.length, missing: missing.length, same: items.map((x) => idOf(x.el)).join(","),
        sample: plain ? texts : items.slice(0, 5).map((x) => flat(x.rowNode.innerText || texts[0]).slice(0, 80)) };
    };
    return arg.sets.map((set) => {
      const act = actSpec(setRows(set), clicked, more);
      if (!act) return [];
      return act.maybe ? [summary(set, act), summary(set, actSpec(setRows(set), clicked, more, true))] : [summary(set, act)];
    });
  }
  if (mode === "setCount") {
    const { items, missing, hidden } = setEntries(arg.set, metrics());
    return { count: items.length, missing, hidden };
  }
  if (mode === "detailPath") {
    const target = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`);
    return target && pathFor(document.body, target, false, stripList(arg.strip));
  }
  // 回 {el} 或 {count}：0 個是找不到，2 個以上是分不出要哪一個。絕不改用同位置的另一個。
  // 按鈕在哪裡（欄名、列名、緊鄰的字、小標題）。專屬的字與數字先去掉，才比得出是同一種地方
  const steady = (text, strip) => squash(cut(squash(window.__webrelayCollect.settled(text)), strip).replace(/[\u0001\s:：()（）|｜,，、.。·_-]+/g, " "));
  const placeText = (el, row, strip) => {
    const place = { ...window.__webrelayCollect.placeOf(el, row) };
    // 檔名就是連結：「甲公司_正本.pdf」和「丁公司_草稿.pdf」不同
    const said = rawText(el);
    place.file = new RegExp(FILE_NAME.source, "i").test(said) ? said.replace(/\.[a-z0-9]{2,5}(?=\s|$)/gi, " ") : "";
    return Object.fromEntries(Object.entries(place).map(([k, v]) => [k, k === "slot" ? v : steady(v, strip)]));
  };
  const samePlace = (k, a, b) => (k === "section" || k === "title" ? window.__webrelayCollect.sameHeading(a, b) : a === b);
  const inPlace = (place, near) => Object.entries(near).every(([k, v]) => samePlace(k, place[k] || "", v));
  const resolvePath = (root, path, strip) => {
    const { want } = path;
    if (!want) return { el: follow(root, path.parts) };
    const all = candidatesOf(root, want, strip);
    let hits = chosen(root, all, path.choose, strip);
    if (path.near && hits.length) {                // 選好之後再核對在哪裡，「第 2 個」才不會因為先去掉別的而變成另一個
      window.__webrelayCollect.freshTables();
      hits = hits.filter((x) => inPlace(placeText(x, root === document.body ? null : root, strip), path.near));
    }
    if (hits.length && (path.choose || []).some((c) => c.by === "all")) return { all: hits };
    if (hits.length === 1) return { el: hits[0] };
    if (hits.length) return { count: hits.length };
    return { count: 0 };
  };
  // 0.5 起的流程（web_collect.py）：找法存在流程檔的 find，元素用 data-webrelay-target 標出來
  // 每一筆專屬的字（項目名稱）由清單的欄位提供。看起來是動作的字不去掉，不然「下載」和「刪除」會變成一樣
  const ownWords = (list) => stripList(list).filter((x) => !DOING.test(sayOf(x)));
  // 只差在數字的按鈕：照寫的字認。別筆只是數字不同時，問要不要算同一種
  const byNumber = (root, target, path, strip, peers) => {
    const text = exactText(target, strip);
    if (!path.want.text || !/\d/.test(text)) return path;
    const exact = { by: "exact", text };
    const texts = (box, own) => candidatesOf(box, path.want, own).map((x) => exactText(x, own));
    const mine = texts(root, strip), others = peers.map(([box, own]) => texts(box, own));
    const twice = [mine, ...others].some((list) => list.length > 1 && new Set(list).size === list.length);
    if (twice) return { ...path, choose: [exact], choices: [exact, ...path.choices.filter((c) => c.by === "heading")], count: 1 };
    // 打開的那一頁看不到別筆，所以有數字就問
    if (mine.length > 1 || (peers.length && !others.some((list) => list.length && !list.includes(text)))) return path;
    return { ...path, choose: [exact], choices: [{ by: "any" }, exact], count: 2 };
  };
  // 示範的在哪裡，別筆的是不是也在同樣的地方。near 是每一筆都一樣的，differs 是不一樣的（正本、草稿）
  const byPlace = (row, target, path, strip, peers) => {
    window.__webrelayCollect.freshTables();
    const mine = placeText(target, row, strip);
    const others = peers.map(([box, own]) => candidatesOf(box, path.want, own).map((x) => placeText(x, row && box, own))).filter((x) => x.length);
    // 四筆以上、每一筆都不同：是上傳的人、承辦人這種各筆自己的字，不是「正本、草稿」
    const single = others.filter((list) => list.length === 1).map((list) => list[0]);
    const personal = (k) => k !== "column" && k !== "slot" && mine[k] && single.length >= 3 && new Set([mine[k], ...single.map((x) => x[k])]).size === single.length + 1;
    const keys = Object.keys(mine).filter((k) => (mine[k] || (!row && (k === "section" || k === "title")) || others.some((list) => list.some((x) => x[k]))) && !personal(k));
    const all = Object.fromEntries(keys.map((k) => [k, mine[k]]));
    const near = Object.fromEntries(keys.filter((k) => others.every((list) => list.some((x) => samePlace(k, x[k], mine[k])))).map((k) => [k, mine[k]]));
    const hits = candidatesOf(row || document.body, path.want, strip);
    const here = hits.filter((x) => inPlace(placeText(x, row, strip), all));
    const known = !others.length || others.some((list) => list.some((x) => inPlace(x, all)));
    const out = { ...path, near, mine: all, places: [mine, ...others.flat()].slice(0, 30) };
    // 同一筆裡有好幾個，在哪裡就分得出來（正本欄、草稿欄）：照示範的那個，不用問
    return hits.length > 1 && here.length === 1 && known && keys.length ? { ...out, near: all, choose: [], choices: [], count: 1 } : out;
  };
  if (mode === "targetPlaces") {
    window.__webrelayCollect.freshTables();
    const strip = ownWords(arg.strip);
    return candidatesOf(document.body, arg.want, strip).map((x) => placeText(x, null, strip));
  }
  if (mode === "targetPath") {
    const target = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`)?.closest(SELECTOR);
    if (!target) return null;
    let path;
    if (arg.row) {
      const { items } = setEntries({ row: arg.row }, metrics());
      const index = items.findIndex((x) => x.rowNode.contains(target));
      if (index < 0) return null;
      const own = (x) => ownWords((arg.strips || [])[x.at]);
      const peers = items.filter((_, i) => i !== index).slice(0, 200).map((x) => [x.rowNode, own(x)]);
      const row = items[index].rowNode;
      // 整張卡片就是連結：按的就是這一筆自己
      if (row === target) return { want: features(target, own(items[index])), choose: [], choices: [], count: 1, self: true };
      path = byPlace(row, target, byNumber(row, target, pathFor(row, target, false, own(items[index]), peers), own(items[index]), peers), own(items[index]), peers);
      path.alone = peers.length > 0 && !peers.some(([box, words]) => candidatesOf(box, path.want, words).length);
      // 去掉這一筆專屬的字就沒有字了：可能是名稱，也可能每一筆是不同的動作（會簽、催辦）。列出來給人看
      const said = flat(rawText(target));
      if (!path.want.text && said && !path.want.file) {
        const alike = [target, ...peers.map(([box, words]) => candidatesOf(box, path.want, words)).filter((x) => x.length === 1).map((x) => x[0])].slice(0, 200);
        path.named = alike.map((x) => flat(rawText(x)));
        // 網址只差編號（/news/1、/news/2）：連到同一種頁面，是名稱。/sign/1、/remind/2 不一樣，是不同的動作
        const shapes = new Set(alike.map((x) => {
          const link = x.closest("a[href]");
          return link && /^https?:/.test(link.href) && !link.hasAttribute("onclick") && !link.getAttribute("href").startsWith("#")
            ? decoded(link.href).split("#")[0].replace(/\d+/g, "#") : null;
        }));
        path.sameLink = shapes.size === 1 && !shapes.has(null) && alike.length > 1;
      }
    } else {
      const strip = ownWords(arg.strip);
      path = byPlace(null, target, byNumber(document.body, target, pathFor(document.body, target, false, strip), strip, []), strip, []);
    }
    return { near: path.near, mine: path.mine, places: path.places, want: path.want, choose: path.choose, choices: path.choices, count: path.count, named: path.named || null, alone: !!path.alone, sameLink: !!path.sameLink };
  }
  if (mode === "targetMark") {
    const root = arg.in ? window.__webrelayCollect.queryAllDeep(`[data-webrelay-target="${CSS.escape(arg.in)}"]`)[0] : document.body;
    if (!root) return { count: 0 };
    const self = arg.find.self && arg.in;
    const found = self ? { el: root.matches(ACTIONS) ? root : null } : resolvePath(root, arg.find, ownWords(arg.strip));
    if (!found.el) return { count: found.count || 0 };
    found.el.setAttribute("data-webrelay-target", arg.token);
    const link = found.el.closest("a[href]");
    return { count: 1, url: link && /^https?:/.test(link.href) ? link.href : "" };
  }
  if (mode === "recordPath") {
    const anchor = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`);
    if (!anchor && !arg.set) return null;
    const target = arg.target.closest(SELECTOR) || arg.target;
    const entries = listOf(anchor, metrics(), !!arg.wide, arg.set).items;
    const index = entries.findIndex(x => (x.rowNode || x.el).contains(target));
    if (index < 0) return null;
    const { el } = entries[index];
    return { index, path: target === el ? null : rowPath(entries, index, target, arg.wide) };
  }
  if (mode === "resolveItem") {
    const el = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`);
    const entries = !arg.detail && el ? listOf(el, metrics(), !!arg.path.wide, arg.set).items : [];
    const index = entries.findIndex(x => x.el === el);
    const root = arg.detail ? document.body : index >= 0 && (entries[index].rowNode || entries[index].el);
    if (!root) return null;
    const strip = arg.detail ? stripList(arg.strip) : rowStrips(entries)[index];
    const found = resolvePath(root, arg.path, strip);
    const hits = found.all || (found.el ? [found.el] : []);
    if (!hits.length) return { count: found.count || 0 };
    const state = { next: arg.next, seen: new Set() };
    const forLabels = buildForLabels();
    const items = hits.map((hit) => {
      const item = describe(hit, { forLabels });
      item.ref = assign(hit, state);
      return item;
    });
    return { items, next: state.next, metrics: metrics() };
  }
  if (mode === "similar") {
    const target = arg.element || (arg.ref ? document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.ref)}"]`) : null);
    if (!target && !arg.set) return null;
    const state = { next: arg.next || 1, seen: new Set() };
    const m = metrics();
    const forLabels = buildForLabels();
    const found = listOf(target, m, !!arg.wide, arg.set);
    if (!arg.set && arg.wide && (found.isTable || !found.items.length)) return null;
    const items = [];
    const keys = [];
    const keySet = new Set();
    let hasDupOrEmpty = false;
    for (const entry of found.items) {
      const item = describe(entry.el, {
        forLabels,
        css: entry.css,
        visible: entry.visible,
        rect: entry.rect,
      });
      const key = itemText(entry.el);
      item.key = key;
      item.row = [];
      item.at = entry.at;
      if (!key || keySet.has(key)) hasDupOrEmpty = true;
      keySet.add(key);
      keys.push(key);
      items.push(item);
    }
    if (found.isTable && (hasDupOrEmpty || arg.fields)) {
      for (let i = 0; i < found.items.length; i++) {
        const r = found.items[i].rowNode;
        if (r && r.cells) {
          const cells = [];
          for (let c = 0; c < r.cells.length; c++) cells.push(trimLabel(fastText(r.cells[c])));
          items[i].row = cells;
        }
      }
    }
    if (arg.set && hasDupOrEmpty) {          // 每一列都叫「下載」：把那一列的各段文字給上層挑一段來稱呼
      const all = found.items.map((x) => leavesOf(x.rowNode));
      const times = new Map();
      for (const list of all) for (const t of new Set(list.map((x) => x.text))) times.set(t, (times.get(t) || 0) + 1);
      // 先用只有這一列才有的字：做完後前面多了「已處理」，還是叫同一個名稱
      const own = all.map((list) => list.filter((x) => times.get(x.text) < 2 && /[a-z\u3400-\u9fff]/i.test(x.text)));
      const use = own.every((list) => list.length) ? own : all;
      use.forEach((list, i) => { items[i].row = list.slice(0, 8).map((x) => x.shown); });
    }
    // Batch DOM writes AFTER all reads to avoid layout thrashing
    for (let i = 0; i < found.items.length; i++) {
      items[i].ref = assign(found.items[i].el, state);
    }
    const out = { items, columns: found.columns, next: state.next, metrics: m, missing: found.missing, hidden: found.hidden };
    if (arg.clicked) {
      const clicked = document.querySelector(`[data-webrelay-ref="${CSS.escape(arg.clicked)}"]`);
      const index = found.items.findIndex(x => (x.rowNode || x.el).contains(clicked));
      if (index < 0) return null;
      const { el, rowNode } = found.items[index];
      out.index = index;
      out.path = clicked === el ? null : rowPath(found.items, index, clicked, arg.wide);
      out.fields = rowNode && rowNode.cells ? Array.from(rowNode.cells, c => trimLabel(fastText(c))) : [];
    }
    return arg.asJson ? JSON.stringify(out) : out;
  }
  if (mode === "slot") {                     // 表格同一欄第 row 個看得見的列
    const target = arg.element;
    const cell = target && target.closest("td");
    const table = cell && cell.closest("table");
    if (!cell || !table) return { error: "notable" };
    const col = Array.from(cell.parentElement.cells).indexOf(cell);
    const path = relPath(cell, target);
    const rows = bodyRows(table).filter((r) => isVisible(r));
    const r = rows[arg.row];
    if (!r) return { item: null, visible: rows.length };
    const hit = r.cells[col] && follow(r.cells[col], path);
    if (!hit) return { item: null, visible: rows.length };
    const state = { next: arg.next || 1, seen: new Set() };
    const item = describe(hit);
    item.ref = assign(hit, state);
    return { item, next: state.next, metrics: metrics(), visible: rows.length };
  }
  if (mode === "scroll") {                   // 把表格所在的捲動區往下捲 rows 列
    const target = arg.element;
    const table = target && target.closest("table");
    if (!table) return false;
    const row = bodyRows(table)[0];
    const h = row ? row.getBoundingClientRect().height : 24;
    let box = table.parentElement;
    while (box && box !== document.body && box.scrollHeight <= box.clientHeight) box = box.parentElement;
    (box && box !== document.body ? box : document.scrollingElement).scrollBy(0, h * (arg.rows || 1));
    return true;
  }

  const el = arg.element;
  if (!el) return null;
  if (mode === "read") {
    const tag = tagOf(el);
    const value = valueOf(el, tag, typeOf(el));
    return value !== null && tag !== "table" ? String(value) : clean(el.innerText, 100000);
  }
  if (mode === "table") return readTable(el, arg.maxRows || 100000);
  if (mode === "options") {
    const tag = tagOf(el);
    return {
      tag, type: typeOf(el), contenteditable: !!el.isContentEditable,
      options: tag === "select" ? Array.from(el.options).map((o) => ({ label: clean(o.label || o.text), value: o.value })) : [],
    };
  }
  return null;
}
