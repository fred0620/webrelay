"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { v2 } = window.PG;
    const trigger = document.getElementById("trigger-btn");
    const modal = document.getElementById("confirm-modal");
    const okBtn = document.getElementById("confirm-ok");
    const cancelBtn = document.getElementById("confirm-cancel");
    const result = document.getElementById("confirm-result");
    let count = 0;

    if (v2) {
      trigger.id = "trigger-btn-v2";
      okBtn.id = "confirm-ok-v2";
      document.getElementById("modal-actions").prepend(okBtn);
    }

    trigger.addEventListener("click", () => {
      modal.hidden = false;
    });
    cancelBtn.addEventListener("click", () => {
      modal.hidden = true;
    });
    okBtn.addEventListener("click", () => {
      count += 1;
      modal.hidden = true;
      result.hidden = false;
      result.textContent = `已確認執行（共 ${count} 次）`;
    });
  });
})();
