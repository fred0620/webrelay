// 測試場共用：?v=2 改版、頁首、保留 v 參數的連結、假資料產生器（和 scripts/make_playground_files.py 同一套）。
"use strict";
(function () {
  const params = new URLSearchParams(location.search);
  const v2 = params.get("v") === "2";
  const rawPoll = parseInt(params.get("poll") || "", 10);
  const pollMs = Number.isFinite(rawPoll) && rawPoll >= 50 ? Math.min(5000, rawPoll) : null;
  if (v2) document.documentElement.classList.add("v2");

  // 加上 v=2（改版）與 poll（背景輪詢）參數
  const keep = (url) => {
    const extra = [];
    if (v2 && !/[?&]v=/.test(url)) extra.push("v=2");
    if (pollMs !== null && !/[?&]poll=/.test(url)) extra.push(`poll=${pollMs}`);
    if (!extra.length) return url;
    return url + (url.includes("?") ? "&" : "?") + extra.join("&");
  };

  // Park–Miller 亂數：同一個種子每次都一樣（Python 那邊用同樣的算法產生下載檔）
  const rng = (seed) => {
    let s = seed % 2147483647;
    if (s <= 0) s += 2147483646;
    return () => (s = (s * 16807) % 2147483647);
  };
  const STATUSES = { open: "未出貨", shipped: "已出貨", cancelled: "已取消" };
  const STATUS_PICK = ["未出貨", "已出貨", "已出貨", "已取消"];
  const pad = (n, w) => String(n).padStart(w, "0");
  const addDays = (iso, d) => {
    const t = new Date(iso + "T00:00:00Z");
    t.setUTCDate(t.getUTCDate() + d);
    return t.toISOString().slice(0, 10);
  };
  // 某客戶的全部假訂單：C001 有 30 筆、C999 沒有資料、格式不對也沒有
  const orders = (customer) => {
    if (!/^C\d{3}$/.test(customer || "") || customer === "C999") return [];
    const n = parseInt(customer.slice(1), 10);
    const next = rng(n * 7919 + 17);
    const count = customer === "C001" ? 30 : 18 + (n % 15);
    const rows = [];
    for (let i = 0; i < count; i++) {
      const a = next(), b = next();
      rows.push({ 訂單: `SO${pad(n, 3)}${pad(i + 1, 3)}`, 客戶: customer, 日期: addDays("2026-11-01", i),
        狀態: STATUS_PICK[a % 4], 金額: String(50 + (b % 495) * 10) });
    }
    return rows;
  };

  const header = () => {
    const bar = document.createElement("header");
    bar.className = "bar";
    const home = document.createElement("a");
    home.className = "sys";
    home.href = keep("index.html");
    home.textContent = document.body.dataset.system || "WebRelay 測試場";
    const env = document.createElement("span");
    env.className = "env";
    env.textContent = v2 ? "練習環境・新版" : "練習環境";
    bar.append(home, env);
    document.body.prepend(bar);
    const foot = document.createElement("footer");
    foot.className = "foot";
    foot.textContent = "這是 WebRelay 的測試場，所有資料都是假的。";
    document.body.append(foot);
    for (const a of document.querySelectorAll("a[data-keep]")) a.href = keep(a.getAttribute("href"));
    for (const f of document.querySelectorAll("form[data-keep]")) {
      if (!v2) continue;
      const hidden = document.createElement("input");
      hidden.type = "hidden"; hidden.name = "v"; hidden.value = "2";
      f.append(hidden);
    }
  };

  // 用 <a download> 觸發下載（檔案是預先產生的）
  const download = (href, name) => {
    const a = document.createElement("a");
    a.href = href;
    a.download = name || href.split("/").pop();
    document.body.append(a);
    a.click();
    a.remove();
  };

  const el = (tag, attrs, ...kids) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "text") node.textContent = v;
      else if (k === "class") node.className = v;
      else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v === true ? "" : v);
    }
    node.append(...kids);
    return node;
  };

  const startPoll = () => {
    if (pollMs === null || document.getElementById("poll-status")) return;
    let polls = 0;
    const tick = () => {
      polls += 1;
      document.documentElement.setAttribute("data-polls", String(polls));
      fetch(`files/report.csv?t=${Date.now()}`, { cache: "no-store" }).catch(() => {});
    };
    setInterval(tick, pollMs);
  };

  window.PG = { params, v2, keep, orders, STATUSES, download, el };
  document.addEventListener("DOMContentLoaded", () => {
    header();
    startPoll();
  });
})();
