"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { v2 } = window.PG;
    if (v2) {
      const frame = document.getElementById("work-frame");
      frame.src = "07-iframe-inner.html?v=2";
    }
  });
})();
