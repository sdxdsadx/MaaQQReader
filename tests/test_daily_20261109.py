"""Offline replay of November 9 evidence; no ADB or process launches."""
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch, Mock

from qqreader.daily_plan import (completed_today, reconcile_run, write_success,
                                write_level_success, level_completed_today)
from qqreader.workflow import DailyFlowRun, FlowStepSnapshot, FlowRunState
from qqreader.gui.app import automation_exit_code
from qqreader.tasks.level_ad import (carrier_ad_landing, coin_completion,
                                    level_row_done)

ROOT = Path(__file__).resolve().parents[1]
OCR = json.loads((ROOT / 'tests/fixtures/daily_20261109_ocr.json').read_text(encoding='utf-8'))
NOW = datetime.fromisoformat('2026-11-09T12:00:00+08:00')


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class DailyEvidenceTests(unittest.TestCase):
    def test_actual_coin_receipt_and_returned_level_page(self):
        self.assertIn('恭喜获得奖励', OCR['coin_reward'])
        boxes = [(t, (0, 0, 10, 10)) for t in OCR['coin_return']]
        self.assertTrue(coin_completion(boxes, reward_seen=True))
        self.assertFalse(coin_completion(boxes))
        self.assertFalse(coin_completion(OCR['carrier_boxes'], reward_seen=True))

    def test_actual_carrier_page_is_not_a_coin_or_points_completion(self):
        self.assertTrue(carrier_ad_landing(OCR['carrier_boxes']))
        self.assertFalse(coin_completion(OCR['carrier_boxes']))
        self.assertFalse(level_row_done(OCR['carrier_boxes'], 'points'))
        self.assertFalse(carrier_ad_landing([('中国移动', (0, 0, 20, 20))]))

    def test_two_components_required_and_business_day_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_level_success(tmp, 'coin', {'receipt': 'verified'}, at=NOW)
            self.assertNotIn('DailyLevelAdFlow', completed_today([tmp], at=NOW))
            write_level_success(tmp, 'points', {'row': '今日已完成'}, at=NOW)
            self.assertIn('DailyLevelAdFlow', completed_today([tmp], at=NOW))
            tomorrow = datetime.fromisoformat('2026-11-10T06:00:00+08:00')
            self.assertEqual(level_completed_today(tmp, at=tomorrow), {})
            self.assertNotIn('DailyLevelAdFlow', completed_today([tmp], at=tomorrow))

    def run_failed(self, task):
        run = DailyFlowRun.start([FlowStepSnapshot.create(
            step_id='1', task_key=task, display_name=task)], at=NOW)
        run.complete_current(2, at=NOW)
        return run

    def test_same_day_receipt_merges_failed_attempt_without_rewriting_raw_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_success(tmp, 'DailyAdFlow', {'final': 12}, at=NOW)
            run = self.run_failed('DailyAdFlow')
            reconcile_run(run, [tmp])
            self.assertEqual(automation_exit_code(run), 0)
            self.assertEqual(run.steps[0].state.value, 'FAILED')
            self.assertIn('DailyAdFlow', run.assessment['evidence'])

    def test_real_reading_failure_stays_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_success(tmp, 'DailyAdFlow', {'final': 12}, at=NOW)
            run = self.run_failed('DailyReadingFlow')
            reconcile_run(run, [tmp])
            self.assertEqual(automation_exit_code(run), 1)

    def test_gui_finish_persists_merged_verdict_and_returns_zero(self):
        from types import SimpleNamespace
        from qqreader.gui.app import QQReaderGui
        with tempfile.TemporaryDirectory() as tmp:
            write_success(tmp, 'DailyAdFlow', {'final': 12}, at=NOW)
            gui = object.__new__(QQReaderGui)
            gui._serial_run = self.run_failed('DailyAdFlow')
            gui._config = SimpleNamespace(machine=SimpleNamespace(record_dir=tmp))
            gui.repo_root = Path(tmp)
            gui._serial_record_path = None
            for name in ('_cleanup_daily_emulator', '_save_serial_run', '_set_current',
                         '_set_status', '_refresh_steps_view', '_log'):
                setattr(gui, name, Mock())
            gui._progress_var = Mock()
            gui._finish_serial()
            self.assertEqual(gui._automation_exit_code, 0)
            gui._save_serial_run.assert_called_once()

    def test_one_successful_reading_repeat_cannot_hide_the_second_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = {'business_day': '2026-11-09', 'steps': [{
                'task_key': 'DailyReadingFlow', 'state': 'SUCCEEDED', 'exit_code': 0,
                'repeat_total': 2, 'repeat_index': 1, 'settings': {'minutes': 35}}]}
            Path(tmp, 'run.json').write_text(json.dumps(data), encoding='utf-8')
            self.assertNotIn('DailyReadingFlow', completed_today([tmp], at=NOW))

    def test_optional_failure_warns_and_captcha_never_turns_green(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self.run_failed('DailyExternalAppFlow')
            reconcile_run(run, [tmp])
            self.assertEqual(automation_exit_code(run), 0)
            self.assertTrue(run.assessment['warnings'])
            run.state = FlowRunState.BLOCKED_BY_CAPTCHA
            reconcile_run(run, [tmp])
            self.assertEqual(automation_exit_code(run), 21)


class AdRetryReplayTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        self.mvp = module('mvp_daily')

    def test_three_dry_ads_then_success_reaches_twelve(self):
        from types import SimpleNamespace
        outputs = ['礼物：(9, 12) → (9, 12)\n礼物增加=False'] * 3 + [
            f'礼物：({n - 1}, 12) → ({n}, 12)\n礼物增加=True' for n in (10, 11, 12)]
        replies = [SimpleNamespace(stdout=t, stderr='', returncode=0) for t in outputs]
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.mvp, 'LOG_DIR', Path(tmp)), \
                patch.object(self.mvp, '_gift_count', return_value=(9, 12)), \
                patch.object(self.mvp.subprocess, 'run', side_effect=replies) as call:
            result = self.mvp.step_ads('unused', 3, full=True)
        self.assertTrue(result['ok'])
        self.assertEqual(result['evidence']['final'], 12)
        self.assertEqual(call.call_count, 6)

    def test_never_gaining_does_not_become_quota_success(self):
        from types import SimpleNamespace
        reply = SimpleNamespace(stdout='礼物：(9, 12) → (9, 12)\n礼物增加=False',
                                stderr='', returncode=0)
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.mvp, 'LOG_DIR', Path(tmp)), \
                patch.object(self.mvp, '_gift_count', return_value=(9, 12)), \
                patch.object(self.mvp.subprocess, 'run', return_value=reply):
            result = self.mvp.step_ads('unused', 3, full=True)
        self.assertFalse(result['ok'])
        self.assertEqual(result['evidence']['attempts'], 36)

    def test_full_ad_quota_does_not_sum_rewards_across_midnight(self):
        from types import SimpleNamespace
        counts = [(4, 5), (5, 6), (6, 7), (7, 0)]
        counts.extend((n, n + 1) for n in range(12))
        replies = [
            SimpleNamespace(stdout=f'礼物：({before}, 12) → ({after}, 12)\n'
                                   f'礼物增加={after > before}',
                            stderr='', returncode=0)
            for before, after in counts
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.mvp, 'LOG_DIR', Path(tmp)), \
                patch.object(self.mvp, '_gift_count', return_value=(4, 12)), \
                patch.object(self.mvp.subprocess, 'run', side_effect=replies) as call:
            result = self.mvp.step_ads('unused', 8, full=True)
        self.assertTrue(result['ok'])
        self.assertEqual(result['evidence']['final'], 12)
        self.assertEqual(call.call_count, len(counts))
        self.assertIn('--stop-at-quota', call.call_args.args[0])

    def test_cached_full_and_unreadable_final_count_cannot_complete(self):
        from types import SimpleNamespace
        reply = SimpleNamespace(stdout='礼物：(12, 12) → None\n礼物增加=False',
                                stderr='', returncode=4)
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.mvp, 'LOG_DIR', Path(tmp)), \
                patch.object(self.mvp, '_gift_count', return_value=(12, 12)), \
                patch.object(self.mvp.subprocess, 'run', return_value=reply):
            result = self.mvp.step_ads('unused', 1, full=True)
        self.assertFalse(result['ok'])
        self.assertIsNone(result['evidence']['final'])

    def test_authentication_submit_is_never_an_ad_creative(self):
        ad = module('mvp_ad_flow')
        self.assertEqual(ad.find_creative(OCR['carrier_boxes']), (None, None))


if __name__ == '__main__':
    unittest.main()
