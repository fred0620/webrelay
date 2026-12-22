import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "scripts")]


def pytest_configure(config):
    config.addinivalue_line("markers", "serial: 量時間或 CPU，不能和其他測試一起跑（見 scripts/check.py）")
