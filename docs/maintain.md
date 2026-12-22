# 維護手冊

目標：新的負責人照著這份做一次，就能獨立修改、測試和發布。先看 [OWNER.md](../OWNER.md) 了解這個工具的定位。

## 開發新功能

功能分成幾個部分（合約、模型、引擎、驅動、外殼、前端、Excel 輸出、整合），各部分只透過 `app/webrelay/contracts/` 溝通。開發流程、分支與完成的定義見 [dev-process.md](dev-process.md)，介面見 [contracts.md](contracts.md)。Windows 與 SAP 的行為照 [windows-test-checklist.md](windows-test-checklist.md)、[sap-test-checklist.md](sap-test-checklist.md) 手動驗證。

## 1. 第一次接手

只需要安裝 [uv](https://docs.astral.sh/uv/) 和 Git，不用另外裝 Python。

```bash
git clone <GitLab 專案網址> webrelay
cd webrelay
uv sync --project app                      # 建立開發環境（app/.venv，含測試套件）
uv run --project app pytest tests          # 全部通過才算環境正確
bash run.sh                                # 或 Windows 雙擊 run.bat，用使用者的方式開啟
```

接手時請一併確認：

- [ ] OWNER.md 的負責人與備援人已改成自己
- [ ] 有 GitLab 專案的 Maintainer 權限，能建立版本標籤
- [ ] 看過一次 [設計決策](design.md)，特別是「發布、更新與資料夾分工」

## 2. 日常開發

| 要做的事 | 指令 |
|---|---|
| 開發中跑測試（只跑改動會影響的） | `uv run --project app --group ui python scripts/check.py` |
| 跑全部測試（含畫面測試） | `uv run --project app --group ui python scripts/check.py --all` |
| 只跑一個檔案 | `uv run --project app pytest tests/test_server.py` |
| 用使用者的方式啟動 | `bash run.sh` 或 `run.bat` |
| 改了使用手冊的示意圖 | 改 `scripts/make_manual_figures.py` 後執行它 |
| 改了使用手冊或換版說明後重建 HTML | `uv run --project app python scripts/build_manual.py` |
| 新增套件 | `uv add --project app 套件名稱` |
| 試打包（不含離線套件） | `uv run --project app python scripts/build_release.py` |

規則：

- 程式放 `app/`，使用者資料只能寫到 `workspace/`。新的檔案位置一律加在 `app/webrelay/paths.py`。
- `app/` 裡不要放任何真實資料，它會整包發給所有人。
- 使用者存在 `workspace` 的檔案（設定、範本等）改格式時，加上版本欄位，並讓新版能讀舊格式。
- 改到核心邏輯時，用自己電腦上的真實樣本跑一次，和上一版的結果比對。真實樣本不進版控。
- 要發布新的資料夾或檔案時，加進 `scripts/build_release.py` 的清單；沒列的不會進發布包。
- 新增套件時，也加進 `__main__.py` 的 doctor 檢查。
- 改了 `app/webrelay/`（前端或後端）或 `tests/ui/`，回報完成前跑一次畫面測試。一輪修改告一段落時跑一次就好，沒有變動會自動略過。找不到瀏覽器而整組跳過時不算通過，要說明沒有實際檢查。新功能或修 bug 時，在 `tests/ui` 補上對應的操作測試。
- 改到 `app/launcher.ps1`（尤其換版與退回）時，在 Windows 上跑 `tests/release/test_update.ps1`。它只用 Windows 內建的 PowerShell 5.1，不需要網路、Python 或 uv；GitLab 的 Linux runner 會顯示略過，所以發版前要自己在 Windows 上跑一次。

## 3. 發布新版

### 版本號怎麼訂

| 改了什麼 | 例子 | 版本 |
|---|---|---|
| 修錯、小調整 | 0.2.0 → 0.2.1 | 第三碼 +1 |
| 新功能，舊資料照樣能用 | 0.2.1 → 0.3.0 | 第二碼 +1 |
| 舊資料要重做，或操作方式大改 | 0.3.0 → 1.0.0 | 第一碼 +1 |

### 步驟

1. 改 `app/pyproject.toml` 的 `version`，然後執行 `uv lock --project app` 讓 `uv.lock` 跟著更新。
2. 在 `CHANGELOG.md` 最上面加一段 `## 版本號 - 日期`，用使用者看得懂的話條列改了什麼。
3. 跑測試，並依 [發版檢查清單](security-checklist.md) 勾選：
   - 全部測試（含畫面測試）：`uv run --project app --group ui python scripts/check.py --all`
   - 換版與退回（Windows）：`powershell -NoProfile -ExecutionPolicy Bypass -File tests\release\test_update.ps1`
   - 弱點檢查：見下方「弱點檢查」
4. 合併到 main 後打標籤：

   ```bash
   git tag v0.2.1
   git push origin v0.2.1
   ```

5. GitLab 會自動跑測試、打包（離線套件逐一比對 uv.lock 的 SHA256），把 ZIP 和 `SHA256SUMS.txt` 上傳到套件庫，並在 **Deploy > Releases** 建立 Release。任何一步失敗都不會發布。
   runner 連不到 pypi.org 時，在 Settings > CI/CD > Variables 設定 `PIP_MIRROR`（公司內部 PyPI 鏡像）；用公司自己的憑證時再加 File 類型的 `CA_BUNDLE`。說明在 `.gitlab-ci.yml` 開頭。
6. 通知同事：到 Releases 頁下載新版 ZIP 和 `SHA256SUMS.txt`，兩個都放進工具資料夾，雙擊 `run.bat`。可以直接把 CHANGELOG 這一段貼給大家，並附上 [換版說明](update-guide.md) 的連結（工具裡也能從使用手冊連過去）。

### 第一次設定（只做一次）

1. **受保護的標籤**（Settings > Repository > Protected tags）：保護 `v*`，只允許 Maintainer 建立。這樣只有負責人能發布。
2. **每月弱點檢查**：照下方「弱點檢查」的方式，每月做一次。
3. **同事的權限**：同事要能看到專案的 Releases 頁才能下載，通常給 Reporter 權限即可。
4. 公司要用內部映像檔或 PyPI 鏡像時，在 Settings > CI/CD > Variables 設定 `UV_IMAGE`、`PIP_MIRROR`（需要時加 `CA_BUNDLE`）。

### 弱點檢查

<!-- 建立專案時依公司的 CI component 決定做法，改寫這一段，和 .gitlab-ci.yml、發版檢查清單第 5 項一致 -->

公司沒有提供弱點掃描的 CI component，而且公司鏡像沒有弱點資料庫，所以弱點檢查不放在 CI，發版前與每月在能連到 pypi.org 的電腦執行：

```bash
python3 scripts/audit.py
```

只檢查同事電腦會安裝的套件。有弱點時用 `uv lock --project app --upgrade-package 套件名稱` 升級，跑完測試後發布修正版。

### 在自己的電腦發布

CI 暫時連不到套件來源時的退路：

1. 在能連到 pypi.org（或鏡像）的電腦跑測試，再執行 `uv run --project app python scripts/build_release.py --wheels`。
2. 到 GitLab 的 **Deploy > Releases** 手動建立 Release，標籤用 `v版本號`，上傳 `dist/` 裡的 ZIP 和 `SHA256SUMS.txt`。

## 4. 例行維護

| 頻率 | 做什麼 |
|---|---|
| 每月 | 照「弱點檢查」做一次。有弱點就升級該套件並發布修正版 |
| 每半年 | 升級全部套件與 uv，發一個小版本；順便確認 OWNER.md 還正確、還有人在用 |
| 交接時 | 新負責人照第 1 節做一次，並在備援人陪同下發布一次 |

### 升級套件

```bash
uv lock --project app --upgrade-package 套件名稱       # 只升級一個（處理弱點時）
uv lock --project app --upgrade                       # 全部升級
uv run --project app pytest tests
python3 scripts/audit.py                              # 先檢查一次弱點（或用公司的掃描）
```

負責讀取外部檔案（PDF、Excel、圖片）的套件最需要跟上更新。

### 升級 uv

1. 到 uv 的 GitHub Release 頁，找新版本的 `.sha256` 檔。
2. 改 `app/launcher.ps1` 的 `$UvVersion` 和 `$UvSha256`，以及 `app/launcher.sh` 的 `UV_VERSION` 和各平台的 `SHA`。
3. 改 `.gitlab-ci.yml` 的 `UV_IMAGE` 版本。
4. 刪掉本機的 `runtime/` 後用 `run.bat` 啟動一次，確認能下載並通過驗證。

### 升級 Python

改 `app/.python-version`，執行 `uv lock --project app`，跑測試，再改 `.gitlab-ci.yml` 的映像檔版本。使用者更新後會自動建立新的環境。

## 5. 使用者回報問題時

請對方提供：

- 版本號（畫面左上角，或 `run.bat version`）
- `workspace/logs/app.log`（只有代號和數量，不含檔名與資料內容）
- 可以的話，一份能重現問題、已去識別化的範例

反映「很慢」時，另外請對方執行 `run.bat bench`（或 `run.bat bench --json`，結果在 `workspace/logs/bench.json`），再看 `app.log` 裡那次執行的 `timing` 那一行：

```text
timing session=x3-… kind=run total_ms=5300 open=2/900 wait=10/1200 locate=14/130 act=5/430 download=5/900 other_ms=1740
```

每一項是「次數/毫秒」：`open` 開啟與關閉網頁或 SAP、`wait` 等畫面好、`locate` 找元素、`act` 點選與輸入、`download` 下載、`read` 讀值、`show` 畫框與截圖、`user` 等使用者回答、`other_ms` 其他。bench 正常但流程的 `wait` 很大，通常是對方的網站慢；bench 也慢，就是那台電腦的問題。bench 的上限是以 Linux 測試機訂的，Windows 的數字先收集，不要直接當成錯誤。

先請對方執行 `run.bat rollback`，確認是不是新版造成的。環境壞掉時，刪除 `runtime` 資料夾重新啟動即可，workspace 不受影響。

## 6. 緊急處理

### 發現嚴重錯誤

1. 通知所有使用者先暫停使用，改回人工作業。
2. 修正後照第 3 節發布，通知大家更新。
3. 要回到上一版的行為時，把有問題的修改 revert，用新的版本號（例如 0.2.2）發布。安裝程式只會往新版更新。

## 7. 資料夾與檔案一覽

| 位置 | 用途 | 進版控 | 進發布包 |
|---|---|---|---|
| `run.bat`、`run.sh` | 使用者入口 | 是 | 是 |
| `app/` | 程式、啟動程式、起始資料、使用手冊 | 是 | 是（逐一列在 `scripts/build_release.py`） |
| `app/wheels/` | Windows 離線套件 | 否 | 是（CI 打包時下載） |
| `workspace/` | 使用者資料，第一次啟動時建立 | 否 | 否 |
| `runtime/` | uv、Python、套件 | 否 | 否 |
| `app.old/` | 使用者電腦上的上一版 | 否 | 否 |
| `docs/`、`scripts/`、`tests/` | 開發用 | 是 | 否 |
| `dist/` | 打包產物 | 否 | — |
