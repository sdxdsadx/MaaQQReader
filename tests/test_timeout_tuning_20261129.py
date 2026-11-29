"""2026-11-29 超时调优与失败快速收敛回归测试。

验证：
1. 任务目录、示例配置、默认配置、动态计划、daily_all 与 1 分钟试跑预设均采用收紧后的合理超时；
2. scripts/run_task.py 对阅读/旧流程/广告/等级广告/外部应用落实独立超时并返回 EXIT_TIMEOUT (11)；
3. scripts/mvp_daily.py::step_ads 在连续 AD_INVENTORY_UNAVAILABLE 或连续单轮超时时提前收敛，
   同时不误杀普通干广告重试；
4. MFAAvalonia 的 1 分钟试跑预设同步收紧 timeout_minutes。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import daily_all  # noqa: E402
import mvp_daily  # noqa: E402
import run_task  # noqa: E402
from qqreader.config import default_config, load_config  # noqa: E402
from qqreader.gui.dynamic_plan import plan_from_cards  # noqa: E402
from qqreader.gui.task_catalog import (  # noqa: E402
    TRIAL_PRESET_KEYS,
    TRIAL_TIMEOUT_MINUTES,
    apply_daily_preset,
    default_settings,
    default_timeout_minutes,
)
from qqreader.mfa.interface import build_interface, option_name  # noqa: E402
from qqreader.runner.exit_codes import EXIT_TIMEOUT  # noqa: E402
from qqreader.tasks.ad import DEFAULT_AD_TIMEOUT_SECONDS  # noqa: E402
from qqreader.tasks.external_app import DEFAULT_EXTERNAL_APP_TIMEOUT_SECONDS  # noqa: E402
from qqreader.tasks.level_ad import (  # noqa: E402
    DEFAULT_LEVEL_AD_TIMEOUT_SECONDS,
    MAX_LEVEL_AD_ATTEMPTS,
    SINGLE_AD_WATCH_TIMEOUT_SECONDS,
)


def test_catalog_and_module_timeout_defaults_are_tightened() -> None:
    expected = {
        "DailyReadingFlow": 43.0,
        "DailyAudiobookFlow": 42.0,
        "DailyGameFlow": 30.0,
        "DailyAdFlow": 30.0,
        "DailyLevelAdFlow": 15.0,
        "DailyExternalAppFlow": 5.0,
        "ClaimOneReward": 4.0,
        "ClaimAudiobookReward": 4.0,
    }
    for task_key, minutes in expected.items():
        assert default_timeout_minutes(task_key) == minutes, task_key

    assert DEFAULT_AD_TIMEOUT_SECONDS == 30 * 60
    assert DEFAULT_LEVEL_AD_TIMEOUT_SECONDS == 15 * 60
    assert SINGLE_AD_WATCH_TIMEOUT_SECONDS == 120
    assert MAX_LEVEL_AD_ATTEMPTS == 6
    assert DEFAULT_EXTERNAL_APP_TIMEOUT_SECONDS == 5 * 60
    assert default_config().task("DailyAdFlow").timeout_seconds == 1800
    assert default_config().task("DailyGameFlow").timeout_seconds == 1800


def test_example_configs_match_tuned_timeouts() -> None:
    expected_seconds = {
        "DailyReadingFlow": 2580,
        "DailyAudiobookFlow": 2520,
        "DailyAdFlow": 1800,
        "DailyGameFlow": 1800,
        "DailyLevelAdFlow": 900,
        "DailyExternalAppFlow": 300,
    }
    json_cfg = load_config(ROOT / "configs" / "qqreader.example.json")
    for task_key, seconds in expected_seconds.items():
        assert json_cfg.task(task_key).timeout_seconds == seconds, task_key

    yaml_text = (ROOT / "configs" / "qqreader.example.yaml").read_text(encoding="utf-8")
    for task_key, seconds in expected_seconds.items():
        assert f"{task_key}:" in yaml_text
        assert f"timeout_seconds: {seconds}" in yaml_text


def test_trial_preset_scales_timeout_down_in_gui_and_mfa() -> None:
    settings = default_settings()
    apply_daily_preset(settings, formal=False)
    for key in TRIAL_PRESET_KEYS:
        assert settings[key].values["timeout_minutes"] == TRIAL_TIMEOUT_MINUTES

    apply_daily_preset(settings, formal=True)
    assert settings["DailyReadingFlow"].values["timeout_minutes"] == 43
    assert settings["DailyAudiobookFlow"].values["timeout_minutes"] == 42
    assert settings["DailyGameFlow"].values["timeout_minutes"] == 30
    assert settings["DailyAdFlow"].values["timeout_minutes"] == 30
    assert settings["DailyLevelAdFlow"].values["timeout_minutes"] == 15
    assert settings["DailyExternalAppFlow"].values["timeout_minutes"] == 5

    interface = build_interface(version="0.1.0")
    trial_preset = next(p for p in interface["preset"] if p["name"] == "1 分钟试跑")
    by_name = {t["name"]: t for t in trial_preset["task"]}
    for name, key in (
        ("每日自动阅读", "DailyReadingFlow"),
        ("每日听书", "DailyAudiobookFlow"),
        ("每日游戏", "DailyGameFlow"),
    ):
        opts = by_name[name]["option"][option_name(key)]
        assert opts["timeout_minutes"] == str(TRIAL_TIMEOUT_MINUTES)


def test_dynamic_plan_uses_tighter_timeout_buffers() -> None:
    settings, _ = plan_from_cards(
        {
            "DailyAudiobookFlow": "每日听书30分钟 再听12分钟即可获得",
            "DailyGameFlow": "玩游戏领赠币 去玩游戏 再玩19分钟即可领取",
            "DailyReadingFlow": "每日阅读领赠币 今日再读30分钟领20赠币",
        }
    )
    assert settings["DailyAudiobookFlow"].values["minutes"] == 17
    assert settings["DailyAudiobookFlow"].values["timeout_minutes"] == 24
    assert settings["DailyGameFlow"].values["duration_minutes"] == 24
    assert settings["DailyGameFlow"].values["timeout_minutes"] == 31
    assert settings["DailyReadingFlow"].values["minutes"] == 35
    assert settings["DailyReadingFlow"].values["timeout_minutes"] == 43


def test_daily_all_assigns_per_task_timeouts() -> None:
    assert daily_all.task_timeout_minutes("DailyReadingFlow", ["--minutes", "35"]) == 43.0
    assert daily_all.task_timeout_minutes("DailyAudiobookFlow", ["--minutes", "35"]) == 42.0
    assert daily_all.task_timeout_minutes("DailyGameFlow", ["--duration-minutes", "22"]) == 28.0
    assert daily_all.task_timeout_minutes("DailyGameFlow", ["--duration-minutes", "25"]) == 31.0
    assert daily_all.task_timeout_minutes("DailyAdFlow", []) == 30.0
    assert daily_all.task_timeout_minutes("DailyLevelAdFlow", []) == 15.0
    assert daily_all.task_timeout_minutes("DailyExternalAppFlow", []) == 5.0


def test_run_task_resolves_timeout_priority() -> None:
    cfg = SimpleNamespace(
        tasks={"DailyExternalAppFlow": SimpleNamespace(timeout_seconds=420)}
    )
    assert (
        run_task._resolve_timeout_minutes(
            Namespace(task="DailyExternalAppFlow", timeout_minutes=9.0), cfg
        )
        == 9.0
    )
    assert (
        run_task._resolve_timeout_minutes(
            Namespace(task="DailyExternalAppFlow", timeout_minutes=None), cfg
        )
        == 7.0
    )
    assert (
        run_task._resolve_timeout_minutes(
            Namespace(task="DailyLevelAdFlow", timeout_minutes=None), cfg
        )
        == 15.0
    )


def test_run_reading_task_enforces_timeout_and_kills_tree(monkeypatch, capsys) -> None:
    killed: list[int] = []

    class HangingProc:
        pid = 54321

        def wait(self, timeout=None):
            assert timeout == 12.0
            raise subprocess.TimeoutExpired(cmd="auto_read", timeout=timeout)

    monkeypatch.setattr(run_task.subprocess, "Popen", lambda *a, **k: HangingProc())
    monkeypatch.setattr(run_task, "_kill_process_tree", lambda proc: killed.append(proc.pid))

    code = run_task._run_reading_task("configs/c.json", 35, timeout_seconds=12.0)

    assert code == EXIT_TIMEOUT
    assert killed == [54321]
    assert "[outcome] TIMEOUT" in capsys.readouterr().out


def test_run_legacy_task_enforces_watchdog_timeout(monkeypatch, tmp_path: Path, capsys) -> None:
    import threading

    killed: list[int] = []
    unblock = threading.Event()

    class BlockingStdout:
        def __iter__(self):
            unblock.wait(timeout=3.0)
            return iter([])

    class HangingLegacyProc:
        pid = 65432
        stdout = BlockingStdout()

        def wait(self, timeout=None):
            return -1

    def fake_kill(proc) -> None:
        killed.append(proc.pid)
        unblock.set()

    resource_dir = tmp_path / "resource"
    (resource_dir / "pipeline").mkdir(parents=True)
    (resource_dir / "pipeline" / "qq_reader_trial.json").write_text("{}", encoding="utf-8")
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            maa_resource_dir=str(resource_dir),
            maa_runtime_dir="dev",
            adb_path="adb.exe",
            adb_address="127.0.0.1:16384",
            package_name="com.qq.reader",
            log_dir=str(tmp_path / "logs"),
        )
    )
    monkeypatch.setattr(run_task.subprocess, "Popen", lambda *a, **k: HangingLegacyProc())
    monkeypatch.setattr(run_task, "_kill_process_tree", fake_kill)
    monkeypatch.setattr("qqreader.maa.adb.ensure_maa_ready", lambda *a, **k: (True, "ok"))

    code = run_task._run_legacy_task(
        "DailyAudiobookFlow", cfg, 1.0, timeout_seconds=0.05
    )

    assert code == EXIT_TIMEOUT
    assert killed == [65432]
    assert "[outcome] TIMEOUT" in capsys.readouterr().out


def test_run_task_external_app_timeout_returns_exit_timeout(monkeypatch, tmp_path: Path) -> None:
    fake_client = SimpleNamespace(close=lambda: None)
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path,
            screenshot_dir=tmp_path,
        )
    )
    monkeypatch.setattr(run_task, "build_maa_client", lambda _cfg: fake_client)
    monkeypatch.setattr(run_task, "run_device_preflight", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        "qqreader.tasks.external_app.run_external_apps",
        lambda *_a, **_k: (_ for _ in ()).throw(TimeoutError("外部应用任务达到超时")),
    )
    args = Namespace(task="DailyExternalAppFlow", config="c.json", timeout_minutes=5.0)

    code = run_task._main(args, object(), cfg)

    assert code == EXIT_TIMEOUT
    records = list(tmp_path.glob("DailyExternalAppFlow_*.json"))
    assert len(records) == 1
    assert json.loads(records[0].read_text(encoding="utf-8"))["outcome"] == "TIMEOUT"


def test_run_task_level_ad_timeout_returns_exit_timeout(monkeypatch, tmp_path: Path) -> None:
    fake_client = SimpleNamespace(close=lambda: None)
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            package_name="com.qq.reader",
            record_dir=tmp_path,
            screenshot_dir=tmp_path,
        ),
        captcha=SimpleNamespace(solver="manual"),
    )
    monkeypatch.setattr(run_task, "build_maa_client", lambda _cfg: fake_client)
    monkeypatch.setattr(run_task, "run_device_preflight", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(run_task, "_build_runtime", lambda *_a, **_k: (None, None, None, None))

    def fake_level_ads(*_a, **kwargs):
        kwargs["failure"]["code"] = "LEVEL_TIMEOUT"
        return False, "等级广告达到独立超时"

    monkeypatch.setattr("qqreader.tasks.level_ad.run_level_ads", fake_level_ads)
    args = Namespace(task="DailyLevelAdFlow", config="c.json", timeout_minutes=15.0, quiet=True)

    code = run_task._main(args, object(), cfg)

    assert code == EXIT_TIMEOUT
    records = list(tmp_path.glob("DailyLevelAdFlow_*.json"))
    assert len(records) == 1
    assert json.loads(records[0].read_text(encoding="utf-8"))["outcome"] == "TIMEOUT"


def test_step_ads_stops_early_on_consecutive_inventory_unavailable() -> None:
    reply = SimpleNamespace(
        returncode=4,
        stdout=(
            "礼物：(0, 12) → (0, 12)\n"
            "礼物增加=False\n"
            "VERDICT: FAIL AD_INVENTORY_UNAVAILABLE\n"
        ).encode("utf-8"),
        stderr=b"",
    )
    with tempfile.TemporaryDirectory() as tmp, \
            patch.object(mvp_daily, "LOG_DIR", Path(tmp)), \
            patch.object(mvp_daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
            patch.object(mvp_daily, "_gift_count", return_value=(0, 12)), \
            patch.object(mvp_daily.subprocess, "run", return_value=reply) as mock_run:
        result = mvp_daily.step_ads("python", 12, full=True)

    assert result["ok"] is False
    assert result["rc"] == 4
    assert mock_run.call_count == mvp_daily.AD_INVENTORY_CONSECUTIVE_LIMIT
    assert "AD_INVENTORY_UNAVAILABLE" in (result["evidence"].get("reason") or "")
    assert mock_run.call_args.kwargs["timeout"] == mvp_daily.AD_ROUND_TIMEOUT_SECONDS
    assert mvp_daily.AD_ROUND_TIMEOUT_SECONDS == 270


def test_step_ads_resets_inventory_streak_after_gift_increase() -> None:
    unavail = SimpleNamespace(
        returncode=4,
        stdout="礼物：(10, 12) → (10, 12)\n礼物增加=False\nVERDICT: FAIL AD_INVENTORY_UNAVAILABLE\n".encode("utf-8"),
        stderr=b"",
    )
    win1 = SimpleNamespace(
        returncode=0,
        stdout="礼物：(10, 12) → (11, 12)\n礼物增加=True\nVERDICT: PASS\n".encode("utf-8"),
        stderr=b"",
    )
    win2 = SimpleNamespace(
        returncode=0,
        stdout="礼物：(11, 12) → (12, 12)\n礼物增加=True\nVERDICT: PASS\n".encode("utf-8"),
        stderr=b"",
    )
    replies = [unavail, unavail, win1, unavail, unavail, win2]
    with tempfile.TemporaryDirectory() as tmp, \
            patch.object(mvp_daily, "LOG_DIR", Path(tmp)), \
            patch.object(mvp_daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
            patch.object(mvp_daily, "_gift_count", return_value=(10, 12)), \
            patch.object(mvp_daily.subprocess, "run", side_effect=replies) as mock_run:
        result = mvp_daily.step_ads("python", 2, full=True)

    assert result["ok"] is True
    assert result["evidence"]["final"] == 12
    assert mock_run.call_count == 6


def test_step_ads_stops_early_on_consecutive_round_timeouts() -> None:
    with tempfile.TemporaryDirectory() as tmp, \
            patch.object(mvp_daily, "LOG_DIR", Path(tmp)), \
            patch.object(mvp_daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
            patch.object(mvp_daily, "_gift_count", return_value=(0, 12)), \
            patch.object(
                mvp_daily.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("mvp_ad_flow", 270, output=b"hung"),
            ) as mock_run:
        result = mvp_daily.step_ads("python", 12, full=True)

    assert result["ok"] is False
    assert result["rc"] == 11
    assert mock_run.call_count == mvp_daily.AD_ROUND_TIMEOUT_CONSECUTIVE_LIMIT
    assert "AD_ROUND_TIMEOUT" in (result["evidence"].get("reason") or "")


def test_step_ads_honors_total_timeout_seconds() -> None:
    reply = SimpleNamespace(
        returncode=0,
        stdout="礼物：(0, 12) → (0, 12)\n礼物增加=False\n".encode("utf-8"),
        stderr=b"",
    )

    def slow_round(*_args, **_kwargs):
        time.sleep(0.03)
        return reply

    with tempfile.TemporaryDirectory() as tmp, \
            patch.object(mvp_daily, "LOG_DIR", Path(tmp)), \
            patch.object(mvp_daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
            patch.object(mvp_daily, "_gift_count", return_value=(0, 12)), \
            patch.object(mvp_daily.subprocess, "run", side_effect=slow_round) as mock_run:
        result = mvp_daily.step_ads("python", 12, full=True, timeout_seconds=0.05)

    assert result["ok"] is False
    assert result["rc"] == 11
    assert mock_run.call_count < 5
    assert "AD_FLOW_TIMEOUT" in (result["evidence"].get("reason") or "")
