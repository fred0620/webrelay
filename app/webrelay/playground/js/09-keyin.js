"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, el } = window.PG;
    const rawRows = parseInt(params.get("rows") || "3", 10);
    const initialRows = Number.isFinite(rawRows) ? Math.min(50, Math.max(1, rawRows)) : 3;
    const tbody = document.getElementById("entry-body");

    if (v2) document.getElementById("entry-table").id = "entry-table-v2";

    const addRow = () => {
      tbody.append(el("tr", null,
        el("td", null, el("input", { type: "text", class: "cell-code", "aria-label": "料號", autocomplete: "off" })),
        el("td", null, el("input", { type: "text", class: "cell-qty", "aria-label": "數量", autocomplete: "off" })),
        el("td", null, el("input", { type: "text", class: "cell-note", "aria-label": "備註", autocomplete: "off" }))));
    };

    for (let i = 0; i < initialRows; i++) addRow();

    const addBtn = el("button", { id: v2 ? "add-row-v2" : "add-row", type: "button", text: "新增一列" });
    addBtn.addEventListener("click", addRow);

    const submitBtn = el("button", {
      id: v2 ? "submit-keyin-v2" : "submit-keyin",
      type: "button",
      class: "primary",
      text: "送出明細",
    });
    submitBtn.addEventListener("click", () => {
      const filled = [];
      let totalQty = 0;
      for (const tr of tbody.querySelectorAll("tr")) {
        const code = tr.querySelector(".cell-code").value.trim();
        const qty = tr.querySelector(".cell-qty").value.trim();
        const note = tr.querySelector(".cell-note").value.trim();
        if (!code && !qty && !note) continue;
        totalQty += parseFloat(qty) || 0;
        filled.push({ code, qty, note });
      }
      const summary = document.getElementById("keyin-summary");
      summary.hidden = false;
      summary.textContent = `已送出 ${filled.length} 筆明細，總數量 ${totalQty}`;
      const outTable = document.getElementById("keyin-submitted");
      const outBody = document.getElementById("keyin-submitted-body");
      outBody.textContent = "";
      for (const item of filled) {
        outBody.append(el("tr", null,
          el("td", { text: item.code }),
          el("td", { class: "num", text: item.qty }),
          el("td", { text: item.note })));
      }
      outTable.hidden = filled.length === 0;
    });

    if (v2) {
      document.getElementById("keyin-bottom").append(submitBtn, addBtn);
    } else {
      document.getElementById("keyin-top").append(addBtn);
      document.getElementById("keyin-bottom").append(submitBtn);
    }
  });
})();
