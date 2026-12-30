"""Run one MaaFramework task entry against the QQ Reader emulator.

Portable standalone runner used by ``scripts/run_task.py`` for legacy Maa
pipeline tasks (such as ``DailyAudiobookFlow``). Creates an ADB controller to
the configured emulator, loads the QQ Reader Maa resource bundle, and executes
the requested pipeline entry.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
STATUS_SUCCEEDED = 3000
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_AUDIOBOOK_FOCUS_RE = re.compile(
    r"com\.qq\.reader/[^\s}]*(?:ReaderPageActivity|QRAudioFlutterActivity)"
)
_WINDOW_APP_RE = re.compile(
    r"Window #\d+\s+Window\{[^\n}]*\s+([A-Za-z0-9_.]+)/([^\s}:]+)"
)
_OVERLAY_PACKAGES = frozenset({
    "android",
    "com.android.systemui",
    "app.lawnchair",
    "com.android.launcher3",
    "com.mumu.launcher",
})
try:
    from qqreader.tasks.audiobook_reward import QQ_MEDIA_STATE_RE as _QQ_MEDIA_STATE_RE
except ImportError:  # 独立运行（sys.path 不含仓库根）时的兜底
    _QQ_MEDIA_STATE_RE = re.compile(
        r"package=com\.qq\.reader\b(?:(?!package=)[\s\S])*?state=PlaybackState\s*\{state=(\d+)"
    )


def _is_audiobook_playing_foreground(win_stdout: str) -> bool:
    """Detect whether QQ Reader's reading/audiobook UI is the active top app window."""
    focus_lines = [
        line
        for line in win_stdout.splitlines()
        if "mCurrentFocus" in line or "mFocusedApp" in line
    ]
    if any("com.qq.reader/" in line for line in focus_lines):
        return any(_AUDIOBOOK_FOCUS_RE.search(line) for line in focus_lines)
    for match in _WINDOW_APP_RE.finditer(win_stdout):
        pkg, act = match.group(1), match.group(2)
        if pkg in _OVERLAY_PACKAGES:
            continue
        return pkg == "com.qq.reader" and (
            "ReaderPageActivity" in act or "QRAudioFlutterActivity" in act
        )
    return False


def _b(value: str | Path) -> bytes:
    return os.fsencode(os.fspath(value))


class MaaTaskRunner:
    def __init__(
        self,
        runtime: Path,
        resource: Path,
        adb: Path,
        device: str,
        log_dir: Path,
    ) -> None:
        self.runtime = runtime
        self.resource_path = resource
        self.adb = adb
        self.device = device
        self.log_dir = log_dir
        self._dll_dir = os.add_dll_directory(str(runtime))
        self.lib = ctypes.CDLL(str(runtime / "MaaFramework.dll"))
        self.resource = ctypes.c_void_p()
        self.controller = ctypes.c_void_p()
        self.tasker = ctypes.c_void_p()
        self._configure_api()

    def _configure_api(self) -> None:
        lib = self.lib
        lib.MaaVersion.restype = ctypes.c_char_p
        lib.MaaGlobalSetOption.argtypes = [
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_uint64,
        ]
        lib.MaaGlobalSetOption.restype = ctypes.c_uint8
        lib.MaaResourceCreate.restype = ctypes.c_void_p
        lib.MaaResourcePostBundle.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.MaaResourcePostBundle.restype = ctypes.c_int64
        lib.MaaResourceWait.argtypes = [ctypes.c_void_p, ctypes.c_int64]
        lib.MaaResourceWait.restype = ctypes.c_int32
        lib.MaaResourceDestroy.argtypes = [ctypes.c_void_p]
        lib.MaaAdbControllerCreate.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_char_p,
            ctypes.c_char_p,
        ]
        lib.MaaAdbControllerCreate.restype = ctypes.c_void_p
        lib.MaaControllerSetOption.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_uint64,
        ]
        lib.MaaControllerSetOption.restype = ctypes.c_uint8
        lib.MaaControllerPostConnection.argtypes = [ctypes.c_void_p]
        lib.MaaControllerPostConnection.restype = ctypes.c_int64
        lib.MaaControllerWait.argtypes = [ctypes.c_void_p, ctypes.c_int64]
        lib.MaaControllerWait.restype = ctypes.c_int32
        lib.MaaControllerDestroy.argtypes = [ctypes.c_void_p]
        lib.MaaTaskerCreate.restype = ctypes.c_void_p
        lib.MaaTaskerBindResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.MaaTaskerBindResource.restype = ctypes.c_uint8
        lib.MaaTaskerBindController.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.MaaTaskerBindController.restype = ctypes.c_uint8
        lib.MaaTaskerPostTask.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
        ]
        lib.MaaTaskerPostTask.restype = ctypes.c_int64
        lib.MaaTaskerWait.argtypes = [ctypes.c_void_p, ctypes.c_int64]
        lib.MaaTaskerWait.restype = ctypes.c_int32
        lib.MaaTaskerDestroy.argtypes = [ctypes.c_void_p]

    def run(self, entry: str) -> dict[str, object]:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log_value = _b(self.log_dir)
        log_buffer = ctypes.create_string_buffer(log_value)
        self.lib.MaaGlobalSetOption(
            1, ctypes.cast(log_buffer, ctypes.c_void_p), len(log_value)
        )

        self.resource = ctypes.c_void_p(self.lib.MaaResourceCreate())
        if not self.resource.value:
            raise RuntimeError("MaaResourceCreate failed")
        resource_id = self.lib.MaaResourcePostBundle(
            self.resource, _b(self.resource_path)
        )
        resource_status = self.lib.MaaResourceWait(self.resource, resource_id)
        if resource_status != STATUS_SUCCEEDED:
            raise RuntimeError(f"MAA resource load failed: {resource_status}")

        self._connect_controller_with_retry(retries=3)

        self.tasker = ctypes.c_void_p(self.lib.MaaTaskerCreate())
        if not self.tasker.value:
            raise RuntimeError("MaaTaskerCreate failed")
        if not self.lib.MaaTaskerBindResource(self.tasker, self.resource):
            raise RuntimeError("MaaTaskerBindResource failed")
        if not self.lib.MaaTaskerBindController(self.tasker, self.controller):
            raise RuntimeError("MaaTaskerBindController failed")

        stop_event = threading.Event()
        watchdog: threading.Thread | None = None
        if entry == "DailyAudiobookFlow":
            wait_seconds = self._read_audiobook_wait_seconds()
            watchdog = threading.Thread(
                target=self._audiobook_watchdog,
                args=(stop_event, wait_seconds),
                daemon=True,
            )
            watchdog.start()
        try:
            task_id = self.lib.MaaTaskerPostTask(
                self.tasker, entry.encode("utf-8"), b"{}"
            )
            task_status = self.lib.MaaTaskerWait(self.tasker, task_id)
        finally:
            if watchdog is not None:
                stop_event.set()
                watchdog.join(timeout=2.0)

        return {
            "success": task_status == STATUS_SUCCEEDED,
            "status": task_status,
            "entry": entry,
            "framework_version": self.lib.MaaVersion().decode("utf-8", "replace"),
            "device": self.device,
        }

    def _adb_run(
        self, *args: str, timeout: float = 10.0
    ) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                [str(self.adb), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    def _adb_get_state(self) -> str:
        res = self._adb_run("-s", self.device, "get-state", timeout=10.0)
        return (res.stdout or "").strip() if res is not None and res.returncode == 0 else ""

    def _ensure_adb_online(
        self, *, boot_timeout: float = 15.0, boot_poll_interval: float = 1.0
    ) -> bool:
        """Reuse parent ADB server (no 5038 override), ensure device state and boot_completed=1."""
        if self._adb_get_state() != "device":
            if ":" in self.device:
                self._adb_run("disconnect", self.device, timeout=10.0)
                self._adb_run("connect", self.device, timeout=10.0)
            if self._adb_get_state() != "device":
                return False

        deadline = time.monotonic() + max(0.0, float(boot_timeout))
        while True:
            boot = self._adb_run(
                "-s", self.device, "shell", "getprop", "sys.boot_completed", timeout=10.0
            )
            if (
                boot is not None
                and boot.returncode == 0
                and (boot.stdout or "").strip() == "1"
            ):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(boot_poll_interval)

    def _connect_controller_with_retry(
        self, *, retries: int = 3, retry_delay: float = 2.0
    ) -> None:
        last_status: int | None = None
        attempts = max(1, int(retries))
        for attempt in range(attempts):
            self._ensure_adb_online()
            ctrl = ctypes.c_void_p(
                self.lib.MaaAdbControllerCreate(
                    _b(self.adb),
                    self.device.encode("utf-8"),
                    1 << 1,
                    1,
                    b"{}",
                    _b(self.runtime / "MaaAgentBinary"),
                )
            )
            if not ctrl.value:
                raise RuntimeError("MaaAdbControllerCreate failed")
            self.controller = ctrl
            short_side = ctypes.c_int32(720)
            self.lib.MaaControllerSetOption(
                self.controller,
                2,
                ctypes.byref(short_side),
                ctypes.sizeof(short_side),
            )
            conn_id = self.lib.MaaControllerPostConnection(self.controller)
            status = self.lib.MaaControllerWait(self.controller, conn_id)
            if status == STATUS_SUCCEEDED:
                return
            last_status = status
            if self.controller.value:
                self.lib.MaaControllerDestroy(self.controller)
                self.controller = ctypes.c_void_p()
            if attempt + 1 < attempts and retry_delay > 0:
                time.sleep(retry_delay)
        raise RuntimeError(f"MAA controller connection failed: {last_status}")

    def _read_audiobook_wait_seconds(self) -> float:
        try:
            pipeline_path = self.resource_path / "pipeline" / "qq_reader_trial.json"
            data = json.loads(pipeline_path.read_text(encoding="utf-8"))
            delay_ms = data.get("AudiobookWaitOneMinute", {}).get("post_delay", 0)
            return max(0.0, float(delay_ms) / 1000.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def _watchdog_step(self, elapsed: float, wait_seconds: float) -> None:
        """Keep ADB alive and resume QQ Reader audio if paused mid-session."""
        self._ensure_adb_online(boot_timeout=0.0)
        if elapsed < 25.0:
            return
        if wait_seconds > 0 and elapsed >= wait_seconds - 15.0:
            return
        win = self._adb_run("-s", self.device, "shell", "dumpsys", "window", timeout=10.0)
        if win is None or win.returncode != 0:
            return
        if not _is_audiobook_playing_foreground(win.stdout or ""):
            return
        ms = self._adb_run(
            "-s", self.device, "shell", "dumpsys", "media_session", timeout=10.0
        )
        if ms is None or ms.returncode != 0:
            return
        match = _QQ_MEDIA_STATE_RE.search(ms.stdout or "")
        if match is None:
            return
        state = match.group(1)
        if state in ("1", "2"):
            self._adb_run(
                "-s", self.device, "shell", "input", "keyevent", "126", timeout=10.0
            )
            print(
                f"[audiobook-watchdog] 检测到播放暂停(state={state})，已发送 KEYCODE_MEDIA_PLAY(126) 恢复播放",
                flush=True,
            )

    def _audiobook_watchdog(
        self,
        stop_event: threading.Event,
        wait_seconds: float,
        *,
        interval: float = 20.0,
    ) -> None:
        started = time.monotonic()
        last_warn_text = ""
        last_warn_at = 0.0
        while not stop_event.wait(interval):
            try:
                self._watchdog_step(time.monotonic() - started, wait_seconds)
            except Exception as exc:  # noqa: BLE001
                warn_text = f"{type(exc).__name__}: {exc}"
                now = time.monotonic()
                if warn_text != last_warn_text or now - last_warn_at >= 60.0:
                    print(f"[audiobook-watchdog] WARN 异常: {warn_text}", flush=True)
                    last_warn_text = warn_text
                    last_warn_at = now

    def close(self) -> None:
        if self.tasker.value:
            self.lib.MaaTaskerDestroy(self.tasker)
            self.tasker = ctypes.c_void_p()
        if self.controller.value:
            self.lib.MaaControllerDestroy(self.controller)
            self.controller = ctypes.c_void_p()
        if self.resource.value:
            self.lib.MaaResourceDestroy(self.resource)
            self.resource = ctypes.c_void_p()
        try:
            self._dll_dir.close()
        except Exception:
            pass


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entry", nargs="?", default="DailyAudiobookFlow")
    parser.add_argument("--runtime", type=Path, default=_ROOT / "dev")
    parser.add_argument("--resource", type=Path, default=_ROOT / "dev" / "resource")
    parser.add_argument("--adb", type=Path, required=True)
    parser.add_argument("--device", default="127.0.0.1:16384")
    parser.add_argument("--log-dir", type=Path, default=_ROOT / "runtime" / "logs")
    args = parser.parse_args()

    runner = MaaTaskRunner(
        args.runtime, args.resource, args.adb, args.device, args.log_dir
    )
    try:
        result = runner.run(args.entry)
    except Exception as exc:
        result = {"success": False, "entry": args.entry, "error": str(exc)}
    finally:
        runner.close()
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("success") else 2


if __name__ == "__main__":
    raise SystemExit(main())
