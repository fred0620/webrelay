"use strict";
(function () {
  const EXPIRE_AFTER = Math.max(1, parseInt(window.PG.params.get("expire") || "3", 10) || 3);

  document.addEventListener("DOMContentLoaded", () => {
    const loginView = document.getElementById("login-view");
    const itemView = document.getElementById("item-view");
    const code = window.PG.params.get("code") || "1";
    const key = "pg18_hits";
    const reauthedKey = "pg18_reauthed";

    let hits = parseInt(sessionStorage.getItem(key) || "0", 10) + 1;
    sessionStorage.setItem(key, String(hits));
    const reauthed = sessionStorage.getItem(reauthedKey) === "1";

    const showItem = () => {
      loginView.hidden = true;
      itemView.hidden = false;
      document.getElementById("ex-status").textContent = `第 ${hits} 次請求（過期門檻：${EXPIRE_AFTER}）。`;
      document.getElementById("ex-id").textContent = code;
      document.getElementById("ex-value").textContent = `項目-${code}-結果`;
    };

    if (!reauthed && hits >= EXPIRE_AFTER) {
      loginView.hidden = false;
      itemView.hidden = true;
    } else {
      showItem();
    }

    document.getElementById("ex-login").addEventListener("click", () => {
      sessionStorage.setItem(reauthedKey, "1");
      showItem();
    });
  });
})();
