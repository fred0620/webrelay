"use strict";
(function () {
  document.addEventListener("DOMContentLoaded", () => {
    const { params } = window.PG;
    const form = document.getElementById("query-form");
    const customer = document.getElementById("customer");
    const dateFrom = document.getElementById("date_from");
    const dateTo = document.getElementById("date_to");
    const status = document.getElementById("status");
    const error = document.getElementById("customer-error");
    const run = document.getElementById("run");

    if (params.get("customer")) customer.value = params.get("customer").trim().toUpperCase().slice(0, 10);
    if (params.get("date_from")) dateFrom.value = params.get("date_from");
    if (params.get("date_to")) dateTo.value = params.get("date_to");
    const st = params.get("status");
    if (st && ["all", "open", "shipped", "cancelled"].includes(st)) status.value = st;

    form.addEventListener("submit", (event) => {
      const value = customer.value.trim().toUpperCase();
      if (!/^C\d{3}$/.test(value)) {
        event.preventDefault();
        error.textContent = "客戶編號格式是 C 加 3 位數字，例如 C001";
        customer.focus();
        return;
      }
      customer.value = value;
      error.textContent = "";
      run.textContent = "查詢中…";
      run.disabled = true;
    });
    customer.addEventListener("input", () => { error.textContent = ""; });
  });
})();
