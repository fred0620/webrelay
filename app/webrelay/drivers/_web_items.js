/* v0.5.0 §2.1：從使用者點的項目，列出所有可能的「同一種項目」並計分排序。
 * 不連網、不學習、不用亂數：同一個網頁、同樣的點選，順序一定相同。
 * 每個候選都是「真的用它的選擇器與條件去抓」的結果，所以數量就是之後會抓到的數量。
 */
(function () {
  "use strict";
  const C = window.__webrelayCollect;
  const { queryAllDeep, isDataRow, semanticClasses, buildRowSelector, cssEscapeIdent, stableContainerSelector,
    guessFields, groupName, collectBatch } = C;

  // ---------- 權重：每一項特徵 0～1，加權後相加，再轉成機率 ----------
  const WEIGHTS = {
    single: 2.5,     // 一列裡只有一個被點的那種東西；裝了好幾個的是「組」，不是項目
    semantics: 2.0,  // tr、li、role=row 這類本來就是清單的標籤
    content: 2.0,    // 不在導覽列、頁尾、分頁列裡
    regular: 1.0,    // 每一列的內部長得一樣
    keys: 1.0,       // 每一列的文字不重複，才能當辨認欄
    link: 0.8,       // 每一列都有連結或按鈕
    size: 0.6,       // 2～500 筆最合理
    aligned: 0.4,    // 排得整齊
    stable: 0.6,     // 選擇器用得到 id 或有意義的 class
    whole: 1.4,      // 沒有另外縮小範圍（只要某種、某字）；縮小要有理由
    examples: 2.4,   // 點了兩個以上時，剛好解釋得了全部範例的小集合較可信
    near: 0.3,       // 平手時偏向「點的那一組」
  };
  const TEMPERATURE = 0.55;                  // 越小越有把握
  const MAX_CANDIDATES = 30, MAX_UNITS = 10, SAMPLE = 200;

  const STATE = /^(active|selected|current|read|unread|visited|open|opened|closed|collapsed|expanded|first|last|odd|even|hover|focus|new|disabled)$/i;
  const NAV = "nav,header,footer,aside,[role=complementary],[role=navigation],[role=menubar],[role=menu],[role=tablist],.breadcrumb,.breadcrumbs,.pagination,.pager,.navbar,.menu";
  const HEADINGS = "h1,h2,h3,h4,h5,h6,legend,caption,summary,[role=heading]";
  const ACTION = "a[href],button,[role=link],[role=button]";
  const SKIP_UNIT = new Set(["HTML", "BODY", "TBODY", "THEAD", "TFOOT", "TD", "TH", "TABLE", "COLGROUP"]);
  const CELL = /^(cell|gridcell|columnheader|rowheader)$/;
  const same = (s) => String(s || "").normalize("NFKC").trim().toLowerCase();   // 和 rules 的「是」一樣
  const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();

  const cache = new WeakMap();
  const classesOf = (el) => {
    let out = cache.get(el);
    if (!out) {
      out = semanticClasses(el).filter((c) => !/\d{3,}/.test(c) && !STATE.test(c));
      cache.set(el, out);
    }
    return out;
  };
  const overlap = (a, b) => {
    const y = new Set(b);
    const common = [...new Set(a)].filter((x) => y.has(x)).length;
    return common / (new Set([...a, ...b]).size || 1);
  };
  const shape = (el) => Array.from(el.children, (c) => c.tagName);
  const alike = (a, b) => {
    if (a.tagName !== b.tagName || (a.getAttribute("role") || "") !== (b.getAttribute("role") || "")) return false;
    const x = classesOf(a), y = classesOf(b);
    if (!x.length && !y.length) return a.children.length === b.children.length || overlap(shape(a), shape(b)) >= .5;
    if (!differ(a, b)) return overlap(x, y) >= .5;
    const shared = x.filter((c) => y.includes(c)).length;
    return shared / Math.min(x.length, y.length) >= .5 && shape(a).join() === shape(b).join();
  };
  // 兩邊各有對方沒有的 class：「row pdf」和「row doc」可能只是種類不同，「col product」和「col banner」則不相干。
  // 從網頁分不出來，所以裡面長得一樣才放在一起，而且不替使用者決定。
  const differ = (a, b) => {
    const x = classesOf(a), y = classesOf(b);
    return x.some((c) => !y.includes(c)) && y.some((c) => !x.includes(c));
  };
  const chain = (el) => {                    // 往上三層的標籤：分開巢狀清單的內外層
    const out = [];
    for (let n = el.parentElement; n && out.length < 3; n = n.parentElement) out.push(n.tagName);
    return out.join(">");
  };
  const upTo = (el, k) => { let n = el; for (let i = 0; i < k && n; i += 1) n = n.parentElement; return n; };
  const compound = (el, classes) => {
    const role = el.getAttribute("role");
    return el.tagName.toLowerCase() + classes.map((c) => "." + cssEscapeIdent(c)).join("") +
      (!classes.length && role ? `[role="${role}"]` : "");
  };
  const common = (els) => classesOf(els[0]).filter((c) => els.every((e) => classesOf(e).includes(c)));
  const rowsOf = (selector) => queryAllDeep(selector).filter(isDataRow);

  /** 剛好抓到 els 的選擇器，越短越好；沒有剛好的就回 null。 */
  const selectorFor = (els) => {
    const first = els[0], want = new Set(els);
    const exact = (selector) => {
      const got = rowsOf(selector);
      return got.length === want.size && got.every((x) => want.has(x));
    };
    const shared = common(els);
    const own = [compound(first, shared.slice(0, 3)), ...shared.map((c) => compound(first, [c])), compound(first, [])];
    const parents = [...new Set(els.map((e) => e.parentElement).filter(Boolean))];
    const up = parents.length ? common(parents) : [];
    const parent = parents.length && parents.every((p) => p.tagName === parents[0].tagName)
      ? [compound(parents[0], up.slice(0, 3)), compound(parents[0], [])] : [];
    let top = first.parentElement;
    while (top && !els.every((e) => top.contains(e))) top = top.parentElement;
    const anchors = [];
    for (let n = top; n && n !== document.body && anchors.length < 3; n = n.parentElement) {
      const s = stableContainerSelector(n);
      if (s) anchors.push(s);
    }
    // buildRowSelector 只略過少數狀態字；含「未讀」這類會變的 class 就不能用
    const steady = semanticClasses(first).every((c) => classesOf(first).includes(c));
    const options = [...(steady ? [buildRowSelector(first)] : []), ...own];
    for (const o of own) for (const p of parent) options.push(`${p} > ${o}`);
    let level = parents, path = parent[1];   // 再往上幾層，用標籤把別處的清單分開
    for (let k = 0; path && k < 3; k += 1) {
      level = [...new Set(level.map((p) => p.parentElement))];
      if (level.some((p) => !p || p === document.body || p.tagName !== level[0].tagName)) break;
      path = `${compound(level[0], common(level).slice(0, 2))} > ${path}`;
      options.push(`${path} > ${own[0]}`);
    }
    for (const a of anchors) for (const o of own) {
      options.push(`${a} > ${o}`, `${a} ${o}`);
      for (const p of parent) options.push(`${a} ${p} > ${o}`, `${a} > ${p} > ${o}`);
    }
    return [...new Set(options)].find(exact) || null;
  };

  // ---------- 組別：每一筆屬於哪一組、組名在哪裡 ----------
  const heading = (el) => el.matches(HEADINGS) || el.tagName === "DT" ||
    (el.tagName === "TR" && el.children.length === 1 && el.children[0].colSpan > 1);
  const groupsOf = (rows) => {
    const read = (spec) => { const seen = new Map(); return rows.map((r) => groupName(r, spec, seen)); };
    const good = (names) => names.filter(Boolean).length === rows.length && new Set(names.map(same)).size >= 2;
    const tried = (spec) => { const names = read(spec); return good(names) ? { spec, names } : null; };

    // 標題和項目排在同一層：<h2>、項目、項目、<h2>、項目
    const before = rows[0].parentElement && Array.from(rows[0].parentElement.children).filter((x) => heading(x) && !rows.includes(x));
    if (before && before.length >= 2) {
      const css = before[0].tagName === "TR" ? "tr:has(> [colspan]:only-child)" : before[0].tagName.toLowerCase();
      const found = tried({ css: "", name: { css }, before: true });
      if (found) return found;
    }
    let fallback = null;                     // 組名在外面的寫法；同一層分組若能在裡面讀到，用裡面的
    for (let k = 1; k <= 6; k += 1) {
      const tops = rows.map((r) => upTo(r, k));
      if (tops.some((t) => !t || t === document.body || t === document.documentElement)) break;
      const groups = [...new Set(tops)];
      if (fallback && groups.length !== fallback.size) break;
      if (groups.length < 2 || !groups.every((g) => alike(g, groups[0]) || g.tagName === groups[0].tagName)) continue;
      const css = compound(groups[0], common(groups).slice(0, 3));
      if (!rows.every((r, i) => r.parentElement.closest(css) === tops[i])) continue;
      const outside = (e) => !rows.some((r) => r.contains(e)) && flat(e.textContent);
      // 正式的標題優先，再來是最裡面那個叫 title、name 的；外框會多帶按鈕上的字
      const named = [...groups[0].querySelectorAll("[class*=title],[class*=name],[class*=head]")].filter(outside);
      const inside = [...groups[0].querySelectorAll(HEADINGS)].filter(outside)
        .concat(named.filter((e) => !named.some((x) => x !== e && e.contains(x))), named).slice(0, 8);
      for (const e of inside) {
        for (const name of [compound(e, classesOf(e).slice(0, 2)), e.tagName.toLowerCase()]) {
          const found = tried({ css, name: { css: name } });
          if (found) return found;
        }
      }
      if (groups.every((g) => g.getAttribute("aria-label"))) {
        const found = tried({ css, name: { css: "", attr: "aria-label" } });
        if (found) return found;
      }
      let prev = groups[0].previousElementSibling;
      while (prev && !heading(prev) && !prev.querySelector(HEADINGS)) prev = prev.previousElementSibling;
      if (!fallback && prev && !groups.includes(prev)) {
        const found = tried({ css, name: { css: compound(prev, classesOf(prev).slice(0, 2)) }, before: true }) ||
          tried({ css, name: { css: prev.tagName.toLowerCase() }, before: true });
        if (found) fallback = { ...found, size: groups.length };
      }
    }
    return fallback;
  };

  // ---------- 主程式 ----------
  const rank = (yes, no) => {
    const find = (list) => list.map((s) => queryAllDeep(s)[0]);
    const picked = find(yes), refused = find(no);
    if (!picked.length || [...picked, ...refused].some((x) => !x)) return { error: "not_found" };
    const clicked = picked.map((x) => x.closest(ACTION) || x);
    const seen = new Map();                  // 同一批連結或文字只算一次：key → 候選

    const units = [];
    for (let u = clicked[0]; u && units.length < MAX_UNITS; u = u.parentElement) {
      if (!SKIP_UNIT.has(u.tagName) && !CELL.test(u.getAttribute("role") || "") && isDataRow(u)) units.push(u);
    }
    const all = [], inner = [];
    units.forEach((unit, depth) => {
      const path = chain(unit);
      const aside = !!unit.closest(NAV);     // 選單、側欄、頁尾裡的，和內容區的不算同一種
      let rows = Array.from(unit.getRootNode().querySelectorAll(unit.tagName))
        .filter((r) => r === unit || (alike(r, unit) && chain(r) === path && !!r.closest(NAV) === aside)).filter(isDataRow);
      if (rows.length < 2 || !clicked.every((c) => rows.some((r) => r.contains(c)))) return;
      const holders = clicked.map((c) => rows.find((r) => r.contains(c)));
      if (new Set(holders).size < clicked.length) return;      // 兩個範例在同一列：這一層太大
      // 更裡面那一層的每一列都在這一列裡：這一層只是裝整份清單的框
      if (inner.some((x) => x.length > 1 && x.every((r) => holders[0].contains(r)))) return;
      let selector = selectorFor(rows);
      if (!selector) {                       // 沒有剛好的選擇器：以同類標籤實際抓得到的為準
        selector = compound(unit, common(rows));
        rows = rowsOf(selector);
        if (!holders.every((h) => rows.includes(h))) return;
      }
      inner.push(rows);
      const like = clicked[0];
      const action = (row) => {              // 每一列裡和點的那個同一種的東西
        if (row === like || (row.matches(ACTION) && row.tagName === like.tagName)) return row;
        const same = [...row.querySelectorAll(like.tagName)].filter((x) => x === like || alike(x, like));
        return same[0] || row.querySelector(ACTION) || null;
      };
      const actions = rows.map(action);
      // 寫成選擇器：在每一列裡找同一種東西。表格同一欄可能有好幾個連結，要帶欄位。
      const act = (() => {
        const home = rows.find((r) => r.contains(like));
        if (home === like) return "";
        const cell = like.closest("td,th");
        const col = cell && home.contains(cell) && cell !== home
          ? `${cell.tagName.toLowerCase()}:nth-of-type(${[...cell.parentElement.children].filter((c) => c.tagName === cell.tagName).indexOf(cell) + 1})` : null;
        const own = [compound(like, classesOf(like).slice(0, 2)), like.tagName.toLowerCase()];
        const all = col ? (cell === like ? [col] : [...own, ...own.map((o) => `${col} ${o}`)]) : own;
        return all.find((css) => home.querySelector(css) === like) || "";
      })();
      const texts = rows.map((r) => flat(r.textContent).slice(0, 200));
      const ownText = actions.map((a, i) => (a ? flat(a.innerText || a.getAttribute("aria-label") || a.title) : texts[i]));
      // 點的是連結或按鈕，一半以上的列卻沒有：這一層是格子或版面，不是項目
      if (like.matches(ACTION) && actions.filter(Boolean).length * 2 <= rows.length) return;
      const at = holders.map((h) => rows.indexOf(h));
      const badAt = refused.map((x) => rows.findIndex((r) => r.contains(x))).filter((i) => i >= 0);

      // 條件要靠欄位表達：先猜欄位，沒有合用的再補一個「名稱」
      // 合併儲存格的續列少幾格，欄位會錯位：用格子最完整的一列來猜
      const cells = Math.max(...rows.map((r) => (r.tagName === "TR" ? r.children.length : 0)));
      const pattern = holders[0].children.length >= cells ? holders[0] : rows.find((r) => r.children.length === cells);
      const fields = guessFields(pattern);
      if (holders[0].matches("a[href]") && !Object.values(fields).some((x) => x.attr === "href")) {
        fields["連結"] = { css: "", attr: "href" };
      }
      const read = new Map();                // 用真正收集的函式取值，合併儲存格也會對
      const valuesOf = (spec) => {
        const id = `${spec.css}|${spec.attr || ""}`;
        if (!read.has(id)) read.set(id, JSON.parse(collectBatch(selector, { v: spec }, 0, rows.length)).rows.map((r) => flat(r.v)));
        return read.get(id);
      };
      const fieldFor = (test) => {
        const hit = Object.entries(fields).find(([, spec]) => test(valuesOf(spec)[at[0]]));
        if (hit) return hit;
        const a = actions[at[0]];
        if (!a) return null;
        for (const css of a === holders[0] ? [""] : [compound(a, classesOf(a).slice(0, 2)), a.tagName.toLowerCase()]) {
          if ((!css || holders[0].querySelector(css) === a) && test(valuesOf({ css })[at[0]])) return ["名稱", { css }];
        }
        return null;
      };

      // 種類：全部、同一種 class、同一種檔案、同樣的字
      const kinds = [{ kind: "all", keep: rows.map(() => true) }];
      const part = (keep) => at.every((i) => keep[i]) && keep.some((x) => !x) && keep.filter(Boolean).length >= 2;
      for (const c of classesOf(holders[0])) {
        const keep = rows.map((r) => r.classList.contains(c));
        if (part(keep)) kinds.push({ kind: "class", keep, value: c });
      }
      const extension = (s) => (/\.([a-z][a-z0-9]{1,4})$/i.exec(s) || [])[1]?.toLowerCase();
      const ext = extension(ownText[at[0]]) || extension(actions[at[0]]?.getAttribute("href") || "");
      const extField = ext && fieldFor((v) => extension(v) === ext);
      if (extField) {
        const keep = valuesOf(extField[1]).map((v) => extension(v) === ext);
        if (part(keep)) kinds.push({ kind: "ext", keep, value: ext, field: extField, op: "ends_with", target: "." + ext });
      }
      const label = ownText[at[0]];
      const labelField = label && ownText.filter((t) => same(t) === same(label)).length >= 2 && fieldFor((v) => same(v) === same(label));
      if (labelField) {
        const keep = valuesOf(labelField[1]).map((v) => same(v) === same(label));
        if (part(keep)) kinds.push({ kind: "label", keep, value: label, field: labelField, op: "is", target: label });
      }

      // 範圍：整頁、點的那一組
      // 整組藏起來的空白範本沒有組名，不能因為它就當成沒有分組
      const seen = rows.filter((r) => r.checkVisibility({ visibilityProperty: true }));
      const grouped = groupsOf(seen.length >= 2 ? seen : rows);
      if (grouped && seen.length !== rows.length) {
        const cache = new Map();
        grouped.names = rows.map((r) => groupName(r, grouped.spec, cache));
      }
      const reaches = [{ reach: "page", keep: rows.map(() => true) }];
      if (grouped) {
        reaches.push({ reach: "group", keep: grouped.names.map((n) => same(n) === same(grouped.names[at[0]])), name: grouped.names[at[0]] });
      } else {
        const keep = rows.map((r) => r.parentElement === holders[0].parentElement);
        reaches.push({ reach: "group", keep, bare: true });
      }

      // ---------- 特徵 ----------
      const some = rows.slice(0, SAMPLE);
      const mark = shape(holders[0]);
      const inside = [...holders[0].querySelectorAll(like.tagName)].filter((x) => alike(x, like)).length || 1;
      const boxes = some.slice(0, 30).map((r) => r.getBoundingClientRect());
      const line = (key) => boxes.filter((b) => Math.abs(b[key] - boxes[0][key]) < 3).length / boxes.length;
      const tag = unit.tagName, role = unit.getAttribute("role") || "";
      const base = {
        single: 1 / inside,
        semantics: tag === "TR" || tag === "LI" || /^(row|listitem|article)$/.test(role) || tag === "ARTICLE" ? 1
          : /^(SPAN|A|BUTTON|H[1-6]|P|B|STRONG|EM|LABEL)$/.test(tag) ? .3 : .6,
        content: unit.closest(NAV) ? 0 : 1,
        regular: some.filter((r) => overlap(shape(r), mark) >= .5 || r.children.length === mark.length).length / some.length,
        aligned: Math.max(line("left"), line("top")),
        stable: /[.#[]/.test(selector) ? 1 : .4,
      };
      for (const reach of reaches) for (const kind of kinds) {
        const keep = rows.map((_, i) => reach.keep[i] && kind.keep[i]);
        const chosen = rows.filter((_, i) => keep[i]);
        if (chosen.length < 2 || !at.every((i) => keep[i]) || badAt.some((i) => keep[i])) continue;
        // 縮小範圍卻和整頁一樣多：就是整頁，不要說成「這一組」
        if (reach.reach === "group" && chosen.length === kind.keep.filter(Boolean).length) continue;
        const where = [];
        const extra = {};
        let row = selector;
        if (kind.kind === "class" || reach.bare) {
          const pool = rows.filter((_, i) => (!reach.bare || reach.keep[i]) && (kind.kind !== "class" || kind.keep[i]));
          row = selectorFor(pool);
          if (!row) continue;                // 沒有穩定的寫法就不提供，不用「第幾個」湊
        }
        if (reach.name) where.push({ field: "組別", op: "is", value: reach.name });
        if (kind.field) {
          extra[kind.field[0]] = kind.field[1];
          where.push({ field: kind.field[0], op: kind.op, value: kind.target });
        }
        const idx = keep.flatMap((k, i) => (k ? [i] : [])).slice(0, SAMPLE);
        all.push({
          row, act, where, fields: { ...fields, ...extra }, count: chosen.length,
          group: grouped ? grouped.spec : null, groupName: reach.name || null,
          mixed: chosen.some((r) => differ(r, unit)),
          reach: reach.reach, kind: kind.kind, value: kind.value || null, grouped: !!grouped, unit: tag.toLowerCase(), depth,
          sample: idx.slice(0, 5).map((i) => (actions[i] && ownText[i]) || texts[i]).map((t) => t.slice(0, 80)),
          key: keep.flatMap((k, i) => (k ? [actions[i] || rows[i]] : [])),
          f: {
            ...base,
            keys: new Set(idx.map((i) => texts[i])).size / idx.length,
            link: idx.filter((i) => actions[i]).length / idx.length,
            size: chosen.length < 3 ? .6 : chosen.length <= 500 ? 1 : .8,
            whole: kind.kind === "all" ? 1 : 0,
            near: reach.reach === "group" ? 1 : 0,
          },
        });
      }
    });
    if (!all.length) return { sets: [] };

    const biggest = Math.max(...all.map((c) => c.count));
    for (const c of all) {
      // 範例越多，「剛好包得住全部範例」的小集合越可信；只有一個範例時不表態
      c.f.examples = clicked.length < 2 || biggest < 3 ? 0 : 1 - Math.log(c.count) / Math.log(biggest + 1);
      c.score = Object.entries(WEIGHTS).reduce((sum, [name, w]) => sum + w * (c.f[name] || 0), 0);
    }
    all.sort((a, b) => b.score - a.score || a.depth - b.depth || b.count - a.count);
    const ids = new WeakMap();
    let next = 0;
    const idOf = (el) => { if (!ids.has(el)) ids.set(el, next += 1); return ids.get(el); };
    for (const c of all) {
      const key = c.key.map(idOf).join(",");
      if (!seen.has(key)) seen.set(key, c);
    }
    // 只差一兩筆的內外層（例如多抓到範本列）看起來會像重複的選項，留比較可能的那個
    const close = (a, b) => a.reach === b.reach && a.kind === b.kind && a.depth !== b.depth &&
      a.key.length >= 10 && b.key.length >= 10 && overlap(a.key, b.key) >= .9;
    const sets = [];
    for (const c of seen.values()) {
      if (!sets.some((s) => close(s, c))) sets.push(c);
      if (sets.length === MAX_CANDIDATES) break;
    }
    const top = sets[0].score;
    const odds = sets.map((c) => Math.exp((c.score - top) / TEMPERATURE));
    const total = odds.reduce((a, b) => a + b, 0);
    return { sets: sets.map(({ key, f, ...c }, i) => ({ ...c, probability: odds[i] / total, features: f })) };
  };

  window.__webrelayItems = { rank: (yes, no) => JSON.stringify(rank(yes, no || [])) };
})();
