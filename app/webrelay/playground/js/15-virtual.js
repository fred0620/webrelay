"use strict";
(function () {
  const TOTAL = Math.max(20, parseInt(window.PG.params.get("count") || "1000", 10) || 1000);
  const ROW_H = 36;
  const VIEW_H = 400;
  const BUFFER = 4;

  document.addEventListener("DOMContentLoaded", () => {
    const scroller = document.getElementById("v-scroll");
    const spacer = document.getElementById("v-spacer");
    const win = document.getElementById("v-window");
    const status = document.getElementById("v-status");
    const el = window.PG.el;

    spacer.style.height = `${TOTAL * ROW_H}px`;
    status.textContent = `共 ${TOTAL} 筆（只畫出可視範圍約 ${Math.ceil(VIEW_H / ROW_H) + BUFFER * 2} 列，支援 ?count=5000）。`;

    const render = () => {
      const top = scroller.scrollTop;
      const start = Math.max(0, Math.floor(top / ROW_H) - BUFFER);
      const end = Math.min(TOTAL, Math.ceil((top + VIEW_H) / ROW_H) + BUFFER);
      win.style.top = `${start * ROW_H}px`;
      const frag = document.createDocumentFragment();
      for (let i = start; i < end; i++) {
        const id = String(i + 1).padStart(4, "0");
        frag.append(el("div", {
          class: "v-row",
          role: "listitem",
          style: `height:${ROW_H}px;line-height:${ROW_H}px;padding:0 12px;border-bottom:1px solid #eee;display:flex;gap:12px;`,
          "data-key": `V-${id}`,
        },
        el("span", { class: "code", text: `V-${id}` }),
        el("span", { class: "name", text: `虛擬項目 ${id}` }),
        el("span", { class: "amount", text: String((i + 1) * 10) })));
      }
      win.replaceChildren(frag);
    };

    render();
    scroller.addEventListener("scroll", render);
  });
})();
