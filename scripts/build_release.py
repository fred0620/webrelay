"""打包發布用的 ZIP。

    uv run --project app python scripts/build_release.py                  只打包程式（測試用）
    uv run --project app python scripts/build_release.py --wheels         附上 Windows 離線套件（正式發布）

輸出到 dist/：
    webrelay-<版本>.zip 解壓後是 run.bat、run.sh 和 app/，不含 workspace 與 runtime。
                            使用者把它放進工具資料夾，雙擊 run.bat 就會安裝
    SHA256SUMS.txt

只打包明確列出的檔案，測試、腳本、開發文件和任何資料都不會進到發布包。
離線套件下載後逐一比對 uv.lock 的 SHA256，不符就停止。
版本號只寫在 app/pyproject.toml；CHANGELOG.md 一定要有這個版本的段落，否則不給發布。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
NAME = "webrelay"
TOP_FILES = ["run.bat", "run.sh"]
APP_FILES = ["launcher.ps1", "launcher.sh", "pyproject.toml", "uv.lock", ".python-version",
             "user-guide.html", "update-guide.html", "flow-spec.md"]
APP_DIRS = ["webrelay", "examples"]  # 新增要發布的資料夾時加在這裡
SKIP = {"__pycache__", ".DS_Store"}
# 只給測試與開發用、不進發布包的檔案（相對於 app/）
EXCLUDE = {"webrelay/contracts/fake.py", "webrelay/contracts/fixtures", "webrelay/web/vendor/stageshow/notes",
           "webrelay/web/vendor/stageshow/tokens.json"}
WINDOWS_TEXT = {".bat", ".cmd", ".ps1"}
WINDOWS_PLATFORM = ("x86_64-pc-windows-msvc", "win_amd64")


def read_version() -> str:
    text = (APP / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"', text, re.MULTILINE)
    if not match:
        sys.exit("app/pyproject.toml 的版本號要是 x.y.z 格式")
    return match.group(1)


def check_changelog(version: str) -> None:
    """CHANGELOG.md 一定要有這個版本的條列，同事才知道這版改了什麼。"""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    match = re.search(rf"^## \[?{re.escape(version)}\]?.*?$(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if not match:
        sys.exit(f"CHANGELOG.md 沒有 {version} 的段落，請先寫好這版改了什麼")
    if not any(line.strip().startswith("- ") for line in match.group(1).splitlines()):
        sys.exit(f"CHANGELOG.md 的 {version} 段落沒有任何條列")


def check_tag(version: str) -> None:
    tag = os.environ.get("CI_COMMIT_TAG")
    if tag and tag.lstrip("v") != version:
        sys.exit(f"標籤 {tag} 和 app/pyproject.toml 的版本 {version} 不一致")


def excluded(path: Path) -> bool:
    rel = path.relative_to(APP).as_posix() if path.is_relative_to(APP) else ""
    return any(rel == e or rel.startswith(e + "/") for e in EXCLUDE)


def copy_tree(source: Path, target: Path) -> None:
    for path in sorted(source.rglob("*")):
        if any(part in SKIP for part in path.relative_to(source).parts) or path.suffix == ".pyc":
            continue
        if excluded(path):
            continue
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)


def normalize_newlines(path: Path) -> None:
    """不管在哪個系統打包，Windows 腳本都用 CRLF，shell 腳本都用 LF。"""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if path.suffix in WINDOWS_TEXT:
        data = data.replace(b"\n", b"\r\n")
    path.write_bytes(data)


def run(command: list[str]) -> None:
    print("  $", " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=ROOT)


def _norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def sdist_only() -> dict[str, dict]:
    """uv.lock 裡只有原始碼包（sdist）、沒有任何 wheel 的套件，例如 proxy-tools。
    回傳 {正規化名稱: {"version", "file", "hash"}}。"""
    lock = tomllib.loads((APP / "uv.lock").read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for package in lock.get("package", []):
        sdist = package.get("sdist")
        if package.get("wheels") or not sdist or "url" not in sdist:
            continue
        out[_norm_name(package["name"])] = {
            "version": package["version"],
            "file": unquote(Path(urlparse(sdist["url"]).path).name),
            "hash": str(sdist.get("hash", "")).split(":", 1)[-1],
        }
    return out


def split_requirements(lines: list[str], sources: dict[str, dict]) -> tuple[list[str], list[str]]:
    """把 requirements 分成「直接下載 wheel」與「只有 sdist、要在打包機 build」兩份。"""
    binary, build = [], []
    for line in lines:
        text = line.split("#", 1)[0].strip()
        if not text:
            continue
        name = _norm_name(re.split(r"[=<>!~;\[ ]", text, maxsplit=1)[0])
        (build if name in sources else binary).append(text)
    return binary, build


def build_pure_wheel(requirement: str, sources: dict[str, dict], target: Path, temp: Path) -> str:
    """下載 sdist、比對 uv.lock 的 SHA256，再 build 成 wheel 放進 target。只接受純 Python（none-any）。"""
    name = _norm_name(re.split(r"[=<>!~;\[ ]", requirement, maxsplit=1)[0])
    info = sources[name]
    folder = temp / f"sdist-{name}"
    folder.mkdir(parents=True, exist_ok=True)
    run(["uv", "run", "--no-project", "--with", "pip", "python", "-m", "pip", "download", "--quiet",
         "--disable-pip-version-check", "--no-deps", "--no-binary=:all:", f"{name}=={info['version']}",
         "-d", str(folder)])
    sdist = folder / info["file"]
    if not sdist.exists() or sha256(sdist) != info["hash"]:
        sys.exit(f"{info['file']} 的 SHA256 和 uv.lock 不符，不打包")
    before = {p.name for p in target.glob("*.whl")}
    run(["uv", "build", "--wheel", "--quiet", "--out-dir", str(target), str(sdist)])
    built = [p.name for p in target.glob("*.whl") if p.name not in before]
    if len(built) != 1 or not built[0].endswith("-none-any.whl"):
        sys.exit(f"{info['file']} 不是純 Python 套件，不能在打包機 build")
    return built[0]


def download_wheels(target: Path) -> set[str]:
    """下載 Windows 64 位元、對應 Python 版本的套件檔，版本完全依照 uv.lock。
    只有 sdist 的純 Python 套件先驗證 SHA256，再在打包機 build 成 wheel。回傳 build 出來的檔名。"""
    python_version = (APP / ".python-version").read_text(encoding="utf-8").strip()
    target.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as temp:
        universal = Path(temp) / "universal.txt"
        run(["uv", "export", "--project", str(APP), "--frozen", "--no-dev", "--no-hashes",
             "--no-emit-project", "--quiet", "--output-file", str(universal)])
        requirements = target / "requirements.txt"
        # 依 Windows 的條件挑出要用的套件；全部都已鎖版本，不會解出不同的版本
        run(["uv", "pip", "compile", str(universal), "--python-platform", WINDOWS_PLATFORM[0],
             "--python-version", python_version, "--no-header", "--no-annotate", "--quiet",
             "--output-file", str(requirements)])
        sources = sdist_only()
        binary, to_build = split_requirements(requirements.read_text(encoding="utf-8").splitlines(), sources)
        binary_file = Path(temp) / "binary.txt"
        binary_file.write_text("\n".join(binary) + "\n", encoding="utf-8")
        run(["uv", "run", "--no-project", "--with", "pip", "python", "-m", "pip", "download",
             "--quiet", "--disable-pip-version-check", "--no-deps", "--only-binary=:all:",
             "--platform", WINDOWS_PLATFORM[1], "--python-version", python_version,
             "--implementation", "cp", "-r", str(binary_file), "-d", str(target)])
        return {build_pure_wheel(req, sources, target, Path(temp)) for req in to_build}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_zip(stage: Path, archive: Path) -> None:
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(stage.rglob("*")):
            if path.is_dir():
                continue
            name = f"{stage.name}/{path.relative_to(stage).as_posix()}"
            info = zipfile.ZipInfo(name, date_time=time.localtime(path.stat().st_mtime)[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.suffix == ".sh" else 0o644) << 16
            bundle.writestr(info, path.read_bytes())


def locked_hashes() -> dict[str, str]:
    """uv.lock 記錄的每個套件檔的 SHA256，以檔名對照。"""
    lock = tomllib.loads((APP / "uv.lock").read_text(encoding="utf-8"))
    hashes: dict[str, str] = {}
    for package in lock.get("package", []):
        for item in [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]:
            if "url" in item and str(item.get("hash", "")).startswith("sha256:"):
                hashes[unquote(Path(urlparse(item["url"]).path).name)] = item["hash"].split(":", 1)[1]
    return hashes


def verify_wheels(target: Path, built: set[str] | None = None) -> None:
    """下載的套件檔必須和 uv.lock 記錄的完全相同，鏡像或 PyPI 上的檔案被換掉時就不打包。
    built：從已驗證的 sdist 在打包機 build 出來的 wheel（uv.lock 沒有它的雜湊）。"""
    expected = locked_hashes()
    built = built or set()
    problems = []
    files = sorted(path for path in target.iterdir() if path.suffix in (".whl", ".gz", ".zip"))
    for path in files:
        digest = expected.get(path.name)
        if path.name in built:
            continue
        if digest is None:
            problems.append(f"{path.name} 不在 uv.lock 裡")
        elif sha256(path) != digest:
            problems.append(f"{path.name} 的 SHA256 和 uv.lock 不符")
    if problems:
        sys.exit("離線套件驗證失敗，不打包：\n  " + "\n  ".join(problems))
    print(f"離線套件 {len(files)} 個，都和 uv.lock 的 SHA256 相符")


def build(out: Path, wheels: bool) -> Path:
    version = read_version()
    check_tag(version)
    check_changelog(version)
    stage = out / f"{NAME}-{version}"
    shutil.rmtree(out, ignore_errors=True)
    (stage / "app").mkdir(parents=True)

    for name in TOP_FILES:
        shutil.copy2(ROOT / name, stage / name)
    for name in APP_FILES:
        shutil.copy2(APP / name, stage / "app" / name)
    for name in APP_DIRS:
        copy_tree(APP / name, stage / "app" / name)
    for path in stage.rglob("*"):
        if path.is_file() and path.suffix in WINDOWS_TEXT | {".sh"}:
            normalize_newlines(path)
    if wheels:
        print("下載 Windows 離線套件...")
        built = download_wheels(stage / "app" / "wheels")
        verify_wheels(stage / "app" / "wheels", built)

    archive = out / f"{stage.name}.zip"
    write_zip(stage, archive)
    digest = sha256(archive)
    (out / "SHA256SUMS.txt").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    shutil.rmtree(stage)
    size = archive.stat().st_size / 1024 / 1024
    print(f"完成：{archive}（{size:.1f} MB）\nSHA256 {digest}")
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT / "dist"))
    parser.add_argument("--wheels", action="store_true", help="附上 Windows 離線套件，使用者不需要連到 PyPI")
    args = parser.parse_args()
    build(Path(args.out), args.wheels)


if __name__ == "__main__":
    main()
