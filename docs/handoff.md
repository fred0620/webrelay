# 交接文件（v0.3 開發進度）

給接手的開發者或 AI（例如 Antigravity）看。**每完成一段工作就更新這份文件並 commit。**

## 0.5.0 6b2 先操作幾步、在網頁上輸入代碼（`feat/collect-steps-ui`）

- 規格在 §3.1「As built in 6b2」。「示範一筆」移到下一個 PR（6b2b），清單的項目也還不能先點進查詢結果裡的連結。
- 錄製在 `_web_record.js` 的「先操作幾步」那一段：只回報能重做的步驟。舊流程的錄製照舊，靠 `window.__webrelaySteps` 分開。
- 重做在 `web_collect.py`：等元素（`_step_target`）、等前一步的網路要求（`_settling`）、按查詢前核對填過的欄位（`_keep_filled`）。執行時和建立時是同一份。
- 清單是查詢出來的：網頁重新載入後要再查一次才能找列（`rewind`、`_touched`）。
- 卡片在 `engine/collect.py` 的「先操作幾步、在網頁上輸入代碼」那一段。錄完一定從頭重做一次，做不到會說是第幾步。
- 已知限制：唯讀的日期欄、排版編輯區、上傳檔案、複選清單記不住，會說明並擋下；一直顯示在頁面上的日曆記的是點了哪一格；從建議清單選公司時，建議裡要看得到打的代碼，只寫公司名稱的會失敗並說明；登入分成兩頁、而且使用者沒有按到登入鈕時，帳號那一格仍可能記下來（卡片上看得到，可以刪除）。
- 測試：`tests/test_collect_steps.py`、`tests/ui/test_collect_real.py`。

## 0.5.0 6b1 好幾頁的清單、貼上的清單（`feat/collect-pages-ui`）

- 規格在 §3.1「As built in 6b1」。原本的 6b 太大，拆成 6b1～6b4，內容見規格 §7。
- 「下一頁」認字不認位置：`more` 多了 `text`，程式在 `_web_collect.js` 的「下一頁」那一段。發現認不出或按錯的寫法，加在 `tests/test_collect_pages.py` 的 `site`。
- 好幾頁的清單：驅動記得每一筆在哪一頁（`position`／`reposition`），試做之後不用整份重讀。在清單那一列示範按鈕時，比的是現在網頁上的列（`rows_now`），不是全部的項目。
- 貼上的清單：分欄位、找網址樣板在 `rules/pasted.py`（純文字，不碰網頁）。清單內容目前不會跟流程一起存，執行畫面（6c）要再請使用者貼。
- 辨認欄分大小寫（`build_key_text`），但「做過的紀錄」（`key_hash`）仍不分，舊紀錄才認得；舊的執行紀錄讀進來時會重算（`_fresh_key`）。所以勾「只做沒做過的」時，只差大小寫的兩筆會被當成同一筆。
- 讀完會核對筆數（`_check_amount`：網頁寫的總數、每一頁的筆數），對不上會在第 4 張卡片和做完的訊息說明。總數怎麼認在 `_web_collect.js` 的 `TOTALS`。
- 已知限制：只有頁碼、沒有「下一頁」的清單不支援（網頁有寫總數時會說少讀幾筆）；往下捲之後超過 4 秒才出現的項目會漏；最後一頁的「下一頁」還能按但沒有反應時，會多問一次；清單在 iframe 裡時，每一筆約多等 10 秒。
- 測試：`tests/test_pasted.py`、`tests/test_collect_pages.py`、`tests/ui/test_collect_real.py`。

## 0.5.0 6a 真的引擎：一個網頁上的清單（`feat/collect-ui`）

- PR 6 分成 6a、6b、6c，內容見規格 §7。6a 走得完：開網頁或選分頁 → 點一筆 → 確認清單 → 條件 → 點進去／下載／抓值 → 試做 → 全部執行或存起來。首頁還沒有入口。
- `engine/cards.py` 是對話規則，真的引擎 `engine/collect.py` 與假引擎 `scripts/dev_collect.py` 共用；改規則只改這裡，`tests/test_card_contract_doc.py` 會隨機亂按檢查。
- 引擎不 import 驅動、流程資料夾、Excel 輸出；由 `wiring.py` 交給 `Engine(collector=, folders=, history=, table_writer=, result_writer=)`。
- 自己試：啟動工具後，在側邊欄的主控台執行下面 5d 那段 `fetch(…{"kind":"collect"}…)`。測試場網址是 `http://127.0.0.1:<埠>/demo/02-list.html`。
- 測試：`tests/test_collect_session.py`（引擎＋真的瀏覽器）、`tests/ui/test_collect_real.py`（再加上真的側邊欄與服務）。截圖 `tests/ui/screens/real-*.png`。
- 按哪個按鈕、抓哪個值都不靠位置：流程檔的 `find`、`label`、`tag`、`line`、`section`、`title`、`frame`、`shape`，見規格「As built in 6a」。做錯的案例都在 `tests/test_collect_session.py` 的 `site`，發現新的就加在那裡。
- 還沒做：規則編輯、樣板、草稿、執行中的完整畫面。停止時已經設定的內容不會保留。

## 0.5.0 5d 對話裡的卡片（`feat/collect-conversation`，[PR #43](https://github.com/fred0620/webrelay/pull/43) 已合併）

- 只有畫面與假資料，首頁沒有入口（規格：PR 6 才出現）。自己試：`uv run --project app python scripts/dev_mock.py`，開 <http://127.0.0.1:8766> 後在主控台執行 `fetch("/api/session", {method: "POST", headers: {"Content-Type": "application/json"}, body: '{"kind":"collect"}'})`。
- 合約在 `docs/contracts.md` 第 5.1 節：卡片是一則訊息，內容在對話裡、按鈕固定在底部；編輯用 `draft: true` 送回引擎重算，改前面的用 `reopen: true`。前端（`web/js/components/cards.js`）不判斷下一張。
- 改前面的卡片：引擎記「原來那一則」與「佇列」，寫在 5.1「改前面的卡片」，假引擎 `scripts/dev_collect.py` 照同一套做。`tests/test_card_contract_doc.py` 隨機亂按，檢查不會卡住、問完沒有漏掉的、改過的都有送出去。PR 6 的真引擎照這節寫，也要過同一種測試。
- 假引擎在 `scripts/dev_collect.py`，走「公司 › 報告 › 附件」三層與代碼清單。截圖是 `tests/ui/screens/card-*.png`，測試是 `tests/ui/test_collect_cards.py`。
- 畫面以使用者打的為準，直到引擎用 `payload.seen` 說處理到那一次編輯（`store.js`）。真的引擎會晚一點才回，假引擎不會，所以另有 `tests/ui/test_card_contract.py`：照合約寫的慢速小引擎，加上每張卡片的最小資料。改合約時兩邊一起改。`tests/test_card_contract_doc.py` 直接讀第 5.1 節的範例與表格，和假引擎對照；接真的引擎時，把 `Collect` 換成真的再跑一次同一份。
- 示範一筆（規格 §3.3）的畫面有了：`示範一次給我看` → `steps` 卡片 → 同名按鈕有好幾個時問要哪一個。`已換成用這一筆示範` 用 `data.note` 顯示，假引擎沒有演。
- 沒做：清單**匯入檔案**（要新的上傳 API，跟真的引擎一起做；現在只能貼上）、接上真的引擎、草稿存檔、首頁（分組、選單、刪除確認都在 PR #28，PR 6 再搬過來，所以 #28 先不關）、批次執行畫面。
- 接的時候要注意：5c2 留下的三項（客戶重名時補選整排、PDF 清單裡新增的小考、`?canDelete=false` 會漏列）可在「再點一個也要的」與「進階調整」處理。

## 測試加速（PR #39 已合併）

新增 `scripts/check.py`，用法與時機見 `AGENTS.md` 第 5 節。沒有刪測試，也沒有改門檻。

- 原本一個一個跑 1,317 秒，其中 CPU 只用了約 394 秒，其餘在等網頁，所以改成平行跑。同一台 2 核心 Linux 上 `--all` 為 379 秒，1,002 通過、1 略過（Windows 換版）。
- 平行只能用 `--dist load`，`worksteal` 會讓同一個行程開兩個 Playwright 而失敗。
- 挑測試的 `RULES` 依據是每個測試檔的實測覆蓋率。漏挑由 `--all` 補上，所以 `--all` 仍是關卡。
- `test_locate_missing_element_2000_rows_scan_cap_and_low_cpu` 仍偶爾掃描 4 次（上限 3 次），單獨跑也會發生，原因未查明。
- 沒有在 macOS、Windows、Edge 上跑過。
- 2026-12-22 併入含 #37、#40 的 `main`，補上新測試檔的規則後重跑：1,124 通過、1 略過、0 失敗，574 秒。同時跑別的瀏覽器工作時，量時間的測試會失敗，請單獨跑。

## 預設瀏覽器改成 Chrome（`fix/default-chrome`，尚未合併）

- 原因：負責人的公司電腦上 Edge 會卡住、Chrome 正常。該電腦的 Edge 政策 `RemoteDebuggingAllowed` 是 false，Chrome 未設定；這很可能是主因，尚未直接證實。
- 做法：`installed_browsers()` 與 `launch_attempts()` 都改成 Chrome 在前，沒裝才用 Edge。已存過的瀏覽器設定不變，要在首頁「變更」改選。
- 測試：Linux Chrome 全套 998 通過、1 略過（Windows 換版）。
- 還沒做：啟動前檢查政策。手動選 Edge 時仍會卡住。未在 Windows、公司電腦驗證。
- 發布前要做：在 `CHANGELOG.md` 寫這項改變；要併入哪一版由負責人決定。

## 0.4.2 逐筆示範與下載（[PR #36](https://github.com/fred0620/webrelay/pull/36)，已合併，尚未發布）

2026-12-22 合併到 main（`191fba3`），內容等於 `2faef19`。實作規格 §3.3 第 2、2a、3、5 點及 §5.4，做法與原因見 `docs/design.md` 的 0.4.2 一節。

**逐筆的按鈕怎麼認**

- 先去掉每一筆不同的部分（項目名稱、檔名、大小、數字），剩下的固定文字、標籤與圖示都要相同；沒有文字時連自己的 class 也要相同。判斷不了就是找不到，不看位置。
- `_web_scan.js`：`features`（特徵）、`signsOf`（標籤與圖示，存成雜湊）、`fileNames` 與 `beforeName`（哪些字是檔名）、`candidatesOf`、`choicesOf`、`resolvePath`。
- `web.py`：`detail_path`、`resolve_items`，會記住 iframe 並等內容穩定。`build.py`：`_settle_choice`（有好幾個時怎麼選）、`_prove_items`（試做兩筆）、`_teach_again`（再指一次，只要求兩筆共同的特徵）。
- 流程檔的 `want` 有 `signs`。PR 合併前在分支上存的逐筆流程沒有這一欄，要重新示範。
- 按錯的案例都在 `tests/test_item_steps.py`，發現新的就加在那裡。不要改回用字清單或位置回退。

**下載**

- 原生下載清單無法兼顧步驟檔名、動態資料夾及 (2) 編號（[Windows 實驗](https://github.com/fred0620/webrelay/pull/36#issuecomment-7884250348)），專用視窗用工具自己的開啟按鈕，瀏覽器歷史可能指向暫存檔。
- 附加個人視窗時保留兩份，負責人已同意。
- 等待下載用到 Playwright 的內部非同步介面，升級 Playwright 時要重跑慢速下載測試。

**測試**：`2faef19` 在 Linux Chrome 全套 994 通過、1 略過（Windows 換版），bench 全部在上限內。

**還沒驗證**

- 最後一個修正（`2faef19`：標點前的字、`aria-labelledby`、樣式畫出來的圖示）沒有在 Edge 與 Windows 跑過，也沒有經過另一個 agent 複驗。前一版 `bff28e9` 在 Windows Chrome、Edge 的 `test_item_steps.py` 各 100 項通過（headless）。
- Windows 桌面、檔案總管選取、公司政策、真實網站、SAP、超大檔案。步驟見 [Windows 手測清單](windows-test-checklist.md)。
- `test_relative_item_steps[same]` 在 Windows Edge 失敗過一次，之後沒有再出現，原因未查明。

**已知限制**：項目打開後網址不變的網站（同頁切換內容）沒有處理。各筆圖示或標籤不一致的網站會比較常停下來問。

**接下來**：負責人在 Windows 用真實網站試逐筆下載，再決定是否發布 0.4.2。

## 0.4.1 修正（`fix/overlay-clicks`，已合併，負責人在 Windows 試過基本上修好）

負責人在 Windows 執行人工步驟時，網頁和「我做完了」都點不到。錄影顯示標記層蓋住整個螢幕，上一步的框也還在。

- 最可能的原因：`_prepare` 在 `before_show` 設好穿透後，pywebview 才改 `Opacity`，WinForms 重算視窗樣式時洗掉了。原因本身沒有另外證實。
- 修法不依賴這個推測：每次顯示前重新確認穿透；用 `SetWindowRgn` 裁到只剩框線；沒有標記就收起來。任一項做不到就不顯示標記層。
- `_web_scan.js` 比對同一種項目時，忽略 class 裡的編號，並新增 `similar_page`（整頁各組）。
- 還沒處理：0.5.0 的 `inferFromTwo`，示範點在不同組的兩個項目時會誤認成「組」。留給 5c 或 5d。

## 0.5.0 5c2 後半：接到建立流程（`feat/item-choices`，PR #42，2026-12-23 已合併）

- 建立流程的「對畫面上的一排東西重複」在網頁上改用候選組合。`build.py` 的 `_choose_set`、`_show_sets`；驅動 `web.py` 的 `item_choices`、`items_in_set`；掃描腳本的 `setEntries`。選到的存在迴圈 `args.set`，沒有這一項的舊流程與 SAP 照原本的做法。
- 每一列要按哪一個由 `_web_scan.js` 的 `actSpec`／`pickAct` 決定：剛好認得出一個才按，認不出就不列入並說出來。三輪 code review 與 Antigravity 第一次驗收的問題都已修：第一輪 8 點的案例在 `tests/test_item_choices.py`，第二輪（文字每列不同的按鈕會按錯、常見頁面太嚴、巢狀表格）與第三輪（操作欄每列不同、檔名變成上傳、同列好幾個下載）、驗收找到的（每列動作都不同、「刪除丙方」、PDF 變 Excel）。擋得太嚴也是錯：課程多一個小考、網址多參數、標題開頭是動作字，都要列進來。連結多出示範時沒有的刪除動作，不管用哪種方式認出來都不按（`pickAct`）。留給 5d 看的：客戶重名時補選整排、PDF 清單裡新增的小考、`?canDelete=false` 這類唯讀參數會漏列在 `tests/test_item_buttons.py`。改這一段時兩份都要過。
- 執行時找不到清單：請使用者指一次，保留原來的範圍、種類與組別，問要不要存回流程（`run.py` 的 `_repoint_loop`）。
- 測試場新增 `27-weeks.html`（每週一組；`?v=2` 改版、`?weeks=6` 多兩週）。測試在 `tests/test_item_choices.py` 與 `tests/ui/test_e2e_ui.py`。
- 順便修正：頁面最後有整組藏起來的空白範本時，原本會認不出分組。浮動對話框的說明太長時只捲動說明，按鈕一直看得到。
- **還沒做**：規格 §2.2 的進階調整與改版後和網頁紀錄比對、只有內層元素 class 不同的圖示。規則 20 與網頁紀錄的回呼要到 5d 才有畫面。

## 0.5.0 5c2 前半（`feat/item-sets`，PR #37 已合併）

分工改為：Claude 開發、subagent 做 code review、Antigravity 做最後驗收。

- 候選組合與計分在 `app/webrelay/drivers/_web_items.js`，權重都在檔案開頭。要說的話與預選在 `rules/item_sets.py`。12 個測試頁與正確答案在 `tests/item_pages.py`，比對實際收集到的項目。
- 組別、示範項目、規則 20（`engine/repeats.py`）、網頁紀錄（`_web_snapshot.js`、`model/snapshots.py`）見 `docs/contracts.md` 的 5c2 一節。
- `infer_row` 給兩個以上範例時改用新排序，不同組的兩個項目不會再被當成「組」。
- [PR #37](https://github.com/fred0620/webrelay/pull/37) 兩輪 code review 共 27 點，已修 25 點並補測試。沒改的兩點寫在規格 §2.1：樣式表隱藏的範本列照舊收集；辨認欄含組別時，虛擬清單的列內操作會明確報錯。Antigravity 最後驗收又找到 4 點（交錯重複誤停、空標題、廣告誤併、快照文字裡的網址參數），已修；複驗再找到快照文字的兩類變體，改成像網址的文字整段不存，用窮舉切法測試（`_web_snapshot.js` 的 `cleaned`）。Windows 的 Chrome、Edge 已跑過三個相關測試檔。等複驗。
- **還沒做**：接到舊的建立流程畫面（`build.py`、`run.py`、`web.py`、`_web_scan.js`；PR #36 已合併，#37 驗收後就能做）；規格 §2.2 的進階調整與改版後重新排序；只有內層元素 class 不同的圖示。新的回呼還沒有畫面會用，5d 才接。

## 0.5.0 目前進度（5b、5c 已合併，下一步 5c2）

PR #30（5b）已合併。5c 從 main 的 `c2a69ca` 開出 `feat/collect-levels`。[PR #33](https://github.com/fred0620/webrelay/pull/33) 已通過驗收並合併。0.4.2（PR #36）已合併。5c2 前半在 [PR #37](https://github.com/fred0620/webrelay/pull/37)（`feat/item-sets`，草稿，待驗收）；它原本在等 #36，現在要先合併最新的 main，再把新的項目組合接到建立流程的畫面。之後才是 5d。

### PR #33 多層收集
### 5c 驗收修正，請再複驗

`8eb11cd` 先寫測試。修正前的兩輪分別有 9 例及 1 例失敗，包含兩筆晚出現的分頁都讀到「一般」、只有判斷用的舊標記沒消失時兩筆都走錯分支。程式修正在 `9a39e87`。

1. `when` 可見性加入查詢快照，包含單層 open 明細與內層操作。未經查詢就直接判斷時，可見立即成立，缺少則等待靜止。走 else 留下原因和「照另一種做」。Chrome 驗證晚 1 秒出現、舊標記延遲消失、真正沒有與 not_exists。逐筆核對合併、一般、正確A 和正確B 等值與備註。
2. 互斥分支可讀取相同欄名。A、B 同欄分別是「合併」、「一般」。不同型別、日期格式或同一路徑重複仍拒絕。
3. 已重現開始下個父項目時沒有目前路徑。改在執行前傳入該筆鍵。測試在收集報告當下核對兩個父項目的路徑依序為 a、b。
4. A35 可省略主表。實讀 Excel 驗證三張來源表與有主表的四張，逐列核對父鍵與明細。省略主表沿用 output.xlsx 預設檔名。

Linux、Google Chrome 159.0.8154.112。完整 pytest 870 通過、1 略過、0 失敗（1,021.34 秒）。bench 12 項門檻全過，五份下載一般頁 3.9 秒、背景更新頁 4.0 秒、2,000 列收集 122 ms、記憶體 59 MB。未測 Windows 換版與退回、Edge、真實公司網站及 5d 介面。規則 11 的已知靜止時間限制仍在。未合併。

- `6fe4bb9` 先寫 A31–A38 測試，實作前 8 個情境失敗。`5c00e01` 遞迴處理清單、條件、選用步驟、數量確認及工作表。`a831e7f` 修正內層 enter 離開後的父頁位置。測試場 25（J6）、26（J7）。
- 內層清單保留獨立列索引，查詢沿用規則 11 的等待判斷。位置遺失時從起點重建。計畫與結果按清單名稱及完整鍵路徑寫入，已完成的子項目可由磁碟還原。見 `engine/level_log.py`、`docs/contracts.md` 與 `tests/test_collect_levels.py`。
- Chrome 核對新分頁、同頁、遺失位置各 36 份檔案及回到父頁。替身驅動驗證第三層強制終止後續跑、只重跑一份失敗附件、第二次只抓 B 新增的報告。四層 5,041 個葉節點獨立量測 RSS 增加約 10 MiB。
- Linux、Google Chrome 159.0.8154.112 全套 859 通過、1 略過（Windows 換版）、0 失敗，941.51 秒。bench 12 項全過。一般與背景頁 5 份下載為 3.9、4.0 秒，2,000 列收集 91 ms，記憶體 59 MB。未驗證 Windows、Edge、封閉式 Shadow DOM 或實站。
- [待確認設定](https://github.com/fred0620/webrelay/pull/33#issuecomment-7882800387) 包含固定清單、儲存全部做完、是否檢查已完成父項目及 A35 主表與三張來源表。5d 介面留待驗收後。

### PR #30 局部更新時讀取舊資料（已合併）

[複驗 847ee21](https://github.com/fred0620/webrelay/pull/30#issuecomment-7881885907) 發現快照會漏掉 `aria-busy` 區域內仍會被收集的結果。`d9bd373` 先重現（4 失敗、1 通過），`aa0665a` 修正並補測開放式 Shadow DOM，新增 6 例均通過。

- 快照保留欄位、列、附件的原值與網址，另檢查元素與祖先的忙碌狀態。解除後重算靜止時間。等到 30 秒仍忙碌且有值時，舊值照規格標記全部或部分相同，全換新則註記「等待逾時，網頁仍在更新」。
- Chrome 重跑 7 組本機重現頁。A、B 的明細和四份附件內容逐一符合 A1、A2、B1、B2，雙欄分別為 (A,A)、(B,B)。刻意保留 OLD 的對照組兩筆均有備註，enter 查無資料時為空清單。
- Linux、Google Chrome 159.0.8154.112 全套 828 通過、1 略過（Windows）、1 失敗。與修正前相同，`test_locate_missing_element_2000_rows_scan_cap_and_low_cpu` 掃描 4 次超出上限 3 次，單獨重跑 3 次均通過。未改定位器或門檻。bench 12 項門檻全過（一般頁 5 份文件 4.2 秒，背景更新頁 3.9 秒，2,000 列收集 92 ms）。
- 未驗證 Windows、Edge、封閉式 Shadow DOM 或實站。無忙碌標記的延遲查詢與暫存結果仍受 §5 規則 11 限制。

### PR #30 複驗後的修正（Claude，847ee21）

[Antigravity 複驗 54bf3dd](https://github.com/fred0620/webrelay/pull/30#issuecomment-7880419688) 找到 4 點，都已重現並修正，重現案例收進 `tests/test_web_collect.py`。

- 比較單位從「一塊」改成「每個元素」。三列明細或三個附件逐一更新時，會等到全部換新。
- 靜止時間從最後一次變化或最後一個要求結束起算，所以「先驗證代碼、再延遲查詢」也會等到。
- **保底：** 讀到的內容和查詢前一樣時一定寫備註（`page_step(note=…)`），不會無聲成功。
- 清單列內的操作也會等，只看同一筆（用辨認欄找列）。
- `enter` 查出查無資料時視為空清單，不收集頁面留著的舊列。
- `_target_frame` 會找巢狀 iframe。

限制寫在規格 §5 規則 11 最後一點。下面一節的等待條件以這一節為準。

### PR #30 第三次驗收與修正（Claude 開發，已由上一節補強）

第二次的修正只涵蓋「點按鈕、網址不變」。頁面有預設內容時，下列情況仍會讀到預設資料並標成 `ok`：用 Enter 或選單查詢、`pushState`、結果分兩批出現、查詢超過 5 秒、頁面原本就寫「查無資料」、清單由 `enter` 查出。規格 §5 規則 11 改寫為通用規則，新增驗收項目 A39。

- `WebCollectDriver.page_step(targets=…)`：所有可能觸發查詢的操作共用。比較後面要讀的區塊，並追蹤操作之後送出的 xhr、fetch、document 要求。用 `_same_document` 分辨真的換頁與只改網址。
- `_query_targets`：遇到下一個操作、`open` 或 `pause` 就停止收集。`_prepare` 對 `enter` 使用同一條規則。
- 一直沒有內容時丟 `QueryTimeout`，試跑會接到 `on_no_data`，包含沒有寫 `wait` 的流程。`enter` 逾時則交給收集步驟回報 0 筆。
- 已知代價：查到的內容剛好和預設相同時，每筆多等 5 秒；背景一直連線的網站，這種情況會等到 30 秒。

測試：`tests/test_web_collect.py` 的 `query_site` 與 `test_query_*`。驗證數字見 PR #30 留言。

### PR #30 第二次驗收修正（已通過，見上一節）

依 [第二次驗收留言](https://github.com/fred0620/webrelay/pull/30#issuecomment-7873453328)，先合入含 #31 的 `main`（`117c9e7`，合併提交 `e025ef7`），再提交重現測試 `743c6f0`，最後修正於 `d75de13`。修正前 11 項新增查詢測試中 9 項失敗，Chrome 讀到「公司DEFAULT」、`A_1.pdf` 內含 `DEFAULT-1`，沒有預設資料時明細表四筆全空。

- 同頁表單保留逐筆重載與 `enter`。點選前按框架記錄下一次 `click` 或 `open` 前要讀取的欄位、明細列與附件。只比較這些目標的文字、指定屬性和連結，等待非空的新內容穩定 300 ms。原本有資料且 5 秒仍相同，繼續並記「內容沒有變」。原本沒有資料最多等 30 秒，輪詢中可停止，出現 `wait.no_data` 即結束該筆並記「查無資料」。
- 省略 `wait` 的 `read_table`、`download.all` 和 `read` 共用上述等待。Chrome 測試按代碼比對值、明細及附件位元組，也涵蓋先顯示載入中、結果在既有或點選後才建立的 iframe、查無資料與中止。
- A28 依 #31 驗證 12 個中文詞及 18 個英文詞，英文忽略大小寫，拆開非字母及 camelCase 後比對整字。檢查按鈕文字、value、aria-label、title、label 及選擇器末段。父層名稱與 address、news、important、design 不觸發確認。

Linux、headless Google Chrome 159.0.8154.112，`d75de13` 全套 **795 通過、1 略過、1 失敗**（521.58 秒）。Windows 換版測試略過。既有 `test_locate_missing_element_2000_rows_scan_cap_and_low_cpu` 在 DOM 持續變動時掃描 4 次，上限 3 次。單獨重跑 3 次均通過，這輪沒有改動 `drivers/web.py` 或該測試。獨立執行 bench 的 12 項限值全部通過，一般／輪詢／新分頁下載 5 份為 4.0／4.1／4.3 秒，2,000 列收集 95 毫秒。未驗證 Windows、Edge、公司電腦、真實網站或跨網域查詢 iframe。保持 PR #30 開啟，等待 Claude 複驗，未開始 5c。

### PR #30 第一次驗收修正（已通過）

依 [驗收留言](https://github.com/fred0620/webrelay/pull/30#issuecomment-7872986909) 先提交重現測試 `d6638e2`，再修正四點。下列內容更新原 5b 的試跑與續跑行為。

- 同頁表單每筆重載、重跑 `enter`，包含已存的 `stay` 與同文件錨點。只有確定結果另開分頁的表單才試用 `stay`。同頁點擊後省略 `wait` 時，等讀取欄位出現且值穩定 300 ms，最長 30 秒。測試使用延遲 0.8 秒的結果，比對一般網址、錨點、無 wait、兩筆同值的試跑與正式執行，每次四筆代碼與公司名稱。
- `then: tab` 等候最長 30 秒，可中止。測試含延遲 3 秒開窗及等待中停止。
- `download.all` 停止時將有檔案的未完成項目以 `running` 寫入 `items.jsonl`，續跑沿用已完成的附件。3 筆各 4 份，在 B 的第 2 份停止，續跑總計 12 次請求、12 份正確檔名。
- 依 PR #31 補齊過帳、核准、確認、申請、更新、新增、匯入。A28 已逐一涵蓋 15 個用字。測試都在 `tests/test_web_collect.py`。

Linux、headless Google Chrome 159.0.8154.112 實測 `5eeba66`。全套 **756 通過、1 略過、0 失敗**（447.59 秒），Windows 換版測試依平台略過。隨後獨立跑 bench，12 項限值全數通過。一般／輪詢／新分頁下載 5 份為 4.1／4.0／4.3 秒，2,000 列收集 100 毫秒。未驗證 Windows、Edge、公司電腦、真實網站與強制終止程序。等待 Claude 複驗，未合併，未開始 5c。

### 5b 初次提交紀錄

PR #27 最後一則留言的五個問題均先以 Chrome 測試重現，再分別提交修正。

1. `414e3b8` 登入後回首頁時重開原明細，涵蓋同頁與新分頁。
2. `b623d25` 直接下載沿用瀏覽器的 User-Agent。
3. `45f1ce7` 同站明細固定顯示密碼欄位時只確認一次。
4. `9bf441c` 分頁繞回已讀頁面時結束，不誤報頁數上限。
5. `9402ab7` 同頁辨認欄重複時執行第一筆，與挑選規則一致。

5b 實作在 `eae2e02`。流程格式見 `app/flow-spec.md`。根流程與子層共用 `Level`，`read_table` 與 `download.all` 走相同的遞迴執行路徑。`ItemResult.children` 保留明細與附件結果，單檔失敗時只補失敗的檔案。續跑沿用 `plan.jsonl` 的回答、開始時間與已選項目。清單欄與讀取欄同名會被拒絕，找不到與空白值各自處理。

對話尚未接線。5d 可接 `rules.confirm_click`、`confirm_hosts`、`infer_url_template` 及 `BatchRunner` 的提問、暫停、前置操作錯誤、重新指認、查無資料與流程更新回呼。試跑能重填才記錄 `stay`，重用失敗重載一次。5c 的 `for_each`、`when`、`optional` 和多層續跑未開始，A29 留在 5d。

測試場從 `/demo/` 開啟第 21–24 頁。第 22 頁用 `?lose=1`、`?captcha=1` 或代碼 `NONE`，第 23 頁用 `?code=MISS`，第 24 頁用 `?delay=7000`。A18–A28、A30 見 `tests/test_web_collect.py` 與 `tests/test_batch_run.py`。

Linux 使用 Google Chrome 159.0.8154.112（headless）。最終全套 **735 通過、1 略過、0 失敗**（377.47 秒）。略過的是 Windows 換版測試。第一輪既有的 `scan_cap` 測試曾掃描 4 次，上限 3 次，單獨重跑與最終全套均通過，未調整門檻。獨立執行 `webrelay bench --json` 的 12 項限值全部通過，一般／輪詢／新分頁下載 5 份分別為 4.0／4.2／4.3 秒，收集 2,000 列 87 毫秒。Windows、Edge、SAP GUI 與實際業務網站未驗證。

## 0.5.0 規格修訂（2026-12-20，Claude）

PR #24–#28 驗收後，依負責人補充的情境改了 `docs/specs/0.5.0.md`：§0 七種情境、§1.0 前置操作與每筆的操作步驟、§1.0.1 不限層數的清單與不一定出現的步驟、§1.6 找不到的值、§3 卡片放進對話、§5 第 12–19 點、A18–A38。背景見 `docs/user-journeys.md` 第 2.1 節。PR 順序新增 5b（操作步驟）、5c（多層清單）與 5d（對話＋卡片，停下來給負責人看截圖）。資料模型和執行器從 5b 起就要寫成遞迴的，不要先做單層再改。先修完各 PR 的驗收留言再開始 5b。

#27 驗收修正：plan.jsonl 保存原選取結果，依辨認欄續跑與重跑。登入期間保留明細頁；補回日期、序號、缺值、換頁逾時決策、上限警告與失敗狀態，未勾選時拒絕 ask。規則、輸出、執行器及 Chromium 驅動測試 63 項通過，含反向九份下載和停止。停止監看使用鎖定版 Playwright 的內部事件迴圈，升級須重驗。Windows 待驗。

#26 驗收修正：重新查找及核對辨認欄，分頁須內容變更且穩定 300ms，逾時交給執行器；登入檢查看明細分頁。Chromium 驗證正反序九份內容、虛擬清單、慢換頁與登入，連同資料夾及頁碼測試 36 項通過。

#25 驗收修正：摘要與詳情提供 has_draft，匯入先檢查 Windows 路徑再由暫存目錄改名。流程與 API 測試 36 項通過，Windows 待實測。

## 0.4.0 修復 #21、#22

- #21 同次執行依起點主機與路徑記住仍顯示密碼欄位的確認結果。找不到目標時仍檢查登入，繼續後重試原步驟一次。
- #22 彈窗關閉後沿用原本的搜尋期限，檢查同次點擊的其他分頁與原頁。沒有可用分頁時仍提示瀏覽器已關閉。驗收時補上：在彈窗裡點擊、稍後才開的第二層分頁也要找得到（較新的點擊優先）。
- 回歸測試在 `tests/test_web_driver_browser.py`。Windows 實機待驗，見 `docs/windows-test-checklist.md` 的登入與多分頁項目。

## 1. 專案在做什麼

WebRelay 是一條貼在 SAP 或網頁旁邊的引導（桌面側邊欄＋覆蓋對話，pywebview，視覺用 Stageshow），用有腳本的對話建立並執行「進入頁面、填條件、執行、下載、複製到 Excel、檢查」的流程，出錯時人機協作修復。架構是 python-euc-app（run.bat、Flask 本機服務只綁 127.0.0.1、資料只寫 workspace/）。

## 2. 先讀這些（依序）

先讀根目錄的 `AGENTS.md`（專案規則、架構、前端設計語言），再依序讀：

1. `docs/adr/0002-loops-editing-playground.md`：本輪的決定
2. `docs/spec.md` 第 12 節：**本輪規格**（優先於前面各節）
3. `docs/contracts.md`、`app/webrelay/contracts/`：各部分之間的介面
4. `docs/dev-process.md`：分支、完成的定義、不能破壞的架構規則
5. `docs/adr/0001-desktop-relay-architecture.md`、`docs/design.md`：v0.2 的架構與理由
6. Gemini 對 PR #11 的審查：`https://github.com/fred0620/webrelay/pull/11`（第一則留言）

## 3. 分支

| 分支 | 狀態 |
|---|---|
| `main` | **v0.3.0**，PR #11、#12 都已合併。新工作從這裡開 `feat/<簡述>` 或 `fix/<簡述>` |
| `feat/desktop-relay`、`feat/relay-v0.3`、`part/*`、`fix/review-1` | 已併入 `main`，不再使用 |

v0.3 的工作清單（下一節）已全部完成，留作紀錄。

## 4. 本輪工作清單與進度

狀態：⬜ 未開始、🟨 進行中、✅ 完成（附 commit）

| # | 工作 | 狀態 | 備註／commit |
|---|---|---|---|
| 0 | ADR-0002、spec 第 12 節、合約新增欄位與驅動方法、fake 新方法 | ✅ | 規格 commit 在 feat/relay-v0.3 第一個 commit |
| 1 | Gemini 修正（spec 12.5，16 項＋P3） | ✅ | 16 項＋P3 全數完成（含 #13 整串正規與千分位數字、#14 done 各列結果、#15 loop 列隱藏重跑鈕），`tests/test_gemini_fixes.py` 與 UI 測試通過 |
| 2 | 驅動新方法：start_watch／stop_watch（網頁攔截點擊）、similar、back、page_signature、table_slot、scroll_table（網頁＋SAP） | ✅ | SAP：`sap.py`＋`tests/test_sap_driver_v03.py`（假 COM）；網頁：`web.py`＋`tests/test_web_driver_browser.py`（真 Chrome 測試 21 通過，含 iframe 攔截、similar、back/page_signature、table_slot/scroll_table） |
| 3 | 引擎：指元素攔截＋試做、SAP 截圖確認、兩種迴圈（rows／elements）、回起點頁、勾選項目、表格逐列、重跑規則、進階設定 args、「重新指定」入口 | ✅ | `engine/`＋`model/` 全部完成，`tests/test_engine_v03.py`、`test_engine_build.py`、`test_engine_run.py`、`test_model_*.py` 全數通過 |
| 4 | 測試場 `app/webrelay/playground/`（10 個情境＋?v=2）、`/demo/` 掛載、`.github/workflows/pages.yml`、示範流程 | ✅ | 10 個靜態情境頁（均支援 `?v=2`）＋`/demo/` 掛載＋`pages.yml`＋`scripts/make_playground_files.py`＋`app/examples/workspace/` 三份示範流程（`demo-orders`、`demo-pdf-list`、`demo-keyin-table`）與完整字典完成 |
| 5 | 前端：可編輯流程圖、變數面板、執行時勾選項目、SAP 截圖確認框、done 每列結果 | ✅ | Milestone C.1（`36bbb1b`）：前端程式與 `scripts/dev_mock.py` 全數完成，`tests/test_dev_mock.py`＋`tests/ui/test_frontend.py` 26 通過 |
| 6 | 整合：`PUT /api/flows/<id>`、Hub 修正、UserError | ✅ | `server.py` 已加入 `PUT /api/flows/<id>`（驗證回 400 `problems`）、`POST /api/session` `step` 參數、`GET /api/runs/<id>` 建立截圖開放；`tests/test_api.py` 通過 |
| 7 | 端對端測試改在測試場跑（情境 1、2、9、10＋改版修復） | ✅ | Milestone C.2（`18f8b0a`）：修補 `WebDriver.locate` 支援非互動文字節點定位；`tests/test_e2e_backend.py`（情境 1、2＋`?v=2` 修復、9、10）與 `tests/ui/test_e2e_ui.py`（含編輯器儲存／紅框驗證）全數通過 |
| 8 | 文件：使用手冊、README、CHANGELOG 0.3.0、版本號、手冊重建；公司版 `company-ci.md`（不進 repo） | ✅ | Milestone C.3（`3fd9d3e`）：升版 `0.3.0`（`app/pyproject.toml`＋`uv.lock`）、更新 `CHANGELOG.md`、`README.md`、`docs/user-guide.md`、重建 `app/*.html`、`scripts/build_release.py` 打包檢查通過；`company-ci.md` 已獨立產出不進公開 repo |
| 9 | 驗收：另一個沒參與開發的 agent 對照 spec 檢查 | ✅ | 由獨立研究 subagent 對照 `docs/spec.md` 第 12 節、contracts、架構邊界與資安清單審查；修正 2 項 Critical（重跑／迴圈修復例外保護與狀態恢復）、2 項 Major（`runs/_point` 遮蔽最新執行截圖、`@item` 顯示文字）與 5 項 Minor 並補齊迴歸測試，複審 **PASS** |

## 5. 怎麼跑

```bash
uv sync --project app --group ui
uv run --project app --group ui python scripts/check.py        # 開發中：只跑改動會影響的
uv run --project app --group ui python scripts/check.py --all  # 全部測試（需要 Chrome 或 Edge）
python scripts/dev_mock.py                               # 只改前端時用假資料
bash run.sh                                              # 用使用者的方式啟動
uv run --project app python scripts/build_release.py     # 打包
```

## 6. 規則（摘要）

- 合約只能新增，不改既有欄位的意思。
- 引擎只用 contracts，不 import playwright、win32com、webview；驅動不知道流程；前端只用 HTTP API 與 SSE。
- 給人看的字用正體中文白話；日誌只記代號與數量；錯誤訊息不含輸入值。
- 前端不載外部資源、不用 inline script。
- 雙 repo（python-euc-app）：公司資訊不進 GitHub；公司版 CI 與 GitLab Pages 只寫在公司 repo 的 `.gitlab-ci.yml` 與 `docs/company-ci.md`。
- 跟負責人溝通一律用正體中文。

## 7. 負責人要在 Windows／SAP 上確認的事

見 `docs/windows-test-checklist.md`、`docs/sap-test-checklist.md`。

## 8. 最新狀況

- 2026-12-17：規格完成，開發 agent 開始做第 1–8 項。
- 2026-12-17：第 1 項後端修正完成並 commit；下一步第 2 項（驅動新方法）。
- 2026-12-17 19:55（Claude 用量到上限，停止開發，交給下一位）：
  - **已 commit**：第 0 項、第 1 項後端部分（d80098b）、第 2 項的驅動程式碼（本次 commit，標「進行中」）。
  - **快速測試**：`tests/test_sap_driver.py tests/test_sap_driver_v03.py tests/test_web_driver_logic.py tests/test_gemini_fixes.py` 共 133 通過。**完整測試還沒跑**；網頁驅動的新方法沒有真瀏覽器測試，可能有錯。
  - **建議接手順序**：
    1. 跑 `uv run --project app --group ui pytest tests -q`，修好失敗的。
    2. 做第 4 項測試場（ADR-0002 第 5 節 10 個情境），因為網頁驅動與端對端測試都靠它。
    3. 補第 2 項網頁驅動的真瀏覽器測試。
    4. 第 3 項引擎（spec 12.1–12.3，最大的一塊）。
    5. 第 6 項整合（`PUT /api/flows/<id>`）。
    6. 第 5 項前端（可編輯流程圖等）。
    7. 第 7 項端對端。
    8. 第 8 項文件。
    9. 第 9 項另請一個 AI 驗收。
  - Gemini 項目中還沒做的：P0-4（重跑規則，跟第 3 項）、P1-6（錄製漏事件，驅動已改成 start_watch 佇列，引擎還沒改用）、P1-7（攔截點擊，跟第 3 項）、#13 前端整串比對、#14 done 每列結果、#15 loop 列重跑按鈕（跟第 5 項）。
  - 公司版 `company-ci.md` 還沒寫（不要放進 repo，寫好交給負責人）。
- 2026-12-17（Milestone A，`f9e089c`）：完成靜態測試場 10 個情境（含 `?v=2`、預產檔案、`pages.yml`、`/demo/` 掛載與 iframe CSP）、修補 `WebDriver.table_slot`/`scroll_table` `_locate_any()` 並補齊 21 項真 Chrome 瀏覽器測試；全套測試 `513 passed, 1 skipped`、`ui_check.py --force` `15 passed`。
- 2026-12-17（Milestone B，`7d33f2d`）：完成第 3、6 項與第 1 項引擎修正（Model `validate_problems`/元素迴圈/@item/TableFill/args 驗證、Engine 兩種起點迴圈/攔截試做/SAP 截圖確認/回起點/表格逐列/重跑規則 P0-4/進階設定/單步重新指定、Server `PUT /api/flows/<id>` 與 `step` 入口）；全套測試 `529 passed, 1 skipped`、`ui_check.py --force` `15 passed`。
- 2026-12-17（Milestone C.1，`36bbb1b`）：完成第 1、5 項（前端可編輯流程圖 `editor.js`、變數面板與改名同步、進階設定 args、單步「重新指定」入口、元素迴圈項目勾選、SAP 截圖確認紅框與大圖放大、`done` 每列執行結果 #14、`loop` 列隱藏重跑鈕 #15、整串正規與千分位數字驗證 #13，及 `scripts/dev_mock.py` 對應更新）；`pytest tests/test_dev_mock.py tests/ui/test_frontend.py -q` **26 passed**。
- 2026-12-17（Milestone C.2，`18f8b0a`）：完成第 4 項收尾與第 7 項（修補 `WebDriver.locate` 依 `id`/`css` 定位純文字節點，更新 `app/examples/workspace/` 示範流程與字典並補齊 `demo-pdf-list`、`demo-keyin-table`，完成 `tests/test_e2e_backend.py` 情境 1／2／`?v=2` 修復／9／10 與 `tests/ui/test_e2e_ui.py` 真伺服器流程圖編輯器測試）；全套測試 **542 passed, 1 skipped**、`scripts/ui_check.py --force` **21 passed**。
- 2026-12-17（Milestone C.3，`3fd9d3e`）：完成第 8 項（`app/pyproject.toml`＋`uv.lock` 升版 `0.3.0`、`CHANGELOG.md`、`README.md`、`docs/user-guide.md`、`scripts/build_manual.py` 重建 `app/*.html`、`scripts/build_release.py` ZIP 驗證 133 檔無誤，並於對話產出區獨立交付公司版 `company-ci.md`）；`uv lock --check` 與 `tests/test_paths.py` 通過。
- 2026-12-17（Milestone C.4／v0.3.0 結案）：完成第 9 項獨立驗收與修補（`engine/run.py` `_safe_reset`/`_replay_range` 全面防護 replay/rescan 例外、`elements` 迴圈初始掃描與項目間修復狀態機與選項補齊、`_ask_repair_question` 與 `actions.find` `@item` 轉譯為「目前這一個項目」、`server.py` `run_screenshot` 排除 `_point` 遮蔽並替 `PUT /api/flows/<id>` 加上執行中 409 防護、`session.py` `RERUN_TO` 顯示人類可讀步驟、`editor.js` `flowSystem` 落回、`paste.py`/`util.py` 全形逗號與有限數字檢查，並補齊迴歸測試）。複審 **PASS**（0 Critical、0 Major）；全套測試 **546 passed, 1 skipped**（Windows 換版 PowerShell 測試於 Linux 環境略過）、`scripts/ui_check.py --force` **21 passed**、`uv lock --check` 與 `scripts/build_release.py` 驗證通過，準備開 PR `feat/relay-v0.3` → `feat/desktop-relay`。
- 2026-12-19：v0.3.0 已在 `main`（PR #11、#12 已合併）。新增 `AGENTS.md`（專案規則、python-euc-app 架構、Stageshow 設計語言）與 `CLAUDE.md`（只引用 `AGENTS.md`）。在 `main` 重跑全部測試：546 通過、1 略過（Windows 換版測試）。補上先前漏掉的通用版 `.gitlab-ci.yml`（取自 data-processor-receipe）；test 與 package 的指令用 uv 0.13.6 在乾淨的 clone、沒有瀏覽器的環境跑過（494 通過、53 略過，離線套件打包成功），**還沒在真的 GitLab runner 與 `UV_IMAGE` 映像檔裡跑過**，`release` job 也沒測。**待處理**：第一次推到公司 GitLab 時確認 pipeline；Windows 與 SAP 的手動測試清單見第 7 節。
- 2026-12-19：完成 `docs/user-journeys.md`（使用情境）與 `docs/specs/`（0.3.1 到 0.8.0 每一版的規格，英文）。這次只有文件，沒有改程式。**下一步**：Antigravity 從 `docs/specs/0.3.1.md` 的 PR 1（`fix/slow-waits`）開始，一次只做一個版本。
- 2026-12-19（v0.3.1 PR 1，`fix/slow-waits`）：完成 `docs/specs/0.3.1.md` §2.1–2.4 與 3 個測試場頁面（`11-polling.html`、`12-long.html`、`13-newtab-list.html`，均支援 `?v=2`）：
  - `contracts/driver.py`＋`docs/contracts.md` §1.2 新增 `close_popup() -> bool`，並更新 `wait_ready()` 說明；`FakeDriver`、`SapDriver` 已同步實作。
  - `drivers/web.py`／`_web_scan.js`／`_web_logic.py`／`_web_record.js`：移除全部 `networkidle`（改 `domcontentloaded`＋DOM 無增刪節點 300 ms、上限 2 秒）；三層定位 `locate()`（id／data-testid → css → 完整掃描，加上 `verify_hit()` 與 `role`/`type` 檢查防誤點被搶走的 id/css，等待改用每框一個 `MutationObserver`＋250 ms debounce，最多 3 次完整掃描）；`similar()` 單次掃描、只算視窗內幾何、批次寫入 ref、`cssPathFast` 快取與 `asJson`（`JSON.stringify`）減少 Playwright IPC 序列化；延遲注入錄製腳本、`HIGHLIGHT_JS`/`RECT_JS`/`CLICK_POINT_JS`（含 `behavior: "instant"`）、`MUT_WAIT_JS`/`MUT_STOP_JS`；追蹤點擊開啟的新分頁並實作 `close_popup()`（非點擊動作清除 `_click_opener`）。
  - `engine/run.py`（`_return_to_anchor` 與元素迴圈結束後）與 `engine/build.py`（`_end_loop`）先嘗試 `close_popup()`。
  - 獨立審查（`research` subagent）發現的問題已修補（`CLICK_POINT_JS` instant scroll、`_fast_locate` `role`/`type` 檢查與跳過多餘 CSS 查詢、`_click_opener` 在 `input`/`key`/`download`/`scroll_table` 清除、`close_popup` 確認分頁已關、`similarOf` 離屏改用 `checkVisibility` 與溢位判斷、補齊 `build.py` `close_popup`／stolen `css`／持續變動缺項／smooth scroll 遮罩測試）。
  - 實測（Linux headless Chrome）：一般 `demo-pdf-list` 5 筆暖啟動 4.73 s（含冷啟動 5.44 s）、輪詢 `11-polling.html` 暖啟動 4.41 s（冷啟動 5.16 s，原 223 s）、新分頁 `13-newtab-list.html` 1 個 context／0 次 reset／殘留 1 分頁（5.55 s 暖／6.27 s 冷）、`locate` by id（2,000 列中位數）5.7 ms（0 次完整掃描）、`similar()`（2,000 列）226.7 ms、缺項 10 s 逾時 2 次完整掃描／瀏覽器 CPU 7.2%、輪詢頁 `wait_ready()` 337 ms、輪詢頁建立流程開起點頁 1.35 s。
  - 驗證：`uv run --project app --group ui pytest tests -q` **565 passed, 1 skipped**（Windows PowerShell 換版測試於 Linux 略過）；`scripts/ui_check.py --force` **21 passed**；`scripts/build_release.py` 打包正常；`rg -n "networkidle" app/` 為空。**未驗證**：Windows、Edge、SAP GUI、真實網站、WebView2 記憶體。**下一步**：待負責人合併 PR 1 後，開 `chore/bench` 做 v0.3.1 PR 2（§2.5 timing 日誌、§2.6 `bench.py`、升版 `0.3.1`、`CHANGELOG.md`）。
- 2026-12-19（v0.3.1 PR #15 驗收修正，`fix/slow-waits`）：完成 Claude 驗收提出的 3 項必修與 3 項應修：
  1. **必修 #1（文字會變的元素找不到）**：`_web_logic.py` 新增 `fallback_accept()` 與 `match_cues()` 最後一層（核對沒過的 id／css：非按鈕／連結／欄位看 tag 相同、按鈕／連結看 tag＋role 相同且去掉數字後文字相同、輸入欄位 label 不同即拒絕）；另擋下第 3 層在有 `label` 但無 `text` 時以裸 `role` 誤配被搶走的欄位／按鈕；`_fast_locate()` 對未通過驗證的命中也進完整掃描。同步更新 `docs/specs/0.3.1.md` §2.2 與驗收 #7。
  2. **必修 #2（`locate()` 白等到逾時）**：`_web_scan.js` 與 `web.py` `MUT_INSTALL_JS` 補上 500 ms 最長等待（max-wait）、監看 `characterData` 與全部屬性（略過 `data-webrelay-*`）；首次嘗試前先裝 observer、裝好即試、每個 tick 都重試便宜的 id／css；完整掃描改為頻率限制 `max(250 ms, 10 × 上次全掃耗時)` 且逾時前必再掃一次，取代固定 3 次上限；同步更新 `docs/specs/0.3.1.md` §2.2 與驗收 #5（只看瀏覽器 CPU < 15%）。
  3. **必修 #3（折行連結／移動中按鈕）**：`CLICK_POINT_JS` 改用 `getClientRects()` 第一個夠大矩形中心、只接受 `hit === el || el.contains(hit)`，並在連續兩個 `requestAnimationFrame`（200 ms 安全逾時）間位置有變動時退回 Playwright `click()`。
  4. **應修 #4（錄製漏換頁後第一下）**：`_web_record.js` 改為只有 `window.__webrelayWatching === false` 才丟事件，未設定時照常回報由 Python `_watching` 過濾。
  5. **應修 #5（內層捲動容器高亮）**：`HIGHLIGHT_JS` 直接呼叫 `scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" })`。
  6. **應修 #6（一次點擊開多分頁）**：`_popup_openers` 改記 `(opener, _click_seq)`，`_on_page` 不再於第一個分頁後清掉 `_click_opener`，`close_popup()` 一併關閉同一次點擊開啟的所有分頁並切回原分頁。同步更新 `contracts/driver.py` 與 `docs/contracts.md` §1.2。
  - 新增 6 個真瀏覽器迴歸測試（先在 `51313f5` 確認 6 個皆失敗，修正後全過）與 `fallback_accept` 單元測試（含圖示／aria-label 按鈕）。
  - 重測（Linux headless Chrome）：#1 一般頁 5 筆暖啟動 4.74／4.79／4.73 s（冷啟動 5.50／5.55／5.43 s）、#2 輪詢頁 暖啟動 4.78／4.65／4.65 s（冷啟動 5.52／5.38／5.34 s）、#3 新分頁 1 context／0 reset／殘留 1 分頁（5.88 s 暖／6.59 s 冷）、#4 `locate` by id（2,000 列中位數）12.5 ms（0 次全掃）、#5 缺項 10 s 靜態 2 次全掃／瀏覽器 CPU 6.9%（持續 400 ms DOM 變動 4 次全掃／14.9%）、`similar()` 2,000 列 134.0 ms。
  - 驗證：`uv run --project app --group ui pytest tests -q` **572 passed, 1 skipped**；`scripts/ui_check.py --force` **21 passed**；`scripts/build_release.py` 打包正常；`rg -n "networkidle" app/` 為空。**未驗證**：Windows、Edge、SAP GUI、真實網站、WebView2 記憶體。

- 2026-12-19（v0.3.1 PR 2，`chore/bench`，Claude 開發，因為 Antigravity 用量到上限）：PR #15 已合併。完成 `docs/specs/0.3.1.md` §2.5–2.6 與 0.3.1 收尾：
  - `engine/timing.py`：`TimedDriver` 包住驅動計時，session 結束寫一行 `timing …`（次數/毫秒）。除了規格的六類，另加 `open`、`show` 與 `other_ms`，加總才對得上總時間。格式說明在 `docs/maintain.md` 第 5 節。
  - `bench.py`：`run.bat bench [--json]`。流程與下載放暫存資料夾，不寫使用者的資料與 `app.log`。有超過上限時結束碼是 1。
  - 新增套件 `psutil`（BSD-3，只有 bench 用），Windows 離線套件已能打包。`uv.lock` 用 uv 0.13.6 更新；較舊的 uv 會把 lock 的 revision 改小，不要用。
  - 刪掉 `_web_scan.js` 沒有人呼叫的模式：`mut_install`、`mut_wait`、`mut_stop`、`highlight`、`intercept`、`rect`。
  - `docs/specs/0.5.0.md` §5 第 11 點與驗收 A16b：按搜尋後網頁不換頁、表格晚一點才更新時，會讀到舊資料。0.3 就有這個問題，留到 0.5.0 處理。
  - **沒有驗證**：Windows、Edge、SAP、真實網站。**下一步**：另一個 agent 驗收、負責人合併並發布 0.3.1，照 `docs/windows-test-checklist.md` 第 11 節在公司電腦測。0.4.0 開始前需要負責人回報 `RemoteDebuggingAllowed`。

## 2026-12-19　v0.4.0 PR 1 本機開發

- 負責人指定先本機開發。依 GitHub main 05c31e0 的檔案建立本機基準。feat/browser-host 已實作常駐工作執行緒、專用設定檔、分頁重設、手動關閉後重開和離開時收尾，見 ADR-0003。尚未推送或發布。
- 獨立檢查跑過 30 項引擎與組裝測試。依回饋處理初始空白頁、noopener 連結、bench 結束時關閉引擎。新增 tests/test_browser_host.py，更新 reset 整合測試。
- 本機 Python 3.12、Playwright 1.65.2。排除 UI、真瀏覽器測試檔及後端端對端測試檔後，514 項通過、2 項跳過、2 項排除。排除項為真實重啟與 bench 錯誤訊息。後者因沙箱禁止監聽本機埠而失敗，模擬 make_server 後單測通過。Chrome 與 Chromium 均未能在沙箱內啟動。
- 待驗收：完整測試、benchmark、雙流程共用瀏覽器、登入重啟、縮放、網站權限、UI 異常退出與殘留程序。公司電腦 RemoteDebuggingAllowed、Windows、Edge、SSO 尚未確認。接續工作見 docs/specs/0.4.0.md §8 PR 2–4。

## v0.4.0 PR 2

判別點擊結果、登入後重試原定位、略過網頁與 SAP 密碼欄位。真實瀏覽器及公司環境待驗收。

## v0.4.0 PR 3

加入瀏覽器設定與分頁選擇，限制既有瀏覽器操作範圍。真實瀏覽器及公司環境待驗收。

## v0.4.0 PR 4

加入限定網站的本機登入匯入、更新使用手冊、Windows 驗收清單與版本 0.4.0。真實瀏覽器及公司環境待驗收。
### 驗收修正 #17

清除專用視窗啟動時還原的分頁，改以 BrowserHost 計時並保留五秒門檻。真實 Chrome 結果見 PR 留言。

### 驗收修正 #18

限制登入提示與無事件等待、重新列舉同組分頁，更新規格 §3–4 和 500 ms 速度測試。真實 Chrome 結果見 PR 留言。

### 驗收修正 #19

保留換頁首擊，補瀏覽器假服務、無 host 回應與兩種寬度的畫面測試。真實 Chrome 結果見 PR 留言。

### 驗收修正 #20

保留來源的 Cookie 網域範圍，依去點後的網站名稱預覽與勾選。子網域轉址不再誤報，網路檢查失敗另列為無法確認。選擇檔案改用可鍵盤操作的中文按鈕。四支分支已依序同步，仍須按 #17 → #18 → #19 → #20 驗收，未合併。

本機 macOS，Python 3.12、Playwright 1.65.2，指定已安裝的 Google Chrome。六項必修都有先失敗的回歸測試。六個相關測試檔排除實機重啟後 43 項通過。完整 pytest tests 結果為 541 通過、2 失敗、1 設定錯誤、77 跳過。Chrome 啟動收到 SIGABRT，專用視窗重啟測試失敗。沙箱拒絕綁定 127.0.0.1，造成速度測試錯誤訊息測試失敗與示範站台 fixture 錯誤。跳過項涵蓋無法啟動或偵測瀏覽器的測試與 Windows 換版測試。

ui_check.py --force 整組跳過，即使開啟 UI_SCREENS=1 也沒有新截圖。bench 在建立本機伺服器時被拒絕，沒有計時結果。請在能啟動 Chrome 和監聽本機埠的環境用鎖定版 Playwright 1.66.0 重跑全部測試，檢視 400 和 720 px 的設定、清除確認、分頁選擇截圖，以及不換頁點擊 500 ms 和五份 PDF 五秒門檻。

## 2026-12-19　v0.5.0 堆疊開發（PR 1–5，停在 PR 5 截圖確認）

### PR 1 `feat/rules`
- 新增 `pyyaml`（MIT）與 `regex`（Apache-2.0），並確認 `uv.lock` 含 Windows `win_amd64` wheel；同步更新 `app/webrelay/__main__.py` 的 `REQUIRED`。
- 先更新 `docs/contracts.md`，再新增 `app/webrelay/contracts/batch.py` 並在 `contracts/messages.py` 新增 `progress`、`items` SSE 事件。
- 新增純函式規則層 `app/webrelay/rules/`（無檔案 I/O、無瀏覽器／Flask／openpyxl 依賴）：安全 YAML 載入與行號追蹤（擋 anchor/alias/tag/重複鍵/>200 KB）、完整驗證一次回報所有問題（含 typo 建議）、西元／民國日期與歧義格式判斷、三值邏輯條件與篩選順序、清理步驟與型別轉換（`00123` 保留文字）、變數與安全 URL 樣板展開、`regex` 500 字元與 1 秒逾時保護。
- 新增 `app/flow-spec.md`（含 3 個通過驗證的完整範例），加入 `paths.FLOW_SPEC` 與 `scripts/build_release.py` 發布白名單。
- 測試：`tests/test_rules.py` 涵蓋 A11、A12、範例驗證與資安邊界；`doctor` 與 `build_release.py` 確認通過。未升版號、未改 `CHANGELOG.md`（留到 PR 7）。未驗證：Windows、Edge、SAP、真實網站。

### PR 2 `feat/flow-folders`
- `app/webrelay/paths.py` 新增 `STATE`、`TRASH`，並在 `prepare()` 建立 `STATE`。
- 修正 `BrowserHost.save()`：寫入 `settings.json` 時保留 `known_flows` 等既有欄位，不再整份覆寫。
- 新增 `app/webrelay/model/folders.py`：`FlowFolderStore`（分組兩層、`id` 快取掃描 500 個流程 < 300 ms、壞檔列 `這個流程檔有問題`、草稿 `draft.yaml`、`previous/` 留 10 份、複製資料夾自動重配 `id`、刪除移至 `workspace/trash/` 不動 `output/`、分享預覽與 ZIP 只含 `flow.yaml`＋`files/`、匯入拒絕路徑越界／symlink／>200 檔／>100 MB）與 `HistoryStore`（SHA-256 鍵雜湊、超過 10 萬行壓縮）。
- `app/webrelay/wiring.py`、`server.py` 接上資料夾流程與全部 v0.5.0 API（`/api/flows` 含 `kind`、`/api/flows2/*`、`/api/flows/check`、`/api/preview`、`/api/flows2/<id>/share`、`/api/flows2/import`、`/api/flows2/<id>/history/clear`、`/api/runs/<id>/items`）。
- 測試：`tests/test_flow_folders.py`＋`test_api.py`＋`test_browser_host.py`＋`test_paths.py`＋`test_release.py` **38 passed, 1 skipped**；`build_release.py` 正常。未驗證：Windows、Edge、SAP、真實網站。

### PR 3 `feat/collect`
- 新增 `app/webrelay/drivers/_web_collect.js` 與 `app/webrelay/drivers/web_collect.py`：實作 `BatchDriver`（單次 evaluate 收集最多 500 筆、1/2 個範例推論清單且 2 個優先、短穩定選擇器不含列層 `:nth-of-type`、略過表頭／小計／合計／隱藏列、分離巢狀表格、`rowspan` 向下補齊、>=80% 日期／數字自動推論並保留 `00123` 文字、同／跨網域 iframe、open shadow root 與 closed shadow root 中文提示、`more.next` 換頁、`more.scroll` 捲動／虛擬清單去重、共用明細分頁、Cookie 直接下載＋HTML 偵測、`wait_list_change` AJAX 指紋等待）。
- 新增 7 個測試場情境（`14-lazy`、`15-virtual`、`16-login-list`、`17-code-page`、`18-expiring-list`、`19-rowspan-totals`、`20-ajax-search`）並於 `demo/__init__.py` 加入本機測試用 `/demo/api/flaky-429/<item_id>`。
- `app/webrelay/bench.py` 新增 `collect_2000_ms`（上限 300 ms）。
- 實測（Linux headless Chrome）：一般 5 份 PDF **4.6 s**、輪詢 **4.6 s**、新分頁 **4.9 s**（殘留 1 分頁）、`locate` **10 ms**、`similar` **118 ms**、`collect_2000_ms` **205 ms**（上限 300 ms）、等待時 CPU **1.6%**、缺項瀏覽器 CPU **6.5%**、記憶體 **216 MB**——全部在上限內。
- 測試：`tests/test_web_collect.py` 全數通過（含 A3 分頁／延遲／1,000 筆虛擬清單、A16b AJAX 搜尋等待、iframe 與 Shadow DOM、429 端點）。未驗證：Windows、Edge、SAP GUI、真實網站。

### PR 4 `feat/batch-run`
- 新增 `app/webrelay/outputs/batch.py`：Level 0 純表格（強制文字 `@` 防公式注入與保留 `00123`）、Level 1 樣板表格（複製後寫入、標題列正規比對、未對應欄提示、複製第 2 列樣式、直接檢查 ZIP 成員拒絕巨集／圖表／圖片／樞紐分析表／標題列下已有資料，不需 Pillow）與 `結果.xlsx`（空白異常原本值顯示 `（空白）`）。
- 新增 `app/webrelay/engine/batch_run.py`（嚴格驅動無關：無 Playwright／drivers／openpyxl／Flask／webview 依賴）：逐筆執行、`items.jsonl` 逐筆 flush＋fsync、續跑（A13，清除 `.tmp-*`）、只重跑失敗（A4）、原子暫存下載與 HTML 檢查、429／503 `Retry-After`（上限 300 s）與 5／15／45 s 退避、登入過期暫停續跑同一筆（A7）、連續失敗停止（A5）、0 列改版提示與更新流程（A8）、AJAX 不換頁等待記 `內容沒有變`（A16b）、Stop < 1 s、試做歷史 `commit_trial_history()`（存檔後才寫入）、SSE `progress` 每秒最多 5 次節流。
- 同步修補 `drivers/web_collect.py`（`open_url()` 與 `wait_for_login()` 沿用原分頁避免清掉 `sessionStorage`）、`playground/js/13-newtab-list.js` 支援 `?count=20`（上限 50，保留預設 5 筆行為），並於 `contracts/fake.py` 加入 `FakeBatchDriver`。
- 測試：`tests/test_batch_outputs.py`＋`tests/test_batch_run.py` **11 passed in 19.44s**；`build_release.py` 與 `networkidle` 檢查通過。未驗證：Windows、Edge、SAP GUI、真實網站。




