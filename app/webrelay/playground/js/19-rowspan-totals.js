"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const tbody = document.getElementById("complex-body");
    const el = window.PG.el;
    tbody.replaceChildren(
      el("tr", null,
        el("td", { rowspan: "2", text: "財務部" }),
        el("td", { text: "辦公用品" }),
        el("td", { text: "300" }),
        el("td", null, el("table", { class: "nested-info" }, el("tbody", null, el("tr", null, el("td", { text: "明細A" })))))),
      el("tr", null,
        el("td", { text: "影印費" }),
        el("td", { text: "400" }),
        el("td", { text: "核可" })),
      el("tr", { class: "subtotal" },
        el("td", { colspan: "2", text: "小計" }),
        el("td", { text: "700" }),
        el("td", { text: "" })),
      el("tr", { hidden: true },
        el("td", { text: "隱藏部門" }),
        el("td", { text: "隱藏項目" }),
        el("td", { text: "999" }),
        el("td", { text: "" })),
      el("tr", null,
        el("td", { text: "人資部" }),
        el("td", { text: "教育訓練" }),
        el("td", { text: "500" }),
        el("td", { text: "完成" })),
    );
  });
})();
