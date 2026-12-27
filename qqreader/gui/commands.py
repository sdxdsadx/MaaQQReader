"""GUI 可测试的纯命令/参数逻辑（不依赖 Tkinter）。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence, Tuple


def build_run_game_flow_command(
    python_executable: str,
    repo_root: Path,
    config_path: Path,
    *,
    python_args: Sequence[str] = (),
    duration_minutes: float = 22.0,
    timeout_minutes: float = 30.0,
    max_steps: int = 2000,
    quiet: bool = False,
) -> Tuple[str, ...]:
    """构造 ``scripts/run_game_flow.py`` 的 subprocess 参数。"""
    if duration_minutes <= 0:
        raise ValueError("duration_minutes 必须 > 0")
    if timeout_minutes <= 0:
        raise ValueError("timeout_minutes 必须 > 0")
    if max_steps < 1:
        raise ValueError("max_steps 必须 >= 1")
    if not str(config_path).strip():
        raise ValueError("config_path 不能为空")

    script = Path(repo_root) / "scripts" / "run_game_flow.py"
    command = [
        str(python_executable),
        *[str(part) for part in python_args],
        str(script),
        "--config",
        str(config_path),
        "--duration-minutes",
        f"{duration_minutes:g}",
        "--timeout-minutes",
        f"{timeout_minutes:g}",
        "--max-steps",
        str(int(max_steps)),
    ]
    if quiet:
        command.append("--quiet")
    return tuple(command)


def build_run_task_command(
    python_executable: str,
    repo_root: Path,
    config_path: Path,
    task_key: str,
    *,
    python_args: Sequence[str] = (),
    settings: Optional[dict] = None,
    quiet: bool = False,
) -> Tuple[str, ...]:
    """构造 ``scripts/run_task.py --task ...`` 的 subprocess 参数。"""
    if not task_key.strip():
        raise ValueError("task_key 不能为空")
    if not str(config_path).strip():
        raise ValueError("config_path 不能为空")
    script = Path(repo_root) / "scripts" / "run_task.py"
    command = [
        str(python_executable),
        *[str(part) for part in python_args],
        str(script),
        "--config",
        str(config_path),
        "--task",
        task_key,
    ]
    values = dict(settings or {})
    for key in (
        "duration_minutes",
        "minutes",
        "max_daily_minutes",
        "timeout_minutes",
        "max_steps",
    ):
        if key not in values or values[key] is None:
            continue
        value = values[key]
        text = (
            str(int(value))
            if key == "max_steps"
            else f"{float(value):g}"
        )
        command.extend((f"--{key.replace('_', '-')}", text))
    # 书目选择：阅读/听书的书名、听书封面（空值表示沿用脚本默认）。
    for key, flag in (("book_title", "--book-title"), ("cover_image", "--cover-image")):
        text = str(values.get(key) or "").strip()
        if text:
            command.extend((flag, text))
    if values.get("first_book_fallback") is False:
        command.append("--no-first-book-fallback")
    if values.get("force_any_day") is True:
        command.append("--force")
    if quiet:
        command.append("--quiet")
    return tuple(command)


def build_handoff_command(
    python_executable: str,
    repo_root: Path,
    config_path: Path,
    next_task: str,
    report_path: Path,
    *,
    python_args: Sequence[str] = (),
) -> Tuple[str, ...]:
    """构造串行交接检查命令（QQR-53）：确认现场可交给 ``next_task`` 再启动它。"""
    command = build_run_task_command(
        python_executable,
        repo_root,
        config_path,
        "HandoffCheck",
        python_args=python_args,
    )
    return command + (
        "--next-task",
        next_task,
        "--handoff-report",
        str(report_path),
    )


def build_daily_coins_check_command(
    python_executable: str,
    repo_root: Path,
    config_path: Path,
    report_path: Path,
    *,
    threshold: int = 150,
    python_args: Sequence[str] = (),
) -> Tuple[str, ...]:
    """构造每日终局「今日已获赠币」确认命令。"""
    command = build_run_task_command(
        python_executable,
        repo_root,
        config_path,
        "DailyCoinsCheck",
        python_args=python_args,
    )
    return command + (
        "--coins-report",
        str(report_path),
        "--coins-threshold",
        str(int(threshold)),
    )


def build_emulator_launch_command(
    emulator_path: Path,
    *,
    vm_index: int = 0,
) -> Tuple[str, ...]:
    """按可执行文件名判断 MuMuManager / MuMuPlayer 的启动参数。"""
    if vm_index < 0:
        raise ValueError("vm_index 必须 >= 0")
    path = Path(emulator_path)
    name = path.name.lower()
    if "mumumanager" in name:
        return (
            str(path),
            "control",
            "--vmindex",
            str(int(vm_index)),
            "launch",
        )
    return (str(path),)


def build_adb_connect_command(adb_path: str, address: str) -> Tuple[str, ...]:
    if not adb_path.strip():
        raise ValueError("adb_path 不能为空")
    if not address.strip():
        raise ValueError("address 不能为空")
    return (str(adb_path), "connect", address)


def build_adb_devices_command(adb_path: str) -> Tuple[str, ...]:
    if not adb_path.strip():
        raise ValueError("adb_path 不能为空")
    return (str(adb_path), "devices")


def command_preview(command: Sequence[str], *, max_length: int = 240) -> str:
    """把命令拼成便于日志显示的字符串。"""
    text = " ".join(f'"{part}"' if " " in part else part for part in command)
    return text if len(text) <= max_length else text[: max_length - 3] + "..."


def default_duration_minutes(value: Optional[float]) -> float:
    return 22.0 if value is None else float(value)
