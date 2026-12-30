"""MaaQQReader 零依赖 L1 静态与结构守卫。

检查项：
1. qqreader/、scripts/、tests/ 全部 .py 文件 AST 语法与 SyntaxWarning 零报错；
2. 滑块验证码锁区文件 SHA256 与基线清单完全一致（如提供 --lock-manifest）；
3. 仓库内源码/测试目录零遗留 *.bak* 文件；
4. configs/runtime/ 不得重新出现（统一收口至根目录 runtime/）；
5. 关键单字符关闭按钮状态栏 y>35 守卫存在；
6. mfa/interface.json 与任务目录同步（scripts/build_mfa_interface.py --check）；
7. 无明文常见密钥模式泄漏。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("qqreader", "scripts", "tests")
SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_ast_and_secrets() -> List[str]:
    errors: List[str] = []
    for folder in SCAN_DIRS:
        base = ROOT / folder
        if not base.is_dir():
            continue
        for py in sorted(base.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            rel = py.relative_to(ROOT).as_posix()
            text = py.read_text(encoding="utf-8")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", SyntaxWarning)
                try:
                    ast.parse(text, filename=rel)
                except SyntaxError as exc:
                    errors.append(f"[SL-AST] {rel}:{exc.lineno}: {exc.msg}")
            for w in caught:
                errors.append(f"[SL-SYNTAX-WARN] {rel}:{w.lineno}: {w.message}")
            for pat in SECRET_PATTERNS:
                if pat.search(text):
                    errors.append(f"[SL-SECRET] {rel}: 命中疑似明文密钥模式")
    return errors


def check_no_bak_and_no_split_runtime() -> List[str]:
    errors: List[str] = []
    for folder in (*SCAN_DIRS, "configs"):
        base = ROOT / folder
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.bak*")):
            if "logs" in p.parts and p.name.startswith("maafw.bak."):
                continue
            errors.append(f"[SL-BAK] 发现违规备份文件: {p.relative_to(ROOT).as_posix()}")
    cfg_rt = ROOT / "configs" / "runtime"
    if cfg_rt.exists():
        errors.append("[SL-SPLIT-RUNTIME] configs/runtime/ 不得重新存在（统一落盘到 runtime/）")
    return errors


def check_status_bar_guards() -> List[str]:
    errors: List[str] = []
    required_snippets = (
        ("qqreader/reward/nav.py", "35 < item[1][1] < 400"),
        ("qqreader/tasks/level_ad.py", "35 < box[1] < 110"),
        ("qqreader/tasks/ad.py", "y > 35 and 35 < cy <= 150"),
        ("scripts/mvp_ad_flow.py", "cx > 560 and y > 35 and cy < 320"),
        ("scripts/mvp_ad_flow.py", "cy <= 35"),
        ("scripts/mvp_ad_flow.py", "max(36, y + dy)"),
        ("scripts/auto_read_30min.py", "is_single_close and box[1] <= 35"),
        ("qqreader/maa/factory.py", '(0, 800, 720, 480)'),
        ("scripts/run_task.py", '(0, 800, 720, 480)'),
        ("scripts/run_game_flow.py", '(0, 800, 720, 480)'),
        ("scripts/run_weekly_burst.py", "launch_instance("),
        ("qqreader/gui/device.py", "MUMU_SCAN_INSTANCES = 8"),
    )
    for rel, needle in required_snippets:
        text = (ROOT / rel).read_text(encoding="utf-8")
        if needle not in text:
            errors.append(f"[SL-GUARD] {rel} 缺失关键防错片段: {needle}")
    adb_guard_text = (ROOT / "scripts/adb_guard.py").read_text(encoding="utf-8")
    if '"kill-server"' in adb_guard_text or "'kill-server'" in adb_guard_text:
        errors.append("[SL-ADB-GLOBAL-KILL] scripts/adb_guard.py 禁止全局 kill-server")
    return errors


def check_locked_manifest(manifest_path: Path) -> List[str]:
    errors: List[str] = []
    expected: Dict[str, str] = json.loads(manifest_path.read_text(encoding="utf-8"))
    for rel, exp_hash in sorted(expected.items()):
        p = ROOT / rel
        if not p.is_file():
            errors.append(f"[SL-LOCK] 锁区文件缺失: {rel}")
            continue
        actual = sha256_file(p)
        if actual != exp_hash:
            errors.append(f"[SL-LOCK] 锁区文件哈希变化: {rel} ({actual[:12]} != {exp_hash[:12]})")
    return errors


def check_mfa_sync() -> List[str]:
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts/build_mfa_interface.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(ROOT),
        check=False,
    )
    if proc.returncode != 0:
        return [f"[SL-MFA] build_mfa_interface --check 失败: {proc.stdout.strip()} {proc.stderr.strip()}"]
    return []


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MaaQQReader L1 static & structural guard")
    parser.add_argument("--lock-manifest", type=Path, default=None, help="锁区 SHA256 基线 JSON")
    args = parser.parse_args(argv)

    errors: List[str] = []
    errors.extend(check_ast_and_secrets())
    errors.extend(check_no_bak_and_no_split_runtime())
    errors.extend(check_status_bar_guards())
    errors.extend(check_mfa_sync())
    if args.lock_manifest is not None:
        errors.extend(check_locked_manifest(args.lock_manifest))

    if errors:
        for e in errors:
            print(e, file=sys.stderr)
        print(f"QQREADER_GUARD=FAIL ({len(errors)} issue(s))", file=sys.stderr)
        return 1
    print("QQREADER_GUARD=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
