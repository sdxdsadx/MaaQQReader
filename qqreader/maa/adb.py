"""ADB 预检：连接设备并等待 Android 启动完成。

MAA 的 ADB 控制器会在连接阶段调用 ``adb -s <address> shell settings get
secure android_id``；如果模拟器刚启动、ADB 仍 offline，就会在 MAA 日志里
留下 ``child return error``。这里先做一次显式 connect + boot_completed
轮询，可显著减少这种噪声和连接失败。
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Optional, Sequence, Tuple


def _adb_command(adb_path: str, *args: str) -> list[str]:
    return [str(Path(adb_path)), *args]


def run_adb(
    adb_path: str,
    *args: str,
    timeout: float = 15.0,
) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(
            _adb_command(adb_path, *args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def connect_device(adb_path: str, address: str, *, timeout: float = 15.0) -> bool:
    state = run_adb(adb_path, "-s", address, "get-state", timeout=timeout)
    if state is not None and state.returncode == 0 and state.stdout.strip() == "device":
        return True
    if ":" in address:
        run_adb(adb_path, "disconnect", address, timeout=timeout)
    result = run_adb(adb_path, "connect", address, timeout=timeout)
    state = run_adb(adb_path, "-s", address, "get-state", timeout=timeout)
    if state is not None and state.returncode == 0 and state.stdout.strip() == "device":
        return True
    return (
        result is not None
        and result.returncode == 0
        and "connected to" in (result.stdout or "").lower()
    )


def wait_for_boot(
    adb_path: str,
    address: str,
    *,
    timeout: float = 30.0,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = run_adb(
            adb_path,
            "-s",
            address,
            "shell",
            "getprop",
            "sys.boot_completed",
            timeout=10.0,
        )
        if (
            result is not None
            and result.returncode == 0
            and result.stdout.strip() == "1"
        ):
            return True
        time.sleep(1.0)
    return False


def ensure_device_ready(
    adb_path: str,
    address: str,
    *,
    timeout: float = 30.0,
) -> Tuple[bool, str]:
    """返回 (ready, 说明)。失败不抛异常，由调用方决定是否继续。"""
    if not adb_path.strip() or not address.strip():
        return False, "adb_path 或 address 为空"
    connected = connect_device(adb_path, address)
    ready = wait_for_boot(adb_path, address, timeout=timeout)
    if ready:
        return True, "设备已连接且 boot_completed=1"
    if connected:
        return False, "ADB 已连接但等待 boot_completed 超时"
    return False, "ADB connect 失败"


def _screencap_bytes(adb_path: str, address: str, *, timeout: float = 15.0) -> bytes:
    try:
        result = subprocess.run(
            _adb_command(adb_path, "-s", address, "exec-out", "screencap", "-p"),
            capture_output=True,
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0:
            return result.stdout or b""
    except (OSError, subprocess.SubprocessError):
        pass
    return b""


def capture_ready(adb_path: str, address: str) -> bool:
    data = _screencap_bytes(adb_path, address)
    return data.startswith(b"\x89PNG") and len(data) > 1024


def current_focus(adb_path: str, address: str) -> str:
    result = run_adb(adb_path, "-s", address, "shell", "dumpsys", "window")
    if result is None:
        return ""
    hits = [
        line.strip()
        for line in result.stdout.splitlines()
        if "mCurrentFocus" in line or "mFocusedApp" in line
    ]
    return " | ".join(hits)


_PROTECTED_READER_ACTIVITIES = ("ReaderPageActivity", "BookRewardFlutterActivity")


def ensure_capture_ready(
    adb_path: str,
    address: str,
    *,
    package_name: str = "com.qq.reader",
    timeout: float = 30.0,
) -> Tuple[bool, str]:
    """确保当前页面可截图。

    QQ 阅读阅读页是 FLAG_SECURE，ADB screencap 会返回空；若确认当前正停在
    阅读器 / 书页浮层（ReaderPageActivity / BookRewardFlutterActivity），优先按
    BACK 退出到可截图书架，避免 force-stop 后冷启仍自动恢复进阅读页死循环；
    其余不可截图场景再回退到退出/重启 QQ 阅读。
    """
    if capture_ready(adb_path, address):
        return True, "screencap 正常"
    focus = current_focus(adb_path, address)
    if any(act in focus for act in _PROTECTED_READER_ACTIVITIES):
        for _ in range(3):
            run_adb(adb_path, "-s", address, "shell", "input", "keyevent", "4")
            time.sleep(1.2)
            if capture_ready(adb_path, address):
                return True, f"已按返回键退出阅读安全页面，screencap 正常（focus={focus}）"
        focus = current_focus(adb_path, address) or focus
    run_adb(adb_path, "-s", address, "shell", "am", "force-stop", package_name)
    time.sleep(1.0)
    run_adb(
        adb_path,
        "-s",
        address,
        "shell",
        "monkey",
        "-p",
        package_name,
        "-c",
        "android.intent.category.LAUNCHER",
        "1",
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if capture_ready(adb_path, address):
            return True, "已退出安全页面/重启 QQ 阅读，screencap 正常"
        time.sleep(1.0)
    return False, f"screencap 仍为空（focus={focus or 'unknown'}）"


def ensure_maa_ready(
    adb_path: str,
    address: str,
    *,
    package_name: str = "com.qq.reader",
    timeout: float = 45.0,
) -> Tuple[bool, str]:
    ready, detail = ensure_device_ready(adb_path, address, timeout=timeout)
    if not ready:
        return False, detail
    return ensure_capture_ready(
        adb_path,
        address,
        package_name=package_name,
        timeout=timeout,
    )
