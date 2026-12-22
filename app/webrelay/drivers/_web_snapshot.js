/* v0.5.0 §2.2：把網頁的結構存下來，網站改版時才有得比。只存結構，不存使用者填的東西。
 * 不存：輸入值、密碼欄、隱藏欄位、cookie、程式碼、網址裡 ? 與 # 後面的內容。
 */
(function () {
  "use strict";
  const { semanticClasses } = window.__webrelayCollect;
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "LINK", "META", "HEAD", "IFRAME", "OBJECT", "EMBED"]);
  const FORM = new Set(["INPUT", "TEXTAREA", "SELECT", "OPTION", "OPTGROUP", "DATALIST", "OUTPUT"]);
  const TEXT = 80;
  const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();

  const link = (raw) => {
    try {
      const url = new URL(raw, location.href);
      return /^https?:$/.test(url.protocol) ? url.origin + url.pathname.split(/[;=]|%3[BDF]|%23/i)[0] : url.protocol;
    } catch (_e) { return ""; }
  };

  // 網頁常把網址直接寫成文字，中間還可能夾著 <wbr>、<b>。先把連在一起的文字接回來，
  // 整段判斷哪裡是參數與帳密，再對應回各個文字節點；逐節點判斷會漏掉被切開的那一半。
  const INLINE = /^(A|ABBR|B|BDI|BDO|BIG|CITE|CODE|DATA|DEL|DFN|EM|FONT|I|INS|KBD|LABEL|MARK|Q|S|SAMP|SLOT|SMALL|SPAN|STRONG|SUB|SUP|TIME|TT|U|VAR|WBR)$/;
  const WORD = "[\\S\\uFEFF]";                // 不可見的 U+FEFF 不算空白
  const PRIVATE = new RegExp([
    `[?#]${WORD}+`,                          // 查詢參數與片段，不管有沒有斜線或等號
    `=[^\\S\\uFEFF]*${WORD}+`,                // 名稱=值，值可能在下一行
    `%(?:3[BDF]|23)${WORD}*`,                // 編碼過的 ; = ? #
    `(?:(?![:/@])${WORD})+:(?:(?![/@])${WORD})*@`,                  // 帳號:密碼@
  ].join("|"), "gi");

  const cleaned = () => {
    const out = new Map();
    let run = "", parts = [];
    const flush = () => {
      if (!/[?#=%@]/.test(run)) {
        for (const [node] of parts) out.set(node, node.data);
      } else {
        const keep = new Uint8Array(run.length).fill(1);
        for (const m of run.matchAll(PRIVATE)) keep.fill(0, m.index, m.index + m[0].length);
        for (const [node, start] of parts) {
          let text = "";
          for (let i = 0; i < node.data.length; i += 1) if (keep[start + i]) text += node.data[i];
          out.set(node, text);
        }
      }
      run = ""; parts = [];
    };
    const walk = (parent) => {
      for (const node of [...(parent.shadowRoot ? parent.shadowRoot.childNodes : []), ...parent.childNodes]) {
        if (node.nodeType === 3) {
          parts.push([node, run.length]);
          run += node.data;
        } else if (node.nodeType === 1 && !SKIP.has(node.tagName.toUpperCase())) {
          const joined = INLINE.test(node.tagName) || (node.tagName !== "BR" && /^(inline|contents)/.test(getComputedStyle(node).display));
          if (!joined) flush();
          walk(node);
          if (!joined) flush();
        }
      }
    };
    walk(document.body);
    flush();
    return out;
  };

  /** 先由上往下一層一層收，節點數超過上限時留下的是上層結構，不是網頁最前面那一塊。 */
  const take = (limit, texts) => {
    const root = {};
    const queue = [[document.body, root, false]];
    let count = 0, truncated = false;
    for (let at = 0; at < queue.length; at += 1) {
      const [el, node, secret] = queue[at];
      if (count >= limit) { truncated = true; break; }
      count += 1;
      const box = el.getBoundingClientRect();
      node.t = el.tagName.toLowerCase();
      const classes = semanticClasses(el), role = el.getAttribute("role");
      const id = el.getAttribute("id");
      if (id) node.id = id.slice(0, TEXT);
      if (role) node.r = role.slice(0, 40);
      if (classes.length) node.c = classes;
      node.b = [box.left + scrollX, box.top + scrollY, box.width, box.height].map(Math.round);
      if (el.tagName === "A" && el.hasAttribute("href")) node.h = link(el.getAttribute("href")).slice(0, 300);
      // 使用者能打字的地方，裡面的字也是輸入值
      const typed = secret || FORM.has(el.tagName) || el.isContentEditable || /^(textbox|searchbox|combobox|spinbutton)$/.test(role || "");
      if (el.tagName === "INPUT") node.i = el.type;
      if (!typed) {
        const own = flat(Array.from(el.childNodes, (n) => (n.nodeType === 3 ? texts.get(n) || "" : " ")).join(""));
        if (own && el.checkVisibility({ checkVisibilityCSS: true, checkOpacity: false })) node.x = own.slice(0, TEXT);
      }
      if (FORM.has(el.tagName)) continue;
      for (const child of [...(el.shadowRoot ? el.shadowRoot.children : []), ...el.children]) {
        if (SKIP.has(child.tagName.toUpperCase()) || (child.tagName === "INPUT" && /^(hidden|password)$/i.test(child.type))) continue;
        const next = {};
        (node.k = node.k || []).push(next);
        queue.push([child, next, typed]);
      }
    }
    const prune = (node) => {                 // 排到但沒收進來的空節點
      if (node.k) node.k = node.k.filter((x) => x.t);
      if (node.k && !node.k.length) delete node.k;
      (node.k || []).forEach(prune);
    };
    if (truncated) prune(root);
    return { tree: root, truncated };
  };

  /** 結構代號：只看有哪些「標籤＋class」的路徑，資料筆數或文字不同不算改版。 */
  const shape = (tree) => {
    const paths = new Set();
    const walk = (node, path) => {
      const here = `${path}>${node.t}${node.r ? "@" + node.r : ""}.${(node.c || []).join(".")}`;
      paths.add(here);
      (node.k || []).forEach((k) => walk(k, here));
    };
    walk(tree, "");
    return [...paths].sort().join("\n");
  };

  window.__webrelaySnapshot = (maxBytes) => {
    const encoder = new TextEncoder();
    const texts = cleaned();
    for (let limit = 20000; ; limit = Math.floor(limit / 2)) {
      const { tree, truncated } = take(limit, texts);
      const data = { page: link(location.href), truncated, tree };
      const text = JSON.stringify(data);
      if (encoder.encode(text).length <= maxBytes || limit < 50) return { text, page: data.page, shape: shape(tree) };
    }
  };
})();
