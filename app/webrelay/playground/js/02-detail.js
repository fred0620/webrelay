"use strict";
(function () {
  const DOCS = {
    "doc-01": { name: "客戶訂單彙總表", date: "2026-12-01" },
    "doc-02": { name: "月度庫存盤點單", date: "2026-12-05" },
    "doc-03": { name: "客戶對帳通知書", date: "2026-12-10" },
    "doc-04": { name: "供應商交貨明細", date: "2026-12-12" },
    "doc-05": { name: "品檢異常追蹤表", date: "2026-12-15" },
    "doc-06": { name: "季度結帳確認單", date: "2026-12-17" },
  };

  document.addEventListener("DOMContentLoaded", () => {
    const { params, v2, download, el } = window.PG;
    const rawId = params.get("id") || "doc-01";
    const id = DOCS[rawId] ? rawId : "doc-01";
    const doc = DOCS[id];

    document.getElementById("doc-title").textContent = doc.name;
    document.getElementById("doc-meta").textContent = `文件編號 ${id}・發布日期 ${doc.date}`;
    document.getElementById("doc-card").textContent = `可下載「${doc.name}」的 PDF 附件（${id}.pdf）。`;

    const dlBtn = el("button", { id: v2 ? "dl-pdf-v2" : "dl-pdf", type: "button", class: "primary", text: "下載 PDF" });
    dlBtn.addEventListener("click", () => download(`files/${id}.pdf`, `${id}.pdf`));

    if (v2) {
      const bottom = document.getElementById("bottom-bar");
      bottom.hidden = false;
      bottom.append(dlBtn);
    } else {
      document.getElementById("top-bar").append(dlBtn);
    }
  });
})();
