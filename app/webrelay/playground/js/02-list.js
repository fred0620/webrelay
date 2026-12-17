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
  window.PG_DOCS = DOCS;

  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, keep, el } = window.PG;
    const rawCount = parseInt(params.get("count") || "5", 10);
    const count = Number.isFinite(rawCount) ? Math.min(DOCS.length, Math.max(1, rawCount)) : 5;
    const items = DOCS.slice(0, count);

    document.getElementById("list-summary").textContent = `共 ${items.length} 份文件`;
    const table = document.getElementById("doc-list");
    if (v2) table.id = "doc-list-v2";

    const head = document.getElementById("doc-head");
    const headers = v2 ? ["名稱", "日期", "文件編號", "操作"] : ["文件編號", "名稱", "日期", "操作"];
    for (const h of headers) head.append(el("th", { text: h }));

    const tbody = document.getElementById("doc-body");
    for (const doc of items) {
      const href = keep(`02-detail.html?id=${encodeURIComponent(doc.id)}`);
      const nameLink = el("a", { class: v2 ? "item-title-v2" : "doc-link", href, text: doc.name });
      const actionLink = el("a", { class: v2 ? "btn action-v2" : "btn open-doc", href, text: "檢視" });
      const cells = v2
        ? [el("td", null, nameLink), el("td", { text: doc.date }), el("td", { text: doc.id }), el("td", null, actionLink)]
        : [el("td", { text: doc.id }), el("td", null, nameLink), el("td", { text: doc.date }), el("td", null, actionLink)];
      tbody.append(el("tr", null, ...cells));
    }
  });
})();
