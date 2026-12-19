"use strict";
(function () {
  const DOCS = [
    { id: "doc-01", name: "客戶訂單彙總表", date: "2026-12-01" },
    { id: "doc-02", name: "月度庫存盤點單", date: "2026-12-05" },
    { id: "doc-03", name: "客戶對帳通知書", date: "2026-12-10" },
    { id: "doc-04", name: "供應商交貨明細", date: "2026-12-12" },
    { id: "doc-05", name: "品檢異常追蹤表", date: "2026-12-15" },
    { id: "doc-06", name: "季度結帳確認單", date: "2026-12-17" },
  ];

  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, keep, el } = window.PG;
    const rawCount = parseInt(params.get("count") || "5", 10);
    const count = Number.isFinite(rawCount) ? Math.min(50, Math.max(1, rawCount)) : 5;
    const rawLate = parseInt(params.get("late") || "3", 10);
    const lateIdx = Number.isFinite(rawLate) ? Math.max(1, Math.min(count, rawLate)) : 3;
    const rawDelay = parseInt(params.get("delay") || "1500", 10);
    const delayMs = Number.isFinite(rawDelay) ? Math.max(0, Math.min(5000, rawDelay)) : 1500;
    const items = [];
    for (let i = 0; i < count; i++) {
      const base = DOCS[i % DOCS.length];
      items.push(i < DOCS.length
        ? base
        : { id: base.id, name: `${base.name} #${i + 1}`, date: base.date, extra: i + 1 });
    }

    document.getElementById("list-summary").textContent = `共 ${items.length} 份文件`;
    const table = document.getElementById("doc-list");
    if (v2) table.id = "doc-list-v2";

    const head = document.getElementById("doc-head");
    const headers = v2 ? ["名稱", "日期", "文件編號", "操作"] : ["文件編號", "名稱", "日期", "操作"];
    for (const h of headers) head.append(el("th", { text: h }));

    const tbody = document.getElementById("doc-body");
    items.forEach((doc, idx) => {
      const suffix = doc.extra ? `&item=${doc.extra}` : "";
      const href = keep(`02-detail.html?id=${encodeURIComponent(doc.id)}${suffix}`);
      const isLate = (idx + 1) === lateIdx;
      const makeLink = (cls, text) => {
        const a = el("a", {
          class: cls,
          href,
          text,
          target: isLate ? null : "_blank",
          rel: isLate ? null : "noopener",
        });
        if (isLate) {
          a.addEventListener("click", (e) => {
            e.preventDefault();
            setTimeout(() => { window.open(href, "_blank"); }, delayMs);
          });
        }
        return a;
      };
      const nameLink = makeLink(v2 ? "item-title-v2" : "doc-link", doc.name);
      const actionLink = makeLink(v2 ? "btn action-v2" : "btn open-doc", "檢視");
      const cells = v2
        ? [el("td", null, nameLink), el("td", { text: doc.date }), el("td", { text: doc.id }), el("td", null, actionLink)]
        : [el("td", { text: doc.id }), el("td", null, nameLink), el("td", { text: doc.date }), el("td", null, actionLink)];
      tbody.append(el("tr", null, ...cells));
    });
  });
})();
