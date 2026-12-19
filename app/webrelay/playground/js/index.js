"use strict";
(function () {
  const SCENARIOS = [
    { num: "01", title: "查詢與匯出結果", desc: "輸入查詢條件送出表單，讀取結果表格並匯出 CSV／xlsx。", href: "01-query.html" },
    { num: "02", title: "一排 PDF 清單（元素迴圈）", desc: "逐筆點進清單內頁下載 PDF 再回清單，支援 ?count=N 改變筆數。", href: "02-list.html" },
    { num: "03", title: "分頁清單", desc: "25 筆資料分 3 頁顯示，練習上一頁／下一頁換頁。", href: "03-paged.html" },
    { num: "04", title: "延遲載入", desc: "模擬資料延遲載入完成後才出現表格與下載按鈕。", href: "04-delayed.html" },
    { num: "05", title: "確認對話框", desc: "點擊作業按鈕後跳出網頁內確認視窗，按下確定才執行。", href: "05-confirm.html" },
    { num: "06", title: "會改資料的「存檔」", desc: "包含「儲存」「過帳」按鈕，練習偵測會改資料的最後一步。", href: "06-save.html" },
    { num: "07", title: "iframe 內嵌表單", desc: "表單位於 iframe 裡面，練習跨框架掃描、定位與攔截。", href: "07-iframe.html" },
    { num: "08", title: "假登入流程", desc: "輸入假帳號密碼登入後才顯示內容，純前端切換不送出。", href: "08-login.html" },
    { num: "09", title: "表格逐列 key in（資料迴圈）", desc: "預設只顯示 3 列輸入格，支援捲動與按「新增一列」擴充。", href: "09-keyin.html" },
    { num: "10", title: "複製憑證到另一頁貼上", desc: "在來源頁讀取憑證編號，切換到目標頁輸入並驗證。", href: "10-source.html" },
    { num: "11", title: "背景輪詢清單", desc: "每 300 ms 發送背景請求不增刪節點，練習不會一直等網路閒置。", href: "11-polling.html" },
    { num: "12", title: "長清單（2000 列）", desc: "動態產生 2000 列項目，測試定位與找同類的速度與 CPU。", href: "12-long.html" },
    { num: "13", title: "新分頁文件清單", desc: "明細以新分頁開啟（含延遲 1.5 秒才開啟），練習關閉彈出分頁並保持登入狀態。", href: "13-newtab-list.html" },
  ];

  document.addEventListener("DOMContentLoaded", () => {
    const list = document.getElementById("scenario-list");
    const el = window.PG.el;
    for (const s of SCENARIOS) {
      const v2Href = s.href + (s.href.includes("?") ? "&" : "?") + "v=2";
      list.append(el("li", null,
        el("b", { text: `${s.num}. ${s.title}` }),
        el("p", { class: "hint", text: s.desc }),
        el("div", { class: "toolbar" },
          el("a", { class: "btn", href: s.href, text: "原版" }),
          el("a", { class: "btn", href: v2Href, text: "改版（v2）" }))));
    }
  });
})();
