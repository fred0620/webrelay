"""跑測試的入口：開發中只跑這次改動會影響的，回報完成前跑全部。兩種都會平行跑。

    uv run --project app --group ui python scripts/check.py          # 上次通過之後改到的部分
    uv run --project app --group ui python scripts/check.py --all    # 全部測試，回報完成前跑一次
    uv run --project app --group ui python scripts/check.py --list   # 只看會跑哪些，不執行

怎麼決定跑哪些：
- 不開瀏覽器的測試全部加起來只要十幾秒，改了程式就全部跑，不挑。
- 開瀏覽器的測試檔（SLOW）很慢，才照下面的 RULES 挑。不認得的檔案一律跑全部。
- 「改到」是跟上次通過時比；第一次跑，或還沒通過過，就跟 main 比。失敗時不記錄，下次會再跑一次。

標了 @pytest.mark.serial 的測試在量時間或 CPU，和別的測試一起跑會不準，所以留到最後一個一個跑。
新增慢的測試檔時要加進 SLOW 與 RULES，tests/test_check.py 會提醒。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from fnmatch import fnmatchcase
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAMP = ROOT / ".pytest_cache" / "check-passed.json"   # 已在 .gitignore

COLLECT = {"tests/test_web_collect.py", "tests/test_collect_levels.py", "tests/test_batch_run.py",
           "tests/test_item_sets.py", "tests/test_snapshots.py",
           "tests/test_collect_session.py", "tests/test_collect_pages.py", "tests/test_collect_steps.py", "tests/ui/test_collect_real.py"}   # 0.5 起的批次流程
GUIDE = {"tests/test_item_steps.py", "tests/test_item_choices.py", "tests/test_item_buttons.py",
         "tests/test_e2e_backend.py", "tests/ui/test_e2e_ui.py"}   # 一步一步的流程
DRIVER = {"tests/test_web_driver_browser.py"}
BENCH = {"tests/test_bench.py"}
SCREEN = {"tests/ui/test_collect_cards.py", "tests/ui/test_card_contract.py", "tests/ui/test_collect_real.py",
          "tests/ui/test_frontend.py", "tests/ui/test_downloads.py", "tests/ui/test_smoke.py"}
SLOW = COLLECT | GUIDE | DRIVER | BENCH | SCREEN

# 由上往下，第一個符合的算數（* 也包含子資料夾）。依據是 2026-12-22 實測每個測試檔執行到哪些程式。
RULES: list[tuple[str, set[str]]] = [
    ("app/webrelay/contracts/*", SLOW),
    ("app/webrelay/drivers/_sap_com.py", set()),
    ("app/webrelay/drivers/sap.py", set()),
    ("app/webrelay/drivers/login_import.py", DRIVER),
    ("app/webrelay/drivers/web_collect.py", COLLECT | BENCH),
    ("app/webrelay/drivers/_web_collect.js", COLLECT | BENCH),
    ("app/webrelay/drivers/_web_snapshot.js", COLLECT),
    ("app/webrelay/drivers/_web_items.js", COLLECT),
    ("app/webrelay/drivers/*", COLLECT | GUIDE | DRIVER | BENCH),
    ("app/webrelay/downloads.py", COLLECT | GUIDE | DRIVER | BENCH),
    ("app/webrelay/filenames.py", COLLECT | GUIDE | DRIVER | BENCH),
    ("app/webrelay/engine/batch_run.py", COLLECT),
    ("app/webrelay/engine/level_log.py", COLLECT),
    ("app/webrelay/engine/repeats.py", COLLECT),
    ("app/webrelay/engine/cards.py", {"tests/test_collect_session.py", "tests/test_collect_pages.py", "tests/test_collect_steps.py", "tests/ui/test_collect_real.py", "tests/ui/test_collect_cards.py"}),
    ("app/webrelay/engine/collect.py", {"tests/test_collect_session.py", "tests/test_collect_pages.py", "tests/test_collect_steps.py", "tests/ui/test_collect_real.py"}),
    ("app/webrelay/engine/actions.py", GUIDE | DRIVER | BENCH),
    ("app/webrelay/engine/*", GUIDE | BENCH),
    ("app/webrelay/rules/*", COLLECT | BENCH),
    ("app/webrelay/model/folders.py", COLLECT),
    ("app/webrelay/model/snapshots.py", COLLECT),
    ("app/webrelay/model/*", GUIDE | BENCH),
    ("app/webrelay/outputs/batch.py", COLLECT),
    ("app/webrelay/outputs/_values.py", COLLECT | GUIDE | BENCH),
    ("app/webrelay/outputs/*", GUIDE | BENCH),
    ("app/webrelay/hub.py", GUIDE | {"tests/ui/test_collect_real.py"}),
    ("app/webrelay/logs.py", GUIDE),
    ("app/webrelay/server.py", GUIDE | SCREEN | {"tests/test_batch_run.py"}),
    ("app/webrelay/web/*", SCREEN | {"tests/ui/test_e2e_ui.py"}),
    ("app/webrelay/demo/*", COLLECT | GUIDE | DRIVER | BENCH),
    ("app/webrelay/playground/*", COLLECT | GUIDE | DRIVER | BENCH),   # 編號頁面另外處理，見 slow_tests_for
    ("app/webrelay/shell/*", set()),
    ("app/webrelay/wiring.py", {"tests/test_collect_session.py"}),
    ("app/webrelay/bench.py", BENCH),
    ("app/webrelay/__main__.py", BENCH),
    ("app/webrelay/__init__.py", set()),
    ("app/webrelay/paths.py", SLOW),
    ("app/examples/*", {"tests/test_e2e_backend.py"} | BENCH),
    ("app/launcher.*", set()),
    ("run.*", set()),
    ("scripts/dev_mock.py", SCREEN),
    ("scripts/dev_collect.py", {"tests/ui/test_collect_cards.py"}),
    ("scripts/*", set()),
    ("docs/contracts.md", set()),
    ("tests/ui/conftest.py", SCREEN | {"tests/ui/test_e2e_ui.py"}),
    ("tests/ui/uihelpers.py", SCREEN | {"tests/ui/test_e2e_ui.py"}),
    ("tests/release/*", set()),
    ("tests/item_pages.py", {"tests/test_item_sets.py"}),
]
# 改了也不影響測試結果
IGNORED = ["docs/*", "*.md", "app/user-guide.html", "app/update-guide.html", "tests/ui/screens/*", ".github/*", ".gitlab-ci.yml",
           ".gitignore", ".gitattributes"]

# 測試會讀的文件
TESTED_DOCS = {"docs/contracts.md"}


def git(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ROOT, input=stdin, capture_output=True,
                          text=True, encoding="utf-8", check=True).stdout


def snapshot() -> dict[str, str]:
    """目前每個檔案的內容代號，包含還沒 commit 與還沒加進 git 的檔案。"""
    listed = set(git("ls-files", "-z", "-co", "--exclude-standard").split("\0")) - {""}
    files = sorted(p for p in listed if (ROOT / p).is_file())
    return dict(zip(files, git("hash-object", "--stdin-paths", stdin="\n".join(files) + "\n").split()))


def main_snapshot() -> dict[str, str] | None:
    """和 main 分開時的檔案內容；找不到 main 就回傳 None。"""
    for name in ("origin/main", "main"):
        try:
            base = git("merge-base", "HEAD", name).strip()
        except subprocess.CalledProcessError:
            continue
        entries = (line.split("\t", 1) for line in git("ls-tree", "-r", "-z", base).split("\0") if line)
        return {path: meta.split()[2] for meta, path in entries}
    return None


def test_files() -> list[str]:
    return sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("test_*.py"))


def rule_for(path: str) -> set[str] | None:
    return next((tests for pattern, tests in RULES if fnmatchcase(path, pattern)), None)


def _using(path: str) -> set[str]:
    """這個測試檔，加上從它 import 共用工具的測試檔。"""
    name = re.compile(rf"^\s*(?:from|import) {re.escape(Path(path).stem)}\b", re.M)
    return {path} | {t for t in test_files() if name.search((ROOT / t).read_text(encoding="utf-8"))}


def slow_tests_for(path: str) -> set[str] | None:
    """改了這個檔案要跑哪些慢的測試；None 是不認得，要跑全部。"""
    if fnmatchcase(path, "tests/*test_*.py"):
        return _using(path) & SLOW
    page = re.fullmatch(r"app/webrelay/playground/(?:js/)?(\d\d-).+", path)
    if page:   # 只跑提到這一頁的測試；工具自己也用到的頁面照 RULES
        def mentions(p: Path) -> bool:
            return bool(re.search(rf"(?<!\d){page[1]}[a-z]", p.read_text(encoding="utf-8")))   # 不要對到日期 2026-
        tool = [*(ROOT / "app/webrelay").glob("*.py"), *(ROOT / "app/webrelay/demo").glob("*.py"),
                *(ROOT / "app/examples").rglob("*.json")]
        if not any(mentions(p) for p in tool):
            return {t for t in SLOW if mentions(ROOT / t)}
    return rule_for(path)


def select(changed: list[str]) -> tuple[list[str], list[str]]:
    """回傳（要跑的測試檔, 不認得的檔案）。"""
    code = [p for p in changed if not any(fnmatchcase(p, pattern) for pattern in IGNORED) or p in TESTED_DOCS]
    if not code:
        return [], []
    slow: set[str] = set()
    unknown = []
    for path in code:
        found = slow_tests_for(path)
        if found is None:
            unknown.append(path)
        else:
            slow |= found
    everything = test_files()
    return (everything if unknown else [t for t in everything if t not in SLOW or t in slow]), unknown


def workers() -> int:
    """大多在等網頁，不是在算，所以核心少也值得多開；上限是避免瀏覽器開太多吃光記憶體。"""
    return min(8, max(6, os.cpu_count() or 6))


def run(tests: list[str], count: int) -> tuple[bool, list[str]]:
    """回傳（是否通過, 因為沒有瀏覽器而略過的原因）。"""
    ok, missing = True, []
    # 只能用 load：每個行程照原順序拿測試。worksteal 會打亂順序，畫面測試共用的瀏覽器還開著就輪到自己開瀏覽器的測試，
    # 同一個行程開兩個 Playwright 會失敗（顯示「無法開啟 Chrome 專用視窗」）。
    phases = [("可以平行的", ["-m", "not serial", "-n", str(count), "--dist", "load"]),
              ("量時間的（一個一個跑）", ["-m", "serial"])]
    with tempfile.TemporaryDirectory() as folder:
        for number, (label, options) in enumerate(phases):
            print(f"\n== {label}測試 ==", flush=True)
            report = Path(folder) / f"{number}.xml"
            code = subprocess.run([sys.executable, "-m", "pytest", "-q", "--show-capture=no", f"--junitxml={report}",
                                   *options, *tests], cwd=ROOT).returncode
            if code not in (0, 5):   # 5：這一段沒有測試
                ok = False
            if report.exists():
                reasons = [s.get("message", "") for s in ElementTree.parse(report).iter("skipped")]
                missing += [r for r in reasons if re.search("瀏覽器|playwright|Edge|Chrome", r)]
    return ok, sorted(set(missing))


def main() -> int:
    parser = argparse.ArgumentParser(description="跑測試：預設只跑這次改動會影響的")
    parser.add_argument("--all", action="store_true", help="全部測試（回報完成前）")
    parser.add_argument("--list", action="store_true", help="只列出會跑哪些，不執行")
    parser.add_argument("-n", type=int, default=workers(), help="同時跑幾個（預設依電腦核心數，6 到 8）")
    args = parser.parse_args()

    now = snapshot()
    if args.all:
        tests = test_files()
        print(f"全部測試：{len(tests)} 個檔案")
    else:
        try:
            before, since = json.loads(STAMP.read_text(encoding="utf-8")), "上次通過"
        except (OSError, ValueError):
            before, since = main_snapshot(), "main"
        if before is None:
            print("找不到可以比較的版本，改跑全部測試")
            before = {}
        changed = sorted(p for p in now.keys() | before.keys() if now.get(p) != before.get(p))
        tests, unknown = select(changed)
        print(f"跟{since}比，改了 {len(changed)} 個檔案")
        if unknown:
            print("不確定會影響什麼，所以跑全部：" + "、".join(unknown[:5]))
        if not tests:
            print("沒有改到會影響測試的檔案，不用跑")
            return 0
        slow = [t for t in tests if t in SLOW]
        print(f"要跑 {len(tests)} 個測試檔，其中開瀏覽器的有 {len(slow)} 個" + "".join(f"\n  {t}" for t in slow))
    if args.list:
        return 0

    started = time.monotonic()
    ok, missing = run(tests, args.n)
    print(f"\n共 {time.monotonic() - started:.0f} 秒")
    if not ok:
        print("測試沒有通過，請修正後再跑一次")
        return 1
    if missing:
        print("有測試因為沒有瀏覽器而略過，不算通過：" + "；".join(missing))
        return 1
    if snapshot() != now:
        print("測試通過，但執行期間有檔案改變，請再跑一次")
        return 1
    STAMP.parent.mkdir(exist_ok=True)
    STAMP.write_text(json.dumps(now, ensure_ascii=False), encoding="utf-8")
    print("通過" if args.all else "這次改到的部分通過。回報完成前要再跑一次 --all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
