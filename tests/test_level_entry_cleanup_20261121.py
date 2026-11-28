import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from qqreader.gui.app import QQReaderGui
from qqreader.runner.handoff import HandoffVerdict
from qqreader.tasks import level_ad


def test_run_1531_shopping_overlay_is_not_a_reward_or_an_ad_to_wait_on():
    # OCR boxes from the run 1531 failure screenshot after clicking 我要加速.
    page = [
        ("开发者：上海寻梦信息技术有限公司应用权限|隐私政策", (72, 106, 572, 27)),
        ("多多抽奖", (72, 817, 117, 32)),
        ("恭喜获得9.9元秒杀资格", (93, 526, 539, 54)),
        ("拼多多|应用版本：8.32.0更新时间：2026/11/20", (99, 129, 519, 31)),
        ("X", (116, 54, 33, 30)),
        ("放弃奖品", (410, 1108, 123, 38)),
        ("领取资格", (566, 1108, 122, 37)),
        ("反馈", (651, 52, 49, 32)),
    ]
    assert level_ad.unknown_thirdparty_landing(page)
    assert level_ad.webview_landing_close(page) == (116, 54, 33, 30)
    assert not level_ad.unknown_thirdparty_landing([(label, None) for label in ("拼多多", "恭喜获得奖励")])
    assert not level_ad.unknown_thirdparty_landing(page + [("奖励已领取|跳过", None)])


def test_level_page_loading_frame_is_rechecked_before_failing():
    fixture = Path(__file__).parent / "fixtures" / "level_ad_manual_chain_20261108.json"
    frames = json.loads(fixture.read_text(encoding="utf-8"))["frames"]
    done_frame = list(frames.values())[-1]["boxes"]
    client = Mock()
    with patch.object(level_ad, "read_level_boxes", side_effect=[
        [], [("等级", (100, 220, 50, 24))], [], done_frame,
    ]), patch.object(level_ad, "check_handoff", return_value=SimpleNamespace(
        verdict=HandoffVerdict.READY,
    )), patch.object(level_ad, "blank_shop_ad_close", return_value=None), patch.object(
        level_ad.time, "sleep"
    ), patch("qqreader.daily_plan.level_completed_today", return_value={"coin": "receipt"}), patch(
        "qqreader.daily_plan.write_level_success"
    ) as write:
        with tempfile.TemporaryDirectory() as directory:
            succeeded, _ = level_ad.run_level_ads(
                client, Mock(), Mock(), Mock(), package="com.qq.reader",
                screenshot_dir=Path(directory), record_dir=directory,
            )
    assert succeeded
    client.click.assert_called_once_with(125, 232)
    client.swipe.assert_not_called()
    assert write.call_args.args[1] == "points"


def test_unknown_page_records_evidence_without_blind_actions():
    client = Mock()
    client.recognize.return_value.text_boxes.return_value = [("读不到等级页", (20, 60, 120, 25))]
    failure = {}
    with tempfile.TemporaryDirectory() as directory, patch.object(
        level_ad, "read_level_boxes", side_effect=[[], [("等级", (100, 220, 50, 24))]] + [[]] * 5,
    ), patch.object(level_ad, "check_handoff", return_value=SimpleNamespace(
        verdict=HandoffVerdict.READY,
    )), patch.object(level_ad, "blank_shop_ad_close", return_value=None), patch.object(
        level_ad.time, "sleep"
    ), patch("qqreader.daily_plan.level_completed_today", return_value={"coin": "receipt"}), patch(
        "qqreader.daily_plan.write_level_success"
    ) as write:
        succeeded, reason = level_ad.run_level_ads(
            client, Mock(), Mock(), Mock(), package="com.qq.reader",
            screenshot_dir=Path(directory), record_dir=directory, failure=failure,
        )
    assert not succeeded and "points" in reason
    assert failure["code"] == "LEVEL_PAGE_NOT_CONFIRMED"
    assert failure["kind"] == "points"
    assert failure["ocr"] == client.recognize.return_value.text_boxes.return_value
    client.screencap.return_value.save.assert_called_once_with(Path(failure["screenshot"]))
    client.click.assert_called_once()
    client.swipe.assert_not_called()
    write.assert_not_called()


def test_failed_shutdown_is_reported_to_daily_caller():
    gui = object.__new__(QQReaderGui)
    gui._daily_cleanup_pending = True
    gui._config = SimpleNamespace(machine=object())
    gui._log = Mock()
    with patch("qqreader.emulator_cleanup.shutdown_emulator", return_value=False):
        assert gui._cleanup_daily_emulator() is False


def test_confirmed_task_with_unconfirmed_shutdown_does_not_exit_green():
    from qqreader.workflow import FlowRunState, FlowStepState

    gui = object.__new__(QQReaderGui)
    gui._serial_run = SimpleNamespace(
        state=FlowRunState.SUCCEEDED,
        assessment={},
        counts=lambda: {state.value: 0 for state in FlowStepState},
    )
    gui._config = SimpleNamespace(machine=SimpleNamespace(record_dir="records"))
    gui.repo_root = Path(".")
    gui._serial_record_path = None
    gui._cleanup_daily_emulator = Mock(return_value=False)
    for name in ("_save_serial_run", "_set_current", "_set_status", "_refresh_steps_view", "_log"):
        setattr(gui, name, Mock())
    gui._progress_var = Mock()
    with patch("qqreader.daily_plan.reconcile_run"):
        gui._finish_serial()
    assert gui._automation_exit_code == 1
    assert gui._serial_run.assessment["cleanup_error"] == "MUMU_SHUTDOWN_UNCONFIRMED"
    gui._save_serial_run.assert_called_once()


def test_window_close_waits_for_current_task_before_cleanup():
    gui = object.__new__(QQReaderGui)
    gui.root = Mock()
    gui._process = Mock()
    gui._process.poll.return_value = None
    gui._stop_process = Mock()
    gui._stop_serial_run = Mock()
    gui._finish_callback = Mock()
    callback = gui._finish_callback
    gui._set_running_ui = Mock()
    with patch("qqreader.gui.app.messagebox.askyesno", return_value=True):
        gui._on_close()
    gui._stop_process.assert_called_once()
    gui._stop_serial_run.assert_not_called()
    gui.root.destroy.assert_not_called()

    gui._on_process_finished(1)
    gui._stop_serial_run.assert_called_once()
    gui.root.destroy.assert_called_once()
    callback.assert_not_called()


def test_cleanup_log_survives_destroyed_gui():
    import tkinter as tk

    gui = object.__new__(QQReaderGui)
    gui._automation_logging = True
    gui._log_text = Mock()
    gui._log_text.winfo_exists.side_effect = tk.TclError("window already destroyed")
    with patch("builtins.print") as output:
        gui._log("[清理] 模拟器状态已确认")
    output.assert_called_once_with("[清理] 模拟器状态已确认", flush=True)
