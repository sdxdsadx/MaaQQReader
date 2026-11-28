import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime
from unittest.mock import patch, Mock

from qqreader.daily_plan import completed_today, DAILY_TASKS
from qqreader.emulator_cleanup import shutdown_emulator


class AcceptanceCleanupTests(unittest.TestCase):
    def test_manual_acceptance_skips_all_daily_tasks_only_on_accepted_day(self):
        now = datetime.fromisoformat("2026-11-05T17:00:00+08:00")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for task in DAILY_TASKS:
                (root / (task + ".json")).write_text(json.dumps(dict(
                    task=task, outcome="SUCCESS", business_day="2026-11-05",
                    acceptance_source="user_confirmation", evidence="用户确认今日正常结束")), encoding="utf-8")
            self.assertEqual(set(completed_today([root], at=now)), set(DAILY_TASKS))
            self.assertEqual(completed_today([root], at=now.replace(day=6)), {})
            data = json.loads((root / "DailyReadingFlow.json").read_text(encoding="utf-8"))
            data.pop("acceptance_source")
            (root / "DailyReadingFlow.json").write_text(json.dumps(data), encoding="utf-8")
            self.assertNotIn("DailyReadingFlow", completed_today([root], at=now))

    def test_shutdown_targets_only_configured_instance_and_verifies_exit(self):
        machine = SimpleNamespace(emulator_path="MuMuManager.exe", emulator_vm_index=4)
        stopped = dict(is_process_started=False, is_android_started=False, player_pid=0, vbox_pid=0)
        with patch("qqreader.emulator_cleanup.Path.is_file", return_value=True), patch(
                "qqreader.emulator_cleanup.subprocess.run", side_effect=[
                    SimpleNamespace(returncode=0),
                    SimpleNamespace(returncode=0, stdout=json.dumps(stopped).encode())]) as run, patch(
                "qqreader.emulator_cleanup._cleanup_mumu_helpers"
        ) as helpers:
            self.assertTrue(shutdown_emulator(machine, Mock()))
            self.assertEqual(run.call_args_list[0].args[0],
                             ["MuMuManager.exe", "control", "--vmindex", "4", "shutdown"])
            self.assertEqual(run.call_count, 2)
            self.assertEqual(helpers.call_args.args[:2], (Path(machine.emulator_path), 4))

    def test_mumu_helper_cleanup_error_makes_shutdown_unconfirmed(self):
        machine = SimpleNamespace(emulator_path="MuMuManager.exe", emulator_vm_index=4)
        info = json.dumps(dict(is_process_started=False, is_android_started=False)).encode()
        log = Mock()
        with patch("qqreader.emulator_cleanup.Path.is_file", return_value=True), patch(
                "qqreader.emulator_cleanup.subprocess.run", side_effect=[
                    SimpleNamespace(returncode=0), SimpleNamespace(returncode=0, stdout=info)]), patch(
                "qqreader.emulator_cleanup._cleanup_mumu_helpers",
                side_effect=RuntimeError("MUMU_HELPERS_NOT_CLEAN"),
        ):
            self.assertFalse(shutdown_emulator(machine, log))
        self.assertIn("MUMU_HELPERS_NOT_CLEAN", log.call_args.args[0])

    def test_shutdown_failure_is_visible_without_masking_task_result(self):
        machine = SimpleNamespace(emulator_path="MuMuManager.exe", emulator_vm_index=4)
        log = Mock()
        with patch("qqreader.emulator_cleanup.Path.is_file", return_value=True), patch(
                "qqreader.emulator_cleanup.subprocess.run", side_effect=OSError("failed")):
            self.assertFalse(shutdown_emulator(machine, log))
        self.assertIn("清理失败", log.call_args.args[0])

    def test_cli_failure_and_interrupt_still_cleanup(self):
        from scripts import daily_all
        for error in [RuntimeError("task failed"), KeyboardInterrupt()]:
            with self.subTest(error=type(error).__name__), patch.object(daily_all, "_main", side_effect=error), patch(
                    "qqreader.config.load_config") as load, patch(
                    "qqreader.emulator_cleanup.shutdown_emulator") as stop, patch("sys.argv", ["daily_all.py"]):
                with self.assertRaises(type(error)):
                    daily_all.main()
                stop.assert_called_once_with(load.return_value.machine)

    def test_gui_failed_daily_run_cleans_configured_machine(self):
        from qqreader.gui.app import QQReaderGui
        gui = object.__new__(QQReaderGui)
        gui._daily_cleanup_pending = True
        gui._config = SimpleNamespace(machine=object())
        gui._log = Mock()
        with patch("qqreader.emulator_cleanup.shutdown_emulator") as stop:
            gui._cleanup_daily_emulator()
            gui._cleanup_daily_emulator()
            stop.assert_called_once_with(gui._config.machine, gui._log)
