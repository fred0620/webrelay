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
      return /^https?:$/.test(url.protocol) ? url.origin + url.pathname : url.protocol;
    } catch (_e) { return ""; }
  };

  // 網頁常把網址直接寫成文字。帳密、? 與 # 後面、和「名稱=值」都拿掉。
  const plain = (s) => s.replace(/\/\/[^\s/@]*@/g, "//").replace(/(\S*\/[^\s?#]*)[?#]\S*/g, "$1")
    .replace(/[^\s=]*=\S*/g, "").replace(/\s+/g, " ").trim();

  /** 先由上往下一層一層收，節點數超過上限時留下的是上層結構，不是網頁最前面那一塊。 */
  const take = (limit) => {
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
        const own = plain(Array.from(el.childNodes, (n) => (n.nodeType === 3 ? n.data : " ")).join(" "));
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
    for (let limit = 20000; ; limit = Math.floor(limit / 2)) {
      const { tree, truncated } = take(limit);
      const data = { page: link(location.href), truncated, tree };
      const text = JSON.stringify(data);
      if (encoder.encode(text).length <= maxBytes || limit < 50) return { text, page: data.page, shape: shape(tree) };
    }
  };
})();
