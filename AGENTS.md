# WebRelay：給 AI agent 的專案規則

WebRelay 是貼在 SAP 或網頁旁邊的**引導**：用有腳本的對話建立並執行「進入頁面、填條件、執行、下載、複製到 Excel、檢查」的流程，出錯時人機協作修復。使用者是不寫程式的同事，用 Windows、SAP GUI（桌面版）、Edge／Chrome、Excel。

跟負責人溝通、寫介面文字與使用手冊一律用正體中文。給開發 agent 看的規格（`docs/specs/`）用英文，以精準為主。回報時先說現在到哪裡，再說需要負責人做什麼。

**規則只改這一份。** `CLAUDE.md` 只有一行 `@AGENTS.md`，會自動讀到這裡的內容；不要在 `CLAUDE.md` 或其他工具的規則檔另外寫規則，兩份才不會不一致。規則改變時，`docs/` 裡講到同一件事的段落也一起更新。

## 1. 先讀哪一份

| 要做的事 | 先讀 |
|---|---|
| 接手未完成的工作 | `docs/handoff.md` |
| 開發 0.3.1 以後的版本 | `docs/specs/README.md`，再讀那一版的規格（英文）；背景看 `docs/user-journeys.md`。都**優先於 `docs/spec.md`** |
| 改功能或對話流程 | `docs/spec.md`，**第 12 節優先於前面各節** |
| 改跨部分的資料結構、API、SSE 事件 | `docs/contracts.md` |
| 想改變既有做法 | `docs/design.md`、`docs/adr/`（0002 優先於 0001） |
| 改畫面 | 本檔第 4 節，再看 `app/webrelay/web/vendor/stageshow/notes/<元件>.md` |
| 發布、升級套件 | `docs/maintain.md`、`docs/security-checklist.md` |
| 動到視窗、Excel COM、SAP | `docs/windows-test-checklist.md`、`docs/sap-test-checklist.md` |

`docs/dev-process.md` 的多 agent 分工與 `part/*` 分支是 v0.2 的做法，已經結束；「完成的定義」仍適用。現在的開發方式以本檔第 6 節為準。

## 2. 產品底線

做任何功能前先對照。和這裡衝突的需求，先問負責人。

- **整個 app 就是一條引導。** 側邊欄和覆蓋對話是同一條對話的兩種外觀，可隨時切換。新功能放進側邊欄的分頁或對話裡，不另開主視窗。PR #1 就是因為做成獨立主視窗、假畫面而被退回。
- **會改資料的最後一步預設由人按。** 存檔、過帳（`saves_data`）高亮並停下來等人。下一版起，使用者可以在單次執行中授權整批自動送出，條件見 `docs/user-journeys.md` 第 5 節；在那之前一律由人按。
- **資料不離開電腦，離線也能用。** 工具只連使用者在流程裡指定的系統。對話是有腳本的問答，不接 LLM。
- **介面一定會改版。** 出錯時請使用者重新指一次，確認後才更新。0.5.0 起的新流程把線索存在流程檔裡，不用元素字典；字典與送審只給 0.3 的流程用，0.8.0 移除。
- **整個流程視為原子。** 出錯時重開到乾淨狀態，依序重跑，已完成的列或項目不重做。
- **對話只問最常用的選項**，細節放流程圖節點的「進階設定」。

## 3. 架構（python-euc-app）

業務端自己開發、同事在自己電腦上用的工具：解壓後雙擊 `run.bat` 就能用，不用裝 Python。有 `python-euc-app` skill 時先載入它；沒有的話，下面就是必守的部分，原因寫在 `docs/design.md`。

### 資料夾

```text
run.bat / run.sh   入口
app/               程式，換版時整包換掉
workspace/         使用者資料，換版不動
runtime/           uv、Python、套件，可刪掉重建
```

- 使用者資料只寫到 `workspace/`。所有路徑只在 `app/webrelay/paths.py` 定義，其他檔案從那裡 import。
- `app/` 會整包發給所有人，裡面只放假資料。`app/examples/workspace/` 是第一次啟動時複製的起始資料。
- 改 `workspace/` 裡檔案的格式時，新版要讀得懂舊格式。
- `.gitignore` 的資料夾規則以 `/` 開頭（`/workspace/`），否則會連起始資料一起忽略。

### 啟動與發布

- 以資料夾加腳本發布，不包成 exe；由使用者下載新版 ZIP 更新，工具不連網檢查更新。
- `run.bat` 維持一行，結尾是 `& call exit /b %%errorlevel%%`。換版時會覆蓋它自己，多行會讀到一半的新內容。
- `.ps1` 存成 UTF-8 with BOM，`.bat`、`.ps1` 用 CRLF。啟動 Python 用 `python -P`。
- 發布包是白名單：新增要發布的頂層檔案或資料夾時，加進 `scripts/build_release.py`。
- 版本號只寫在 `app/pyproject.toml`。`CHANGELOG.md` 沒有這一版的段落就不能發布。
- 新增套件：`uv add --project app <套件>`，加進 `app/webrelay/__main__.py` 的 doctor 檢查，確認授權不是 GPL／AGPL，並能在 Windows 離線安裝。

### 本機服務與資安

- 只綁 `127.0.0.1`。新 API 走 `server.py` 既有的 Host／Origin 檢查、安全標頭與 CSP。
- 錯誤只回給人看的話，不含輸入值、檔名、路徑；只有 `UserError` 的訊息會傳到前端。
- 日誌只記代號與數量，不記資料內容與檔名。
- 頁面或外殼關閉後，工具要自己結束：保留 SSE 連線（`/api/session/events`、`/api/live`）與 `/api/bye`。
- 寫 Excel 時，文字儲存格去控制字元並強制文字格式，防公式注入。

### 模組邊界

各部分只透過 `app/webrelay/contracts/` 溝通：

| 部分 | 可以知道 | 不能碰 |
|---|---|---|
| `engine/` | contracts | `playwright`、`win32com`、`webview` |
| `drivers/` | 找元素、操作、讀值、報位置（螢幕實體像素） | 流程、步驟、對話 |
| `web/` | HTTP API 與 SSE | 驅動與 Python 物件 |
| `shell/` | 視窗的大小、位置、置頂、穿透、Esc | 流程與對話 |

改合約的順序：先改 `docs/contracts.md`，再改程式。**只新增，不改既有欄位的意思。**

## 4. 前端設計語言：Stageshow

所有 WebRelay 介面（側邊欄、浮動對話框、標記層）都用 Stageshow 的 `light` 主題，目標是安靜、精簡、像真的桌面 app。唯一的例外是 `playground/`：它模擬別人的內部系統，刻意保持樸素，有自己的 `css/site.css`。

Stageshow 原本是用來畫「假產品畫面」的。WebRelay 是真的在用的工具，所以**採用它的 token、元件外觀、層次與用色紀律，不採用它的展示手法**：placeholder 灰條、視窗出血、hero／satellite 構圖、游標演出的 beat 都不用在這裡。

### Token

顏色、圓角、陰影、控制項高度一律用 `--ss-*` 變數。下面是用途；數值以 `vendor/stageshow/bundle.css` 為準。

| 用途 | Token |
|---|---|
| 頁面底 → 卡片、標題列 → 浮在上面的選單 | `--ss-canvas` → `--ss-surface` → `--ss-raised` |
| 內文、標題 | `--ss-text-strong` |
| 副標、meta（對白底約 4.3:1） | `--ss-text`，只放次要資訊 |
| 欄位 placeholder | `--ss-text-faint`，不放必須讀到的字 |
| 分隔線、淡底 | `--ss-line`、`--ss-ink-1`～`--ss-ink-5` |
| 唯一亮色：主要按鈕、focus、目前元素 | `--ss-accent`（`#3b82f6`，不另設品牌色） |
| 狀態 | `--ss-success`／`--ss-danger`／`--ss-warning`；Badge 用 `-soft` 底配 `-text` 字 |
| 圓角 | `-sm` 6 按鈕、`-md` 8 欄位、`-lg` 10 卡片與列、`-window` 12 浮動視窗、`-pill` Badge |
| 陰影 | 卡片 `--ss-shadow-card`、浮動層 `--ss-shadow-float` |
| 高度 | 欄位 `--ss-control` 34px、選單列 `--ss-row` 26px、按鈕 24／28／32px |

字級：頁面標題 15px/600、內文與按鈕 13px（按鈕 500）、列表標題 12px/600、欄位標籤 11.5px/500、meta 11px。字型只用 `--ss-font`、`--ss-mono`（系統字）。會變動或要比較的數字加 `font-variant-numeric: tabular-nums`。

### 版面與層次

- 側邊欄寬 400px，展開 720px；浮動對話框等回答時 420×220，自動執行中是一條 340×44。新畫面在 400px 寬先做對，再看展開。
- 內容區內距 16px，間距沿用 `app.css` 現有的級距（4、6、8、10、12、14、16、18）。
- 白色卡片放在暖灰底上，用細線與 `--ss-shadow-card` 分層。同一組列表放在一張卡片裡，用分隔線隔開，不要每列一張卡片、也不要卡片包卡片。
- 一個畫面只有一個 `primary` 按鈕，給當下最該做的事；其他用 `secondary`（預設）或 `ghost`。
- 回答區固定在底部，永遠對應目前等回答的那一則訊息。
- 不用：漸層、紫色、sparkles、emoji、色塊裡一個字母的假 logo、裝飾插圖。

### 元件

前端沒有 build 工具，也沒有 JSX：用 `js/h.js` 的 `h()`，React 18 與 Stageshow 從 `web/vendor/` 載入。

1. 先用 `js/components/ui.js` 已包好的 `Btn`、`Badge`、`TextField`、`SelectField`、`TextArea`、`CheckBox`、`Seg`、`TabBar`、`MiniTable`、`Notice`。它們補上了鍵盤操作、focus 與 aria。
2. 沒有的，看 `vendor/stageshow/notes/`，把 Stageshow 元件包進 `ui.js` 再用。
3. Stageshow 有些元件只是畫出來的（例如 `Field` 只有打字動畫、不能輸入）。這種用真正的 HTML 控制項加上同樣的 `ss-*` class 或 token，外觀要一致。
4. 圖示只用 `components/icon.js` 的 `Icon`（24 格、1.5 線寬）。缺的在該檔用同樣規格補。

樣式加在 `css/app.css` 對應的區段。`web/vendor/` 唯讀，更新時整包換成新版 Stageshow。

### 文字

- 用同事平常說的話，說明發生什麼、接下來能做什麼：「找不到『匯出』按鈕。畫面可能改版了。」
- 介面不出現 ref、id、JSON、例外名稱。
- 按鈕寫動作（「重開並重跑到第 5 步」），不寫「確定」「提交」。
- 欄位錯誤放在造成它的欄位下面，改好就消失。

### 動態與無障礙

- 動畫只用來說明因果：游標移到下一個元素、狀態改變、Toast 出現。新增動畫時一併處理 `prefers-reduced-motion`。
- 所有操作都能用鍵盤完成，focus 看得見（2px `--ss-accent`）；只有圖示的按鈕要給 `label`。
- 狀態除了顏色，還要有文字或圖示。

### 容易踩到的坑

- Stageshow 對 `.ss-stage` 裡的原生標籤做 `all: revert`，而且元件樣式在 `@layer` 裡。原生標籤「樣式不見了」時用 class 規則補，參考 `app.css` 開頭的寫法。
- CSP 是 `script-src 'self'`：沒有 inline script，不載入 CDN、外部字型或圖片。
- 標記層在 Windows 用色鍵 `#F0F0F0` 做透明：不用這個顏色、不畫半透明的大面積或陰影，柔光用實色環。它永遠點擊穿透，只畫標記。
- 驅動給的座標是實體像素，換算：`css = (px - screen.x) / scale`。
- 前端不解讀選項 id，外觀只看 `tone`（唯一例外 `rerun_to`，見 contracts 第 4 節）。
- 改了 API 或事件時，`scripts/dev_mock.py` 要一起改。

## 5. 指令與驗證

```bash
uv sync --project app --group ui                              # 第一次
uv run --project app python scripts/dev_mock.py               # 只改前端：假資料伺服器
uv run --project app --group ui python scripts/check.py       # 開發中：只跑上次通過後改到的部分；加 --list 只看會跑哪些
uv run --project app --group ui python scripts/check.py --all # 回報完成前：全部測試（平行跑），需要 Chrome 或 Edge
uv run --project app --group ui pytest tests/test_rules.py    # 只跑一個檔案
UI_SCREENS=1 uv run --project app --group ui pytest tests/ui  # 更新 tests/ui/screens/ 的截圖
uv run --project app python scripts/build_release.py          # 試打包
bash run.sh                                                   # 用使用者的方式啟動
```

GitHub 上沒有跑測試的 CI（只有發布測試場的 `pages.yml`）；`.gitlab-ci.yml` 只在 GitLab 執行，而且映像檔沒有瀏覽器，真瀏覽器測試會略過。所以**本機的全部測試才是關卡**。

**什麼時候跑哪些**（不要每改一次就跑全部）：

- 正在改：只跑相關的那個測試檔，或 `pytest -k 名稱`。
- 改完一段：`check.py`。只改文件時它會說不用跑。
- 開 PR 前、驗收時：各跑一次 `check.py --all`。它已包含畫面測試，不用再跑 `ui_check.py`。

新增測試時：量時間或 CPU 的標 `@pytest.mark.serial`；開瀏覽器的新測試檔加進 `scripts/check.py` 的 `SLOW` 與 `RULES`；只差輸入值的案例，先看能不能在同一次開瀏覽器裡測完，不要每個值都重跑一次完整流程。

回報完成前：

- [ ] `check.py --all` 通過。`tests/release/` 的 Windows 換版測試在非 Windows 會略過，屬正常；因為找不到瀏覽器而略過的畫面測試不算通過。
- [ ] 新功能與修 bug 都有測試；畫面操作補在 `tests/ui/`，端對端用 `playground/` 的情境，改版修復用 `?v=2`。
- [ ] 改了畫面：打開截圖親眼看過側邊欄 400px、720px 與浮動對話框，並對照第 4 節。
- [ ] 改了 `docs/user-guide.md` 或 `docs/update-guide.md`：跑 `scripts/build_manual.py` 重建 HTML。
- [ ] 行為或決定改變：更新 `docs/spec.md` 或 `docs/design.md`；使用者感覺得到的改變寫進 `CHANGELOG.md`。
- [ ] 明講**沒有驗證到的**。這裡沒有 Windows 與 SAP 時，把要測的步驟加進對應清單，請負責人測，不要寫成「已確認」。

## 6. 開發方式

- 從最新的 `main` 開 `feat/<簡述>` 或 `fix/<簡述>`，開 PR 回 `main`。合併、打 `v*` 標籤與發布由負責人決定。
- **先規劃再開發**：Claude 寫規劃（`docs/`）並開發，沒參與開發的 subagent 做 code review，最後由 Antigravity 驗收。規劃沒寫到或做不到的地方，先問，不要自己改方向。
- **一個 agent 開發，另一個沒參與的 agent 驗收**（對照 spec、contracts 與本檔，並跑測試）。不要拆成多個平行開發的 agent，太耗 token。
- 方向或外觀有大改時，先用截圖或簡短說明跟負責人確認，再全部做完。
- PR 說明寫：做了什麼、怎麼測的、沒有驗證到的、要負責人做的事；改了畫面附截圖。
- 每完成一段就更新 `docs/handoff.md` 並 commit，用量到上限時下一位（例如 Antigravity）才接得上。

### 兩個 repo

核心程式只在這個 GitHub repo 改，再同步到公司 GitLab 發布。**這個 repo 是公開的**，commit 前檢查：

- 沒有公司內部網址、主機名稱、proxy、CI component 路徑、人員資料。
- 沒有真實的 SAP 畫面、截圖、匯出檔或流程；測試資料都是假的。
- `.gitlab-ci.yml` 維持通用版。公司版專屬內容（公司的 `.gitlab-ci.yml`、`docs/company-ci.md`）直接交給負責人，不 commit 到這裡。
