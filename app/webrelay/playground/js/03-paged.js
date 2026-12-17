"use strict";
(function () {
  const PAGE_SIZE = 10;
  const ITEMS = Array.from({ length: 25 }, (_, i) => ({
    code: `P-${String(i + 1).padStart(3, "0")}`,
    name: `測試物料 ${i + 1}`,
    cat: ["電子料", "機構件", "包材"][i % 3],
    qty: String((i + 1) * 5),
  }));

  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, keep, el } = window.PG;
    const totalPages = Math.ceil(ITEMS.length / PAGE_SIZE);
    const raw = parseInt(params.get("page") || "1", 10);
    const page = Number.isFinite(raw) ? Math.min(totalPages, Math.max(1, raw)) : 1;
    const slice = ITEMS.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

    const tbody = document.getElementById("paged-body");
    for (const item of slice) {
      tbody.append(el("tr", null,
        el("td", { text: item.code }),
        el("td", { text: item.name }),
        el("td", { text: item.cat }),
        el("td", { class: "num", text: item.qty })));
    }

    const prevBtn = el("button", {
      id: v2 ? "prev-page-v2" : "prev-page",
      type: "button",
      disabled: page <= 1,
      text: "上一頁",
    });
    prevBtn.addEventListener("click", () => {
      if (page > 1) location.href = keep(`03-paged.html?page=${page - 1}`);
    });
    const info = el("span", { id: "page-info", text: `第 ${page} / ${totalPages} 頁（共 ${ITEMS.length} 筆）` });
    const nextBtn = el("button", {
      id: v2 ? "next-page-v2" : "next-page",
      type: "button",
      disabled: page >= totalPages,
      text: "下一頁",
    });
    nextBtn.addEventListener("click", () => {
      if (page < totalPages) location.href = keep(`03-paged.html?page=${page + 1}`);
    });

    if (v2) {
      const top = document.getElementById("pager-top");
      top.hidden = false;
      top.append(prevBtn, info, nextBtn);
    } else {
      document.getElementById("pager-bottom").append(prevBtn, info, nextBtn);
    }
  });
})();
