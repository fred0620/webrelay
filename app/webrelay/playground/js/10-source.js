"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2 } = window.PG;
    const code = document.getElementById("ref-code");
    const custom = (params.get("code") || "").trim();
    if (custom) code.textContent = custom.slice(0, 40);
    if (v2) {
      code.id = "ref-code-v2";
      document.getElementById("go-target").id = "go-target-v2";
    }
  });
})();
