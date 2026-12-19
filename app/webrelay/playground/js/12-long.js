"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, keep, el } = window.PG;
    const rawRows = parseInt(params.get("rows") || "2000", 10);
    const rows = Number.isFinite(rawRows) ? Math.min(5000, Math.max(1, rawRows)) : 2000;

    document.getElementById("long-summary").textContent = `共 ${rows} 筆項目`;

    const table = document.getElementById("long-list");
    const filterInput = document.getElementById("filter-input");
    const filterLabel = document.getElementById("filter-label");
    const targetBtn = document.getElementById("target-btn");
    if (v2) {
      table.id = "long-list-v2";
      filterInput.id = "filter-input-v2";
      filterLabel.setAttribute("for", "filter-input-v2");
      targetBtn.id = "target-btn-v2";
      const bottom = document.getElementById("long-bottom");
      bottom.hidden = false;
      bottom.append(targetBtn);
    }

    const head = document.getElementById("long-head");
    const headers = v2 ? ["名稱", "日期", "編號", "操作"] : ["編號", "名稱", "日期", "操作"];
    for (const h of headers) head.append(el("th", { text: h }));

    const tbody = document.getElementById("long-body");
    const frag = document.createDocumentFragment();
    for (let i = 1; i <= rows; i++) {
      const num = String(i).padStart(4, "0");
      const code = `ITEM-${num}`;
      const name = `項目 ${num}`;
      const day = String(((i - 1) % 28) + 1).padStart(2, "0");
      const date = `2026-12-${day}`;
      const href = keep(`02-detail.html?id=doc-01`);
      const nameLink = el("a", {
        id: v2 ? `item-${num}-v2` : `item-${num}`,
        class: v2 ? "item-title-v2" : "doc-link",
        href,
        text: name,
      });
      const actionLink = el("a", {
        class: v2 ? "btn action-v2" : "btn open-doc",
        href,
        text: "檢視",
      });
      const cells = v2
        ? [el("td", null, nameLink), el("td", { text: date }), el("td", { text: code }), el("td", null, actionLink)]
        : [el("td", { text: code }), el("td", null, nameLink), el("td", { text: date }), el("td", null, actionLink)];
      frag.append(el("tr", null, ...cells));
    }
    tbody.append(frag);
  });
})();
