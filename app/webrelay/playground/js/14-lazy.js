"use strict";
(function () {
  const TOTAL = parseInt(window.PG.params.get("count") || "60", 10) || 60;
  const BATCH = Math.max(1, parseInt(window.PG.params.get("batch") || "15", 10) || 15);
  let loaded = 0;
  let loading = false;

  document.addEventListener("DOMContentLoaded", () => {
    const box = document.getElementById("lazy-box");
    const list = document.getElementById("lazy-list");
    const status = document.getElementById("lazy-status");
    const tip = document.getElementById("lazy-loading");
    const el = window.PG.el;

    const appendBatch = () => {
      const end = Math.min(TOTAL, loaded + BATCH);
      for (let i = loaded; i < end; i++) {
        const id = String(i + 1).padStart(3, "0");
        const prefix = i % 2 === 0 ? "A" : "B";
        list.append(el("li", { class: "lazy-item", "data-id": `LZ-${id}` },
          el("span", { class: "code", text: `LZ-${id}` }),
          " ",
          el("span", { class: "title", text: `${prefix}課程講義 ${id}` }),
          " ",
          el("a", { class: "dl", href: `files/doc-0${(i % 6) + 1}.pdf`, text: "下載" })));
      }
      loaded = end;
      status.textContent = `已載入 ${loaded} / ${TOTAL} 筆。`;
    };

    appendBatch();
    box.addEventListener("scroll", () => {
      if (loading || loaded >= TOTAL) return;
      if (box.scrollTop + box.clientHeight >= box.scrollHeight - 40) {
        loading = true;
        tip.hidden = false;
        setTimeout(() => {
          appendBatch();
          tip.hidden = true;
          loading = false;
        }, 120);
      }
    });
  });
})();
