"""Package MaaQQReader source, quickstart prompts, and MaaFramework runtime for GitHub Releases.

Usage:
    python scripts/package_release.py [--version 2026.11.28] [--output-dir dist] [--no-runtime]

Strictly excludes personal local configs (`configs/qqreader.local.json`), logs,
screenshots (`runtime/`, `configs/runtime/`), virtual environments (`.venv/`),
temporary agent files (`_agent/`), and `*.bak*` backups.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import zipfile
from pathlib import Path
from typing import Dict, Optional

ROOT = Path(__file__).resolve().parents[1]

#: Active production & utility scripts included in releases (no one-off scratch probes).
INCLUDED_SCRIPTS = (
    "adb_guard.py",
    "auto_read_30min.py",
    "build-gui-exe.cmd",
    "build_mfa_interface.py",
    "daily_all.py",
    "dynamic_plan.py",
    "live_captcha_auto.py",
    "live_sendevent.py",
    "mvp_ad_flow.py",
    "mvp_daily.py",
    "package_release.py",
    "run_game_flow.py",
    "run_maa_ad.py",
    "run_task.py",
    "run_weekly_burst.py",
    "setup_env.py",
    "win_capture.py",
)

ROOT_FILES = (
    "README.md",
    "PROMPTS.md",
    "CHANGELOG.md",
    "AGENTS.md",
    "pyproject.toml",
    "requirements.txt",
    "启动QQReaderGUI.cmd",
    "调试QQReader.cmd",
)

CONFIG_FILES = (
    "configs/qqreader.example.json",
    "configs/qqreader.example.yaml",
)

MFA_FILES = (
    "mfa/interface.json",
    "mfa/resource/pipeline/qqreader.json",
    "mfa/agent/main.py",
)

FORBIDDEN_PREFIXES = (
    "runtime/",
    "configs/runtime/",
    ".venv/",
    "venv/",
    "_agent/",
    "_backup_",
    "pytest-of-",
)

FORBIDDEN_SUBSTRINGS = (
    "qqreader.local.json",
    ".bak",
    ".codex_before_",
    "__pycache__/",
)


def build_usage_note(version: str) -> str:
    return f"""QQReader (MaaQQReader) {version} Windows 整合发布包

============================================================
一、最快上手方式（推荐交给 AI 助手自动配置）
============================================================
解压本包到任意目录（支持中文和空格路径）后，打开目录内的 PROMPTS.md
（或 prompts/01-install-and-configure.md），把提示词复制给 Claude Code /
Codex / Cursor / Antigravity / Trae 等 AI 助手即可自动完成配置与体检。

============================================================
二、手动 3 步快速开始
============================================================
前置条件：
  1. Windows 10/11
  2. Python 3.10+（官方安装包需勾选 tcl/tk 以支持内置 GUI）
  3. 安卓模拟器（推荐 MuMu 模拟器 12，亦支持雷电 9 / BlueStacks 5 / 夜神 / 逍遥）
     分辨率设为：竖屏 720x1280、240 DPI，并在模拟器中安装且登录 QQ 阅读。

步骤：
  1. 在本目录打开 PowerShell / 终端，创建独立虚拟环境、安装滑块依赖并自动生成本机配置：
       python scripts\\setup_env.py --create-venv --install-deps --mirror --init-config
  2. 启动模拟器后执行联机与分辨率体检：
       python scripts\\setup_env.py --doctor
  3. 双击 启动QQReaderGUI.cmd 打开桌面控制台：
       - 首次使用请先点侧栏「选择1分钟试跑」→「直接运行已选」确认环境正常；
       - 日常使用点「一键执行今日任务」即可。

排障与调试：
  双击 调试QQReader.cmd 可进行环境体检、冷重启、页面识别检查、单任务运行与单元测试。

============================================================
三、本整合包包含内容
============================================================
- 完整源码（qqreader/、gui/、scripts/ 核心脚本）
- 内置 MaaFramework 运行时 DLL、Agent 与 OCR 模型（dev/）
- 便携听书运行器（scripts/run_maa_ad.py，无需旧备份目录）
- 配置模板（configs/qqreader.example.json / .yaml）
- 快速上手提示词库（PROMPTS.md、prompts/、.claude/skills/）
- 完整文档（README.md、docs/）与单元测试（tests/）
- 完整性清单（MANIFEST.sha256.json）

本包严格不含任何个人配置、运行日志、截图、账号信息或临时备份文件。
"""


def _is_clean_file(rel_posix: str) -> bool:
    if rel_posix.startswith(FORBIDDEN_PREFIXES):
        return False
    for bad in FORBIDDEN_SUBSTRINGS:
        if bad in rel_posix:
            return False
    if rel_posix.endswith((".pyc", ".pyo", ".log", ".zip", ".sha256")):
        return False
    return True


def collect_release_files(
    root: Path = ROOT,
    *,
    version: str,
    include_runtime: bool = True,
) -> Dict[str, bytes]:
    """Collect all clean files to include in a release archive."""
    files: Dict[str, bytes] = {}

    def add_file(path: Path) -> None:
        if not path.is_file():
            return
        rel = path.relative_to(root).as_posix()
        if not _is_clean_file(rel):
            return
        files[rel] = path.read_bytes()

    for folder in ("qqreader", "gui", "docs", "prompts", "tests", ".claude/skills"):
        folder_path = root / folder
        if not folder_path.is_dir():
            continue
        for path in sorted(folder_path.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                add_file(path)

    for rel in ROOT_FILES + CONFIG_FILES + MFA_FILES:
        add_file(root / rel)

    for name in INCLUDED_SCRIPTS:
        add_file(root / "scripts" / name)

    if include_runtime and (root / "dev").is_dir():
        for path in sorted((root / "dev").rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root / "dev")
            if rel.parts[0] in ("debug", "config", "__pycache__"):
                continue
            if path.name == "run_tests_no_pytest.py":
                continue
            add_file(path)

    # Optional pre-built GUI exe if present in dist/
    gui_exe = root / "dist" / "QQReaderGUI.exe"
    if gui_exe.is_file():
        files["QQReaderGUI.exe"] = gui_exe.read_bytes()

    files["使用说明.txt"] = build_usage_note(version).encode("utf-8")

    # Security & hygiene assertion gate before manifest generation
    for rel in files:
        if not _is_clean_file(rel):
            raise RuntimeError(f"禁止打包的文件混入清单: {rel}")

    manifest = {
        name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())
    }
    files["MANIFEST.sha256.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    return files


def build_release_zip(
    root: Path = ROOT,
    *,
    version: str,
    output_dir: Optional[Path] = None,
    include_runtime: bool = True,
) -> tuple[Path, Path, str, int]:
    """Build release zip + .sha256 checksum file and validate archive integrity."""
    out_dir = output_dir or (root / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = "windows" if include_runtime else "source"
    pkg_name = f"QQReader-{version}-{suffix}"
    files = collect_release_files(
        root, version=version, include_runtime=include_runtime
    )
    zip_path = out_dir / f"{pkg_name}.zip"
    with zipfile.ZipFile(
        zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(f"{pkg_name}/{name}", data)

    with zipfile.ZipFile(zip_path, "r") as archive:
        bad_member = archive.testzip()
        if bad_member is not None:
            raise RuntimeError(f"ZIP 完整性校验失败，损坏条目: {bad_member}")

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sha_path = zip_path.with_suffix(".zip.sha256")
    sha_path.write_text(f"{digest}  {zip_path.name}\n", encoding="ascii")
    return zip_path, sha_path, digest, len(files)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="构建 QQReader GitHub Release 发布包")
    parser.add_argument(
        "--version",
        default=time.strftime("%Y.%m.%d"),
        help="发布版本号（默认当天 YYYY.MM.DD）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "dist",
        help="输出目录（默认 dist/）",
    )
    parser.add_argument(
        "--no-runtime",
        action="store_true",
        help="不含 dev/ MaaFramework 二进制运行时的轻量化源码包",
    )
    args = parser.parse_args(argv)

    zip_path, sha_path, digest, count = build_release_zip(
        ROOT,
        version=args.version,
        output_dir=args.output_dir,
        include_runtime=not args.no_runtime,
    )
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"[OK] {zip_path}")
    print(f"     files  : {count}")
    print(f"     size   : {size_mb:.2f} MB ({zip_path.stat().st_size} bytes)")
    print(f"     sha256 : {digest}")
    print(f"     check  : {sha_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
