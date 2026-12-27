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
- `driver.py`：`start_watch(intercept)`、`stop_watch()`、`similar(ref)`、`similar_page(ref)`（0.4.1，選用：項目分成好幾組時，整頁同一種的項目，沒有就回空清單）、`back()`、`page_signature()`、`table_slot(cues, row)`、`scroll_table(cues, rows)`；`UserAction.intercepted`、`UserAction.before`。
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

引擎拒絕回答時只補一則 say（原訊息維持等待）；**卡片例外**：用 `payload.error` 說明，見 5.1。「一次只會有一則等回答」在改前面的卡片時也有例外：可能有兩則 `answered: false`，以 `state.waiting` 為準。前端收到任何新的 relay 訊息就結束「送出中」狀態。

### 外觀切換不會來回打轉

- 引擎要求切換（例如出錯）→ 發 `view` 事件 → 整合層叫外殼切視窗，側邊欄頁面收到後回送一次 control view。
- 頁面送 control view → 整合層叫外殼切視窗、引擎更新 state；**不再發 `view` 事件**，只發 `state`。

## 5. SSE 事件

`GET /api/session/events?client=<代號>`（同時算是頁面保持連線，取代 `/api/live` 的作用）。一連上就重播 `snapshot()`：依序送 `state`、全部 `message`、`steps`、`marks`。之後每個事件一行 `event: <名稱>`＋`data: <JSON>`。事件清單見 `contracts/messages.py` 檔尾。

### 5.1 卡片（`kind: "card"`，0.5.0 建立引導）

卡片是對話裡的一則訊息：`payload` 是 `Card`，`options` 是固定在底部的按鈕。引擎決定下一張是什麼；前端只畫 `data`，把改過的欄位送回來。

| 使用者做的事 | 前端送 | 引擎做 |
|---|---|---|
| 編輯卡片內容 | `{message, draft: true, values: {改過的欄位}}`（停 0.25 秒才送） | 重算數量、預覽、`blocked`，用**同一個 id** 再送一次訊息。內容存在引擎，切換側邊欄與浮動對話框不會不見 |
| 按底部的按鈕 | `{message, option, values}` | 標成 `answered`，給 `summary`，送下一則 |
| 按收起來那一行的「修改」 | `{message, reopen: true}` | 那張改回 `answered: false`，`state.waiting` 指向它。答完後，受影響的後面卡片標 `stale` 並重新問 |

**編輯不能不見。** 每個請求都帶 `rev: {id, n}`：`id` 是那個畫面的代號，`n` 遞增。引擎處理完一個請求（包含拒絕）後，用同一個 id 再送一次那則卡片，並在 `payload.seen[id]` 寫上 `n`。前端在 `seen` 到達之前，畫面以使用者打的為準，所以引擎可以晚一點才回。

- `n` 不大於 `seen[id]` 的編輯是舊的，略過。兩個畫面改同一個欄位時，後到的為準；清單型的欄位（`where`、`items`、`steps`…）整份算一個欄位。
- 引擎可以改正值（例如去掉空白），前端等使用者離開欄位才換上。
- 重算編輯時 `state.waiting` 不要變：變成 `null` 會把正在改的卡片收起來。
- 回答被拒絕時，同一個請求裡的 `values` 仍然要存下來；`seen` 一到，前端就不再記著它們。
- `seen` 一直留在那則卡片上，重問、重新打開都不清空。`state.id` 每個 session 都要不同，前端靠它丟掉上一次的編輯。
- HTTP 只回報「收下了沒」。內容不行時不要送 say（可能在畫面外），用 `payload.error` 說明原因；還不能繼續用 `blocked`。

**誰在等回答**：`state.guide = "collect"` 時只看 `state.waiting`。正在做事（不含重算編輯）時給 `null`，前端顯示「工具正在做，不用回答」，不會去開後面還沒答的卡片。這時側邊欄只有對話，沒有步驟、流程圖、字典分頁。

**重問**：同一張卡片後面又問一次時（例如加了一個動作），前面那則標 `replaced`，不再顯示。

#### 一則完整的卡片與回答

```json
{"id": "c2", "role": "relay", "kind": "card", "text": "要抓的東西在哪裡？", "answered": false, "at": "2026-12-23T15:30:00",
 "options": [{"id": "next", "label": "下一步", "tone": "primary"}],
 "payload": {"card": "where", "title": "", "summary": "公司公開資料", "level": [], "n": 1, "total": 7, "edit": true,
             "stale": false, "seen": {},
             "yaml": "start:\n  url: \"https://reports.example.com/companies\"",
             "data": {"from": "page", "tabs": [{"id": "t1", "title": "公司公開資料", "host": "reports.example.com"}], "tab": "t1", "url": ""}}}
```

使用者換了分頁（編輯），再按「下一步」（回答），再從後面回來改（重新打開）：

```json
{"message": "c2", "draft": true, "rev": {"id": "k3f", "n": 7}, "values": {"tab": "t2"}}
```

```json
{"message": "c2", "option": "next", "rev": {"id": "k3f", "n": 8}, "values": {}}
```

```json
{"message": "c2", "reopen": true, "rev": {"id": "k3f", "n": 21}}
```

編輯的回音是同一個 `id`、`answered: false`、`seen: {"k3f": 7}`；回答的回音是 `answered: true`、`seen: {"k3f": 8}`，接著送 `state`（`waiting: null`）和下一則。卡片收成一行就是回答的紀錄，不另外補使用者的訊息；`point`、`choices`、`form` 照第 4 節補一則。

#### 底部的按鈕與下一步

`options` 的 `id` 固定，文字可以依情況換（例如「先試做 3 筆」只有 2 筆時寫 2）。`point` 是「請在網頁上點」的訊息，點完才送下一張。

| `card` | `option` | 文字 | 接下來 |
|---|---|---|---|
| `where` | `next` | 下一步 | 網頁：`before`。清單：在網頁上輸入 → `steps`；其他 → `actions` |
| `before` | `no` | 不用，已經看到了 | `point` → `list` |
| `before` | `record` | 要，我操作一次給你看 | `steps`（`recording: true`） |
| `steps` | `arrived` | 到了／這一筆做完了 | 先操作：同一張，`recording: false`，按鈕換成下面三個。示範一筆：同名按鈕有好幾個時先用 `choices` 問要哪一個，再回 `actions` |
| `steps` | `next` | 可以了 | 網頁：`point` → `list`。清單：`actions` |
| `steps` | `replay`、`again` | 重播一次、重新操作 | 同一張；`again` 清空步驟、`recording: true` |
| `list` | `yes` | 對 | `pick` |
| `list` | `more` | 再點一個也要的 | `point` → 重問 `list` |
| `list` | `adjust` | 進階調整 | `adjust` |
| `adjust` | `next`、`cancel` | 用這一種、取消 | 重問 `list`；`cancel` 用原來那一種 |
| `adjust` | `refresh` | 用現在的網頁更新 | 同一張，換新的 `taken` 與 `items` |
| `pick` | `next` | 下一步 | `actions` |
| `actions` | `next` | 下一步／這一層好了，回到「…」 | 最外層：`output`。裡面那層：重問外面一層的 `actions`，多一個 `inner` 動作 |
| `value` | `next` | 對 | 重問 `actions`，多一個動作（改已經加好的值時，更新原來那個） |
| `value` | `point` | 重新指一次 | `point` → 同一張 |
| `output` | `next` | 先試做 3 筆 | 試做；有問題時用 `choices` 問，最後是 `trial` |
| `trial` | `run` | 全部執行 | 開始全部執行 |
| `trial` | `change` | 修改 | 同一張，`notes` 說明按哪裡改 |
| `trial` | `save` | 存起來 | `form`（流程名稱、分組） |
| `point` | `cancel` | 先不要 | 重新打開問之前的那一張 |

卡片內容裡的按鈕：`actions` 的 `add` → `point`（或 `demo` 的 `steps`、`inner` 的 `point` → 下一層 `list`）；`suggest` 等於加 `inner`；`open` → 裡面那層的 `actions`，或 `value`；`remove`、`clear_history` → 同一張；`point` → `point` → 同一張。

#### 改前面的卡片：哪些要再確認

引擎記兩樣東西：**原來那一則**（第一次按「修改」時在等的訊息），以及**佇列**（要再確認的卡片）。

1. **打開**（`reopen`）：還沒有原來那一則就記下現在的 `waiting`。已經有了，表示正在改別張：那一張設 `answered: true`、`stale: true` 放進佇列；等回答的是 `point`、`choices` 時設 `answered: true`，放進佇列的是問它的那張卡片（`adjust`、示範一筆也一樣，設 `replaced`，換問它的那張）。然後把要改的那張移出佇列，設 `answered: false`，`waiting` 指向它。每張卡片記住第一次打開時的 `data`，答完才丟掉。
2. **還沒答完的**：`list` 的 `more`、`adjust`，`value` 的 `point`，`actions` 裡加或打開動作，都照按鈕表走。中間新出現的卡片照平常的順序問完，直到重問那一張；新的卡片還沒答就被放進佇列的，輪到時也照平常往下走。重問會產生新的一則（舊的 `replaced`），由新的接手打開時的 `data`、佇列裡的位置，或原來那一則。
3. **答完**：`data` 和打開時不一樣，照下表把受影響的卡片（答過、沒有 `replaced`）設 `stale: true` 與 `why`，重算內容後放進佇列，已經在裡面的不重複。原來那一則也受影響時，只重算內容、不放進佇列，反正最後會回到它。
   - `before` 的 `data.choice` 記住選了哪個，才比得出來。從「不用」改成「操作一次」：先問 `steps`，做完當作有改，再看佇列。反過來：`steps` 設 `replaced`；原來那一則就是它，或是它問的，就不用回去：佇列問完後，從最後答的那張照平常往下走。
   - `value`：更新原來那個動作，不是再加一個。裡面那層的 `actions`：更新外面那層的 `inner` 動作。
4. **下一張**：佇列有東西，就照**對話裡的順序**拿第一張來問：`answered: false`、`waiting` 指向它，`stale` 留到答完。這時又改了內容，照第 3 步。
5. **都問完**：回到原來那一則，`id` 不變，內容重算後再送一次。它是 `point` 時重新開始等使用者點，是還在錄的 `steps` 時重新開始錄。這次真的改了東西，而它是 `trial`、試做時問的 `choices` 或存檔的 `form`：舊的收掉（卡片設 `replaced`，其他設 `answered: true`），重新試做。

`adjust` 和示範一筆的 `steps` 答完就設 `replaced`：結果已經在 `list`、`actions` 裡，要改從那裡再打開。`actions` 的 `open` 帶著原來的內容打開，答完更新同一個動作，順序不變。`remove` 刪掉動作時，它的 `value` 卡片或裡面各層的卡片也設 `replaced`，移出佇列。

刪掉的動作裡包含原來那一則時（例如停在裡面那層，回來把整層刪掉）：原來那一則跟著收掉，不用回去，佇列問完後從最後答的那張照平常往下走。

`waiting` 是 null（引擎正在做事）時不能打開：回錯誤「等這一步做完，再改前面的。」，什麼都不變。

所以除了原來那一則和正在問的那一張，其他卡片都是 `answered: true`，都能按「修改」。

| 改了 | 要再確認 | 不用問的 |
|---|---|---|
| `where`，還是同一種來源 | 最外層的 `list`、`pick` | `actions` 與裡面各層：是每一筆自己網頁上的事，試做時會檢查，做不到再用對話問 |
| `where`，後面要問的卡片不一樣了（網頁 ↔ 清單，或清單的「網址」↔「在網頁上輸入」） | 最外層的 `before`、`steps`、`list`、`pick` 設 `replaced`，照上面的按鈕表重新建立，再問佇列、回到原來那一則。原來那一則是這幾張之一，或是它們問的，也一樣不用回去 | 同上 |
| `before`、`steps`（先操作） | 最外層的 `list`、`pick` | 同上 |
| `list` | 同一層的 `pick`。清單的欄位不一樣了，要交出的欄位也要換，答過就一起確認 | 同上 |
| `pick`、`adjust`、`trial` | 沒有 | 全部 |
| `actions`、`value` | `output`（多了或少了欄位、檔案時） | 其他 |
| `output` | 沒有 | 全部 |

例：在第三層（附件）的 `actions` 改最前面的分頁。`c2`＝資料在哪裡、`c6`＝公司清單、`c7`＝要哪幾家、`c20`＝每一份附件要做什麼。

| 使用者 | `waiting` | `c2` | `c6` | `c7` | `c20` |
|---|---|---|---|---|---|
| 停在附件 | `c20` | 答過 | 答過 | 答過 | 等回答 |
| 修改 `c2` | `c2` | 等回答 | 答過 | 答過 | 還沒答 |
| 換分頁，下一步 | `c6` | 答過 | 等回答、`stale` | 答過、`stale` | 還沒答 |
| 對 | `c7` | 答過 | 答過 | 等回答、`stale` | 還沒答 |
| 下一步 | `c20` | 答過 | 答過 | 答過 | 等回答 |

報告、附件那兩層的 `list`、`pick`、`actions` 都不動。

**規則**：`payload.yaml` 是這張卡片的規則，沒有就不顯示「規則」。使用者改規則時送 `values: {yaml: 文字}`。合法就更新 `data`；不合法時 `yaml` **原樣留著**、給 `yaml_error` 與 `blocked`，`data` 不變。之後使用者改了卡片的欄位，就以卡片為準重新產生 `yaml`，錯誤的文字丟掉。同一個請求裡兩種都有時以 `yaml` 為準。

`data` 的欄位。兩種清單的寫法：**choices** 是 `[{id, label, hint?, count?}]`（一列一列或按鈕），**options** 是 `[{value, label}]`（下拉選單）。有 `id` 的清單 `id` 不能重複，名稱可以重複。

| `card` | 欄位 |
|---|---|
| `where` | `from`（`page`／`list`）；網頁：`tabs: [{id, title, host}]`、`tab`（分頁的 id，或 `url`＝自己貼）、`url`；清單：`text`、`count`、`first: [文字]`、`whole`（貼的就是完整網址，不用再問怎麼到）、`how`（`url`／`type`）、`examples: [網址, 網址]`、`template`、`previews: [網址]`、`hosts: [網站]`（貼的是完整網址時，會打開哪些網站；按「下一步」就是同意）、`note`（例如有幾筆重複） |
| `before` | `choice`（`no`／`record`，還沒答是 null） |
| `steps` | `recording`、`hint?`（操作時的說明）、`note?`（例如已換成另一筆示範）、`dropped`、`columns: [欄位名稱]`、`steps: [{id, text, where: once／each, value?, source?: fixed／ask／column, column?, optional?}]`。先操作一次與示範一筆都用這張 |
| `list` | `label`、`choices`（各有 `sample: [文字]`）、`chosen`、`pages?: {value: one／next／scroll, options}`（清單有幾頁；`next` 只有知道下一頁按鈕時才列出來） |
| `adjust` | `taken`、`choices`、`chosen`、`rules: [{id, label, value, options}]`、`items: [{id, text, state: same／added／removed}]`、`count` |
| `pick` | `mode`（`all`／`where`／`ask`）、`fields: [{name, ops: options}]`、`where: [{id, field, op, value}]`、`counts: {in, out, unknown}`、`items: [{id, text, meta?, state: in／out／unknown, checked?}]`；能記住做過哪些時才有 `only_new`，以及 `note`、`retry_failed`、`identify: {value, options, note}`、`history`（做過幾筆）；清單只先讀了前幾頁時有 `partial: 文字` |
| `actions` | `item`、`actions: [{id, kind, title, detail?, when?, optional?, inner?}]`、`add: choices`、`more: choices`、`suggest?: {id, text, yes?}` |
| `value` | `name`、`clean: [{id, op, label, arg?}]`、`ops: [{value, label, arg?}]`（有 `arg` 的要填字，值是預設）、`preview: [[項目, 原本, 結果]]` |
| `output` | `filename`（沒有下載時是 null）、`filename_preview`、`vars: ["{公司}"]`、`sheets: [{id, name, on, columns: [{id, name, on, from?}]}]`、`template` |
| `trial` | `rows: [{text, depth, status: ok／partial／failed／skipped／running, detail?}]`、`notes: [文字]`、`estimate` |

「先操作幾步」與「在網頁上輸入代碼」（0.5.0 6b2）：

- `where` 選「在網頁上輸入」時，也要選從哪個分頁開始（`tab`、`url`，和網頁一樣）。
- `steps` 的 `text`、`value` 由引擎決定；畫面只能改 `where`、`source`、`column`、`optional`，以及刪除。用到清單欄位的那一步和它後面的，一定是 `each`。
- 錄完（`arrived`）才問看起來會改資料的按鈕；使用者說會，就不記這一步。
- `next` 會從起點把每一步重做一次，做不到就留在這張說明是第幾步。`replay` 也是，做得到時寫在 `note`。
- `n`、`total`：網頁 7 步；清單直接有網址 4 步；清單要在網頁上輸入 5 步。

引擎還做不到的選項不要列出來，前端就不會顯示：`where` 的 `sources?: ["page"]`、`hows?: ["url"]`、`pick` 的 `modes?: ["all", "where"]`（沒給就是全部都有）；`output` 的 `template` 是 null 時沒有樣板欄；`actions` 裡 `always: true` 的動作不能設成「有些筆沒有」。`before` 這張也可以整張跳過，`n`、`total` 只算會出現的。`pick.items` 最多列 200 筆，數量看 `counts`。

卡片內容裡的按鈕（不在 `options`）：

| `card` | `option` | `values` |
|---|---|---|
| `actions` | `add` | `{kind}`：`add` 或 `more` 的 id。`demo` 是示範一筆 |
| `actions` | `open`／`remove`／`point` | `{id}`：打開（裡面那一層或抓的值）／刪除／重新指一次 |
| `actions` | `suggest` | `{id}` |
| `steps` | `point` | `{id}`：重做到前一步，請使用者重新指這一步的位置 |
| `pick` | `clear_history` | 沒有；使用者已經再按一次確認 |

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
| POST | `/api/session` | `{kind: "build", flow?, step?}`（step：直接重新指定那一步的元素）、`{kind: "collect", flow?}`（0.5.0 網頁抓資料；`flow` 還沒支援）或 `{kind: "run", flow, rows: [{變數: 值}], mode: "auto"\|"step"}` | `{id}`；已有進行中的 session 回 409 |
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

## v0.5.0 批次抓資料合約

### 1. 資料結構（`app/webrelay/contracts/batch.py`）

新流程（`flow.yaml`，`webrelay: 1`）與 0.3 舊流程（`*.json`）並存，互不覆蓋：

- 流程模型：`BatchFlow`（`webrelay`、`id`、`description`、`system`、`start`、`items`、`pick`、`each`、`output`、`run`）。顯示名稱取自資料夾名稱，`flow.yaml` 不含 `name`。
- `items`：`ItemsSpec`（`from` → Python 屬性 `from_kind`: `page`｜`list`、`row`、`frame`、`fields: dict[str, FieldSpec]`、`more: MoreSpec | None`、`source: ListSource | None`、`url`、`key: list[str]`）。
- `FieldSpec`：`css`（允許 `""` 代表列本身）、`attr`（`href`／`src`／`title`／`value`／`alt`／`data-*`）、`type`（`text`／`number`／`integer`／`date`）、`format`（明確日期格式）、`clean`（清理步驟清單）。只用在 `read`：`label`（旁邊寫的名稱，對不上時改找同名的）、`tag`、`line`（同一欄有好幾列時，第一格寫著什麼的那一列）、`section`（同名的有好幾個時，在哪個標題底下）、`title`（那個標題上面的標題；`＃` 是每一筆不同的數字、`＊` 是每一筆不同的一個詞、`{欄位}` 是那一筆在清單上的字）、`frame`、`shape`（沒有名稱時，周圍固定的字的順序與位置結構）。對不上就算找不到。
- `MoreSpec`：`next`（`text?`：按鈕寫什麼，有它就認字，`next` 只說是哪一種標籤；`size?`：建立時一頁有幾筆，後面還有卻比較少時先等它到齊）＋`max_pages`，或 `scroll: true`＋`max_items`。
- `ListSource`：`kind`（`paste`｜`excel`）、`path`（相對流程資料夾）、`sheet`。
- `pick`：`PickSpec`（`mode`: `all`｜`rules`｜`ask`、`match`: `all`｜`any`、`where: list[Condition]`、`order: OrderSpec | None`、`limit: int | None`、`only_new: OnlyNewSpec | None`）。
- `each`：有序動作清單，支援 `OpenAction`（`open`）、`ReadAction`（`read`）、`DownloadAction`（`download`）；`then` 為 `same`｜`tab`｜`none`｜`download`。`open`、`download` 的 `find` 是示範的按鈕長什麼樣（`{want, choose, near?, strip?, self?, direct?}`；`near` 是欄名、列名、前後緊鄰的字、小標題、第幾格，由 `driver.find_like` 產生）；有它就只照它找，不看 `css` 的位置，找不到就是找不到。
- `output`：`OutputSpec`（`table: TableOutputSpec | None`）；`TableOutputSpec` 含 `file`、`columns`（清單或對照字典）、`template`（相對流程資料夾的 `.xlsx`）。
- `run`：`RunSpec`（`trial`、`stop_after_failures`、`delay_ms`）。
- 驗證與結果：`Problem(path, line, message, suggestion)`、`ItemStatus`（`pending`｜`running`｜`ok`｜`failed`｜`skipped`｜`undecided`）、`Item`、`ItemResult`。
- 驅動合約：`BatchDriver` Protocol（`open_url`、`collect`、`infer_row`、`open_item`、`close_item`、`read_fields`、`download_item`、`fetch_url`、`list_snapshot`、`wait_list_change`、`login_needed`、`wait_for_login`、`close`）與輔助資料 `InferredList`、`CollectedBatch`、`FetchResult`、`ListSnapshot`。

#### 5c 多層收集

- `for_each` 是有 `each` 的 `Level`，與 `BatchFlow` 共用 `items`、`pick`、`enter`、`each`。無操作的明細表仍用 `Level`。`When` 依條件選擇 `steps` 或 `otherwise`。網頁步驟、明細表與下載接受 `optional`，下載可指定 `folder`。
- `BatchDriver.inner_list` 以 context manager 保存父層位置，回傳該層驅動與批次迭代器。`exists` 在目前頁面或指定列檢查可見的目標，無法判斷時拋出驅動錯誤。
- `ItemResult.path` 依次存正規化的辨認鍵，`levels` 存每個內層清單名稱。同一父層的不同清單可有相同的鍵。內層計畫逐列附加，以含筆數及起始位移的結尾紀錄提交。結果每筆獨立寫入，父項目有未完成的子項目時為 `partial`（部分完成），另計筆數。進度含目前路徑、層名、該層筆數與已發現的總數下限。
- `trial_inner` 預設 2，`confirm_above` 預設 500。超出時 `on_confirm_count` 收到已發現的筆數，可回覆「繼續到 2000 筆」、「全部做完」或「停止」。未回覆時暫停，設定保存在本次計畫。
- `output.tables` 可取用各層清單或明細表，以及該層可見的上層欄位。

#### 5c2 項目組合、組別與網頁紀錄

- `ItemsSpec.group: GroupSpec | None`（`css`、`name: FieldSpec`、`before`）：每一筆多一個文字欄位 `組別`（`GROUP_FIELD`）。`ItemsSpec.reads()` 回傳收集時要讀的全部欄位。`ItemsSpec.examples: ExamplesSpec | None`（`wanted`、`unwanted`、`chosen`）。讀不到組名、而條件或辨認欄用到組別時，該筆是 `undecided`。兩者都只能用在 `from: page`。
- `BatchDriver.rank_items(yes, no=None, *, frame=None) -> list[ItemSet]`：傳入元素的選擇器，回傳所有可能的組合，最可能的在前面。`count` 是照實際挑選規則算出的筆數，`unclear` 是分不出來、不會處理的筆數。`ItemSet.items(wanted, unwanted)` 與 `ItemSet.pick()` 產生存進流程的內容（`wanted`、`unwanted` 是顯示的文字）。`probability` 只供排序，不顯示。
- 一步一步的流程（`drivers/web.py`，選用，SAP 沒有）：`item_choices(wanted, unwanted=None) -> list[ItemSet]` 收元素代號（`ref`），`count` 是畫面上看得見的個數；`items_in_set(saved, timeout=0) -> list[ScannedElement]` 照存好的組合列出項目，並讓之後的 `item_target`、`resolve_item`、`record_list` 都以這份清單為準，直到下一次 `similar()`。`items_left` 是沒有列進清單的個數：`group` 讀不到組別、`missing` 分不出要按哪一個、`hidden` 目前看不見。`saved` 由 `ItemSet.saved(wanted, unwanted)` 產生，存在 `Step.args["set"]`。
- `rules.alternatives(sets, current)`：已經選了一種時，旁邊列出的另外兩種。
- `rules.offer(sets) -> Offer`（`question`、`choices: list[(文字, ItemSet)]`、`preselected`）：決定要不要預選，最多三個選項。
- `BatchDriver.opened_address()`：這一筆開啟後的網址，和清單同一頁時回 `None`。`BatchDriver.page_snapshot(frame=None)`：`{text, page, shape}`，`text` 是要存的 JSON，`page` 不含 `?` 與 `#` 之後的內容，`shape` 用來判斷結構有沒有變。
- `ItemResult.prints`（`page`、`files`、`read`）：只存摘要，供規則 20 比對。
- `BatchRunner(on_same_content=…)`：連續三筆內容一樣時收到要顯示的話，回 `True` 繼續；沒有提供時停止並寫下原因，可疑的幾筆改回 `pending`、不寫歷史，續跑時整筆重做（`LevelLog.forget` 讓內層清單重新收集）。`BatchRunner(on_snapshot=…)`：收到第一頁時呼叫 `(snapshot, trial)`，失敗不影響執行。
- `FlowFolderStore.save_snapshot(flow_id, snapshot, trial)`、`clear_snapshots(flow_id)`：存在流程資料夾的 `snapshots/`，每頁最多五份、每份最多 2 MB。不進分享與匯入，流程刪除時直接刪掉、不進回收區。

### 2. HTTP API（`docs/specs/0.5.0.md` §6）

| 方法 | 路徑 | 請求 | 回應 |
|---|---|---|---|
| GET | `/api/flows` | — | 同時回傳舊版（`kind: "legacy"`）與新版資料夾流程（`kind: "collect"`, `group`, `broken`, `problems`, `draft`, `description`） |
| GET | `/api/flows2/<id>` | — | `{id, name, group, yaml, flow, broken, problems, draft, files}` |
| PUT | `/api/flows2/<id>` | `{yaml, name?, group?}` | `{id, name, group, flow, yaml}`；驗證失敗 400 `{error, problems}`；執行中 409 |
| DELETE | `/api/flows2/<id>` | — | `{ok}`（資料夾移至 `workspace/trash/`，不刪 `workspace/output/`）；執行中 409 |
| POST | `/api/flows/check` | `{yaml}` | `{ok, flow?, problems}` |
| POST | `/api/preview` | `{yaml, rows, history?, today?}` | `{items, counts, duplicate_count, cleaning, filenames, problems?}` |
| POST | `/api/flows2/<id>/share` | `{preview?: bool}` | `preview=true` 回傳內容清單（含 `start_url`、固定值、`files`）；否則回傳 ZIP |
| POST | `/api/flows2/import` | ZIP bytes（最多 100 MB、200 檔），query 可帶 `group`、`name` | `{id, name, group, flow}`；路徑越界或驗證失敗 400 |
| POST | `/api/flows2/<id>/history/clear` | `{confirm: true}` | `{ok}` |
| GET | `/api/runs/<id>/items` | `?status=&offset=&limit=` | `{total, offset, limit, items}` |

### 3. SSE 事件

在既有 `EventName` 新增：

- `progress`：批次執行計數器（`total`、`done`、`ok`、`failed`、`skipped`、`undecided`、`current`），每秒最多 5 次。
- `items`：有變動的列（`list[ItemResult]`），只送增量。


### 0.4.2 逐筆操作與下載

元素迴圈的 `@item` 可搭配 `args.item_path`（同一列內）或 `args.detail_path`（項目打開的頁面），格式如下。`item_target` 與 `detail_path` 另外回傳 `choices`、`count` 供建立時詢問，不存進流程。

| 欄位 | 內容 |
|---|---|
| `want` | 示範的特徵：`tag`、`text`（固定文字）、`words`、`file`（是不是檔案連結）、`classes`；`learned` 為真表示由兩筆示範歸納 |
| `choose` | 有好幾個一樣的時候怎麼選，依序試：`{by: name, text}`、`{by: heading, text}`、`{by: nth, index}`、`{by: all}` |
| `frame` | 明細頁的 iframe 選擇器，沒有就是 null |
| `parts`、`wide` | 列內位置（只有沒有文字、檔案與 class 可以認時才用）、清單是不是整頁 |

`resolve_item(ref, path, strip, timeout)` 找不到或分不出時一律丟 `NotFound`。`strip` 是這一筆專屬的文字，不存進流程。互動記錄用 `item_target` 判斷所屬項目，執行與試做用 `resolve_item` 取回該列內的目標。重複內容經確認後記在 `args.trial_notes`。下載事件 `download` 與完成訊息的 `files` 含伺服器產生的 id、name、manual、can_open。POST /api/download/open 只接受 id 和布林值 folder，不能傳路徑。
