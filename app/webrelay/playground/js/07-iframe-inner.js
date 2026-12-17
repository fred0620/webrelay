"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { v2 } = window.PG;
    const code = document.getElementById("inner-code");
    const qty = document.getElementById("inner-qty");
    const submit = document.getElementById("inner-submit");
    const result = document.getElementById("inner-result");

    if (v2) submit.id = "inner-submit-v2";

    submit.addEventListener("click", () => {
      const c = code.value.trim() || "（未填）";
      const q = qty.value.trim() || "0";
      result.hidden = false;
      result.textContent = `已送出：${c} × ${q}`;
    });
  });
})();
