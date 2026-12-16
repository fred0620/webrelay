// 示範網站的小腳本：查詢前檢查客戶編號格式，送出時顯示「查詢中…」。
document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("query-form");
  if (!form) return;
  const customer = document.getElementById("customer");
  const error = document.getElementById("customer-error");
  const run = document.getElementById("run");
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
