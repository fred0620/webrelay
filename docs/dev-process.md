# 開發流程（v0.2 桌面引導）

這份文件給實作各部分的人（或 AI agent）與整合者看。規格見 [spec.md](spec.md)，介面見 [contracts.md](contracts.md)，分工的理由見 [ADR-0001](adr/0001-desktop-relay-architecture.md)。專案架構規則沿用 [維護手冊](maintain.md) 與 python-euc-app 的規則（下面「不能破壞的架構規則」）。

## 1. 分支

```text
main
 └─ feat/desktop-relay          整合分支（第 0 部分合約已在這裡）
     ├─ part/1-model
     ├─ part/2-engine
     ├─ part/3-web-driver
     ├─ part/4-sap-driver
     ├─ part/5-shell
     ├─ part/6-frontend
     ├─ part/6b-excel-output
     └─ part/7-integration      1–6b 合併後才開始
```

- 每個部分從 `feat/desktop-relay` 開分支，各自一個 worktree，完成後開 PR 合回 `feat/desktop-relay`。
- 全部合併、整合完成、獨立審查通過後，`feat/desktop-relay` 開一個 PR 到 `main`。
- 合併用 merge，不 rebase 別人的 commit。

## 2. 各部分的範圍

每個部分**只改自己的資料夾與自己的測試檔**。需要別的部分的東西，用 `contracts/` 與 `contracts/fake.py`。

| 部分 | 可以改 | 測試 |
|---|---|---|
| 1 模型 | `app/webrelay/model/` | `tests/test_model*.py` |
| 2 引擎 | `app/webrelay/engine/` | `tests/test_engine*.py` |
| 3 網頁驅動＋示範網站 | `app/webrelay/drivers/__init__.py`、`drivers/web.py`、`drivers/_web_*.py`、`app/webrelay/demo/` | `tests/test_web_driver*.py`、`tests/test_demo*.py` |
| 4 SAP 驅動 | `drivers/sap.py`、`drivers/_sap_*.py`、`docs/sap-test-checklist.md` | `tests/test_sap_driver*.py` |
| 5 外殼 | `app/webrelay/shell/`、`docs/windows-test-checklist.md` | `tests/test_shell*.py` |
| 6 前端 | `app/webrelay/web/`（`vendor/` 只能讀）、`tests/ui/`、`scripts/dev_mock.py` | `tests/ui/test_*.py`、`tests/test_dev_mock.py` |
| 6b Excel 輸出 | `app/webrelay/outputs/` | `tests/test_outputs*.py` |
| 7 整合 | `server.py`「功能」區塊與新的 blueprint 註冊、`__main__.py`、`paths.py`、文件、`scripts/build_release.py` 清單、`CHANGELOG.md`、`OWNER.md` | `tests/test_api*.py`、`tests/ui/test_e2e*.py` |

`drivers/__init__.py` 由第 3 部分建立，內容只有 `make_driver(system)` 工廠：`"web"` 回網頁驅動、`"sap"` 延遲 import `drivers.sap`。第 4 部分不改它。

共用的檔案（`pyproject.toml`、`uv.lock`、`contracts/`、`paths.py`）**只有整合者能改**。需要新套件或新路徑時，在 PR 說明裡寫出來，由整合者加。

## 3. 完成的定義

一個部分可以開 PR，要全部符合：

1. 照 spec 與 contracts 實作，沒有改別人的資料夾。
2. 測試：
   - 單元測試涵蓋主要路徑與錯誤路徑，只用假驅動／假輸出，不連網、不需要 Windows。
   - Windows 才能跑的程式（COM、pywin32、Win32 視窗）隔離在薄薄一層，用假物件測上層邏輯；真的 Windows 行為寫進對應的手動測試清單。
   - `scripts/check.py --all` 全部通過（含其他部分既有的測試）。
3. 程式風格：模組開頭一段說明這個檔案做什麼；給人看的字是正體中文；不記資料內容到日誌；沒有 `print`（CLI 除外）。
4. 不新增外部資源（CDN、字型、遠端 API）。
5. PR 說明：做了什麼、怎麼測的、**沒有驗證到的**（例如「Windows 穿透未實測」）、需要整合者加的套件或路徑、對合約的疑問。

## 4. 指令

```bash
uv sync --project app --group ui                    # 第一次
uv run --project app --group ui python scripts/check.py         # 開發中：只跑改動會影響的（需要 Chrome 或 Edge）
uv run --project app --group ui python scripts/check.py --all   # 完成前：全部測試
python scripts/dev_mock.py                          # 前端開發：用假資料的伺服器（第 6 部分建立）
bash run.sh                                         # 用使用者的方式啟動
```

## 5. 整合者的工作順序

1. 第 0 部分：合約、規格、本文件、`paths.py`、新套件、Stageshow 與 React 放進 `web/vendor/`（已完成）。
2. 派工 1–6b，平行進行。
3. 依序合併：1 → 6b → 3 → 4 → 2 → 5 → 6（依賴少的先合；每合一個跑一次全部測試）。
4. 第 7 部分：API、SSE、示範網站註冊、`__main__` 啟動外殼、doctor、發布清單、文件、端對端測試。
5. 獨立審查：另一個沒參與實作的 agent 對照 spec、contracts、設計稿檢查並跑測試，回報不符之處；修正後再審一次。
6. python-euc-app 的交付前檢查（見 maintain.md），開 PR 到 main。

## 6. 不能破壞的架構規則（python-euc-app）

- `app/` 每次換版整包換掉；使用者資料只寫 `workspace/`；路徑只在 `paths.py` 定義。
- 本機服務只綁 127.0.0.1，保留 Host／Origin 檢查、安全標頭、一般化錯誤；新增 API 不能繞過。
- 頁面關閉後工具要自己結束：保留 `/api/live`（或等效的 SSE 連線）與 `/api/bye`。桌面外殼關閉所有視窗時也要結束。
- 日誌不記資料內容與檔名，只記代號與數量。
- 不包成 exe；不連網檢查更新；啟動用 `python -P`。
- 發布包用白名單，新增要發布的資料夾要加進 `scripts/build_release.py`。
- CHANGELOG 沒寫不能發布。

## 7. Windows 與 SAP 的驗證

開發環境沒有 Windows 與 SAP。這兩類的行為由負責人照清單手動測：

- `docs/windows-test-checklist.md`（第 5 部分寫）：側邊欄位置與置頂、覆蓋層穿透、連按兩下 Esc、DPI、多螢幕、目標視窗排列、Excel COM 寫入。
- `docs/sap-test-checklist.md`（第 4 部分寫）：每一項寫「做什麼、預期看到什麼、失敗時請附上什麼」（截圖、`workspace/logs/app.log` 的最後 50 行、`workspace/runs/<id>/` 資料夾）。

回報問題後，修正走同樣的流程：從 `feat/desktop-relay`（或已合併後的 `main`）開 `fix/<簡述>` 分支，附測試，開 PR。
