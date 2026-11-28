"""QQReader 一键环境体检、依赖安装与本机配置向导。

供首次上手的用户或 AI 助手（Claude Code / Codex / Cursor / Antigravity 等）调用：

    python scripts/setup_env.py                   # 只读环境体检（不修改任何文件）
    python scripts/setup_env.py --init-config     # 自动发现模拟器并生成 configs/qqreader.local.json
    python scripts/setup_env.py --install-deps --mirror  # 安装滑块/封面依赖（清华镜像）
    python scripts/setup_env.py --doctor          # 连接模拟器并检查 720×1280/240 DPI 与 OCR
    python scripts/setup_env.py --json            # 以 JSON 输出体检结果，便于脚本/AI 解析
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):
    _reconf = getattr(_stream, "reconfigure", None)
    if _reconf is not None:
        _reconf(encoding="utf-8", errors="replace")

TSINGHUA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"
REQUIRED_RUNTIME_FILES = (
    "dev/MaaFramework.dll",
    "dev/resource/pipeline/qq_reader_trial.json",
    "dev/resource/model/ocr/det.onnx",
    "dev/resource/model/ocr/rec.onnx",
    "dev/resource/model/ocr/keys.txt",
)


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _python_info() -> Dict[str, Any]:
    return {
        "executable": sys.executable,
        "version": ".".join(str(x) for x in sys.version_info[:3]),
        "version_ok": sys.version_info >= (3, 9),
        "tkinter": _has_module("tkinter"),
        "numpy": _has_module("numpy"),
        "cv2": _has_module("cv2"),
        "pytest": _has_module("pytest"),
        "venv_exists": (ROOT / ".venv" / "Scripts" / "python.exe").is_file(),
    }


def _runtime_info(root: Path = ROOT) -> Dict[str, Any]:
    missing = [rel for rel in REQUIRED_RUNTIME_FILES if not (root / rel).is_file()]
    has_audiobook_runner = (root / "scripts" / "run_maa_ad.py").is_file() or any(
        root.glob("_backup_old_project_*/tools/run_maa_ad.py")
    )
    return {
        "root": str(root),
        "maa_runtime_ready": len(missing) == 0,
        "missing_runtime_files": missing,
        "audiobook_runner_ready": has_audiobook_runner,
        "local_config_exists": (root / "configs" / "qqreader.local.json").is_file(),
    }


def _discover_emulators() -> List[Dict[str, Any]]:
    from qqreader.maa.emulator import discover_installations

    results: List[Dict[str, Any]] = []
    for inst in discover_installations():
        results.append(
            {
                "kind": inst.kind,
                "label": inst.label,
                "root": str(inst.root),
                "adb_path": str(inst.adb_path) if inst.adb_path else None,
                "manager_path": str(inst.manager_path) if inst.manager_path else None,
            }
        )
    return results


def create_venv(root: Path = ROOT) -> Path:
    venv_py = root / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file():
        print(f"[venv] 已存在: {venv_py}")
        return venv_py
    print(f"[venv] 正在创建独立虚拟环境: {root / '.venv'}")
    subprocess.run([sys.executable, "-m", "venv", str(root / ".venv")], check=True)
    return venv_py


def install_deps(python_exe: Path, *, mirror: bool = False) -> int:
    cmd = [
        str(python_exe),
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "numpy",
        "opencv-python-headless",
    ]
    if mirror:
        cmd.extend(["-i", TSINGHUA_PYPI])
    print("[pip] 执行:", " ".join(cmd))
    return subprocess.run(cmd, check=False).returncode


def init_local_config(
    root: Path = ROOT,
    *,
    vm_index: int = 0,
    python_exe: Optional[Path] = None,
    force: bool = False,
) -> Path:
    """根据模板与本机探测结果生成或更新 configs/qqreader.local.json。"""
    config_path = root / "configs" / "qqreader.local.json"
    example_path = root / "configs" / "qqreader.example.json"
    if config_path.is_file() and not force:
        print(f"[config] 已存在本机配置（未覆盖，如需重建请加 --force）: {config_path}")
        return config_path

    data = json.loads(example_path.read_text(encoding="utf-8"))
    machine = data.setdefault("machine", {})
    machine["emulator_vm_index"] = int(vm_index)

    chosen_py = python_exe
    if chosen_py is None:
        venv_py = root / ".venv" / "Scripts" / "python.exe"
        chosen_py = venv_py if venv_py.is_file() else Path(sys.executable)
    machine["python_executable"] = str(chosen_py.resolve())

    # 自动探测本机模拟器
    from qqreader.maa.emulator import detect_device

    detection = detect_device(index=vm_index)
    if detection.adb_path:
        machine["adb_path"] = detection.adb_path
    if detection.address:
        machine["adb_address"] = detection.address
    if detection.installation and detection.installation.manager_path:
        machine["emulator_path"] = str(detection.installation.manager_path)
    elif detection.installation is not None:
        machine["emulator_path"] = str(detection.installation.root)

    # 若未安装 cv2/numpy，自动将默认滑块改为 manual 避免首次运行直接报错
    has_slide_deps = _has_module("cv2") and _has_module("numpy")
    if chosen_py.resolve() != Path(sys.executable).resolve():
        chk = subprocess.run(
            [str(chosen_py), "-c", "import cv2, numpy"],
            capture_output=True,
            check=False,
        )
        has_slide_deps = chk.returncode == 0
    data.setdefault("captcha", {})["solver"] = "slide" if has_slide_deps else "manual"

    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[config] 已写入本机配置: {config_path}")
    print(f"         adb_path={machine.get('adb_path')}")
    print(f"         adb_address={machine.get('adb_address')}")
    print(f"         emulator_path={machine.get('emulator_path')}")
    print(f"         captcha.solver={data['captcha']['solver']}")
    return config_path


def run_doctor_check(config_path: Path) -> int:
    from qqreader.config import load_config
    from qqreader.maa.doctor import run_doctor

    config = load_config(config_path)
    report = run_doctor(config)
    print(report.render())
    return 0 if report.ok else 2


def collect_status(root: Path = ROOT) -> Dict[str, Any]:
    py_info = _python_info()
    rt_info = _runtime_info(root)
    emus = _discover_emulators()
    issues: List[str] = []
    if not py_info["version_ok"]:
        issues.append("需要 Python >= 3.9（推荐 Python 3.10–3.12）")
    if not py_info["tkinter"]:
        issues.append("当前 Python 缺少 tkinter，内置 GUI 无法启动（安装标准 Python 时请勾选 tcl/tk）")
    if not (py_info["cv2"] and py_info["numpy"]):
        issues.append("缺少 opencv-python-headless / numpy（自动过滑块验证码需要，可运行 --install-deps --mirror）")
    if not rt_info["maa_runtime_ready"]:
        issues.append(
            "缺少 MaaFramework 运行时目录 dev/（请从 GitHub Releases 下载 Windows 整合包，或补齐缺失文件）"
        )
    if not emus:
        issues.append("未自动发现 MuMu 12 / 雷电 9 / BlueStacks / 夜神 / 逍遥，请确认已安装模拟器")
    return {
        "ok": len(issues) == 0,
        "python": py_info,
        "runtime": rt_info,
        "emulators": emus,
        "issues": issues,
    }


def _print_human_report(status: Dict[str, Any]) -> None:
    py = status["python"]
    rt = status["runtime"]
    print("=== QQReader 环境体检 ===")
    print(f"项目目录      : {rt['root']}")
    print(f"Python        : {py['version']} ({py['executable']})")
    print(
        f"依赖状态      : tkinter={'OK' if py['tkinter'] else 'MISSING'} | "
        f"numpy={'OK' if py['numpy'] else 'MISSING'} | "
        f"cv2={'OK' if py['cv2'] else 'MISSING'} | "
        f".venv={'已建' if py['venv_exists'] else '未建'}"
    )
    print(
        f"MaaFramework  : {'OK (dev/ 完整)' if rt['maa_runtime_ready'] else 'MISSING (' + ', '.join(rt['missing_runtime_files']) + ')'}"
    )
    print(f"听书运行器    : {'OK' if rt['audiobook_runner_ready'] else 'MISSING'}")
    print(f"本机配置文件  : {'已存在 configs/qqreader.local.json' if rt['local_config_exists'] else '未生成（可运行 --init-config）'}")
    emus = status["emulators"]
    if emus:
        print(f"已发现模拟器  : {len(emus)} 个")
        for item in emus:
            print(f"  - {item['label']} | root={item['root']} | adb={item['adb_path']}")
    else:
        print("已发现模拟器  : 无")
    if status["issues"]:
        print("\n待处理项：")
        for idx, msg in enumerate(status["issues"], 1):
            print(f"  {idx}. {msg}")
    else:
        print("\n[OK] 基础环境已就绪，可直接运行 启动QQReaderGUI.cmd 或 --doctor 联机校验。")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="QQReader 环境体检与快速配置向导")
    parser.add_argument("--create-venv", action="store_true", help="创建仓库内独立虚拟环境 .venv")
    parser.add_argument("--install-deps", action="store_true", help="安装 numpy 与 opencv-python-headless")
    parser.add_argument("--mirror", action="store_true", help="使用清华大学 PyPI 镜像安装依赖")
    parser.add_argument("--init-config", action="store_true", help="自动探测模拟器并生成 configs/qqreader.local.json")
    parser.add_argument("--force", action="store_true", help="与 --init-config 联用，覆盖已有本机配置")
    parser.add_argument("--vm-index", type=int, default=0, help="模拟器多开实例序号（默认 0）")
    parser.add_argument("--doctor", action="store_true", help="连接设备并执行分辨率/DPI/OCR 联机体检")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出只读体检结果")
    args = parser.parse_args(argv)

    target_py = Path(sys.executable)
    if args.create_venv:
        target_py = create_venv(ROOT)
    elif (ROOT / ".venv" / "Scripts" / "python.exe").is_file() and args.install_deps:
        target_py = ROOT / ".venv" / "Scripts" / "python.exe"

    if args.install_deps:
        rc = install_deps(target_py, mirror=args.mirror)
        if rc != 0:
            return rc

    if args.init_config:
        init_local_config(
            ROOT,
            vm_index=args.vm_index,
            python_exe=target_py,
            force=args.force,
        )

    if args.doctor:
        cfg = ROOT / "configs" / "qqreader.local.json"
        if not cfg.is_file():
            print("[ERROR] 缺少 configs/qqreader.local.json，请先运行 --init-config", file=sys.stderr)
            return 2
        return run_doctor_check(cfg)

    status = collect_status(ROOT)
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    else:
        _print_human_report(status)
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
