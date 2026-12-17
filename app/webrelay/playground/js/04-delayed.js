"use strict";
(function () {
  const ROWS = [
    ["業務一課", "標準訂單", "12", "48,000"],
    ["業務二課", "急件訂單", "5", "22,500"],
    ["採購部", "備品補貨", "20", "16,000"],
    ["資材部", "例行調撥", "8", "9,600"],
    ["客服組", "換貨處理", "3", "4,500"],
  ];

  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, download, el } = window.PG;
    const raw = parseInt(params.get("ms") || "800", 10);
    const ms = Number.isFinite(raw) ? Math.min(5000, Math.max(0, raw)) : 800;

    setTimeout(() => {
      const tbody = document.getElementById("delayed-body");
      for (const r of ROWS) {
        tbody.append(el("tr", null,
          el("td", { text: r[0] }),
          el("td", { text: r[1] }),
          el("td", { class: "num", text: r[2] }),
          el("td", { class: "num", text: r[3] })));
      }
      const btn = el("button", {
        id: v2 ? "delayed-action-v2" : "delayed-action",
        type: "button",
        class: "primary",
        text: "下載報表",
      });
      btn.addEventListener("click", () => download("files/report.csv", "report.csv"));

      if (v2) {
        const bottom = document.getElementById("delayed-bottom");
        bottom.hidden = false;
        bottom.append(btn);
      } else {
        document.getElementById("delayed-top").append(btn);
      }
      document.getElementById("loading").hidden = true;
      document.getElementById("loaded-area").hidden = false;
    }, ms);
  });
})();
