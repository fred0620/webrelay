# WebRelay

貼在 SAP 或網頁旁邊的引導：用對話一步一步建立「進入頁面、填條件、執行、下載、複製到 Excel、檢查」的流程，之後自動執行，人隨時可以接手；畫面改版時「指給它看」就能修好。全部在本機執行，資料不會離開這台電腦。

| 你是 | 請看 |
|---|---|
| 使用者 | [使用手冊](docs/user-guide.md)（工具右上角也能開啟）、[換版說明](docs/update-guide.md) |
| 負責人、接手的人 | [工具卡](OWNER.md) → [維護手冊](docs/maintain.md) → [設計決策](docs/design.md) |
| 開發 | [規格](docs/spec.md) → [介面合約](docs/contracts.md) → [開發流程](docs/dev-process.md) → [ADR-0001](docs/adr/0001-desktop-relay-architecture.md) → [ADR-0002](docs/adr/0002-loops-editing-playground.md) |
| 在 Windows／SAP 上驗證 | [Windows 測試清單](docs/windows-test-checklist.md)、[SAP 測試清單](docs/sap-test-checklist.md) |
| 要發布新版 | [維護手冊的發布步驟](docs/maintain.md) 與 [發版檢查清單](docs/security-checklist.md) |

## 使用

不需要先安裝 Python。從 GitLab 的 Releases 頁下載 `webrelay-版本.zip`，解壓後雙擊 `run.bat`（macOS / Linux 執行 `bash run.sh`）。第一次會自動下載 uv 和 Python，約 1 到 3 分鐘。

更新時，把新版 ZIP 直接放進工具資料夾，雙擊 `run.bat` 就會詢問要不要安裝。更新只換掉 `app` 和 `run.bat`，`workspace` 裡的資料不受影響；新版有問題時執行 `run.bat rollback` 就能退回。

```text
webrelay/
  run.bat       入口
  app/          程式，每次更新整包換掉，不要放自己的檔案
  workspace/    使用者資料（第一次啟動時建立，更新不會動）
  runtime/      uv、Python 和套件（自動建立，刪掉會重建）
```

## 專案結構

```text
run.bat, run.sh          使用者入口（只有一行，轉給 app/launcher）
app/                     發布時整包給使用者的內容
  launcher.ps1           Windows 啟動程式：環境、安裝新版、回滾
  launcher.sh            macOS / Linux 啟動程式（開發用）
  pyproject.toml         套件與版本號（版本只寫在這裡）
  uv.lock                鎖定的套件版本
  webrelay/
    paths.py             所有檔案位置
    logs.py              本機日誌（不記資料內容）
    server.py            本機網頁後端（已含安全檢查與自動結束）、HTTP API
    bench.py             速度測試（run.bat bench）
    hub.py、wiring.py    把引擎事件送到各頁面；把各部分接起來
    contracts/           介面合約（第 0 部分），其他部分只透過它互相使用
    model/               流程模型、元素字典、驗證、表單與流程圖推導
    engine/              對話引擎：建立精靈、執行、出錯修復
    drivers/             網頁（Playwright）與 SAP（GUI Scripting）驅動
    outputs/             Excel 輸出（新檔、寫到開著的 Excel）
    shell/               桌面外殼（側邊欄、覆蓋對話框、標記層）
    playground/          10 個情境的靜態測試場（/demo/ 與 GitHub Pages 共用，均支援 ?v=2）
    demo/                將測試場掛載到本機服務的 /demo/ Blueprint
    web/                 前端（Stageshow），React 與 Stageshow 放在 web/vendor，無外部相依
  examples/workspace/    第一次啟動時複製到 workspace 的起始資料（含 3 個示範流程）
  user-guide.html、update-guide.html   由 docs/ 產生
docs/                    使用手冊、換版說明、設計決策、維護手冊、發版檢查清單
scripts/                 打包發布、CI 輔助、弱點檢查、畫面測試、重建手冊與示意圖
tests/                   一般測試；ui/ 是畫面測試，release/ 是 Windows 換版測試
.github/workflows/pages.yml   發布 playground 到 GitHub Pages
.gitlab-ci.yml           測試、打包與 Release（弱點檢查見 docs/maintain.md）
OWNER.md                 工具卡
CHANGELOG.md             每一版改了什麼（發布時必填）
```

## 開發

```bash
uv sync --project app --group ui                      # 含開發用套件與畫面測試
uv run --project app --group ui python scripts/check.py        # 只跑這次改動會影響的測試
uv run --project app --group ui python scripts/check.py --all  # 全部測試（含真瀏覽器與測試場端對端測試，需要 Chrome 或 Edge）
python scripts/dev_mock.py                            # 只改前端時：用假資料的伺服器
bash run.sh                                           # 用使用者的方式啟動
uv run --project app python scripts/build_release.py  # 打包到 dist/
```

詳細流程見 [維護手冊](docs/maintain.md)。
