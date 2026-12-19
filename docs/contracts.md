# 介面合約（第 0 部分）

程式碼在 `app/webrelay/contracts/`，本文件說明怎麼用與不能改的規則。**改合約要先改這份文件，由整合者決定**；各部分不在自己的資料夾裡另外定義相同的東西。

## 1. 誰實作什麼、誰用什麼

| 合約 | 檔案 | 實作 | 使用 |
|---|---|---|---|
| 流程模型、元素字典、執行紀錄 | `contracts/model.py` | —（資料結構） | 全部 |
| `Driver` | `contracts/driver.py` | 3 網頁、4 SAP | 2 引擎 |
| 訊息、回答、事件、標記 | `contracts/messages.py` | 2 引擎產生 | 6 前端顯示、7 轉成 SSE |
| `FlowStore`、`FormSpec`、`ChartSpec` | `contracts/ports.py` | 1 模型 | 2 引擎、7 整合 |
| `Engine`、`Session`、`Emit` | `contracts/ports.py` | 2 引擎 | 7 整合 |
| `ExcelOutput`、`ClearPlan` | `contracts/ports.py` | 6b 輸出 | 2 引擎 |
| `Shell` | `contracts/ports.py` | 5 外殼 | 7 整合 |
| 假驅動、記憶體倉庫、假輸出、示範流程 | `contracts/fake.py` | 0 | 各部分的測試 |
| 前端假資料 | `contracts/fixtures/` | 0 | 6 前端開發與測試 |

## 1.1 v0.3 新增（ADR-0002）

- `model.py`：`Step.loop`（rows／elements）、`item`、`pick`、`key`、`back`、`anchor`（`Anchor`）、`table`（`TableFill`）；`ITEM = "@item"`；`Value.kind="item"`；`Step.args` 的進階設定鍵。
- `driver.py`：`start_watch(intercept)`、`stop_watch()`、`similar(ref)`、`back()`、`page_signature()`、`table_slot(cues, row)`、`scroll_table(cues, rows)`；`UserAction.intercepted`、`UserAction.before`。
- 執行中選項目：multi 訊息，`payload.items: [{id, label}]`、`payload.defaults`。
- SAP 點擊確認：choices 訊息，`payload.screenshot`（點之前的截圖網址）＋`payload.box`（截圖上的 `[x, y, w, h]`，以截圖像素為單位）。

## 1.2 v0.3.1 新增

- `driver.py`：`close_popup() -> bool`（若目前分頁是工具點擊開出來的新分頁且原分頁仍開著，就一併關閉同一次點擊開啟的所有新分頁並切回原分頁回傳 `True`，否則回傳 `False`）；`wait_ready(timeout)` 在網頁端改為等 `domcontentloaded` 加上 DOM 無增刪節點 300 ms（上限 2 秒），不再等待 `networkidle`。

## 2. 不能違反的規則

- 引擎只認 `Driver` Protocol，不 import `playwright`、`win32com`、`webview`。
- 驅動不知道流程、步驟、對話；只做「找元素、操作、讀值、報位置」。
- 前端只認 HTTP API 與 SSE 事件，不知道驅動與 Python 物件。
- 外殼不知道流程與對話；只管視窗（大小、位置、置頂、透明、穿透、Esc）。
- 座標：驅動回報**螢幕實體像素**；前端（標記層）用 `/api/shell` 的 `scale` 與 `screen` 換算成 CSS 像素：`css = (px - screen.x) / scale`。
- 所有給人看的字是正體中文；錯誤訊息不含輸入值、檔名或路徑。
- 存檔格式＝`to_dict()`，空值與空清單不寫；讀檔忽略不認得的欄位。
- `fake.py` 只能在測試與開發用的假伺服器引用。

## 3. 流程檔範例

見 `contracts/fixtures/flow.json`。重點：

```json
{
  "id": "demo-orders",
  "name": "示範：查客戶訂單",
  "system": "web",
  "start": {"system": "web", "url": "http://127.0.0.1/demo/query"},
  "variables": [{"name": "客戶", "label": "客戶編號", "default": "C001", "pattern": "^C\\d{3}$"}],
  "steps": [
    {"id": "s1", "title": "開啟查詢頁", "action": "open", "safe_point": true},
    {"id": "s2", "title": "輸入客戶", "action": "input", "element": "客戶", "value": {"kind": "var", "name": "客戶"}},
    {"id": "s4", "title": "複製結果到 Excel", "action": "copy_table", "element": "結果表",
     "output": {"kind": "open_workbook", "workbook": "追蹤表.xlsx", "sheet": "Sheet1", "cell": "A2",
                "write": "clear", "confirm_clear": true}}
  ]
}
```

- 值的四種來源：`fixed`（value）、`var`（name，執行前表單）、`column`（source＋column，迴圈的這一列）、`saved`（name，前面 read 存的）。
- 字串裡的 `{名稱}` 會用變數或存的值展開；`{date}`＝YYYYMMDD、`{time}`＝HHMMSS。
- `loop` 步驟：`over` 是資料來源名稱，`steps` 是迴圈內的步驟。沒有 loop 但有多列輸入時，整個流程對每列跑一次（第 1 列之後從最近的安全點開始）。

## 4. 對話

- 引擎每產生或更新一則訊息就 `emit("message", msg.to_dict())`；同 id 再送一次代表更新（例如 `answered: true`）。
- 使用者的回答由前端 `POST /api/session/answer`，引擎接受後會自己補一則 `role: "user"` 的訊息顯示回答內容。
- 一次只會有一則「等回答」的訊息（最後一則 `answered: false` 且種類需要回答的）。前端的回答區永遠對應它。
- 選項 id 是固定字串，前端不解讀意思；只有 `tone` 影響外觀。
- 前端可另外送的控制（不是回答訊息）：`POST /api/session/control`，`{"action": "stop" | "view", "view": ...}`；重跑到某步用回答 error 訊息的方式（`option: "rerun_to"`, `values: {"step": "s3"}`），步驟分頁的按鈕也走這條。

### 訊息 payload 慣例（第 2、6 部分實作後確定）

| 訊息 | payload |
|---|---|
| text | `default`：預設文字（前端也接受 `value`） |
| multi | `defaults`：預設勾選的選項 id（前端也接受 `selected`） |
| point | `waiting: true` |
| progress | `step`、`row`、`rows` |
| check | `rules: [{label, ok, actual}]`、`ok`、`table: {columns, rows}` |
| error | `step`、`reason`（not_found／ambiguous／timeout／error）、`screenshot`（可直接放進 img 的網址） |
| done | `outputs`（檔名清單）、`rows` |

選項 id 的完整對照在 `engine/text.py`。前端不解讀選項 id，只依 `tone` 決定外觀；唯一的例外是 error 訊息的 `rerun_to`：前端不直接送出，而是切到步驟分頁（覆蓋對話框先展開成側邊欄），由使用者在某一步按「重跑到這一步」送 `option: "rerun_to"`、`values: {step}`。

引擎拒絕回答時只補一則 say（原訊息維持等待）；前端收到任何新的 relay 訊息就結束「送出中」狀態。

### 外觀切換不會來回打轉

- 引擎要求切換（例如出錯）→ 發 `view` 事件 → 整合層叫外殼切視窗，側邊欄頁面收到後回送一次 control view。
- 頁面送 control view → 整合層叫外殼切視窗、引擎更新 state；**不再發 `view` 事件**，只發 `state`。

## 5. SSE 事件

`GET /api/session/events?client=<代號>`（同時算是頁面保持連線，取代 `/api/live` 的作用）。一連上就重播 `snapshot()`：依序送 `state`、全部 `message`、`steps`、`marks`。之後每個事件一行 `event: <名稱>`＋`data: <JSON>`。事件清單見 `contracts/messages.py` 檔尾。

## 6. HTTP API（第 7 部分實作，前端只用這些）

所有 `/api/` 都經過既有的 Host／Origin 檢查；錯誤回 `{"error": "給人看的話"}`。

| 方法 | 路徑 | 請求 | 回應 |
|---|---|---|---|
| GET | `/api/flows` | — | `[{id, name, system, steps, updated_at, updated_by, last_run: {status, ended_at} \| null}]` |
| GET | `/api/flows/<id>` | — | `{flow, form: FormSpec, chart: ChartSpec}` |
| PUT | `/api/flows/<id>` | 完整流程 JSON（流程圖編輯器） | `{flow, form, chart}`；驗證失敗 400 `{error, problems: [{step, message}]}` |
| DELETE | `/api/flows/<id>` | — | `{ok}` |
| POST | `/api/flows/<id>/parse` | `{text}`（從 Excel 貼上的 TSV） | `{columns, rows, errors: [{row, column, message}]}` |
| GET | `/api/dictionary` | — | `{elements: {名稱: Element}, pending: [PendingUpdate], usage: {名稱: [flow id]}}` |
| POST | `/api/dictionary/pending/<id>` | `{approve: bool}` | `{ok}` |
| POST | `/api/session` | `{kind: "build", flow?, step?}`（step：直接重新指定那一步的元素） 或 `{kind: "run", flow, rows: [{變數: 值}], mode: "auto"\|"step"}` | `{id}`；已有進行中的 session 回 409 |
| GET | `/api/session` | — | `snapshot()` 或 `null` |
| POST | `/api/session/answer` | `Answer` | `{ok}` |
| POST | `/api/session/control` | `{action: "stop"}`、`{action: "view", view}` 或 `{action: "width", width}`（側邊欄展開 720／收合 400） | `{ok}` |
| GET | `/api/session/events` | `?client=` | SSE |
| GET | `/api/runs/<run id>/<檔名>.png` | — | 截圖（只限目前 session 或最近一次執行的資料夾、檔名只允許 `[\w-]+\.png`） |
| POST | `/api/output/open` | — | 用檔案總管開 `workspace/output`（只開這個固定資料夾） |
| GET | `/api/shell` | — | `Shell.info()`，另有 `escape: "global"\|"window"`（window 時前端自己聽連按兩下 Esc）；沒有外殼時 `{available: false, view, scale: 1, screen: [0,0,0,0], ...}` |
| — | `/demo/...` | — | 示範網站（第 3 部分提供 Flask Blueprint，第 7 部分註冊） |

## 7. 頁面

| 路徑 | 內容 | 誰開 |
|---|---|---|
| `/` | 側邊欄 app | 外殼的側邊欄視窗；沒有外殼時瀏覽器 |
| `/?view=dialog` | 覆蓋模式的浮動對話框 | 外殼 |
| `/?view=marks` | 覆蓋模式的標記層（透明背景） | 外殼 |

三個頁面共用 `web/` 的同一份程式，依 `view` 參數決定顯示哪個外觀；都連同一條 SSE。

## v0.4.0 瀏覽器

所有瀏覽器操作在同一工作執行緒依序處理。流程中呼叫管理 API 會收到 409。GET /api/settings 提供 browser（mode、channel）、installed、recent_hosts、connected、first。PUT 同一路徑可更新 browser 或傳入空陣列清除 recent_hosts。POST /api/browser/connect 在 attached 模式需要明確的 consent=true。GET /api/tabs 只回傳一般網頁的 id、title、host，id 在下一次列舉或選擇後失效。POST /api/browser/clear 需要 confirm=true，清除目前選定的專用設定檔。

### 登入匯入

只在專用視窗使用。POST /api/browser/cookies/inspect 接受 application/octet-stream（UTF-8，最多 5 MB），或明確授權的 JSON 物件 source=browser、consent=true。檔案只回網站與筆數，瀏覽器只列 HTTPS 網站，選定前不讀取登入資料。回應含一次性 token，5 分鐘後失效。取消時傳 cancel=true 與原 token。POST /api/browser/cookies/import 接受 token 和 hosts，瀏覽器來源限一個網站，回傳 needs_login 網站清單。連線失敗而無法判斷的網站另列於 unverified。不得記錄或回傳 Cookie 值。
