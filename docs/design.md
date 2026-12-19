# 設計決策

記錄「為什麼這樣做」，給接手的人看。改變決策時更新這份文件，並在 commit 說明原因。
前半是這個工具自己的決策，後半是共用架構，沒有特別理由不要改。

## 範圍
- 做：讓不寫程式的同事用對話建立並執行「進入 SAP 交易代碼或網頁、填條件、執行、下載、複製到 Excel、檢查」的流程；出錯時人機協作修復。
- 不做：存檔、過帳等會改資料的最後一步（停下來由人按）；寫入 SAP；連 RFC；排程；多人共用伺服器。
- 使用者：部門同事，在自己的 Windows 電腦上使用，每天或每週數次。
- 詳細規格：[spec.md](spec.md)；架構與分工：[ADR-0001](adr/0001-desktop-relay-architecture.md)；介面：[contracts.md](contracts.md)。

## 主要決策
- **介面上的一切都會變。** 流程只引用元素字典裡的名稱；字典存多條線索（id、標籤、角色、文字、相對位置），定位器依序嘗試。改版時只修字典一筆，所有流程一起好。（2026-12-16）
- **整個 app 是一條引導，不是另一個主視窗。** 側邊欄與覆蓋對話是同一條對話的兩種外觀（使用者在 PR #1 退回後確認的方向）。覆蓋模式用兩個視窗：全螢幕永遠點擊穿透的標記層，與可操作的浮動對話框。（2026-12-16）
- **桌面外殼用 pywebview**（Windows 用 WebView2），才能留在 run.bat 的發布方式；不能開桌面視窗時退回瀏覽器。點擊穿透、置頂、Esc 掛鉤用 ctypes 呼叫 Win32。（2026-12-16）
- **對話是有腳本的問答，不接 LLM。** 資料不離開電腦；訊息格式預留之後接 LLM。（2026-12-16）
- **整個流程視為原子。** 不做「回上一步」；出錯時重開到乾淨狀態，用同一份輸入重跑到出錯的前一步，再交給人。（設計稿）
- **字典更新要審核。** 修復時指出的新線索先送審，這次執行先用；負責人核准後才給大家用。
- **Excel 寫入已開的活頁簿時，清空只清內容、保留格式，清之前一定確認。**（2026-12-16）
- **視覺用 Stageshow light 主題與元件**，React 18 與 Stageshow bundle 放在 `web/vendor`，不載入外部資源。
- **分成八個部分由不同 agent 實作**，部分之間只透過 `contracts/` 溝通；每部分用假驅動自己測完。見 [dev-process.md](dev-process.md)。
- 套件：pywebview（BSD）、Playwright（Apache-2.0）、openpyxl（MIT）、psutil（BSD，只有速度測試用）、pywin32（PSF）、Flask（BSD）、React（MIT）、Stageshow（MIT）。沒有 AGPL／GPL。

## 共用架構：發布、更新與資料夾分工
- 不包成 exe。PyInstaller 這類打包常被防毒誤判，每次啟動要解壓到暫存，也不能只更新一部分。資料夾加啟動腳本比較透明，IT 也容易審核。
- 資料夾分三塊：`app/` 是程式，更新整包換；`workspace/` 是使用者資料，更新不動；`runtime/` 放 uv、Python 與套件，可隨時刪掉重建。所有路徑集中在 `app/webrelay/paths.py`，啟動程式用 `APP_HOME` 指定最外層。
- `run.bat` 只有一行並以 `exit /b` 結尾。cmd 執行批次檔時是一行一行讀，整行讀完才執行，更新時覆蓋 `run.bat` 才不會接著讀到新檔案的內容。
- 發布走 GitLab Release。使用者下載 ZIP 後不用解壓，放進工具資料夾，雙擊 `run.bat` 就會偵測並詢問安裝。不需要共用資料夾，也不用在使用者電腦存 token。
- 不做連網自動檢查；換版步驟寫在附圖解的換版說明，並保留自動換版失敗時的手動做法。
- 只在雙擊開啟時找新版 ZIP；指令列模式不檢查也不暫停，才能放進排程。
- 從網路下載的 ZIP 會被 Windows 標成「來自網路」。第一次安裝要使用者解除封鎖；之後由 `run.bat` 用 PowerShell 解壓安裝，不會再遇到。
- 安裝順序：解壓、確認版本與檔名一致，才把 `app` 改名成 `app.old`、新版移入。中途失敗就換回原狀。保留一份 `app.old` 給使用者自行 `rollback`。
- 啟動程式只會往新版更新；要讓所有人回到舊行為，就發一個還原修改的新版本。
- 發布包附 Windows 64 位元的套件檔（`app/wheels`），用 `uv pip sync` 讓環境和清單完全一致。使用者不需要連到 PyPI，只有第一次要從 GitHub 下載 uv 和 Python（都驗證 SHA256）。
- 版本號只寫在 `app/pyproject.toml`。程式、啟動腳本、CI 都讀它；打標籤時 CI 會比對標籤和版本，CHANGELOG 沒有這一版的段落就不能發布。
- `app/examples/workspace` 的內容只在第一次建立 `workspace` 時放入，使用者刪掉後不會再出現。

## 共用架構：資安原則
- 本機服務只綁 127.0.0.1，只接受 Host 為 127.0.0.1／localhost 的請求（擋 DNS rebinding）；`/api/` 拒絕跨站的 Sec-Fetch-Site 與不符的 Origin（擋 CSRF）。
- 回應加 CSP、X-Frame-Options、nosniff、Referrer-Policy、CORP/COOP；API 回應 no-store。
- 錯誤只回一般訊息，例外細節寫進 `workspace/logs/app.log`。`/api/ping` 只回路徑雜湊，不外洩本機路徑。
- 日誌只記代號與數量，不記檔名與使用者資料的內容。輪替 1 MB × 5 份，30 天以上刪除，外部字串去控制字元。
- 上傳檔案時：檢查檔頭（例如 PDF 要 `%PDF-` 開頭），檔名去掉路徑、控制字元與 Windows 不允許的字元，暫存放 `workspace/uploads`，結束時刪除。
- 輸出 Excel 時：文字儲存格去控制字元並強制文字格式，避免以 `=`、`+`、`-`、`@` 開頭的內容被當成公式。
- 使用者輸入當作檔名或代號時，限制字元與長度，並排除 Windows 保留名稱（CON、PRN、AUX、NUL、COM1–9、LPT1–9）。
- 前端不載入任何外部資源（字型、CDN 套件），公司網路擋外部資源時也能用，也沒有供應鏈風險。

## 共用架構：資源釋放
- 頁面保持一條 Server-Sent Events 連線（`/api/session/events`，同時傳送對話事件；`/api/live` 保留給相容），瀏覽器整個關掉時連線會斷，工具約 10 秒內結束；heartbeat 只當備援。有背景工作時會等工作完成。
- 桌面外殼模式：側邊欄視窗關掉就停止進行中的流程（連同它開的瀏覽器），然後結束工具。
- 已開著時再啟動，只開啟原本的頁面，不會多開一份。
- 上傳暫存在結束時清除，異常結束則在下次啟動時清除。

## 治理
- 負責人、備援人、處理的資料與出問題時的做法記在 `OWNER.md`。
- 只留大架構：工具卡、發版檢查清單、維護手冊。不寫各公司不同的政策或登記流程，公司另有規定時以公司為準。
- 每次發版依 `docs/security-checklist.md` 勾選；CI 自動做測試、`uv lock --check` 與打包驗證；弱點檢查的做法見維護手冊「弱點檢查」。
- 發布權限：版本標籤設為受保護，只有負責人能建立 Release。

## 待確認
- WebView2 色鍵透明與點擊穿透、SAP 在前景時的 Esc 掛鉤、多螢幕與混合縮放：照 [windows-test-checklist.md](windows-test-checklist.md) 在 Windows 上確認。
- SAP 存檔對話框的欄位 id、部分 VKey 編號、ALV 匯出功能碼：照 [sap-test-checklist.md](sap-test-checklist.md) 在真 SAP 上確認。
- 元素字典更新的審核由誰負責（設計稿第 10 節）。
- 公司有沒有 SAP WebGUI／Fiori 或 RFC 可用（設計稿第 10 節）。
