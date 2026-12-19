"use strict";
(function () {
  const DATA = {
    "00123": { code: "00123", amount: "NT$ 1,250", date: "2026-12-01" },
    "00124": { code: "00124", amount: "NT$ 890", date: "2026-12-02" },
    "00125": { code: "00125", amount: "NT$ 3,400", date: "2026-12-03" },
    "00126": { code: "00126", amount: "", date: "2026-12-04" },
    "00127": { code: "00127", amount: "NT$ 520", date: "2026-12-05" },
    "00128": { code: "00128", amount: "NT$ 2,100", date: "2026-12-06" },
    "00129": { code: "00129", amount: "NT$ 760", date: "2026-12-07" },
    "00130": { code: "00130", amount: "NT$ 4,000", date: "2026-12-08" },
    "00131": { code: "00131", amount: "NT$ 150", date: "2026-12-09" },
    "00132": { code: "00132", amount: "NT$ 980", date: "2026-12-10" },
  };

  document.addEventListener("DOMContentLoaded", () => {
    const code = window.PG.params.get("code") || "00123";
    const rec = DATA[code] || { code, amount: "", date: "" };
    document.getElementById("page-title").textContent = `代碼 ${code}`;
    document.getElementById("part-code").textContent = rec.code;
    document.getElementById("part-amount").textContent = rec.amount;
    document.getElementById("part-date").textContent = rec.date;
    if (!rec.amount) document.getElementById("missing-note").hidden = false;
  });
})();
