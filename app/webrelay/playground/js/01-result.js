"use strict";
(function () {
  const COLUMNS = ["訂單", "客戶", "日期", "狀態", "金額"];
  const KNOWN_FILES = new Set(["C001", "C002", "C003"]);
  const normDate = (raw) => {
    const v = (raw || "").trim().replace(/\//g, "-");
    return /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : "";
  };

  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, orders, STATUSES, download, el } = window.PG;
    const customer = (params.get("customer") || "").trim().toUpperCase().slice(0, 10);
    const dateFrom = normDate(params.get("date_from"));
    const dateTo = normDate(params.get("date_to"));
    const st = params.get("status");
    const status = st && STATUSES[st] ? st : "all";

    document.getElementById("q-customer").value = customer;
    document.getElementById("q-date-from").value = dateFrom;
    document.getElementById("q-date-to").value = dateTo;
    document.getElementById("q-status").value = status;

    let rows = orders(customer);
    if (dateFrom) rows = rows.filter((r) => r["日期"] >= dateFrom);
    if (dateTo) rows = rows.filter((r) => r["日期"] <= dateTo);
    if (status !== "all") rows = rows.filter((r) => r["狀態"] === STATUSES[status]);

    const statusName = STATUSES[status] || "全部";
    document.getElementById("conditions").textContent =
      `客戶 ${customer || "（未填）"}・日期 ${dateFrom || "不限"} ～ ${dateTo || "不限"}・狀態 ${statusName}`;

    const tbody = document.getElementById("result-body");
    let total = 0;
    for (const r of rows) {
      total += parseInt(r["金額"], 10) || 0;
      tbody.append(el("tr", null, ...COLUMNS.map((c) => el("td", c === "金額" ? { class: "num", text: r[c] } : { text: r[c] }))));
    }
    document.getElementById("count").textContent = String(rows.length);
    document.getElementById("sum").textContent = total.toLocaleString("en-US");
    document.getElementById("empty").hidden = rows.length > 0;

    const fileKey = KNOWN_FILES.has(customer) ? customer : "default";
    const csvBtn = el("button", { id: v2 ? "export-v2" : "export", type: "button", title: "匯出 CSV", text: "匯出" });
    csvBtn.addEventListener("click", () => {
      const name = /^C\d{3}$/.test(customer) ? `orders_${customer}.csv` : "orders_default.csv";
      download(`files/orders_${fileKey}.csv`, name);
    });
    const xlsxBtn = el("button", { id: v2 ? "download-xlsx-v2" : "download-xlsx", type: "button", text: "下載 xlsx" });
    xlsxBtn.addEventListener("click", () => {
      const name = /^C\d{3}$/.test(customer) ? `orders_${customer}.xlsx` : "orders_default.xlsx";
      download(`files/orders_${fileKey}.xlsx`, name);
    });

    if (v2) {
      const bottom = document.getElementById("bottom-actions");
      bottom.hidden = false;
      bottom.append(csvBtn, xlsxBtn);
    } else {
      document.getElementById("top-actions").append(csvBtn, xlsxBtn);
    }
  });
})();
