"""11月10日真实OCR及隔离设备回放，不启动GUI或ADB。"""
import ast
import ctypes
from ctypes import wintypes as wt
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from qqreader.daily_plan import completed_today, write_success
from qqreader.tasks import level_ad as level
from qqreader.tasks import reading_reward as reward

ROOT = Path(__file__).resolve().parents[1]
READING = json.loads((ROOT / 'tests/fixtures/reading_20261110_windows_ocr.json').read_text(encoding='utf-8-sig'))
ADS = json.loads((ROOT / 'tests/fixtures/level_20261110_log_ocr.json').read_text(encoding='utf-8'))


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class ReadingTests(unittest.TestCase):
    def test_real_reading_cards_keep_task_status_out_of_completion(self):
        """11-10 截图只露出卡片标题和任务状态，档位行还在屏幕外。

        旧的完成判定把「今日任务已完成」当成已领取，于是从不点击档位按钮；
        2026-11-17 的实机截图证明同一张卡片里该文案与两个「领取」并存。
        """
        for frame in READING.values():
            boxes = [(e['text'], tuple(e['box'])) for e in frame['entries']]
            self.assertFalse(reward.reading_rewards_complete(boxes))
            self.assertTrue(reward.reading_task_done(boxes))
            self.assertEqual(reward.reading_claim_buttons(boxes), ())
            self.assertFalse(reward._card_rows_visible(boxes))

    def test_truncated_card_is_scrolled_before_deciding(self):
        """卡片贴在屏幕底部时必须先滚动，不能当成“没有奖励可领”。"""
        frame = next(iter(READING.values()))
        boxes = [(e['text'], tuple(e['box'])) for e in frame['entries']]
        revealed = tuple(boxes) + (
            ('10分钟', (150, 1200, 60, 20)),
            ('30分钟', (420, 1200, 60, 20)),
            ('领取', (197, 1230, 37, 21)),
            ('领取', (483, 1230, 37, 21)),
        )
        client = Mock()
        with patch.object(reward, '_boxes', return_value=revealed), \
                patch.object(reward.time, 'sleep'):
            result = reward._reveal_reading_rows(client, boxes)
        client.swipe.assert_called_once()
        self.assertEqual(len(reward.reading_claim_buttons(result)), 2)

    def test_completion_in_another_card_or_pending_text_alone_cannot_complete_reading(self):
        boxes = [('每日阅读领赠币', (60, 200, 200, 30)), ('今日还可领205+205赠币', (60, 240, 300, 30)),
                 ('明日再来', (570, 250, 100, 30)), ('每日听书', (60, 500, 200, 30)),
                 ('今日任务已完成', (60, 550, 200, 30))]
        self.assertFalse(reward.reading_rewards_complete(boxes))
        self.assertFalse(reward.reading_rewards_complete([('今日任务已完成', (60, 200, 200, 30))]))
        self.assertFalse(reward.reading_rewards_complete([
            ('今日任务已完成', (60, 150, 200, 30)), ('每日阅读领赠币', (60, 200, 200, 30))]))

    def test_verified_35_minutes_receipt_is_same_day_only(self):
        now = datetime.fromisoformat('2026-11-10T12:00:00+08:00')
        with tempfile.TemporaryDirectory() as tmp:
            for evidence in ({'minutes': 1, 'reward_completed': True, 'screenshot': 'proof'},
                             {'minutes': 35, 'reward_completed': False, 'screenshot': 'proof'},
                             {'minutes': 35, 'reward_completed': True}):
                write_success(tmp, 'DailyReadingFlow', evidence, at=now)
            self.assertNotIn('DailyReadingFlow', completed_today([tmp], at=now))
            write_success(tmp, 'DailyReadingFlow', {'minutes': 35, 'reward_completed': True, 'screenshot': 'proof'}, at=now)
            self.assertIn('DailyReadingFlow', completed_today([tmp], at=now))
            self.assertNotIn('DailyReadingFlow', completed_today([tmp], at=now+timedelta(days=1)))

    def test_second_daily_reading_does_not_start_another_35_minutes(self):
        runner = load_script('run_task')
        args = runner._build_parser().parse_args(['--config', 'unused-test.json', '--task', 'DailyReadingFlow', '--minutes', '35'])
        with tempfile.TemporaryDirectory() as tmp:
            config = SimpleNamespace(machine=SimpleNamespace(record_dir=Path(tmp), screenshot_dir=Path(tmp)))
            result = reward.ReadingRewardClaimResult(True, '今日任务已完成',
                                                    after_screenshot=Path(next(iter(READING.values()))['source']))
            with patch.object(runner, '_run_reading_task', return_value=0) as read, \
                    patch.object(runner, 'build_maa_client', return_value=Mock()), \
                    patch.object(runner, 'claim_reading_rewards', return_value=result), \
                    patch.object(runner, '_ROOT', Path(tmp)):
                self.assertEqual(runner._main(args, None, config), 0)
                self.assertEqual(runner._main(args, None, config), 0)
            self.assertEqual(read.call_count, 1)

    def test_real_reading_failure_and_short_trial_are_not_hidden(self):
        runner = load_script('run_task')
        with tempfile.TemporaryDirectory() as tmp:
            config = SimpleNamespace(machine=SimpleNamespace(record_dir=Path(tmp), screenshot_dir=Path(tmp)))
            args = runner._build_parser().parse_args(['--config', 'unused-test.json', '--task', 'DailyReadingFlow', '--minutes', '35'])
            with patch.object(runner, '_run_reading_task', return_value=2), \
                    patch.object(runner, 'claim_reading_rewards') as claim, patch.object(runner, '_ROOT', Path(tmp)):
                self.assertEqual(runner._main(args, None, config), 2)
                claim.assert_not_called()
                self.assertNotIn('DailyReadingFlow', completed_today([tmp]))
            write_success(tmp, 'DailyReadingFlow', {'minutes': 35, 'reward_completed': True, 'screenshot': 'proof'})
            args.minutes = 1
            with patch.object(runner, '_run_reading_task', return_value=2) as read, patch.object(runner, '_ROOT', Path(tmp)):
                self.assertEqual(runner._main(args, None, config), 2)
                read.assert_called_once()

    def test_today_optional_external_failure_is_a_warning_not_the_missing_task(self):
        from qqreader.daily_plan import reconcile_run
        from qqreader.workflow import DailyFlowRun, FlowRunState, FlowStepSnapshot

        now = datetime(2026, 11, 10, 7, 49, 56)
        snapshots = [
            FlowStepSnapshot.create(
                step_id='01-DailyReadingFlow-1',
                task_key='DailyReadingFlow',
                display_name='每日阅读',
            ),
            FlowStepSnapshot.create(
                step_id='02-DailyLevelAdFlow-1',
                task_key='DailyLevelAdFlow',
                display_name='等级页广告',
            ),
            FlowStepSnapshot.create(
                step_id='03-DailyExternalAppFlow-1',
                task_key='DailyExternalAppFlow',
                display_name='外部应用',
            ),
            FlowStepSnapshot.create(
                step_id='04-DailyAdFlow-1',
                task_key='DailyAdFlow',
                display_name='每日广告',
            ),
        ]
        run = DailyFlowRun.start(snapshots, at=now)
        run.complete_current(2, reason='reading failed', at=now + timedelta(seconds=1))
        run.start_next(at=now + timedelta(seconds=2))
        run.complete_current(2, reason='level ad failed', at=now + timedelta(seconds=3))
        run.start_next(at=now + timedelta(seconds=4))
        run.complete_current(2, reason='external app failed', at=now + timedelta(seconds=5))
        run.start_next(at=now + timedelta(seconds=6))
        run.complete_current(0, at=now + timedelta(seconds=7))
        with tempfile.TemporaryDirectory() as tmp:
            reconcile_run(run, [tmp])
        self.assertIs(run.state, FlowRunState.COMPLETED_WITH_ERRORS)
        self.assertEqual(set(run.assessment['missing']), {'DailyReadingFlow', 'DailyLevelAdFlow'})
        self.assertTrue(any('DailyExternalAppFlow' in w for w in run.assessment['warnings']))


class LevelAdReplayTests(unittest.TestCase):
    def watch(self, first_boxes):
        tree = ast.parse(Path(level.__file__).read_text(encoding='utf-8'))
        watch = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'watch')
        state = SimpleNamespace(now=0.0, page=0)
        events = []
        next_boxes = [('等级福利', (20, 150, 100, 30)), ('提升等级', (20, 90, 100, 30))]
        def read():
            return first_boxes if state.page == 0 else next_boxes
        def sleep(seconds, token):
            state.now += seconds
        def tap(client, box):
            events.append((state.now, box))
            state.page = 1
        env = dict(vars(level), kind='coin', record_dir=None, deadline=500,
                   clock=SimpleNamespace(now=lambda: state.now, sleep=sleep), token=None,
                   time=SimpleNamespace(monotonic=lambda: state.now),
                   definition=SimpleNamespace(contract=None), read=read, _tap=tap,
                   observer=SimpleNamespace(observe=lambda arg: SimpleNamespace(ocr_texts=[t for t, _ in read()])),
                   client=Mock(), recognizer=Mock())
        exec(compile(ast.Module(body=[watch], type_ignores=[]), str(level.__file__), 'exec'), env)
        return env['watch'](), events

    def test_actual_retention_dialog_exits_before_clicking_skip(self):
        boxes = ADS['gui_output_118508.log']['final_boxes']
        expected = (308, 836, 102, 33)
        self.assertEqual(tuple(level.retention_exit_button(boxes)), expected)
        result, events = self.watch(boxes)
        self.assertTrue(result[0])
        self.assertEqual(tuple(events[0][1]), expected)

    def test_actual_wechat_browse_offer_waits_before_close(self):
        labels = ADS['gui_output_118508.log']['observations'][0]
        boxes = [(text, (80, 50, 20, 30) if text == 'X' else (200, 300, 200, 30)) for text in labels]
        self.assertTrue(level.webview_browse_landing(boxes))
        required = level.browse_wait_seconds(boxes)
        result, events = self.watch(boxes)
        self.assertTrue(result[0])
        self.assertGreaterEqual(events[0][0], required)
        self.assertGreaterEqual(required, 15)

    def test_required_points_and_coin_evidence_stay_separate(self):
        boxes = [('用户等级', (30, 30, 100, 30)), ('等级福利', (30, 200, 100, 30)),
                 ('看小视频，+5积分', (30, 600, 200, 30)), ('每日上限20积分', (30, 650, 200, 30))]
        self.assertTrue(level.coin_card_removed(boxes))
        self.assertFalse(level.level_row_done(boxes, 'points'))
        boxes.append(('今日已达上限', (550, 600, 120, 30)))
        self.assertTrue(level.level_row_done(boxes, 'points'))

    def test_skip_waits_for_reward_or_full_ad_duration(self):
        boxes = ADS['gui_output_118508.log']['final_boxes']
        self.assertFalse(level.skip_ready(boxes, 5))
        self.assertTrue(level.skip_ready(boxes, 35))
        self.assertTrue(level.skip_ready([('奖励已领取|跳过', (500, 20, 200, 30))], 5))

    def test_captcha_cannot_write_a_coin_receipt_from_unsettled_reward_text(self):
        tree = ast.parse(Path(level.__file__).read_text(encoding='utf-8'))
        watch = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'watch')
        with tempfile.TemporaryDirectory() as tmp:
            client = Mock()
            env = dict(vars(level), kind='coin', record_dir=tmp, deadline=500, stamp='test',
                       screenshot_dir=Path(tmp), clock=SimpleNamespace(now=lambda: 0), token=None,
                       time=SimpleNamespace(monotonic=lambda: 0), client=client,
                       definition=SimpleNamespace(contract=None, captcha_guard=SimpleNamespace(
                           handle=lambda context: SimpleNamespace(solved=False, detail='blocked'))),
                       observer=SimpleNamespace(observe=lambda arg: SimpleNamespace(ocr_texts=['恭喜获得奖励', '安全验证'])),
                       recognizer=Mock())
            exec(compile(ast.Module(body=[watch], type_ignores=[]), str(level.__file__), 'exec'), env)
            with self.assertRaises(level.RewardCaptchaBlocked): env['watch']()
            self.assertEqual(list(Path(tmp).rglob('*.json')), [])
            client.screencap.assert_not_called()


class WindowHandleTests(unittest.TestCase):
    def test_visible_window_callback_preserves_a_64_bit_hwnd(self):
        hwnd = 0x12345678ABCDEF
        seen = []
        class Function:
            def __init__(self, call): self.call = call
            def __call__(self, *args): return self.call(*args)
        user32 = SimpleNamespace(
            SetProcessDPIAware=Mock(),
            IsWindowVisible=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND)(lambda value: seen.append(value) or 1),
            GetWindowTextLengthW=Function(lambda value: 4),
            GetWindowTextW=Function(lambda value, buf, length: setattr(buf, 'value', 'qq阅读') or 4),
            EnumWindows=Function(lambda callback, param: callback(hwnd, param)),
            GetClientRect=Function(lambda *args: 1), ClientToScreen=Function(lambda *args: 1))
        with patch.object(ctypes, 'windll', SimpleNamespace(user32=user32)):
            module = load_script('win_capture')
            result = module.list_windows()
        self.assertEqual(user32.IsWindowVisible.argtypes, [wt.HWND])
        self.assertEqual(seen, [hwnd])
        self.assertEqual(result, [(hwnd, 'qq阅读')])


if __name__ == '__main__':
    unittest.main()
