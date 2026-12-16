# WebRelay

人機協作的 UI 自動化工具：讓同事不寫程式，就能建立從 SAP 或網頁系統下載、查詢資料的流程；建立與執行時有側邊欄或覆蓋式對話在旁引導。全部在本機執行，資料不會離開這台電腦。

| 你是 | 請看 |
|---|---|
| 使用者 | [使用手冊](docs/user-guide.md)（工具右上角也能開啟）、[換版說明](docs/update-guide.md) |
| 負責人、接手的人 | [工具卡](OWNER.md) → [維護手冊](docs/maintain.md) → [設計決策](docs/design.md) |
| 要發布新版 | [維護手冊的發布步驟](docs/maintain.md) 與 [發版檢查清單](docs/security-checklist.md) |

## 使用

不需要先安裝 Python。從 GitLab 的 Releases 頁下載 `webrelay-版本.zip`，解壓後雙擊 `run.bat`（macOS / Linux 執行 `bash run.sh`）。第一次會自動準備 uv 和 Python，約 1 到 3 分鐘。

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
    server.py            本機網頁後端（已含安全檢查與自動結束）
    web/                 前端，無外部相依
  examples/workspace/    第一次啟動時複製到 workspace 的起始資料
  user-guide.html、update-guide.html   由 docs/ 產生
docs/                    使用手冊、換版說明、設計決策、維護手冊、發版檢查清單
scripts/                 打包發布、CI 輔助、弱點檢查、畫面測試、重建手冊與示意圖
tests/                   一般測試；ui/ 是畫面測試，release/ 是 Windows 換版測試
.gitlab-ci.yml           測試、打包與 Release（弱點檢查見 docs/maintain.md）
OWNER.md                 工具卡
CHANGELOG.md             每一版改了什麼（發布時必填）
```

## 開發

```bash
uv sync --project app                                 # 含開發用套件
uv run --project app pytest tests
bash run.sh                                           # 用使用者的方式啟動
uv run --project app python scripts/build_release.py  # 打包到 dist/
```

詳細流程見 [維護手冊](docs/maintain.md)。
