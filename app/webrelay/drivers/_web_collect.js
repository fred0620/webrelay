/* v0.5.0 批次清單推論、單次 evaluate 收集、捲動與 AJAX 變更指紋。
 * 全部函式以單次 evaluate 執行並回傳 JSON 字串，減少 Playwright IPC 序列化成本。
 */
(function () {
  "use strict";

  const TOTAL_RE = /^(?:(?:合計|小計|總計|總金額)(?:$|[\s:：(\[（【\d.,，])|(?:total|subtotal|grand\s*total)\b)/i;
  const GEN_TOKEN_RE = /\d{5,}|^[a-f0-9]{8,}$|__[a-z0-9]{5,}$|css-[a-z0-9]{5,}$|sc-[a-z0-9]{5,}$/i;

  function hasShadow(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let node = walker.nextNode();
    while (node) {
      if (node.shadowRoot) return true;
      node = walker.nextNode();
    }
    return false;
  }

  function queryAllDeep(selector, root) {
    const base = root || document;
    let direct = [];
    try {
      direct = Array.from(base.querySelectorAll(selector));
    } catch (_e) {
      return [];
    }
    if (direct.length > 0) return direct;
    // 只有找不到時才穿透 open shadowRoot，避免一般頁面多掃一次整棵 DOM
    const found = [];
    const seen = new Set();
    const visit = (scope) => {
      try {
        for (const el of scope.querySelectorAll(selector)) {
          if (!seen.has(el)) {
            seen.add(el);
            found.push(el);
          }
        }
      } catch (_e) { /* ignore invalid selector in sub-scope */ }
      const els = scope.querySelectorAll ? scope.querySelectorAll("*") : [];
      for (const el of els) {
        if (el.shadowRoot) visit(el.shadowRoot);
      }
    };
    visit(base);
    return found;
  }

  function isGeneratedToken(tok) {
    return !tok || tok.length > 40 || GEN_TOKEN_RE.test(tok);
  }

  function semanticClasses(el) {
    if (!el || !el.classList) return [];
    const out = [];
    for (const c of el.classList) {
      if (!isGeneratedToken(c) && !/^(active|selected|hover|focus|hidden|v2|even|odd|row-\d+)$/i.test(c)) {
        out.push(c);
      }
    }
    return out;
  }

  function cssEscapeIdent(s) {
    return (window.CSS && CSS.escape) ? CSS.escape(s) : String(s).replace(/([^a-zA-Z0-9_-])/g, "\\$1");
  }

  function stableContainerSelector(el) {
    if (!el || el === document.body || el === document.documentElement) return "";
    const id = el.getAttribute("id");         // 表單裡有 name="id" 的欄位時，form.id 會變成那個欄位
    if (id && !isGeneratedToken(id)) return "#" + cssEscapeIdent(id);
    for (const attr of el.attributes || []) {
      if (attr.name === "data-testid" || attr.name === "data-list" || attr.name === "data-table") {
        if (attr.value && !isGeneratedToken(attr.value)) {
          return `${el.tagName.toLowerCase()}[${attr.name}="${attr.value.replace(/"/g, '\\"')}"]`;
        }
      }
    }
    const classes = semanticClasses(el);
    if (classes.length) {
      const sel = `${el.tagName.toLowerCase()}.${cssEscapeIdent(classes[0])}`;
      if (document.querySelectorAll(sel).length === 1) return sel;
    }
    return "";
  }

  function isRowHidden(el) {
    if (!el) return true;
    if (el.hidden || el.getAttribute("aria-hidden") === "true") return true;
    const style = el.style;
    if (style && (style.display === "none" || style.visibility === "hidden")) return true;
    if (el.classList && (el.classList.contains("hidden") || el.classList.contains("sr-only"))) return true;
    return false;
  }

  function isHeaderOrTotalRow(row) {
    if (!row || !row.tagName) return false;
    const tag = row.tagName.toLowerCase();
    if (tag === "tr") {
      const parent = row.parentElement;
      if (parent) {
        const ptag = parent.tagName.toLowerCase();
        if (ptag === "thead" || ptag === "tfoot") return true;
      }
      const cells = Array.from(row.children).filter((c) => c.tagName === "TD" || c.tagName === "TH");
      if (cells.length > 0 && cells.every((c) => c.tagName === "TH")) return true;
      if (row.classList && (row.classList.contains("total") || row.classList.contains("subtotal") || row.classList.contains("summary") || row.classList.contains("total-row"))) {
        return true;
      }
      const firstText = (cells[0] ? cells[0].textContent : row.textContent || "").trim();
      if (TOTAL_RE.test(firstText)) return true;
      if (cells.length === 1) {
        const span = parseInt(cells[0].getAttribute("colspan") || "1", 10);
        if (span >= 2) return true;
      }
    } else if (row.classList && (row.classList.contains("total") || row.classList.contains("subtotal") || row.classList.contains("header"))) {
      return true;
    }
    return false;
  }

  function isDataRow(row) {
    return !isRowHidden(row) && !isHeaderOrTotalRow(row);
  }

  function buildRowSelector(rowEl) {
    const tag = rowEl.tagName.toLowerCase();
    const parent = rowEl.parentElement;
    if (tag === "tr") {
      const table = rowEl.closest("table");
      if (table) {
        const tSel = stableContainerSelector(table) || "table";
        if (parent && parent.tagName.toLowerCase() === "tbody") {
          return `${tSel} > tbody > tr`;
        }
        return `${tSel} > tr`;
      }
    }
    if (parent) {
      const pSel = stableContainerSelector(parent);
      const role = rowEl.getAttribute("role");
      const rCls = semanticClasses(rowEl);
      let child = tag;
      if (role === "row" || role === "listitem") {
        child = `${tag}[role="${role}"]`;
      } else if (rCls.length) {
        child = `${tag}.${cssEscapeIdent(rCls[0])}`;
      }
      if (pSel) return `${pSel} > ${child}`;
      // 往上再找一層有穩定 id/class 的容器，避免誤抓別的清單
      let anc = parent.parentElement;
      let chain = [parent.tagName.toLowerCase()];
      while (anc && chain.length < 3) {
        const aSel = stableContainerSelector(anc);
        if (aSel) return `${aSel} > ${chain.reverse().join(" > ")} > ${child}`;
        chain.push(anc.tagName.toLowerCase());
        anc = anc.parentElement;
      }
      return child;
    }
    return tag;
  }

  function structuralSig(el) {
    return el.tagName + ":" + (el.getAttribute("role") || "") + ":" + el.children.length;
  }

  function rowPriority(el) {
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute("role") || "";
    if (tag === "tr") return 4;
    if (tag === "li") return 3;
    if (role === "row" || role === "listitem") return 2;
    return 1;
  }

  function inferFromOne(el) {
    let best = null;
    let cur = el;
    while (cur && cur !== document.body && cur !== document.documentElement) {
      const parent = cur.parentElement;
      if (parent && parent !== document.documentElement) {
        const tag = cur.tagName;
        const sibs = Array.from(parent.children).filter(
          (c) => c.tagName === tag && !isRowHidden(c) && !isHeaderOrTotalRow(c)
        );
        if (sibs.length >= 2) {
          const sig = structuralSig(cur);
          const sameSig = sibs.filter((s) => s.tagName === tag && ((s.getAttribute("role") || "") === (cur.getAttribute("role") || "")));
          if (sameSig.length >= 2) {
            const prio = rowPriority(cur);
            if (!best || prio > best.prio) {
              best = { el: cur, prio, sig };
              if (prio >= 3) break;
            }
          }
        }
      }
      cur = parent;
    }
    return best ? best.el : el;
  }

  function inferFromTwo(a, b) {
    if (a === b) return inferFromOne(a);
    const ancA = new Set();
    let cur = a;
    while (cur) { ancA.add(cur); cur = cur.parentElement; }
    let lca = b;
    while (lca && !ancA.has(lca)) lca = lca.parentElement;
    if (!lca) return inferFromOne(a);
    let branchA = a;
    while (branchA && branchA.parentElement !== lca) branchA = branchA.parentElement;
    let branchB = b;
    while (branchB && branchB.parentElement !== lca) branchB = branchB.parentElement;
    return branchA || branchB || lca;
  }

  function tableHeaders(rowEl) {
    const table = rowEl.closest("table");
    if (!table) return [];
    const headerRow = table.querySelector("thead tr");
    if (!headerRow) return [];
    const names = [];
    for (const cell of headerRow.children) {
      if (cell.tagName !== "TH" && cell.tagName !== "TD") continue;
      const span = Math.max(1, parseInt(cell.getAttribute("colspan") || "1", 10));
      const label = (cell.textContent || "").trim();
      for (let i = 0; i < span; i++) names.push(label);
    }
    return names;
  }

  function uniqueName(raw, used) {
    const base = (raw || "").trim().slice(0, 30) || `欄${used.size + 1}`;
    let name = base;
    let n = 2;
    while (used.has(name)) {
      name = `${base}${n}`;
      n += 1;
    }
    used.add(name);
    return name;
  }

  function expandTableRowsWithRowspan(rows) {
    // 僅在真的有 rowspan 時才建矩陣；保留每列的有效儲存格文字與連結
    const matrix = [];
    const active = []; // colIdx -> {text, href, remaining}
    for (const row of rows) {
      if (row.tagName !== "TR") {
        matrix.push(null);
        continue;
      }
      const cells = Array.from(row.children).filter((c) => c.tagName === "TD" || c.tagName === "TH");
      const out = [];
      let col = 0;
      let ci = 0;
      while (ci < cells.length || col < active.length) {
        while (active[col] && active[col].remaining > 0) {
          out[col] = { text: active[col].text, href: active[col].href, el: null };
          active[col].remaining -= 1;
          col += 1;
        }
        if (ci >= cells.length) break;
        const cell = cells[ci++];
        const rs = Math.max(1, parseInt(cell.getAttribute("rowspan") || "1", 10));
        const cs = Math.max(1, parseInt(cell.getAttribute("colspan") || "1", 10));
        const link = cell.querySelector("a[href]");
        const text = (cell.innerText || cell.textContent || "").trim();
        const href = link ? resolveAttr(link, "href") : null;
        for (let k = 0; k < cs; k++) {
          out[col] = { text, href, el: cell };
          if (rs > 1) active[col] = { text, href, remaining: rs - 1 };
          col += 1;
        }
      }
      matrix.push(out);
    }
    return matrix;
  }

  function resolveAttr(el, attr) {
    if (el && el.type === "password") return "";
    if (!el) return "";
    if (!attr && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) return (el.tagName === "SELECT" ? el.selectedOptions[0]?.textContent || "" : String(el.value || "")).trim();
    if (!attr) return (el.innerText || el.textContent || "").trim();
    if (attr === "href" || attr === "src") {
      const raw = el.getAttribute(attr);
      if (!raw) return "";
      try {
        return new URL(raw, document.baseURI).href;
      } catch (_e) {
        return raw;
      }
    }
    if (attr === "value") return el.value !== undefined ? String(el.value) : (el.getAttribute("value") || "");
    return el.getAttribute(attr) || "";
  }

  function guessFields(sampleRow) {
    const used = new Set();
    const fields = {};
    if (sampleRow.tagName === "TR") {
      const headers = tableHeaders(sampleRow);
      const cells = Array.from(sampleRow.children).filter((c) => c.tagName === "TD" || c.tagName === "TH");
      cells.forEach((cell, idx) => {
        const rawLabel = headers[idx] || cell.getAttribute("aria-label") || `欄${idx + 1}`;
        const link = cell.querySelector("a[href]");
        const text = (cell.textContent || "").trim();
        const colSel = `td:nth-of-type(${idx + 1})`;
        if (link) {
          const name = uniqueName(rawLabel, used);
          fields[name] = { css: `${colSel} a` };
          const linkName = uniqueName(`${name}連結`, used);
          fields[linkName] = { css: `${colSel} a`, attr: "href" };
        } else if (text || headers[idx]) {
          const name = uniqueName(rawLabel, used);
          fields[name] = { css: colSel };
        }
      });
      return fields;
    }

    // 非表格項目：挑有語意的子元素與連結
    const candidates = Array.from(sampleRow.querySelectorAll("a[href], [data-field], span, div, p, h2, h3, h4, time"));
    const picked = [];
    for (const node of candidates) {
      if (node.children.length > 0 && node.tagName !== "A") continue;
      if (node.closest("table") && node.closest("table") !== sampleRow.closest("table")) continue;
      const text = (node.textContent || "").trim();
      const cls = semanticClasses(node);
      if (!text && node.tagName !== "A") continue;
      let sel = "";
      if (node.dataset && node.dataset.field) sel = `[data-field="${node.dataset.field}"]`;
      else if (cls.length) sel = `.${cssEscapeIdent(cls[0])}`;
      else if (node.tagName === "A") sel = "a[href]";
      else if (node.tagName === "TIME") sel = "time";
      else continue;
      if (sampleRow.querySelectorAll(sel).length !== 1) continue;
      const label = node.getAttribute("aria-label") || (node.dataset && node.dataset.field) || (cls[0] || `欄${used.size + 1}`);
      if (node.tagName === "A") {
        const name = uniqueName(label, used);
        fields[name] = { css: sel };
        const linkName = uniqueName(`${name}連結`, used);
        fields[linkName] = { css: sel, attr: "href" };
      } else {
        const name = uniqueName(label, used);
        fields[name] = { css: sel };
      }
      picked.push(node);
      if (picked.length >= 10) break;
    }
    if (!Object.keys(fields).length) {
      fields["內容"] = { css: "" };
      const link = sampleRow.querySelector("a[href]");
      if (link) fields["連結"] = { css: "a[href]", attr: "href" };
    }
    return fields;
  }

  function hasRowspan(rows) {
    for (const r of rows) {
      if (r.tagName === "TR" && r.querySelector("td[rowspan], th[rowspan]")) return true;
    }
    return false;
  }

  // 這一列屬於哪一組。group.css 空白代表列本身；before 代表組名在前面的同層標題。
  // cache 記住已經往前找過的標題，幾千列時不必每一列從頭找。
  function groupHeading(row, group, cache) {
    const box = group.css ? (row.parentElement && row.parentElement.closest(group.css)) : row;
    if (!box) return null;
    let target = null;
    if (group.before) {
      const passed = [];
      for (let el = box; el; el = el.previousElementSibling) {
        if (cache.has(el)) { target = cache.get(el); break; }
        if (el !== box && el.matches(group.name.css)) { target = el; break; }
        passed.push(el);
      }
      for (const el of passed) cache.set(el, target);
    } else {
      target = group.name.css ? box.querySelector(group.name.css) : box;
    }
    return target;
  }

  function groupName(row, group, cache = new Map()) {
    const target = groupHeading(row, group, cache);
    return target ? resolveAttr(target, group.name.attr || null).replace(/\s+/g, " ").trim() : "";
  }

  const WAITING = /^(資料|更多)?(正在)?(載入|讀取|加載|加载|查詢)中?.{0,3}$|^請稍[候後].{0,3}$|^loading.{0,4}$|^please wait.{0,3}$/i;
  function collectBatch(rowSelector, fieldsSpec, offset, limit) {
    const allDom = queryAllDeep(rowSelector);
    const dataRows = allDom.filter(isDataRow);
    const total = dataRows.length;
    const start = Math.max(0, offset || 0);
    const end = Math.min(total, start + (limit || 500));
    const useMatrix = dataRows.length > 0 && hasRowspan(dataRows);
    const matrix = useMatrix ? expandTableRowsWithRowspan(dataRows.slice(0, end)) : null;
    const fieldEntries = Object.entries(fieldsSpec || {});
    const rows = [];
    const waiting = [];               // 整列只寫著「載入中…」的，不是資料
    const headings = new Map();
    let unheaded = 0;                 // 開頭有幾列在網頁上找不到標題；有標題但沒有字的不算

    for (let i = start; i < end; i++) {
      const row = dataRows[i];
      const rec = {};
      if (WAITING.test(flatName(row.textContent))) waiting.push(i - start);
      for (const [name, spec] of fieldEntries) {
        if (spec.group) {
          rec[name] = groupName(row, spec.group, headings);
          if (unheaded === i - start && !groupHeading(row, spec.group, headings)) unheaded += 1;
          continue;
        }
        const css = spec.css || "";
        const attr = spec.attr || null;
        if (useMatrix && matrix[i] && css) {
          const m = /^td:nth-of-type\((\d+)\)(?:\s+(a(?:\[href\])?))?$/.exec(css.trim());
          if (m) {
            const cIdx = parseInt(m[1], 10) - 1;
            const slot = matrix[i][cIdx];
            if (slot) {
              if (attr === "href" && m[2]) {
                rec[name] = slot.href || "";
                continue;
              }
              if (!attr) {
                rec[name] = slot.text || "";
                continue;
              }
            }
          }
        }
        let target = null;
        if (!css) {
          target = row;
        } else {
          try {
            target = row.querySelector(css);
          } catch (_e) {
            target = null;
          }
          if (!target && row.shadowRoot) {
            try { target = row.shadowRoot.querySelector(css); } catch (_e) { target = null; }
          }
        }
        rec[name] = target ? resolveAttr(target, attr) : "";
      }
      rows.push(rec);
    }

    return JSON.stringify({
      rows,
      total,
      waiting, unheaded,
      offset: start,
      pageUrl: location.href,
      title: document.title || "",
    });
  }

  function inferRow(selectors) {
    const els = [];
    for (const sel of selectors || []) {
      const found = queryAllDeep(sel);
      if (!found.length) return JSON.stringify({ error: "not_found" });
      const el = found[0];
      // 偵測 closed shadow root：自訂元素且沒有 shadowRoot 也沒有子節點
      if (el.tagName && el.tagName.includes("-") && el.shadowRoot === null && el.children.length === 0 && !(el.textContent || "").trim()) {
        return JSON.stringify({ closedShadow: true });
      }
      els.push(el);
    }
    if (!els.length) return JSON.stringify({ error: "empty" });
    const rowEl = els.length >= 2 ? inferFromTwo(els[0], els[1]) : inferFromOne(els[0]);
    const rowSelector = buildRowSelector(rowEl);
    const matches = queryAllDeep(rowSelector).filter(isDataRow);
    const fields = guessFields(matches[0] || rowEl);
    const sampleData = JSON.parse(collectBatch(rowSelector, fields, 0, Math.min(20, matches.length || 1)));
    return JSON.stringify({
      row: rowSelector,
      fields,
      count: sampleData.total,
      sampleRows: sampleData.rows,
    });
  }

  function findScrollContainer(rowSelector) {
    const first = queryAllDeep(rowSelector)[0];
    let cur = first ? first.parentElement : null;
    while (cur && cur !== document.body && cur !== document.documentElement) {
      const style = getComputedStyle(cur);
      if ((style.overflowY === "auto" || style.overflowY === "scroll") && cur.scrollHeight > cur.clientHeight + 2) {
        return cur;
      }
      cur = cur.parentElement;
    }
    return document.scrollingElement || document.documentElement;
  }

  function scrollStep(rowSelector) {
    const el = findScrollContainer(rowSelector);
    const before = el.scrollTop;
    const step = Math.max(200, Math.floor((el.clientHeight || window.innerHeight || 600) * 0.8));
    el.scrollTop = Math.min(el.scrollHeight, before + step);
    const atBottom = el.scrollTop + (el.clientHeight || window.innerHeight) >= el.scrollHeight - 4;
    return JSON.stringify({
      moved: el.scrollTop > before,
      scrollTop: el.scrollTop,
      scrollHeight: el.scrollHeight,
      atBottom,
    });
  }

  function findRow([selector, fields, expected]) {
    const rows = queryAllDeep(selector).filter(isDataRow);
    const values = JSON.parse(collectBatch(selector, fields, 0, rows.length)).rows;
    const matches = rows.filter((_, i) => Object.keys(expected).every(k => values[i][k] === expected[k]));
    return matches[0] || null;
  }

  function markRowTarget(identity, css, token) {
    const row = findRow(identity);
    if (!row) return false;
    const target = css ? (queryAllDeep(css, row)[0] || null) : row;
    if (!target) return false;
    target.setAttribute("data-webrelay-target", String(token));
    // 等待可點擊期間，虛擬清單可能已經重用同一個節點。
    const guard = event => {
      if (findRow(identity) !== row || !row.contains(target)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    };
    target.addEventListener("click", guard, {capture: true, once: true});
    target.__wrGuard = guard;
    return true;
  }

  function clearRowTarget(token) {
    const sel = `[data-webrelay-target="${cssEscapeIdent(String(token))}"]`;
    for (const el of queryAllDeep(sel)) {
      el.removeEventListener("click", el.__wrGuard, true);
      delete el.__wrGuard;
      el.removeAttribute("data-webrelay-target");
    }
    return true;
  }

  function readFields(fieldsSpec, identity) {
    const root = identity ? findRow(identity) : document;
    if (!root) return JSON.stringify(null);
    const out = {};
    for (const [name, spec] of Object.entries(fieldsSpec || {})) {
      const css = spec.css || "";
      const attr = spec.attr || null;
      let target = null;
      if (!css) target = root === document ? document.body : root;
      else {
        target = findValue(spec, root);
      }
      if (target && target.type !== "password") out[name] = resolveAttr(target, attr);
    }
    return JSON.stringify(out);
  }

  // ---------- 建立流程時：使用者點的東西怎麼記（0.5.0 §3.2） ----------

  function closestDeep(el, test) {
    for (let at = el; at; at = at.parentElement || (at.getRootNode && at.getRootNode().host) || null) if (test(at)) return at;
    return null;
  }

  /** 從 root 到 el 的路徑。每一段都確認找得回同一個元素，找不回就說做不到。 */
  function pathWithin(el, root) {
    if (el === root) return "";
    const found = (css) => { try { return queryAllDeep(css, root)[0] === el; } catch { return false; } };
    if (root === document) {
      const own = stableContainerSelector(el);
      if (own && found(own)) return own;
    }
    const parts = [];
    for (let at = el; at && at !== root && at !== document.documentElement; at = at.parentElement) {
      const parent = at.parentElement;
      const box = root === document && at !== el ? stableContainerSelector(at) : "";
      if (box) {
        parts.unshift(box);
        const css = parts.join(" > ");
        return found(css) ? css : null;
      }
      const tag = at.tagName.toLowerCase();
      const alike = parent ? Array.from(parent.children).filter((x) => x.tagName === at.tagName) : [at];
      const name = semanticClasses(at).find((c) => alike.filter((x) => x.classList.contains(c)).length === 1);
      parts.unshift(alike.length === 1 ? tag : name ? `${tag}.${cssEscapeIdent(name)}` : `${tag}:nth-of-type(${alike.indexOf(at) + 1})`);
    }
    const css = root === document ? parts.join(" > ") : `:scope > ${parts.join(" > ")}`;
    if (found(css)) return css;
    const loose = parts.join(" > ");
    return found(loose) ? loose : null;
  }

  const flatName = (s) => String(s || "").replace(/\s+/g, " ").trim().replace(/[：:]$/, "").trim();
  const isName = (text) => !!text && text.length <= 20 && !/\d/.test(text);
  // 大小、日期、次數、編號每一筆本來就不同；「第1季」「2023年」這種會改變意思，要留著
  const SHIFTY = [/[\d.,]+\s*(bytes?|[kmgt]i?b)\b/gi, /\d{2,4}\s*[-/.年]\s*\d{1,2}\s*([-/.月]\s*\d{1,2}\s*日?)?/g, /\d{1,2}:\d{2}(:\d{2})?/g,
    /[(（]\s*[\d,]+\s*[)）]/g, /\d+\s*(天|小時|分鐘|秒|週|個月|年)前/g, /(?<!第\s*)[\d,.]+\s*(次|筆|頁|人|個|元|份|%|％)/g, /^\s*#?\d+\s*[.、)]?\s*$/];
  const settled = (text) => SHIFTY.reduce((t, r) => t.replace(r, " "), String(text || "")).replace(/\s+/g, " ").trim();
  /** 「資本額：100 元」自己就寫著名稱。 */
  const ownName = (text) => { const found = /^([^：:]{1,20})[：:]\s*\S/.exec(flatName(text)); return found && isName(found[1].trim()) ? found[1].trim() : ""; };
  const shown = (list) => { const seen = list.filter((x) => x.getClientRects().length); return seen.length ? seen : list; };      // 手機版、桌面版各一份時，只看顯示的

  /** 表格攤平成格子（算進 colspan、rowspan）。一次呼叫裡只算一次，freshTables() 清掉。 */
  let grids = new WeakMap();
  const freshTables = () => { grids = new WeakMap(); };
  function gridOf(table) {
    if (grids.has(table)) return grids.get(table);
    const rows = Array.from(table.rows), at = new Map(), grid = rows.map(() => []);
    rows.forEach((tr, y) => {
      let x = 0;
      for (const cell of tr.cells) {
        while (grid[y][x]) x += 1;
        at.set(cell, [y, x]);
        const down = Math.min(cell.rowSpan || 1, rows.length - y);
        for (let dy = 0; dy < down; dy++) for (let dx = 0; dx < Math.min(cell.colSpan || 1, 200); dx++) grid[y + dy][x + dx] = cell;
        x += cell.colSpan || 1;
      }
    });
    // 表頭列：整列都是 th，或在 thead 裡。橫跨整張表的一格是標題，不是欄名
    const heads = rows.map((tr, y) => tr.cells.length > 0 && new Set(grid[y]).size > 1 && (tr.parentElement.tagName === "THEAD" || Array.from(tr.cells).every((c) => c.tagName === "TH")));
    const out = { grid, at, heads };
    grids.set(table, out);
    return out;
  }

  /** 這一格在哪個欄名底下。兩層表頭兩層都要：「今年 預算」和「去年 預算」不同。沒有表頭是空字串。 */
  function columnOf(el) {
    const cell = el.closest("td,th"), table = cell && cell.closest("table");
    // 手機版面用 CSS 顯示的欄名，寫在屬性裡
    const said = el.closest("[data-label],[data-title],[data-th]");
    if (said && !(table && gridOf(table).heads.some(Boolean))) return flatName(said.dataset.label || said.dataset.title || said.dataset.th).slice(0, 60);
    if (!table) return "";
    const { grid, at, heads } = gridOf(table);
    const place = at.get(cell);
    if (!place) return "";
    let y = place[0] - 1;
    while (y >= 0 && !heads[y]) y -= 1;
    const names = [];
    for (; y >= 0 && heads[y]; y--) {
      const head = grid[y][place[1]];
      if (head && !names.includes(head)) names.unshift(head);
    }
    return names.map((x) => flatName(x.textContent)).filter(Boolean).join(" ").slice(0, 60);
  }

  /** 有表頭的表格裡，這一列是誰的：左邊各格的字（類別、項目）。編號、金額這種純數字不算，順序會變。 */
  function lineOf(el) {
    const cell = el.closest("td,th"), table = cell && cell.closest("table");
    const { grid, at } = table ? gridOf(table) : {};
    const place = table && at.get(cell);
    if (!place) return "";
    const left = [...new Set(grid[place[0]].slice(0, place[1]))].filter((x) => x && x !== cell).map((x) => flatName(x.textContent));
    return left.filter((x) => /[^\d\s.,:/%$()#-]/.test(x)).join(" ").slice(0, 60);
  }

  const OTHER_BLOCK = "h1,h2,h3,h4,h5,h6,table,dl,ul,ol,section,article,header,footer,nav,hr,form,fieldset";
  const CLICKABLE = "a,button,input,select,[role=button]";
  /** 緊鄰的字：「正本 1.3 MB [下載]」的「正本 1.3 MB」。同一層的字全部接起來，遇到別的按鈕就停。只看同一格裡的。
   *  side：previousSibling 或 nextSibling。node 是最靠近的那一個。 */
  function wordNear(el, stop, side) {
    for (let at = el, up = 0; at && at !== stop && up < 4; at = at.parentElement, up++) {
      if (/^(TD|TH|DD|LI|TR|BODY)$/.test(at.tagName)) return null;       // 隔壁格是別的資料
      const texts = [];
      let nearest = null;
      for (let node = at[side]; node; node = node[side]) {
        if ((node.nodeType !== 3 && node.nodeType !== 1) || /^(SCRIPT|STYLE)$/.test(node.nodeName)) continue;
        if (node.nodeType === 1 && (node.matches(CLICKABLE) || node.querySelector(CLICKABLE))) { nearest = nearest || node; break; }
        if (node.nodeType === 1 && node.matches(OTHER_BLOCK)) { nearest = nearest || node; break; }      // 整張表、整段資料、標題不是「旁邊的字」
        const text = flatName(node.textContent);
        if (!text) continue;
        nearest = nearest || node;
        if (side === "previousSibling") texts.unshift(text); else texts.push(text);
      }
      if (texts.length && settled(texts.join(" "))) return { text: texts.join(" "), node: nearest };
      if (nearest && nearest.nodeType === 1 && (nearest.matches(CLICKABLE) || nearest.matches(OTHER_BLOCK))) return null;
      if (at.parentElement && at.parentElement.children.length > 1 && up) return null;
    }
    return null;
  }
  const wordBefore = (el, stop) => wordNear(el, stop, "previousSibling");

  /** 旁邊寫的名稱：欄名、列名、標籤、「上傳日：」。row：在清單的一列裡找，前一格是別的資料，不是名稱。 */
  function nameBeside(el, row = null) {
    const cell = el.closest("td,dd"), before = cell && cell.previousElementSibling;
    if (cell && cell.tagName === "DD") return before?.tagName === "DT" ? flatName(before.textContent).slice(0, 30) : "";
    const column = columnOf(el);
    if (column) return column;
    const own = ownName(el.textContent);
    if (own && el.children.length <= 2) return own;
    if (before && before.tagName === "TH") return flatName(before.textContent).slice(0, 30);
    // 用一般儲存格寫名稱的表格：「資本額｜100」
    if (!row && before && !cell.closest("table")?.querySelector("th") && isName(flatName(before.textContent))) return flatName(before.textContent);
    const all = wordBefore(el, row);
    const word = all && { node: all.node, text: flatName(all.node.textContent) };       // 名稱只看最靠近的那一段
    if (!word || word.text.length > 30) return "";
    if (/[：:]\s*$/.test(word.node.textContent)) return word.text;
    // 「預算 101」：前面只有一段字，而且不是標題或可以點的東西
    if (!isName(word.text) || (word.node.nodeType === 1 && word.node.matches("h1,h2,h3,h4,h5,h6,a,button,input,select"))) return "";
    if (word.node.nodeType === 1 && word.node.children.length > 1) return "";      // 一整排的字，不是一個名稱
    const box = word.node.parentElement;
    return word.node.nodeType === 3 || box.children.length === 2 || word.node.matches("strong,b,label,th") ? word.text : "";
  }

  /** 按鈕在哪裡：欄名、列名（打開的那一頁才有）、前後緊鄰的字、小標題、第幾格。同樣寫「下載」的，靠這個分。 */
  function placeOf(el, row = null) {
    const near = (side) => {
      const word = wordNear(el, row, side);
      return word && !(word.node.nodeType === 1 && word.node.matches("h1,h2,h3,h4,h5,h6")) ? settled(word.text).slice(0, 80) : "";
    };
    const cell = el.closest("td,dd"), before = cell && cell.previousElementSibling;
    const line = row ? "" : cell && cell.tagName === "DD" ? (before?.tagName === "DT" ? flatName(before.textContent) : "") : cell ? lineOf(cell) : "";
    const column = columnOf(el);
    // 沒有欄名時看在哪一格：有自己的 class 就用它，不然是「2/4」
    let slot = "";
    if (row && !column) {
      let box = row;
      while (box.children.length === 1 && box.children[0] !== el && box.children[0].contains(el)) box = box.children[0];
      const kids = Array.from(box.children), at = kids.findIndex((x) => x.contains(el));
      const own = at >= 0 && semanticClasses(kids[at]).find((c) => kids.filter((x) => x.classList.contains(c)).length === 1);
      if (at >= 0 && kids.length > 1) slot = own ? `.${own}` : `${at + 1}/${kids.length}`;
    }
    return { column, line, before: near("previousSibling"), after: near("nextSibling"), ...(row ? { section: "", title: "" } : headingsOf(el)), slot };
  }

  /** 沒有用標題標籤的小標題：表格裡跨欄的一列，或表格、這一組資料前面單獨的一小段字（div、整段粗體）。 */
  function plainHeading(el) {
    const like = (x, longest) => {
      const text = flatName(x.textContent), only = x.children.length === 1 && flatName(x.children[0].textContent) === text && x.children[0].matches("strong,b,em,span,font");
      return (!x.children.length || only) && text.length <= longest && /\p{L}/u.test(settled(text)) && !ownName(text) && !/[。.!！?？]$/.test(text);
    };
    const tr = el.closest("tr");
    for (let row = tr && tr.previousElementSibling; row; row = row.previousElementSibling) {
      if (row.cells && row.cells.length === 1 && row.cells[0].colSpan > 1 && like(row.cells[0], 40)) return row.cells[0];
    }
    for (let at = el.closest("table,dl,ul") || el.parentElement, up = 0; at && at !== document.body && up < 3; at = at.parentElement, up++) {
      for (let one = at.previousElementSibling, near = true; one && !one.matches("h1,h2,h3,h4,h5,h6,[role=heading]"); one = one.previousElementSibling, near = false) {
        // 緊接在前面的一小段字；隔著別的內容時，整段是粗體才算
        if ((near || (one.children.length === 1 && one.children[0].matches("strong,b"))) && !one.matches("td,th,dt,dd,a,button,label,strong,b,script,style") && like(one, 20)) return one;
      }
    }
    return null;
  }

  /** 在哪個標題底下。section 是最近的那一個（「本期」），title 是它上面的（「核准 › 明細」的「核准」）。
   *  每一筆都不同的標題（課名、訂單 1）由 engine 比過幾筆之後決定不看。 */
  function headingsOf(el) {
    const level = (x) => Number(x.getAttribute("aria-level") || (/^H([1-6])$/.exec(x.tagName) || [])[1] || 7);
    const text = (x) => x.textContent.replace(/\s+/g, " ").trim().slice(0, 120);
    const above = [...document.querySelectorAll("h1,h2,h3,h4,h5,h6,legend,caption,[role=heading]")]
      .filter((x) => !x.contains(el) && text(x) && (x.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING))
      .filter((x) => !/^(LEGEND|CAPTION)$/.test(x.tagName) || x.parentElement.contains(el));
    let heading = null;
    for (let node = el.parentElement; node && !heading; node = node.parentElement) heading = above.filter((x) => node.contains(x)).pop() || null;
    const last = [heading, plainHeading(el)].filter(Boolean).sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1)).pop();
    if (!last) return { section: "", title: "" };
    const higher = [];
    let top = last === heading ? level(last) : 7, below = last;
    for (const x of above.filter((h) => h !== last && (h.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_FOLLOWING)).reverse()) {
      // 同一級的兩個標題緊接著（核准、基本資料），前一個也是上面的標題
      if (level(x) < top || (level(x) === top && x.nextElementSibling === below)) { higher.unshift(text(x)); top = level(x); below = x; }
    }
    return { section: text(last), title: higher.join(" › ") };
  }
  const sectionOf = (el) => headingsOf(el).section;
  // 存的字裡「＃」是每一筆不同的數字、「＊」是每一筆不同的一個詞（rules/headings.py）。網頁自己寫的先換成半形
  const sameHeading = (text, want) => {
    const got = String(text || "").replace(/＃/g, "#").replace(/＊/g, "*");
    if (!/[＃＊]/.test(want)) return got === want;
    const marks = { "＃": "\\d+", "＊": "[^\\s:：|｜/()（）\\[\\]【】「」,，、·_-]+" };
    return new RegExp(`^${want.split(/([＃＊])/).map((x) => marks[x] || x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("")}$`).test(got);
  };
  const underHeadings = (el, spec) => {
    if (spec.section == null && spec.title == null) return true;
    const at = headingsOf(el);
    return ["section", "title"].every((k) => spec[k] == null || sameHeading(at[k], spec[k]));
  };

  /** 周圍固定的字，照順序。沒有名稱可以對時用：欄位換了位置，這些字的順序也會變。 */
  function frameOf(el) {
    for (let box = el.parentElement; box; box = box.parentElement) {
      const words = [];
      for (const x of box.querySelectorAll("*")) {
        if (x !== el && !x.contains(el) && !el.contains(x) && !x.children.length && !/^(SCRIPT|STYLE|OPTION)$/.test(x.tagName)) {
          const text = flatName(x.textContent), word = isName(text) ? text : ownName(text);
          if (word) words.push(word);
        }
        if (words.length >= 60) break;
      }
      if (words.length > 1 || box === document.body) return words;
    }
    return [];
  }

  // 有欄名的表格才要看是哪一列。「資本額｜100｜員工｜51」這種一列好幾組的，左邊是別組的字
  const rowNameOf = (el) => (columnOf(el) ? lineOf(el) : "");

  /** 旁邊寫著同一個名稱的，同一種標籤。 */
  const namedLike = (tag, label, root) => shown(queryAllDeep(tag, root)).filter((x) => nameBeside(x, root === document ? null : root) === label);

  /** 路徑上每一層有幾個同類的。多一欄、少一欄時就不一樣，同一個位置不能當成同一個東西。 */
  function shapeOf(el, root) {
    const out = [];
    for (let at = el; at && at !== root && at !== document.body; at = at.parentElement) {
      if (root === document && at !== el && stableContainerSelector(at)) break;
      const n = at.parentElement ? Array.from(at.parentElement.children).filter((x) => x.tagName === at.tagName).length : 1;
      out.unshift(`${at.tagName.toLowerCase()}${n}`);
    }
    return out.join(" ");
  }

  /** 照存好的找法找要讀的元素。旁邊的名稱或結構對不上時，回傳 null，不拿同位置的別的東西。 */
  function findValue(spec, root) {
    freshTables();
    if (spec.label) {
      let same = namedLike(spec.tag || "*", spec.label, root);
      if (spec.line != null) same = same.filter((x) => sameHeading(rowNameOf(x), spec.line));
      same = same.filter((x) => underHeadings(x, spec));
      return same.length === 1 ? same[0] : null;
    }
    const el = queryAllDeep(spec.css, root)[0] || null;
    if (!el || (spec.shape && shapeOf(el, root) !== spec.shape) || !underHeadings(el, spec)) return null;
    if (spec.frame && frameOf(el).filter((x) => spec.frame.includes(x)).join("\n") !== spec.frame.join("\n")) return null;
    return el;
  }

  /** 建立時多看幾筆用的：這一頁上同名的值各在哪一列、哪個小標題底下，以及周圍固定的字。 */
  function surveyValue(spec, root) {
    freshTables();
    const el = spec.label ? null : queryAllDeep(spec.css, root)[0];
    const seen = spec.label ? namedLike(spec.tag || "*", spec.label, root) : el ? [el] : [];
    return JSON.stringify({ places: seen.map((x) => ({ line: rowNameOf(x), ...headingsOf(x) })),
      frame: el ? frameOf(el) : [] });
  }

  /** 使用者點的元素：在清單的哪一列、用什麼路徑找得到。work：要按的是連結或按鈕，不是裡面的字。 */
  function describeTarget([ref, rowSelector, fields, work, own]) {
    freshTables();
    let el = queryAllDeep(`[data-webrelay-ref="${cssEscapeIdent(String(ref))}"]`)[0];
    if (!el) return JSON.stringify(null);
    const rows = rowSelector ? queryAllDeep(rowSelector).filter(isDataRow) : [];
    const row = rows.length ? closestDeep(el, (x) => rows.includes(x)) : null;
    if (work) el = closestDeep(el, (x) => x.matches("a[href],button,[role=button],[role=link],input[type=submit],input[type=button]")) || el;
    if (row && !row.contains(el)) return JSON.stringify(null);
    const css = pathWithin(el, row || document);
    const same = row ? Object.entries(fields || {}).filter(([, f]) => (queryAllDeep(f.css || ":scope", row)[0] || (f.css ? null : row)) === el) : [];
    const tag = el.tagName.toLowerCase();
    let name = nameBeside(el, row);
    // 旁邊其實是這一筆自己的名稱（甲公司 100）：不是欄位名稱
    if (name && (own || []).some((x) => flatName(x) === name)) name = "";
    // 在清單的一列裡：別列也要有同樣的字，才是欄位名稱
    if (name && row && rows.length > 1 && !rows.some((x) => x !== row && namedLike(tag, name, x).length)) name = "";
    // 同名的有好幾個：先看是哪一列，還分不出來才看小標題。都分不出來就不能靠名稱
    let alike = name ? namedLike(tag, name, row || document) : [], line = null, section = null;
    if (alike.length > 1 && !row && rowNameOf(el)) { line = rowNameOf(el); alike = alike.filter((x) => rowNameOf(x) === line); }
    if (alike.length > 1 && !row && sectionOf(el)) { section = sectionOf(el); alike = alike.filter((x) => sectionOf(x) === section); }
    if (alike.length > 1) { name = ""; line = section = null; }
    return JSON.stringify({
      tag, section, line, at_line: row ? "" : rowNameOf(el), at_section: row ? "" : sectionOf(el), at_title: row ? "" : headingsOf(el).title,
      row: row ? rows.indexOf(row) : null, css, link: el.matches("a[href]") ? el.href : null,
      href_field: (same.find(([, f]) => f.attr === "href") || [null])[0], text_field: (same.find(([, f]) => !f.attr) || [null])[0],
      in_field: row ? (Object.entries(fields || {}).find(([, f]) => { const x = !f.attr && f.css && queryAllDeep(f.css, row)[0]; return x && (x.contains(el) || el.contains(x)); }) || [null])[0] : null,
      name, shape: css && !css.startsWith("#") && !/^[^\s>]*[.#][^\s>:]+$/.test(css.split(">").pop().trim()) ? shapeOf(el, row || document) : "", text: String(el.innerText || el.value || "").replace(/\s+/g, " ").trim().slice(0, 80),
    });
  }

  function hashText(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0).toString(16);
  }

  function queryBusy(el) {
    // closest 不會越過 ShadowRoot，繼續往宿主及其祖先檢查。
    for (let node = el; node; node = node.getRootNode().host) {
      if (node.closest('[aria-busy="true" i]')) return true;
    }
    return false;
  }

  // 只比較後面要讀的欄位、明細列與連結，逐個元素記錄。相同文字的附件也要檢查網址。
  function querySnapshot({fields, rows, links, noData, conditions = []}, identity) {
    const visible = el => !isRowHidden(el) && el.getClientRects().length &&
      getComputedStyle(el).visibility !== "hidden";
    const empty = noData.some(css => queryAllDeep(css).some(visible));
    const blocks = {};
    const root = identity ? findRow(identity) : document;
    let busy = false;
    if (!root) return {blocks, empty, busy};
    const add = (name, elements, attr) => {
      const entries = [];
      for (const el of elements) {
        if (!el || el.type === "password") continue;
        const text = resolveAttr(el);
        // 忙碌中的舊值仍會被讀取，必須保留在快照中才能比對及寫備註。
        if (queryBusy(el)) busy = true;
        if (/^(載入中|查詢中|loading)[.…。]*$/i.test(text)) {
          busy = true;
          continue;
        }
        const data = [text, resolveAttr(el, "href")];
        if (attr && attr !== "href") data.push(resolveAttr(el, attr));
        for (const link of el.querySelectorAll("a[href]")) data.push(resolveAttr(link, "href"));
        if (data.some(Boolean)) entries.push(JSON.stringify(data));
      }
      if (entries.length) blocks[name] = entries;
    };
    // 空白的按鈕也會影響 when。只比較實際可見的條件目標。
    conditions.forEach((css, i) => {
      const el = queryAllDeep(css, root).find(visible);
      if (el) {
        if (queryBusy(el)) busy = true;
        blocks["when" + i] = [JSON.stringify([resolveAttr(el), resolveAttr(el, "href")])];
      }
    });
    // 欄位和 readFields 讀同一個元素；明細列和 collectBatch 用同樣的條件。
    fields.forEach(([css, attr], i) => add("field" + i,
      [css ? queryAllDeep(css, root)[0] : root === document ? document.body : root], attr));
    rows.forEach((css, i) => add("row" + i, queryAllDeep(css, root).filter(isDataRow)));
    links.forEach((css, i) => add("link" + i, queryAllDeep(css, root).filter(isDataRow)));
    return {blocks, empty, busy};
  }

  function listFingerprint(rowSelector, keySpec) {
    const rows = queryAllDeep(rowSelector).filter(isDataRow);
    const keys = [];
    const parts = [];
    for (const row of rows) {
      parts.push((row.textContent || "").trim().slice(0, 120));
      if (keySpec && keySpec.css !== undefined) {
        let target = keySpec.css ? row.querySelector(keySpec.css) : row;
        keys.push(target ? resolveAttr(target, keySpec.attr || null) : "");
      } else {
        keys.push((row.textContent || "").trim().slice(0, 60));
      }
    }
    return JSON.stringify({ keys, textHash: hashText(parts.join("\n")) });
  }

  // ---------- 下一頁 ----------

  // 越前面越確定。「»」有的網站是最後一頁，所以有「›」時不選它
  const NEXT_WORDS = [/^(下一?頁|下一页|后一页|next|(go to )?next page)$/i, /^(載入|顯示|加载|load|show) ?(更多|more)( ?\S{1,6})?$/i, /^[›>→❯]$/, /^(»|>>)$/];
  const PRESS = "a,button,[role=button],[role=link],input[type=button],input[type=submit]";
  /** 按鈕寫什麼：字、標籤、title 或圖示的說明。去掉後面的箭頭與數字（「下一頁（3）›」→「下一頁」）。 */
  function controlName(el) {
    const only = el.parentElement && el.parentElement.children.length === 1 ? el.parentElement : null;      // <li title="下一頁"><button/></li>
    const icon = el.querySelector("img[alt],svg title,[aria-label],[title]");
    const said = [el.innerText || "", el.value, el.getAttribute("aria-label"), el.title, icon && (icon.getAttribute("alt") || icon.getAttribute("aria-label") || icon.getAttribute("title") || icon.textContent),
      only && (only.getAttribute("aria-label") || only.title)].map((t) => flatName(t || "")).find(Boolean) || "";
    // 「載入更多（13 筆）」的數字每次都不同
    return said.replace(/[(（]?\s*(還有|剩下?|共)?\s*\d[\d,/ ]*\s*(筆|項|個|則|件|頁|條|items?\b|results?\b)?(資料)?\s*[)）]?/gi, " ")
      .replace(/(?<=\S)\s*[›»>→❯]+\s*$/, "").replace(/\s+/g, " ").trim();
  }
  const isOff = (el) => {
    const only = el.parentElement && el.parentElement.children.length === 1 ? [el.parentElement] : [];
    return [el, ...only].some((x) => x.disabled || x.getAttribute("aria-disabled") === "true" || [...x.classList].some((c) => /(^|[-_])disabled$/i.test(c)))
      || getComputedStyle(el).pointerEvents === "none";
  };
  const visible = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
  /** 離清單最近的先：共同的外框越裡面越近。 */
  function nearestTo(row, found) {
    const depth = (el) => { let box = row; while (box && !box.contains(el)) box = box.parentElement; let n = 0; for (; box; box = box.parentElement) n++; return n; };
    return row ? found.map((el, i) => [depth(el), -i, el]).sort((a, b) => b[0] - a[0] || b[1] - a[1]).map((x) => x[2]) : found;
  }
  const kindOf = (el) => (el.tagName === "A" ? (el.hasAttribute("href") ? "a[href]" : "a") : el.getAttribute("role") && !/^(BUTTON|INPUT)$/.test(el.tagName) ? `[role=${el.getAttribute("role")}]` : el.tagName.toLowerCase());

  /** 清單的「下一頁」在哪裡。ref 是使用者指的那一個；沒有就自己找常見的寫法。 */
  function findNextControl([rowSelector, ref]) {
    const row = queryAllDeep(rowSelector)[0];
    if (ref) {
      const hit = queryAllDeep(`[data-webrelay-ref="${ref}"]`)[0];
      const el = hit && (hit.closest(PRESS) || hit);
      const name = el ? controlName(el) : "";
      if (el && !/\d/.test(el.innerText || "") && !name) {      // 只有圖示：看 class 或 id 有沒有寫是「下一頁」
        const css = [...el.classList].filter((c) => /next|right/i.test(c)).map((c) => `${el.tagName.toLowerCase()}.${CSS.escape(c)}`).find((c) => queryAllDeep(c).length === 1);
        return JSON.stringify(css ? { next: css, text: "", off: isOff(el) } : { problem: "這個按鈕只有圖示，沒有辦法記住。請改選「往下捲還有」，或只做這一頁。" });
      }
      if (!el || !/\p{L}{2}|^[›»>→❯]+$/u.test(name) || name.length > 20) return JSON.stringify({ problem: "請點「下一頁」這種按鈕，不要點頁碼。" });
      return JSON.stringify({ next: kindOf(el), text: name, off: isOff(el) });
    }
    const all = queryAllDeep(PRESS).filter((el) => visible(el) && !(row && row.contains(el)));
    for (const word of NEXT_WORDS) {
      const el = nearestTo(row, all.filter((x) => word.test(controlName(x)) && !isOff(x)))[0];
      if (el) return JSON.stringify({ next: kindOf(el), text: controlName(el), off: false });
    }
    return JSON.stringify({});
  }

  /** 清單現在的樣子。和 clickNextControl 一起用：按的那一刻列有變，就先不按。 */
  function rowsStamp(rowSelector) {
    return JSON.stringify(rowSelector ? queryAllDeep(rowSelector).map((r) => [r.textContent, ...[...r.querySelectorAll("a[href]")].map((a) => a.href)].join("|")).join("\n") : "");
  }

  function clickNextControl(selector, text, rowSelector, stamp, hold) {
    if (stamp != null) {
      const first = rowSelector ? queryAllDeep(rowSelector)[0] : null;
      const box = first && (first.closest("table") || first.parentElement);
      if (box && (box.closest("[aria-busy=true]") || box.querySelector("[aria-busy=true]"))) return JSON.stringify({ status: "busy" });
      if (JSON.parse(rowsStamp(rowSelector)) !== stamp) return JSON.stringify({ status: "changed" });
    }
    let found = queryAllDeep(selector);
    if (text) {
      const row = rowSelector ? queryAllDeep(rowSelector)[0] : null;
      found = nearestTo(row, found.filter((el) => visible(el) && !(row && row.contains(el)) && controlName(el) === text));
      found = found.filter((el) => !found.some((x) => x !== el && el.contains(x)));      // 外框和按鈕是同一種標籤時，按裡面的
    }
    const el = found[0];
    if (!el) return JSON.stringify({ status: "missing" });
    if (isOff(el)) return JSON.stringify({ status: "disabled" });
    if (hold) return JSON.stringify({ status: "ready" });      // 有下一頁，但這一頁好像還沒到齊：先不按
    window.__webrelayBeforeNext = true;
    let hit = el;                                          // 和真的點一樣，從最裡面那個開始：有的網站把動作寫在裡面
    while (hit.children.length === 1 && hit.children[0] instanceof HTMLElement && flatName(hit.children[0].textContent) === flatName(hit.textContent)) hit = hit.children[0];
    hit.click();
    return JSON.stringify({ status: "clicked" });
  }

  /** 網頁自己寫的總筆數（「共 23 筆」「1-10 of 23」），從清單往外找最近的。看不出來或有好幾種說法就是 null。 */
  const TOTALS = [/共\s*[\d,]+\s*頁[\s，,、;；/|]*(?:共\s*)?([\d,]+)\s*[筆項則件條]/g, /(?:共計?|總共|總計|合計|全部)\s*(?:有|找到|[:：])?\s*([\d,]+)\s*[筆項則件條]/g,
    /[/／]\s*([\d,]+)\s*筆/g, /\d+\s*(?:-|–|~|to)\s*\d+\s+of\s+([\d,]+)/gi, /\b(?:total|found)\s*(?:of)?\s*:?\s*([\d,]+)\s*(?:entries|items|results|records|rows)/gi];
  function listTotal(rowSelector) {
    const row = rowSelector ? queryAllDeep(rowSelector)[0] : null;
    for (let at = row && row.parentElement, up = 0; at && at !== document.documentElement && up < 12; at = at.parentElement, up++) {
      const box = at.parentElement;
      if (!box) break;
      // 旁邊如果是別的表格，它的「共 N 筆」說的是它自己
      const said = [...box.childNodes].filter((x) => x !== at && (x.nodeType === 3 || (x.nodeType === 1 && !/^(SCRIPT|STYLE|TEMPLATE)$/.test(x.tagName) && !x.matches("table") && !x.querySelector("table"))))
        .map((x) => (x.nodeType === 1 ? x.innerText || "" : x.data)).join(" ").replace(/\s+/g, " ").slice(0, 20000);
      const found = new Set(TOTALS.flatMap((r) => [...said.matchAll(r)].map((m) => Number(m[1].replace(/,/g, "")))));
      if (found.size) return JSON.stringify(found.size === 1 ? [...found][0] : null);
    }
    return "null";
  }

  /** 捲到最底，看會不會再多出來。 */
  function scrollEnd(rowSelector, top) {
    const el = findScrollContainer(rowSelector);
    const can = el.scrollHeight > (el.clientHeight || window.innerHeight) + 4;
    el.scrollTop = top ? 0 : el.scrollHeight;
    return JSON.stringify({ can });
  }

  window.__webrelayCollect = {
    inferRow,
    collectBatch,
    scrollStep,
    findScrollContainer,
    readFields,
    markRowTarget,
    clearRowTarget,
    listFingerprint,
    querySnapshot,
    clickNextControl,
    rowsStamp,
    listTotal,
    findNextControl,
    scrollEnd,
    queryAllDeep,
    // 給 _web_items.js 共用，兩邊的「哪些算資料列」才會一致
    isDataRow, semanticClasses, buildRowSelector, cssEscapeIdent, stableContainerSelector,
    guessFields, resolveAttr, groupName, collectBatch, describeTarget, placeOf, settled, sameHeading, freshTables, surveyValue,
  };
})();
