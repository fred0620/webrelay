"use strict";
(() => {
  const {el, params} = window.PG;
  const code = params.get("code") || "001";
  if (code === "NONE") {
    document.querySelector("#result").remove();
    document.querySelector("#empty").hidden = false;
  } else {
    document.querySelector("#result").hidden = false;
    document.querySelector("#name").textContent = "公司 " + code;
    if (code === "MISS") document.querySelector("#value").remove();
    for (let i = 1; i <= 6; i++) {
      document.querySelector("#files").append(el("a", {class: "pdf", href: "files/doc-0" + i + ".pdf?code=" + encodeURIComponent(code), text: "附件 " + i}));
    }
    for (let i = 1; i <= 12; i++) {
      document.querySelector("#monthly tbody").append(el("tr", null, el("td", {text: i + " 月"}), el("td", {text: String(i * 100)})));
    }
  }
})();
