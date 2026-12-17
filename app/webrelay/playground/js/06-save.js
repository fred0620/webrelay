"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { v2 } = window.PG;
    const docNo = document.getElementById("doc-no");
    const saveBtn = document.getElementById("save-btn");
    const postBtn = document.getElementById("post-btn");
    const status = document.getElementById("save-status");

    if (v2) {
      saveBtn.id = "save-btn-v2";
      postBtn.id = "post-btn-v2";
      document.getElementById("save-actions").prepend(postBtn);
    }

    const show = (action) => {
      const idText = docNo.value.trim() || "（未填單號）";
      status.hidden = false;
      status.textContent = `單據 ${idText} 已${action}`;
    };
    saveBtn.addEventListener("click", () => show("儲存"));
    postBtn.addEventListener("click", () => show("過帳"));
  });
})();
