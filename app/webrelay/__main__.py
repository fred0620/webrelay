"""指令列入口。

    python -m webrelay                開啟工具（桌面側邊欄；不能開桌面視窗時用瀏覽器）
    python -m webrelay --browser      強制用瀏覽器開啟
    python -m webrelay doctor         檢查環境
    python -m webrelay sap-probe      SAP 診斷：連線、session、目前畫面前 30 個元素（不顯示欄位值）
    python -m webrelay bench [--json] 速度測試：用內建測試場量速度、CPU 與記憶體
    python -m webrelay --version      顯示版本

指令列模式不能停下來等使用者輸入。
"""
from __future__ import annotations

import argparse
import platform
import sys

REQUIRED = ("flask", "openpyxl", "playwright", "psutil", "regex", "webview", "yaml")  # 新增套件時加在這裡


def _command_doctor(_args) -> int:
    from . import __version__, paths

    print(f"WebRelay {__version__}，Python {platform.python_version()}，{platform.system()}")
    print(f"資料位置：{paths.WORKSPACE}")
    healthy = True
    for name in REQUIRED:
        try:
            __import__(name)
            print(f"  OK   {name}")
        except ImportError as exc:
            healthy = False
            print(f"  缺少 {name}：{exc}")
    if sys.platform == "win32":
        try:
            __import__("win32com.client")
            print("  OK   pywin32（SAP、Excel）")
        except ImportError as exc:
            healthy = False
            print(f"  缺少 pywin32：{exc}")
    try:
        from .shell import desktop_unavailable_reason
        reason = desktop_unavailable_reason()
        print("  OK   桌面視窗" if reason is None else f"  注意 桌面視窗無法使用（{reason}），會改用瀏覽器")
    except Exception as exc:  # noqa: BLE001 doctor 只回報，不中斷
        print(f"  注意 無法檢查桌面視窗：{type(exc).__name__}")
    from .drivers import web as _web  # noqa: F401  確認驅動能載入
    print("  OK   網頁驅動")
    return 0 if healthy else 1


def _command_sap_probe(_args) -> int:
    try:
        from .drivers.sap import probe
    except ImportError:
        print("這台電腦不能使用 SAP 驅動")
        return 1
    try:
        for line in probe():
            print(line)
    except Exception as exc:  # noqa: BLE001 給人看的診斷，不印細節以外的東西
        print(f"SAP 診斷失敗：{exc}")
        return 1
    return 0


def _command_bench(args) -> int:
    from .bench import run

    return run(write_json=args.json)


def main() -> int:
    from . import __version__

    parser = argparse.ArgumentParser(prog="webrelay", description="WebRelay")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="只啟動服務，不開視窗（測試用）")
    parser.add_argument("--browser", action="store_true", help="用瀏覽器開啟，不用桌面側邊欄")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("doctor", help="檢查環境")
    commands.add_parser("sap-probe", help="SAP 診斷")
    bench = commands.add_parser("bench", help="速度測試")
    bench.add_argument("--json", action="store_true", help="另外寫一份 workspace/logs/bench.json")
    args = parser.parse_args()
    if args.command == "doctor":
        return _command_doctor(args)
    if args.command == "sap-probe":
        return _command_sap_probe(args)
    if args.command == "bench":
        return _command_bench(args)
    from .server import serve

    serve(args.port, open_browser=not args.no_browser, desktop=not args.browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
