"use strict";
(() => {
  const {el, params} = window.PG;
  const form = document.querySelector("#form");
  document.querySelector("#challenge").hidden = !params.has("captcha");
  document.querySelector("#prepare").onclick = () => { form.hidden = false; };
  document.querySelector("#query").onclick = () => {
    if (params.has("captcha") && document.querySelector("#captcha").value !== "1234") return;
    const code = document.querySelector("#code").value;
    window.open("23-company.html?code=" + encodeURIComponent(code));
    if (params.get("lose")) form.hidden = true;
  };
})();
