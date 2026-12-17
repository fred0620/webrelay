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
//   intercept 設定錄製腳本要不要攔下點擊（指元素時）
//   rect / read / table / options / highlight   對 arg.element 這一個元素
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

  const ownText = (el) => clean(el.innerText || el.textContent);

  // 同一列前面的文字：表格的前一格，或往前（最多往上三層）找到的第一段文字；中間隔著別的控制項就停。
  const prevText = (el) => {
    const cell = el.closest("td, th");
    if (cell && cell.previousElementSibling) {
      const t = trimLabel(cell.previousElementSibling.innerText);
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
          const t = trimLabel(sib.innerText);
          if (t) return t.slice(0, 40);
        }
      }
      node = node.parentElement;
    }
    return "";
  };

  const labelOf = (el, tag, type, role) => {
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const t = trimLabel(by.split(/\s+/).map((id) => document.getElementById(id))
        .filter(Boolean).map((n) => n.innerText || n.textContent).join(" "));
      if (t) return t;
    }
    const aria = trimLabel(el.getAttribute("aria-label"));
    if (aria) return aria;
    if (el.id) {
      const forLabel = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      const t = forLabel && trimLabel(forLabel.innerText);
      if (t) return t;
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

  const describe = (el) => {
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
    return {
      ref: el.getAttribute("data-webrelay-ref") || "",
      tag, type, role,
      id: el.id || "",
      testid: el.getAttribute("data-testid") || "",
      label: labelOf(el, tag, type, role),
      text,
      css: cssPath(el),
      visible: isVisible(el),
      rect: rectOf(el),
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
    let cssHits = null;
    if (arg.css) {
      try { cssHits = new Set(document.querySelectorAll(arg.css)); } catch (e) { cssHits = new Set(); }
    }
    const items = [];
    const seenEls = new Set();
    const push = (el) => {
      if (!el || seenEls.has(el)) return;
      seenEls.add(el);
      if (tagOf(el) === "input" && typeOf(el) === "hidden") return;
      if (!isVisible(el)) return;
      const item = describe(el);
      item.ref = assign(el, state);
      item.cssHit = cssHits ? cssHits.has(el) : false;
      items.push(item);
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
    return { items, next: state.next, metrics: metrics(), anchors: arg.near ? anchorsFor(arg.near) : [] };
  }
  if (mode === "describe") {
    let el = arg.target;
    if (el && el.nodeType !== 1) el = el.parentElement;
    if (!el) return null;
    el = el.closest(SELECTOR) || el;
    if (arg.token) el.setAttribute("data-webrelay-pick", arg.token);   // 錄製時標記，之後用 pick 找回
    return { item: describe(el), metrics: metrics() };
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
      const same = Array.from(node.children).filter((c) => c.tagName === tag);
      node = same[index];
      if (!node) return null;
    }
    return node;
  };
  const bodyRows = (table) => {
    const head = table.tHead ? Array.from(table.tHead.rows) : [];
    const foot = table.tFoot ? Array.from(table.tFoot.rows) : [];
    let rows = Array.from(table.rows).filter((r) => !head.includes(r) && !foot.includes(r));
    if (!head.length && rows.length && rows[0].querySelector("th")) rows = rows.slice(1);
    return rows.filter((r) => r.closest("table") === table);
  };
  const itemText = (el) => trimLabel(ownText(el) || el.value || el.getAttribute("aria-label") || el.title || "");
  const similarOf = (el) => {
    const cell = el.closest("td, th");
    const table = cell && cell.closest("table");
    if (cell && table && tagOf(cell) === "td") {           // 同一個表格、同一欄
      const row = cell.parentElement;
      const col = Array.from(row.cells).indexOf(cell);
      const path = relPath(cell, el);
      const out = [];
      for (const r of bodyRows(table)) {
        const c = r.cells[col];
        const hit = c && path && follow(c, path);
        if (hit && isVisible(hit)) out.push({ el: hit, row: Array.from(r.cells).map((x) => trimLabel(x.innerText)) });
      }
      if (out.length >= 2) return { items: out, columns: (table.tHead && table.tHead.rows.length)
        ? Array.from(table.tHead.rows[table.tHead.rows.length - 1].cells).map((x) => trimLabel(x.innerText)) : [] };
    }
    let node = el;                                          // 同一個清單的同層項目
    for (let depth = 0; depth < 6 && node && node.parentElement && node !== document.body; depth++) {
      const parent = node.parentElement;
      const sibs = Array.from(parent.children).filter((c) => c.tagName === node.tagName && c.className === node.className);
      if (sibs.length >= 2) {
        const path = relPath(node, el);
        const out = [];
        for (const sib of sibs) {
          const hit = path && follow(sib, path);
          if (hit && isVisible(hit) && hit.tagName === el.tagName) out.push({ el: hit, row: [] });
        }
        if (out.length >= 2) return { items: out, columns: [] };
      }
      node = parent;
    }
    const pattern = cssPath(el).replace(/:nth-of-type\(\d+\)/g, "");   // 相同的 tag＋路徑樣式
    let hits = [];
    try { hits = Array.from(document.querySelectorAll(pattern)); } catch (e) { hits = []; }
    hits = hits.filter((h) => isVisible(h) && h.className === el.className);
    if (!hits.includes(el)) hits = [el];
    return { items: hits.map((h) => ({ el: h, row: [] })), columns: [] };
  };
  if (mode === "similar") {
    const target = arg.element;
    if (!target) return null;
    const state = { next: arg.next || 1, seen: new Set() };
    const found = similarOf(target);
    const items = found.items.map(({ el, row }) => {
      const item = describe(el);
      item.ref = assign(el, state);
      item.key = itemText(el);
      item.row = row;
      return item;
    });
    return { items, columns: found.columns, next: state.next, metrics: metrics() };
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
  if (mode === "intercept") { window.__webrelayIntercept = !!arg.on; return true; }

  const el = arg.element;
  if (!el) return null;
  if (mode === "rect") return { rect: rectOf(el), visible: isVisible(el) };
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
  if (mode === "highlight") {
    const KEY = "data-webrelay-outline";
    if (arg.on) {
      if (!el.hasAttribute(KEY)) el.setAttribute(KEY, `${el.style.outline}|${el.style.outlineOffset}`);
      el.style.outline = "3px solid #3b82f6";
      el.style.outlineOffset = "2px";
    } else if (el.hasAttribute(KEY)) {
      const [outline, offset] = el.getAttribute(KEY).split("|");
      el.style.outline = outline || "";
      el.style.outlineOffset = offset || "";
      el.removeAttribute(KEY);
    }
    return true;
  }
  return null;
}
