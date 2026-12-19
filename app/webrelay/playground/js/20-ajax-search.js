"use strict";
(function () {
  const SETS = {
    old: [["OLD-1", "舊資料一"], ["OLD-2", "舊資料二"]],
    new: [["NEW-1", "新資料一"], ["NEW-2", "新資料二"], ["NEW-3", "新資料三"]],
    same: [["NEW-1", "新資料一"], ["NEW-2", "新資料二"], ["NEW-3", "新資料三"]],
  };

  document.addEventListener("DOMContentLoaded", () => {
    const input = document.getElementById("q-input");
    const btn = document.getElementById("q-btn");
    const tbody = document.getElementById("ajax-body");
    const state = document.getElementById("q-state");
    const el = window.PG.el;

    btn.addEventListener("click", () => {
      const key = (input.value || "").trim();
      state.textContent = "查詢中…";
      setTimeout(() => {
        const rows = SETS[key] || SETS.old;
        tbody.replaceChildren(...rows.map(([id, name]) => el("tr", null, el("td", { text: id }), el("td", { text: name }))));
        state.textContent = `已更新（${rows.length} 筆）。`;
      }, 1500);
    });
  });
})();
