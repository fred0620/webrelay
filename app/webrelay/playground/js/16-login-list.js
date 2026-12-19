"use strict";
(function () {
  const ROWS = [
    { name: "A_數學講義_01", date: "2026-12-01", href: "files/doc-01.pdf" },
    { name: "A_英文講義_02", date: "2026-10-15", href: "files/doc-02.pdf" },
    { name: "A_去年講義_03", date: "2025-05-01", href: "files/doc-03.pdf" },
    { name: "B_物理講義_04", date: "2026-12-10", href: "files/doc-04.pdf" },
    { name: "A_化學講義_05", date: "2026-11-20", href: "files/doc-05.pdf" },
    { name: "C_備註清單_06", date: "2026-12-05", href: "files/doc-06.pdf" },
  ];

  const isLoggedIn = () => sessionStorage.getItem("pg16_ok") === "1";

  document.addEventListener("DOMContentLoaded", () => {
    const loginBox = document.getElementById("login-box");
    const contentBox = document.getElementById("content-box");
    const tbody = document.getElementById("course-body");
    const el = window.PG.el;

    const showContent = () => {
      loginBox.hidden = true;
      contentBox.hidden = false;
      tbody.replaceChildren(...ROWS.map((r) => el("tr", null,
        el("td", null, el("a", { class: "doc-name", href: r.href, text: r.name })),
        el("td", { class: "doc-date", text: r.date }),
        el("td", null, el("a", { class: "dl-link", href: r.href, download: r.href.split("/").pop(), text: "下載" })))));
    };

    if (isLoggedIn()) showContent();
    document.getElementById("login-btn").addEventListener("click", () => {
      sessionStorage.setItem("pg16_ok", "1");
      showContent();
    });
  });
})();
