"""Bounded shutdown of the configured QQReader MuMu instance only."""
from pathlib import Path
import json
import os
import subprocess
import time


_CLEAN_MUMU_HELPERS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$deviceRoot = Join-Path $env:QQREADER_MUMU_ROOT 'nx_device'
$pathPattern = '^' + [regex]::Escape($deviceRoot) + '\\[^\\]+\\shell\\MuMuNxDevice\.exe$'
$runStart = if ($env:QQREADER_MUMU_RUN_START_UTC) {
    [DateTimeOffset]::Parse($env:QQREADER_MUMU_RUN_START_UTC).UtcDateTime
} else { [DateTime]::MinValue }
function Get-InstanceHelpers {
    Get-CimInstance Win32_Process -Filter "Name='MuMuNxDevice.exe'" | Where-Object {
        $_.CreationDate -and $_.CreationDate.ToUniversalTime() -ge $runStart -and
        $_.ExecutablePath -match $pathPattern -and $_.CommandLine -match (
            '^"?' + [regex]::Escape($_.ExecutablePath) + '"?\s+-v\s+"?' +
            [regex]::Escape($env:QQREADER_MUMU_INDEX) + '"?\s*$'
        )
    }
}
foreach ($helper in Get-InstanceHelpers) {
    $process = Get-Process -Id $helper.ProcessId -ErrorAction SilentlyContinue
    # CIM reports microseconds; Get-Process also reports the last 100 ns digit.
    if ($process -and [Math]::Abs(($process.StartTime - $helper.CreationDate).Ticks) -lt 10) {
        Stop-Process -InputObject $process -ErrorAction Stop
        if (-not $process.WaitForExit(3000)) {
            throw "MuMuNxDevice PID $($helper.ProcessId) did not exit"
        }
        Write-Output $helper.ProcessId
    }
}
if (Get-InstanceHelpers) { throw 'Instance-scoped MuMuNxDevice processes remain' }
"""


def _cleanup_mumu_helpers(manager, index, log, timeout):
    if os.name != "nt":
        return
    env = dict(os.environ, QQREADER_MUMU_ROOT=str(manager.resolve().parent.parent),
               QQREADER_MUMU_INDEX=str(index))
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _CLEAN_MUMU_HELPERS],
        capture_output=True, timeout=timeout, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"MUMU_HELPERS_NOT_CLEAN: {detail}")
    stopped = result.stdout.decode(errors="replace").split()
    if stopped:
        log(f"[清理] MuMu 实例 {index} 残留设备进程已退出：{', '.join(stopped)}")


def shutdown_emulator(machine, log=print, timeout=30):
    try:
        manager = Path(machine.emulator_path)
        if "mumumanager" not in manager.name.lower():
            manager = manager.with_name("MuMuManager.exe")
        index = int(machine.emulator_vm_index)
        if index < 0 or not manager.is_file():
            raise ValueError("MuMuManager / instance configuration is invalid")
        prefix = [str(manager)]
        options = dict(capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = subprocess.run(prefix + ["control", "--vmindex", str(index), "shutdown"], **options)
        if result.returncode:
            log(f"[清理] 关停命令 exit={result.returncode}，再发一次关停并核对实际状态")
            subprocess.run(prefix + ["control", "-v", str(index), "shutdown"], **options)
        deadline = time.monotonic() + timeout
        while True:
            result = subprocess.run(prefix + ["info", "--vmindex", str(index)], **options)
            try:
                info = json.loads(result.stdout.decode("utf-8-sig")) if result.returncode == 0 else None
            except (UnicodeError, json.JSONDecodeError):
                info = None
            if (result.returncode == 0 and isinstance(info, dict)
                    and info.get("is_process_started") is False
                    and info.get("is_android_started") is False
                    and all(int(info.get(key) or 0) <= 0
                            for key in ("player_pid", "vbox_pid", "vm_pid", "pid", "headless_pid"))):
                _cleanup_mumu_helpers(manager, index, log, timeout)
                log(f"[清理] MuMu 实例 {index} 已确认关闭")
                return True
            if time.monotonic() >= deadline:
                raise TimeoutError("MuMu instance did not stop before deadline")
            time.sleep(1)
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError) as exc:
        log(f"[清理失败] {exc}")
        return False
