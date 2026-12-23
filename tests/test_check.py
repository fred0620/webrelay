"""scripts/check.py：挑測試的規則。漏挑會讓壞掉的程式看起來通過，所以每個檔案都要對得到規則。"""
import re

import check


def _slow(*paths):
    tests, unknown = check.select(list(paths))
    assert not unknown
    return {t for t in tests if t in check.SLOW}


def test_every_program_file_has_a_rule():
    files = [p for p in check.snapshot() if p.startswith(("app/webrelay/", "scripts/"))]
    assert len(files) > 100
    assert [p for p in files if check.rule_for(p) is None] == []


def test_rules_point_to_existing_files():
    files = check.snapshot()
    assert check.SLOW <= set(check.test_files())
    assert [pattern for pattern, _ in check.RULES
            if not any(check.fnmatchcase(p, pattern) for p in files)] == []


def test_browser_tests_are_listed_as_slow():
    """新的測試檔用到真瀏覽器時，要決定改了什麼才跑它。"""
    opens = re.compile(r"headless=True|open_page|def test_\w+\((?:.*, )?page\b")
    quick = {"tests/test_check.py", "tests/test_browser_host.py", "tests/test_click_outcome.py",   # 加起來幾秒，每次都跑
             "tests/test_login_import.py", "tests/test_tabs_attach.py", "tests/test_web_driver_logic.py",
             "tests/test_flow_folders.py"}
    found = {t for t in check.test_files() if opens.search((check.ROOT / t).read_text(encoding="utf-8"))}
    assert found - quick - check.SLOW == set()


def test_docs_need_no_tests():
    assert check.select(["docs/handoff.md", "AGENTS.md", "tests/ui/screens/dialog.png"]) == ([], [])
    assert "tests/test_card_contract_doc.py" in check.select(["docs/contracts.md"])[0]      # 測試會讀這一份
    assert check.select(["app/webrelay/web/index.html"])[0] and check.select(["app/webrelay/playground/02-list.html"])[0]


def test_quick_tests_always_run():
    tests, _ = check.select(["app/webrelay/shell/geometry.py"])
    assert set(tests) == set(check.test_files()) - check.SLOW


def test_only_related_browser_tests_run():
    assert _slow("app/webrelay/web/css/app.css") == check.SCREEN | {"tests/ui/test_e2e_ui.py"}
    assert _slow("app/webrelay/rules/dates.py") == check.COLLECT | check.BENCH
    assert "tests/test_web_collect.py" not in _slow("app/webrelay/engine/build.py")
    assert _slow("app/webrelay/playground/26-optional.html") == {"tests/test_collect_levels.py"}
    assert check.BENCH <= _slow("app/webrelay/playground/js/02-list.js")


def test_shared_test_helpers_rerun_their_users():
    assert {"tests/test_web_collect.py", "tests/test_item_steps.py", "tests/test_collect_levels.py",
            "tests/test_item_choices.py", "tests/test_item_buttons.py",
            "tests/test_item_sets.py", "tests/test_snapshots.py"} == _slow(
        "tests/test_web_collect.py")


def test_unknown_file_runs_everything():
    for path in ("app/uv.lock", "app/pyproject.toml", "tests/conftest.py", "something/new.py"):
        assert check.select([path]) == (check.test_files(), [path])
