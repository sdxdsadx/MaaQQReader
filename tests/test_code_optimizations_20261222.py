"""回归测试：2026-12-22 源码审查与安全优化批次。"""

from __future__ import annotations

import json
import sys
import threading
import time
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from qqreader import daily_plan
from qqreader.maa import ctypes_client
from qqreader.maa.client import RecoResult
from qqreader.page import blocking_popup, captcha_markers
from qqreader.reward import nav
from qqreader.runner import handoff
from qqreader.runner.exit_codes import EXIT_BLOCKED_BY_CAPTCHA
from qqreader.tasks import reading_reward, sunday_lottery, weekly_reading
from qqreader.workflow import CHINA_TIMEZONE
from scripts import daily_all, run_maa_ad, run_task


class _FakeShot:
    def save(self, path: Path) -> Path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"PNG")
        return Path(path)


class _CountingClient:
    def __init__(self, frames):
        self._frames = list(frames)
        self._idx = 0
        self.connected = 0
        self.closed = 0
        self.screencaps = 0
        self.clicks = []
        self.swipes = []
        self.keys = []
        self.started = []

    def connect(self):
        self.connected += 1

    def close(self):
        self.closed += 1

    def screencap(self):
        self.screencaps += 1
        return _FakeShot()

    def recognize(self, _kind, _params, _shot):
        frame = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1
        return RecoResult(
            "OCR",
            hit=bool(frame),
            detail={"all": [{"text": t, "box": list(b)} for t, b in frame]},
        )

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def swipe(self, *args):
        self.swipes.append(args)
        return True

    def click_key(self, code):
        self.keys.append(code)
        return True

    def start_app(self, package):
        self.started.append(package)
        return True


def test_captcha_markers_unified_across_modules() -> None:
    expected = captcha_markers.CAPTCHA_MARKERS
    assert "请在下图依次点击" in expected
    assert nav._CAPTCHA_MARKERS == expected
    assert handoff.CAPTCHA_MARKERS == expected
    assert blocking_popup.CAPTCHA_MARKERS == expected
    assert captcha_markers.has_captcha_boxes([("请在下图依次点击", (10, 10, 100, 30))])
    assert sunday_lottery._has_captcha([("请在下图依次点击", (10, 10, 100, 30))])
    client = _CountingClient([[("请在下图依次点击", (10, 10, 100, 30))]])
    with pytest.raises(reading_reward.RewardCaptchaBlocked):
        reading_reward.checked_reward_boxes(client)


def test_daily_all_main_skips_shutdown_on_captcha_exit(monkeypatch) -> None:
    shutdown = MagicMock()
    monkeypatch.setattr(sys, "argv", ["daily_all.py"])
    monkeypatch.setattr(
        "qqreader.config.load_config",
        lambda _p: SimpleNamespace(machine=SimpleNamespace(emulator_path="")),
    )
    monkeypatch.setattr("qqreader.emulator_cleanup.shutdown_emulator", shutdown)
    monkeypatch.setattr(daily_all, "_main", lambda: EXIT_BLOCKED_BY_CAPTCHA)

    code = daily_all.main()

    assert code == EXIT_BLOCKED_BY_CAPTCHA
    shutdown.assert_not_called()


def test_daily_all_main_shuts_down_on_normal_exit(monkeypatch) -> None:
    shutdown = MagicMock()
    monkeypatch.setattr(sys, "argv", ["daily_all.py"])
    monkeypatch.setattr(
        "qqreader.config.load_config",
        lambda _p: SimpleNamespace(machine=SimpleNamespace(emulator_path="")),
    )
    monkeypatch.setattr("qqreader.emulator_cleanup.shutdown_emulator", shutdown)
    monkeypatch.setattr(daily_all, "_main", lambda: 0)

    assert daily_all.main() == 0
    shutdown.assert_called_once()


def test_daily_all_plan_includes_weekly_and_respects_sunday_gate(monkeypatch, capsys) -> None:
    fake_cfg = SimpleNamespace(
        machine=SimpleNamespace(
            emulator_path="",
            record_dir=Path("."),
            python_executable="",
        )
    )
    monkeypatch.setattr("qqreader.config.load_config", lambda _p: fake_cfg)
    monkeypatch.setattr("qqreader.daily_plan.completed_today", lambda _dirs: {})

    with patch("qqreader.tasks.sunday_lottery.is_sunday_business_day", return_value=False):
        monkeypatch.setattr(sys, "argv", ["daily_all.py", "--plan-only"])
        assert daily_all._main() == 0
    out_weekday = capsys.readouterr().out
    assert "WeeklyReadingFlow" in out_weekday
    assert "SundayLotteryFlow" not in out_weekday

    with patch("qqreader.tasks.sunday_lottery.is_sunday_business_day", return_value=True):
        monkeypatch.setattr(sys, "argv", ["daily_all.py", "--plan-only"])
        assert daily_all._main() == 0
    out_sunday = capsys.readouterr().out
    assert "WeeklyReadingFlow" in out_sunday
    assert "SundayLotteryFlow" in out_sunday


def test_sunday_lottery_view_prizes_clicked_at_most_once(tmp_path: Path) -> None:
    reward_with_view_prizes = (
        ("今日已获赠币 100", (40, 120, 200, 30)),
        ("看小视频领好礼", (40, 300, 220, 30)),
        ("查看奖品", (520, 500, 120, 40)),
    )
    lottery_card = (
        ("抽奖回馈礼献不停", (40, 400, 240, 32)),
        ("每周5天听书30分钟，抽奖机会+1", (40, 520, 320, 30)),
        ("再听2天", (40, 556, 120, 26)),
        ("今日已听", (520, 530, 120, 40)),
        ("本周签满7天，抽奖机会+2", (40, 650, 300, 30)),
        ("再签5天", (40, 686, 120, 26)),
        ("抽奖", (520, 660, 120, 40)),
    )
    client = _CountingClient(
        [reward_with_view_prizes, reward_with_view_prizes, reward_with_view_prizes, lottery_card]
    )
    ok, _boxes = sunday_lottery._navigate_to_lottery_card(
        client, tmp_path, max_scrolls=6, sleep=lambda _: None
    )
    assert ok is True
    assert len(client.clicks) == 1
    assert len(client.swipes) >= 1


def test_sunday_lottery_spin_wait_respects_monotonic_deadline(tmp_path: Path) -> None:
    ready_frame = (
        ("抽奖回馈礼献不停", (40, 400, 240, 32)),
        ("本周签满7天，抽奖机会+2", (40, 650, 300, 30)),
        ("抽奖(0/2)", (520, 660, 140, 40)),
    )
    client = _CountingClient([ready_frame] * 10)
    ticks = iter([0.0, 20.0, 40.0])
    with patch("qqreader.tasks.sunday_lottery.time.monotonic", side_effect=lambda: next(ticks, 40.0)):
        res = sunday_lottery._execute_target_spins(
            client,
            tmp_path,
            "20261227_120000",
            key="checkin_7d",
            label="本周签满7天",
            parser=sunday_lottery.parse_checkin_7d_row,
            max_spins=2,
            spin_wait_seconds=15.0,
            poll_interval=1.0,
            sleep=lambda _: None,
            initial_boxes=ready_frame,
        )
    assert res.status == "FAILED"
    # 初始帧复用，且 monotonic 超时后不再继续轮询。
    assert client.screencaps <= 4


def test_weekly_reading_reuses_initial_client_without_reconnect(tmp_path: Path) -> None:
    row_frame = (
        ("今日已获赠币 100", (40, 120, 200, 30)),
        ("每周阅读600分钟", (40, 420, 260, 30)),
        ("再读500分钟", (40, 456, 150, 26)),
    )
    after_frame = (
        ("今日已获赠币 100", (40, 120, 200, 30)),
        ("每周阅读600分钟", (40, 420, 260, 30)),
        ("再读495分钟", (40, 456, 150, 26)),
    )
    initial = _CountingClient([row_frame, row_frame])
    verify = _CountingClient([after_frame, after_frame])
    tue = datetime(2026, 12, 22, 13, 0, tzinfo=CHINA_TIMEZONE)

    res = weekly_reading.run_weekly_reading(
        lambda: verify,
        tmp_path,
        lambda _mins: 0,
        at=tue,
        explicit_cap_minutes=5,
        sleep=lambda _: None,
        initial_client=initial,
    )
    assert res.succeeded is True
    assert res.status == "PROGRESSED"
    assert initial.connected == 0
    assert initial.closed == 1
    assert verify.connected == 1
    assert verify.closed == 1


def test_run_task_passes_preflight_client_to_weekly_reading(monkeypatch, tmp_path: Path) -> None:
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path / "records",
            screenshot_dir=tmp_path / "shots",
            package_name="com.qq.reader",
        ),
        tasks={},
    )
    probe = _CountingClient([])
    monkeypatch.setattr(run_task, "build_maa_client", lambda _c: probe)
    monkeypatch.setattr(run_task, "run_device_preflight", lambda *_a, **_k: (True, "ok"))
    captured = {}

    def fake_run(*_args, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            succeeded=True,
            status="PACING_COVERED",
            reason="ok",
            planned_minutes=0,
            before_remaining=10,
            after_remaining=10,
            weekly_claimed=False,
            truncated_by_explicit_cap=True,
            exit_code=0,
            before_screenshot=None,
            after_screenshot=None,
        )

    with patch("qqreader.tasks.weekly_reading.run_weekly_reading", side_effect=fake_run):
        code = run_task._main(
            Namespace(
                task="WeeklyReadingFlow",
                config="cfg.json",
                timeout_minutes=20.0,
                minutes=3.0,
                duration_minutes=None,
                max_daily_minutes=75.0,
                force=False,
                book_title="",
                cover_image="",
                no_first_book_fallback=False,
            ),
            object(),
            cfg,
        )
    assert code == 0
    assert captured["initial_client"] is probe
    assert probe.closed == 1


def test_ctypes_client_cleans_custom_state_and_partial_connect() -> None:
    state = ctypes_client._CustomState([b"PNG"])
    key = ctypes_client._register_state(state)
    cfg = ctypes_client.CtypesMaaConfig(runtime_dir=Path("."), controller="custom", custom_images=(b"PNG",))
    client = ctypes_client.CtypesMaaClient(cfg)
    client._state_key = key
    client._custom_state = state
    assert key in ctypes_client._STATES
    client.close()
    assert key not in ctypes_client._STATES
    assert client._state_key is None
    assert client._custom_state is None

    dll_dir = MagicMock()

    def fake_ensure():
        client._dll_dir = dll_dir

    client._ensure_library = fake_ensure
    client._create_resource = MagicMock(side_effect=RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        client.connect()
    dll_dir.close.assert_called_once()
    assert client._dll_dir is None


def test_daily_plan_atomic_write_and_date_prefilter(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "daily_success" / "sample.json"
    daily_plan._atomic_write_json(target, {"ok": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert not target.with_suffix(".tmp").exists()

    now = datetime(2026, 12, 22, 12, 0, tzinfo=CHINA_TIMEZONE)
    old_file = tmp_path / "daily_success" / "DailyAdFlow_20250101_100000.json"
    old_file.write_text(
        json.dumps({"task": "DailyAdFlow", "outcome": "SUCCESS", "business_day": "2025-01-01"}),
        encoding="utf-8",
    )
    today_file = tmp_path / "daily_success" / "DailyAdFlow_20261222_100000.json"
    today_file.write_text(
        json.dumps({"task": "DailyAdFlow", "outcome": "SUCCESS", "business_day": "2026-12-22"}),
        encoding="utf-8",
    )
    dateless = tmp_path / "daily_flows" / "manual.json"
    dateless.parent.mkdir(parents=True, exist_ok=True)
    dateless.write_text(
        json.dumps(
            {
                "business_day": "2026-12-22",
                "steps": [
                    {
                        "task_key": "DailyExternalAppFlow",
                        "state": "SUCCEEDED",
                        "exit_code": 0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    real_read_text = Path.read_text
    read_names: list[str] = []

    def tracking_read_text(self: Path, *args, **kwargs):
        read_names.append(self.name)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", tracking_read_text)
    done = daily_plan.completed_today([tmp_path], at=now)
    assert "DailyAdFlow" in done
    assert "DailyExternalAppFlow" in done
    assert old_file.name not in read_names
    assert today_file.name in read_names
    assert dateless.name in read_names


def test_gui_finish_serial_without_config_attribute_does_not_crash() -> None:
    from qqreader.gui.app import QQReaderGui

    gui = object.__new__(QQReaderGui)
    gui._daily_cleanup_pending = False
    gui._serial_run = SimpleNamespace(
        state=None,
        assessment={},
        counts=lambda: {"SUCCEEDED": 0, "FAILED": 0, "SKIPPED": 0},
    )
    gui._log = MagicMock()
    gui._set_current = MagicMock()
    gui._set_status = MagicMock()
    gui._refresh_steps_view = MagicMock()
    gui._progress_var = SimpleNamespace(set=lambda _v: None)
    gui._serial_record_path = None
    gui._finish_serial()
    gui._set_status.assert_called_once()


def test_audiobook_watchdog_logs_throttled_warn(capsys) -> None:
    runner = object.__new__(run_maa_ad.MaaTaskRunner)
    stop = threading.Event()
    calls = 0

    def boom(_elapsed, _wait):
        nonlocal calls
        calls += 1
        if calls >= 2:
            stop.set()
        raise RuntimeError("adb lost")

    runner._watchdog_step = boom
    runner._audiobook_watchdog(stop, 60.0, interval=0.01)
    out = capsys.readouterr().out
    assert out.count("[audiobook-watchdog] WARN 异常: RuntimeError: adb lost") == 1


def test_mumu_launch_instance_uses_detached_popen_and_keeps_mock_runner() -> None:
    import subprocess
    from qqreader.maa import emulator

    install = emulator.Installation(
        kind=emulator.KIND_MUMU,
        root=Path("C:/MuMu"),
        adb_path=Path("C:/MuMu/adb.exe"),
        manager_path=Path("C:/MuMu/MuMuManager.exe"),
    )
    fake_proc = MagicMock()
    with patch("qqreader.maa.emulator.subprocess.Popen", return_value=fake_proc) as popen:
        assert emulator.launch_instance(install, 4) is True
    popen.assert_called_once()
    args, kwargs = popen.call_args
    assert args[0] == ["C:\\MuMu\\MuMuManager.exe", "control", "-v", "4", "launch"]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["close_fds"] is True
    fake_proc.wait.assert_called_once()

    custom_runner = MagicMock(return_value=SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert emulator.launch_instance(install, 4, runner=custom_runner) is True
    custom_runner.assert_called_once()


def test_gui_start_process_without_capture_detaches_stdio(tmp_path: Path) -> None:
    import subprocess
    from qqreader.gui.app import QQReaderGui

    gui = object.__new__(QQReaderGui)
    gui._busy = False
    gui._adb_override = None
    gui.repo_root = tmp_path
    gui._log = MagicMock()
    gui._set_running_ui = MagicMock()
    gui._set_status = MagicMock()
    fake_proc = MagicMock()
    fake_proc.stdout = None
    fake_proc.wait.return_value = 0

    with patch("qqreader.gui.app.subprocess.Popen", return_value=fake_proc) as popen, patch(
        "qqreader.gui.app.threading.Thread"
    ):
        gui._start_process(
            ["MuMuManager.exe", "control", "--vmindex", "4", "launch"],
            status="启动中",
            capture_output=False,
        )
    _, kwargs = popen.call_args
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["close_fds"] is True


def test_ensure_reward_page_retries_once_and_stops_on_captcha(tmp_path: Path) -> None:
    launcher = (("QQ阅读", (520, 420, 90, 30)), ("桌面", (220, 420, 90, 30)))
    reward = (("今日已获赠币 120", (40, 120, 200, 30)),)
    client = _CountingClient([launcher] * 6 + [reward])
    res = nav.ensure_reward_page(
        client, package="com.qq.reader", diag_dir=tmp_path, start_wait=0.0, sleep=lambda _: None
    )
    assert res.ok is True
    assert client.started == ["com.qq.reader"]

    cap_client = _CountingClient([[("安全验证", (10, 10, 100, 30))]])
    cap_res = nav.ensure_reward_page(
        cap_client, package="com.qq.reader", diag_dir=tmp_path, start_wait=0.0, sleep=lambda _: None
    )
    assert cap_res.blocked_by_captcha is True
    assert cap_client.started == []


def test_media_state_regex_shared_between_audiobook_and_runner() -> None:
    from qqreader.tasks import audiobook_reward

    assert run_maa_ad._QQ_MEDIA_STATE_RE.pattern == audiobook_reward.QQ_MEDIA_STATE_RE.pattern


def test_auto_read_win_capture_gracefully_returns_none_without_pil(monkeypatch) -> None:
    from scripts import auto_read_30min

    monkeypatch.setattr(auto_read_30min, "_WIN_CAPTURE_WARNED", False)
    monkeypatch.setitem(sys.modules, "PIL", None)
    assert auto_read_30min._win_capture() is None
    assert auto_read_30min._snap() is None


def test_ctypes_screencap_runs_ensure_capture_ready_only_once_on_retries(
    tmp_path: Path, monkeypatch
) -> None:
    import ctypes
    from qqreader.maa.client import MaaClientError

    client = object.__new__(ctypes_client.CtypesMaaClient)
    client._connected = True
    client._controller = ctypes.c_void_p(1)
    client._config = ctypes_client.CtypesMaaConfig(
        runtime_dir=tmp_path,
        controller="adb",
        adb_path="adb.exe",
        adb_address="127.0.0.1:16512",
    )
    fake_lib = MagicMock()
    fake_lib.MaaControllerPostScreencap.side_effect = [101, 102, 103]
    fake_lib.MaaControllerWait.return_value = 4000
    client._lib = fake_lib

    ensure_calls = []
    sleeps = []
    monkeypatch.setattr(
        "qqreader.maa.adb.ensure_capture_ready",
        lambda *args, **kwargs: ensure_calls.append((args, kwargs)) or False,
    )
    monkeypatch.setattr(ctypes_client.time, "sleep", sleeps.append)

    with pytest.raises(MaaClientError, match="4000"):
        client.screencap()

    assert len(ensure_calls) == 1
    assert sleeps == [1.0, 2.0]


def test_game_open_row_fast_fails_when_online_card_absent_at_bottom() -> None:
    from qqreader.page.feature_keys import DEFAULT_FEATURE_KEYS
    from qqreader.page.observation import PageObservation
    from qqreader.page.states import Orientation, RunState
    from qqreader.tasks import Action, GameTaskAdapter, feature_key
    from qqreader.tasks.common import health_fatal_errors
    from qqreader.tasks.game import build_game_action_plan
    from tests.helpers import QQ, SimulatedDevice, make_context
    from tests.test_daily_popups import FakeClient

    keys = DEFAULT_FEATURE_KEYS
    bottom_frame = [
        ("今日已获赠币 174", (40, 120, 220, 32)),
        ("游戏任意充值领赠币 +70赠币", (40, 620, 360, 34)),
        ("去玩游戏", (560, 620, 110, 42)),
        ("抽奖回馈礼献不停", (40, 960, 240, 32)),
        ("回到顶部", (280, 1180, 160, 36)),
    ]
    client = FakeClient([bottom_frame])
    device = SimulatedDevice()
    adapter = GameTaskAdapter(
        game_duration_seconds=60.0,
        exit_action=Action.tap_point(695, 302),
        device=device,
        plan=build_game_action_plan(keys),
        expected_package=keys.qq_reader_package,
        popup_feature=feature_key(keys, keys.popup_close),
        navigation_client=client,
    )
    obs = PageObservation(
        current_app=QQ,
        orientation=Orientation.PORTRAIT,
        ocr_texts=tuple(text for text, _ in bottom_frame),
    )
    ctx = make_context(obs, run_state=RunState.RUNNING)
    ctx.update_data(game_entry_scrolls=adapter._max_entry_scrolls)

    step1 = adapter._open_game_row(ctx)
    assert step1.progress is False
    assert not ctx.get("game_entry_missing")
    assert ctx.get("game_entry_missing_checks") == 1
    assert client.clicks == []

    step2 = adapter._open_game_row(ctx)
    assert step2.progress is False
    assert ctx.get("game_entry_missing") is True
    assert ctx.get("game_entry_missing_checks") == 2
    assert client.clicks == []

    fatal_names = [
        spec.name
        for spec in health_fatal_errors(keys)
        if spec.when.evaluate(ctx).satisfied
    ]
    assert "game_entry_missing" in fatal_names


def test_game_open_row_does_not_fast_fail_when_target_row_visible() -> None:
    from qqreader.page.feature_keys import DEFAULT_FEATURE_KEYS
    from qqreader.page.observation import PageObservation
    from qqreader.page.states import Orientation, RunState
    from qqreader.tasks import Action, GameTaskAdapter, feature_key
    from qqreader.tasks.game import build_game_action_plan
    from tests.helpers import QQ, SimulatedDevice, make_context
    from tests.test_daily_popups import FakeClient

    keys = DEFAULT_FEATURE_KEYS
    frame_with_target = [
        ("今日已获赠币 120", (40, 120, 220, 32)),
        ("玩游戏领赠币", (40, 620, 220, 34)),
        ("抽奖回馈礼献不停", (40, 960, 240, 32)),
    ]
    client = FakeClient([frame_with_target])
    device = SimulatedDevice()
    adapter = GameTaskAdapter(
        game_duration_seconds=60.0,
        exit_action=Action.tap_point(695, 302),
        device=device,
        plan=build_game_action_plan(keys),
        expected_package=keys.qq_reader_package,
        popup_feature=feature_key(keys, keys.popup_close),
        navigation_client=client,
    )
    obs = PageObservation(
        current_app=QQ,
        orientation=Orientation.PORTRAIT,
        ocr_texts=tuple(text for text, _ in frame_with_target),
    )
    ctx = make_context(obs, run_state=RunState.RUNNING)
    ctx.update_data(game_entry_scrolls=adapter._max_entry_scrolls, game_entry_missing_checks=1)

    step = adapter._open_game_row(ctx)
    assert step.progress is False
    assert not ctx.get("game_entry_missing")
    assert ctx.get("game_entry_missing_checks") == 0


def test_auto_read_recover_skips_redundant_screencap_when_ocr_failed(
    tmp_path: Path, monkeypatch
) -> None:
    from scripts import auto_read_30min as arm

    calls = 0
    logs = []

    class _FailingClient:
        def screencap(self):
            nonlocal calls
            calls += 1
            raise RuntimeError("截图失败，Maa 状态码 4000")

    monkeypatch.setattr(arm, "_client", _FailingClient())
    monkeypatch.setattr(arm, "_evidence_dir", tmp_path)
    monkeypatch.setattr(arm, "_adb_path", None)
    monkeypatch.setattr(arm, "_LAST_OCR_CAPTURE_FAILED", False)
    monkeypatch.setattr(
        arm,
        "reader_focus",
        lambda: "  mCurrentFocus=Window{def u0 com.qq.reader/com.qq.reader.MainActivity}",
    )
    monkeypatch.setattr(arm, "log", logs.append)
    monkeypatch.setattr(arm.time, "sleep", lambda _: None)

    with pytest.raises(RuntimeError, match="无法确认安全页面"):
        arm.recover_reader_page(1)

    assert calls == 3
    assert sum("现场记录" in line for line in logs) == 3



