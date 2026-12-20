"use strict";
(() => {
  const {el, params} = window.PG;
  const filters = document.querySelector("#filters");
  document.querySelector("#reports").onclick = () => { filters.hidden = false; };
  document.querySelector("#search").onclick = () => {
    const year = document.querySelector("#year").value;
    const q = document.querySelector("#quarter").value;
    document.querySelector("#reports-list").replaceChildren(...[1, 2, 3].map(i =>
      el("li", null, el("a", { href: "files/doc-0" + i + ".pdf", text: year + "-Q" + q + "-" + i }))));
  };
})();
