"use strict";
(() => {
  const {el, params} = window.PG;
  let page = Number(params.get("page") || 1);
  const next = document.querySelector("#next");
  function render() {
    document.querySelector("#rows").replaceChildren(...[1,2,3].map(i => el("li", {text: "項目 " + (3 * (page - 1) + i)})));
    next.disabled = page === 3;
  }
  next.onclick = () => {
    const url = new URL(location.href);
    url.searchParams.set("page", String(++page));
    history.pushState({}, "", url);
    setTimeout(render, Number(params.get("delay") || 800));
  };
  render();
})();
