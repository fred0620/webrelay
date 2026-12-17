"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { v2 } = window.PG;
    const form = document.getElementById("login-form");
    const user = document.getElementById("login-user");
    const pass = document.getElementById("login-pass");
    const loginBtn = document.getElementById("login-btn");
    const error = document.getElementById("login-error");
    const loggedIn = document.getElementById("logged-in");
    const welcome = document.getElementById("welcome-user");
    const logoutBtn = document.getElementById("logout-btn");

    if (v2) {
      loginBtn.id = "login-btn-v2";
      logoutBtn.id = "logout-btn-v2";
    }

    loginBtn.addEventListener("click", () => {
      const u = user.value.trim();
      const p = pass.value;
      if (!u || !p) {
        error.textContent = "請輸入帳號與密碼（測試場接受任意非空值）";
        return;
      }
      error.textContent = "";
      form.hidden = true;
      loggedIn.hidden = false;
      welcome.textContent = `歡迎登入，${u}`;
    });

    logoutBtn.addEventListener("click", () => {
      loggedIn.hidden = true;
      form.hidden = false;
      pass.value = "";
    });
  });
})();
