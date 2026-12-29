"""Unit tests verifying run_weekly_burst logs uncaught exceptions and shuts down."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_weekly_burst  # noqa: E402
from qqreader.workflow import CHINA_TIMEZONE  # noqa: E402


def _make_config(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path / "records",
            screenshot_dir=tmp_path / "screenshots",
            package_name="com.qq.reader",
            emulator_path=tmp_path / "MuMuManager.exe",
            emulator_vm_index=4,
            adb_path=tmp_path / "adb.exe",
            adb_address="127.0.0.1:16512",
        )
    )


def test_uncaught_exception_logs_traceback_shuts_down_and_returns_nonzero(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(run_weekly_burst, "ROOT", tmp_path)
    cfg = _make_config(tmp_path)
    shutdown_calls: list[object] = []

    def boom_client() -> object:
        raise RuntimeError("boom")

    def fake_shutdown(machine: object, log_fn: object) -> bool:
        shutdown_calls.append(machine)
        return True

    rc = run_weekly_burst.run_burst_session(
        cfg,
        tmp_path / "qqreader.local.json",
        now_fn=lambda: datetime(2026, 12, 26, 0, 30, tzinfo=CHINA_TIMEZONE),
        game_checker=lambda _path, _idx: [],
        launcher=lambda _cfg, _log: None,
        client_factory=boom_client,
        shutdown_fn=fake_shutdown,
    )

    assert rc != 0
    assert len(shutdown_calls) == 1
    log_path = tmp_path / "runtime" / "logs" / "weekly_burst_20261226.log"
    assert log_path.is_file()
    content = log_path.read_text(encoding="utf-8")
    assert "FAILED" in content
    assert "TRACEBACK" in content
    assert "RuntimeError: boom" in content
    assert "shutdown_ok=True" in content


def test_dry_run_exits_zero_without_launching(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(run_weekly_burst, "ROOT", tmp_path)
    cfg = _make_config(tmp_path)
    launched: list[bool] = []
    shutdowns: list[bool] = []

    rc = run_weekly_burst.run_burst_session(
        cfg,
        tmp_path / "qqreader.local.json",
        dry_run=True,
        now_fn=lambda: datetime(2026, 12, 26, 0, 30, tzinfo=CHINA_TIMEZONE),
        game_checker=lambda _path, _idx: [],
        launcher=lambda _cfg, _log: launched.append(True),
        shutdown_fn=lambda _m, _log: (shutdowns.append(True) or True),
    )

    assert rc == 0
    assert launched == []
    assert shutdowns == []
    log_path = tmp_path / "runtime" / "logs" / "weekly_burst_20261226.log"
    assert "DRY_RUN" in log_path.read_text(encoding="utf-8")
