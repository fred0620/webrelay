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
    { num: "14", title: "捲動延遲載入清單", desc: "捲到底自動載入下一批項目（共 60 筆）。", href: "14-lazy.html" },
    { num: "15", title: "虛擬化長清單", desc: "預設 1000 筆（支援 ?count=5000），只繪製可視列。", href: "15-virtual.html" },
    { num: "16", title: "需登入的課程清單", desc: "假登入後顯示 A／B 開頭與不同日期的可下載講義（A1）。", href: "16-login-list.html" },
    { num: "17", title: "依代碼查詢頁", desc: "以 ?code= 開啟，含 00123 前導零、金額與缺值案例（A2）。", href: "17-code-page.html?code=00123" },
    { num: "18", title: "登入途中過期", desc: "請求達 ?expire=N 次後出現假登入畫面（A7）。", href: "18-expiring-list.html?expire=3" },
    { num: "19", title: "合併列與合計列", desc: "含 rowspan、小計／合計、隱藏列與巢狀表格。", href: "19-rowspan-totals.html" },
    { num: "20", title: "不換頁 AJAX 搜尋", desc: "點擊搜尋 1.5 秒後取代清單，支援相同結果案例（A16b）。", href: "20-ajax-search.html" },
    { num: "21", title: "財務報告查詢", desc: "將滑鼠移到報表選單，選擇年度、季別後下載。", href: "21-reports.html" },
    { num: "22", title: "逐筆查詢公司", desc: "結果另開視窗。輸入 NONE 測試查無資料，lose=1 會在查詢後重設表單。", href: "22-form.html" },
    { num: "23", title: "月營收與附件", desc: "每家公司有十二個月的營收與六份附件。代碼 MISS 缺少淨值。", href: "23-company.html" },
    { num: "24", title: "慢速翻頁", desc: "網址先變，資料稍後才更新。delay=7000 可測試等候七秒。", href: "24-slow-pages.html" },
    { num: "25", title: "公司、報告與附件", desc: "J6 每家公司四份報告，每份報告三個附件。", href: "25-levels.html" },
    { num: "26", title: "公告與查核意見", desc: "J7 輸入 A 或 B，比較不同的分頁與附件。", href: "26-optional.html" },
    { num: "27", title: "課程單元", desc: "每週一組的清單：只要這一週、整頁，或只要 PDF。可加 ?v=2（改版）、?weeks=6（多兩週）。", href: "27-weeks.html" },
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
