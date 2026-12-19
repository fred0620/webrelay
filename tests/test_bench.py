"""速度測試指令（0.3.1 §2.6）：判斷與輸出，以及用真的瀏覽器跑一次短版。"""
from __future__ import annotations

import json
import shutil
import sys

import pytest

from webrelay import __main__ as cli
from webrelay import bench, paths

USAGE = {g: {"idle_cpu_pct": 1.0, "missing_cpu_pct": 2.0, "memory_mb": 30.0} for g in bench.GROUPS}


def test_report_marks_over_budget():
    results = [bench.Result("a", "快的項目", 4.2, "秒", 5), bench.Result("b", "慢的項目", 61, "毫秒", 50),
               bench.Result("c", "沒有上限", 9, "秒")]
    assert [r.ok for r in results] == [True, False, True]
    text = bench.format_report(results, USAGE)
    assert "快的項目（上限 5 秒）" in text and "有 1 項超過上限" in text
    assert next(line for line in text.splitlines() if "慢的項目" in line).strip().startswith("超過")
    assert "全部在上限內" in bench.format_report(results[:1], USAGE)


def test_processes_are_grouped_by_kind():
    assert bench.group_of("node.exe") == bench.group_of("node") == "Playwright"
    assert bench.group_of("msedge.exe") == bench.group_of("chrome") == "瀏覽器"


def test_command_passes_json_flag_and_exit_code(monkeypatch):
    seen = []
    monkeypatch.setattr(bench, "run", lambda write_json=False: seen.append(write_json) or 1)
    monkeypatch.setattr(sys, "argv", ["webrelay", "bench", "--json"])
    assert cli.main() == 1
    monkeypatch.setattr(sys, "argv", ["webrelay", "bench"])
    cli.main()
    assert seen == [True, False]


def test_browser_problem_is_explained_without_traceback(monkeypatch, capsys):
    from webrelay.contracts.driver import DriverError

    def broken(*_args):
        raise DriverError("找不到 Edge 或 Chrome")
    monkeypatch.setattr(bench, "measure_driver", broken)
    assert bench.run() == 1
    assert "速度測試沒有完成：找不到 Edge 或 Chrome" in capsys.readouterr().out


@pytest.mark.skipif(not (shutil.which("google-chrome") or shutil.which("msedge") or shutil.which("chromium")),
                    reason="找不到瀏覽器")
def test_bench_runs_and_keeps_out_of_user_data(tmp_path, monkeypatch, capsys):
    """只確認會跑完、數字齊全、不動使用者的流程與輸出；快慢由正式的 bench 判斷，不在這裡卡。"""
    home = tmp_path / "workspace"
    monkeypatch.setattr(paths, "WORKSPACE", home)
    for name in ("OUTPUT", "LOGS", "FLOWS", "RUNS"):
        monkeypatch.setattr(paths, name, home / name.lower())
    monkeypatch.setattr(bench, "IDLE_SECONDS", 1)
    monkeypatch.setattr(bench, "MISSING_SECONDS", 1)
    assert bench.run(write_json=True) in (0, 1)
    out = capsys.readouterr().out
    assert "workspace/logs/bench.json" in out and str(tmp_path) not in out
    data = json.loads((home / "logs" / "bench.json").read_text(encoding="utf-8"))
    values = {r["key"]: r["value"] for r in data["results"]}
    assert {"flow_normal_s", "flow_polling_s", "flow_newtab_s", "locate_ms", "idle_cpu_pct", "memory_mb"} <= set(values)
    assert values["newtab_tabs_left"] == 1 and values["flow_normal_s"] > 0 and values["memory_mb"] > 0
    assert set(data["processes"]) == set(bench.GROUPS)
    assert list((home / "output").iterdir()) == [] and list((home / "runs").iterdir()) == []
    assert (home / "flows" / "demo-pdf-list.json").is_file()     # 第一次就跑 bench，起始資料也要在
    assert str(tmp_path) not in json.dumps(data)
