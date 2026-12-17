"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { v2 } = window.PG;
    const input = document.getElementById("paste-code");
    const label = document.querySelector('label[for="paste-code"]');
    const btn = document.getElementById("verify-code");
    const result = document.getElementById("verify-result");

    if (v2) {
      input.id = "paste-code-v2";
      label.setAttribute("for", "paste-code-v2");
      btn.id = "verify-code-v2";
    }

    btn.addEventListener("click", () => {
      const value = input.value.trim();
      result.hidden = false;
      result.textContent = value ? `驗證通過：${value}` : "請先輸入憑證編號";
    });
  });
})();
