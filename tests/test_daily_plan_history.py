import json
import tempfile
import unittest
from unittest.mock import Mock
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from qqreader.daily_plan import completed_today, filter_completed_plans, write_success
from qqreader.gui.task_catalog import apply_daily_preset, default_settings


NOW = datetime.fromisoformat("2026-10-29T15:00:00+08:00")


class DailyPlanHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def save(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def step(self, task, *, state="SUCCEEDED", minutes=35):
        return {"task_key": task, "state": state, "exit_code": 0 if state == "SUCCEEDED" else 10,
                "settings": {"minutes": minutes}}

    def test_failed_batch_preserves_completed_long_steps_but_not_blocked_task(self):
        self.save("daily_flows/a.json", {"business_day": "2026-10-29", "state": "BLOCKED_BY_CAPTCHA",
                  "steps": [self.step("DailyReadingFlow"), self.step("DailyAdFlow", state="BLOCKED_BY_CAPTCHA")]})
        self.assertEqual(set(completed_today([self.root], at=NOW)), {"DailyReadingFlow"})

    def test_short_smoke_and_yesterdays_success_do_not_complete_today(self):
        self.save("daily_flows/smoke.json", {"business_day": "2026-10-29", "steps": [self.step("DailyReadingFlow", minutes=1)]})
        self.save("daily_flows/old.json", {"business_day": "2026-10-28", "steps": [self.step("DailyAudiobookFlow")]})
        self.assertEqual(completed_today([self.root], at=NOW), {})

    def test_legacy_cli_step_requires_real_duration_when_settings_empty(self):
        step = self.step("DailyGameFlow")
        step.update(settings={}, started_at="2026-10-29T08:00:00+08:00", ended_at="2026-10-29T08:23:00+08:00")
        self.save("daily_flows/cli.json", {"business_day": "2026-10-29", "steps": [step]})
        self.assertIn("DailyGameFlow", completed_today([self.root], at=NOW))

    def test_receipt_and_standalone_external_success_are_seen_from_both_record_roots(self):
        other = self.root / "other"
        write_success(other, "DailyAdFlow", {"final": 12}, at=NOW)
        self.save("DailyExternalAppFlow_20261029_141117.json", {"task": "DailyExternalAppFlow", "outcome": "SUCCESS"})
        self.assertEqual(set(completed_today([self.root, other], at=NOW)), {"DailyAdFlow", "DailyExternalAppFlow"})

    def test_day_changes_at_four_beijing_time_and_corrupt_records_are_ignored(self):
        write_success(self.root, "DailyLevelAdFlow", {"coin": "done", "points": "done"},
                      at=datetime.fromisoformat("2026-10-29T03:30:00+08:00"))
        (self.root / "broken.json").write_text("{", encoding="utf-8")
        self.assertEqual(completed_today([self.root], at=NOW), {})
        self.assertIn("DailyLevelAdFlow", completed_today([self.root], at=datetime.fromisoformat("2026-10-29T03:59:00+08:00")))

    def test_explicit_short_trial_remains_available_after_daily_success(self):
        def plan(minutes):
            return SimpleNamespace(spec=SimpleNamespace(key="DailyReadingFlow"),
                                   settings=SimpleNamespace(values={"minutes": minutes}))
        trial, formal = plan(1), plan(35)
        remaining, skipped = filter_completed_plans([formal, trial], {"DailyReadingFlow": "proof.json"})
        self.assertEqual(remaining, [trial])
        self.assertEqual(skipped, ["DailyReadingFlow"])

    def test_formal_daily_preset_includes_the_two_new_tasks(self):
        settings = default_settings()
        apply_daily_preset(settings, formal=True)
        self.assertTrue(settings["DailyLevelAdFlow"].enabled)
        self.assertTrue(settings["DailyExternalAppFlow"].enabled)

    def test_gui_does_not_start_a_process_when_all_six_daily_tasks_are_done(self):
        from qqreader.daily_plan import DAILY_TASKS
        from qqreader.gui.app import QQReaderGui
        from qqreader.gui.task_catalog import DEFAULT_TASK_CATALOG
        from unittest.mock import patch
        gui = object.__new__(QQReaderGui)
        gui._prepare_serial = lambda: True
        gui._settings = default_settings()
        apply_daily_preset(gui._settings, formal=True)
        gui._catalog = DEFAULT_TASK_CATALOG
        gui._ordered_catalog = DEFAULT_TASK_CATALOG
        gui._config = SimpleNamespace(machine=SimpleNamespace(record_dir=self.root))
        gui.repo_root = self.root
        gui._start_serial_plan = Mock()
        gui._log = Mock()
        gui._set_status = Mock()
        with patch("qqreader.daily_plan.completed_today", return_value={key: "proof.json" for key in DAILY_TASKS}):
            gui._run_serial()
        gui._start_serial_plan.assert_not_called()
        self.assertEqual(gui._serial_plan, [])

