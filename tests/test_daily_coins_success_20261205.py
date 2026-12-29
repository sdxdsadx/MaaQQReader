"""2026-12-05：QQ 阅读自动化终局「今日总获得赠币 > 150 即判成功」回归测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from qqreader.daily_plan import (
    DAILY_COINS_SUCCESS_THRESHOLD,
    daily_coins_verified_today,
    reconcile_run,
    write_daily_coins_receipt,
    write_success,
)
from qqreader.gui.app import QQReaderGui, automation_exit_code
from qqreader.gui.commands import build_daily_coins_check_command
from qqreader.gui.task_catalog import DEFAULT_TASK_CATALOG, apply_daily_preset, default_settings
from qqreader.maa.client import RecoResult, Screenshot
from qqreader.reward.coins_check import (
    DailyCoinsVerdict,
    check_daily_coins,
    parse_today_coins,
)
from qqreader.workflow import DailyFlowRun, FlowRunState, FlowStepSnapshot, FlowStepState


NOW = datetime.fromisoformat("2026-12-05T14:00:00+08:00")
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class FakeClient:
    def __init__(self, frames):
        self._frames = list(frames)
        self._idx = 0
        self.clicks = []
        self.swipes = []
        self.started = []
        self.stopped = []

    def connect(self):
        return None

    def close(self):
        return None

    def screencap(self):
        return Screenshot(data=PNG_BYTES, width=720, height=1280)

    def recognize(self, reco_type, params, screenshot):
        frame = self._frames[min(self._idx, len(self._frames) - 1)]
        if self._idx < len(self._frames) - 1:
            self._idx += 1
        return RecoResult(
            reco_type=reco_type,
            hit=bool(frame),
            detail={"all": [{"text": text, "box": list(box)} for text, box in frame]},
        )

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def swipe(self, x1, y1, x2, y2, duration_ms=300):
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        return True

    def click_key(self, keycode):
        return True

    def start_app(self, package):
        self.started.append(package)
        return True

    def stop_app(self, package):
        self.stopped.append(package)
        return True


def _make_run_with_failed_ad():
    snap_ok = FlowStepSnapshot(
        step_id="01-DailyReadingFlow-1",
        task_key="DailyReadingFlow",
        display_name="阅读",
        repeat_index=1,
        repeat_total=1,
        settings=(("minutes", 35.0),),
    )
    snap_fail = FlowStepSnapshot(
        step_id="02-DailyAdFlow-1",
        task_key="DailyAdFlow",
        display_name="广告",
        repeat_index=1,
        repeat_total=1,
        settings=(("timeout_minutes", 30.0),),
    )
    run = DailyFlowRun.start([snap_ok, snap_fail], config_path="test.json", at=NOW)
    run.complete_current(0, at=NOW)
    run.start_next(NOW)
    run.complete_current(1, reason="广告停在 11/12", at=NOW)
    run.state = FlowRunState.COMPLETED_WITH_ERRORS
    return run


class DailyCoinsParserAndCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_parse_today_coins_inline_and_split_boxes(self):
        self.assertEqual(
            parse_today_coins([("今日已获赠币 174", (40, 170, 220, 30))]),
            174,
        )
        self.assertEqual(
            parse_today_coins([("今日已获赠币151", (40, 170, 220, 30))]),
            151,
        )
        # Split box layout observed in 2026-12-05 real welfare screenshot
        self.assertEqual(
            parse_today_coins([
                ("今日已获赠币", (43, 174, 152, 26)),
                ("174", (208, 166, 62, 42)),
                ("237", (200, 820, 50, 25)),
            ]),
            174,
        )
        self.assertIsNone(
            parse_today_coins([
                ("今日已获赠币", (43, 174, 152, 26)),
                ("237", (200, 820, 50, 25)),  # below header y>=450 ignored
            ])
        )

    def test_check_daily_coins_passes_above_150_and_saves_evidence(self):
        reward_frame = [
            ("今日已获赠币", (43, 174, 152, 26)),
            ("174", (208, 166, 62, 42)),
            ("每日阅读领赠币", (60, 960, 200, 30)),
        ]
        client = FakeClient([reward_frame, reward_frame, reward_frame])
        res = check_daily_coins(
            client,
            threshold=150,
            evidence_dir=self.root / "ev",
            sleep=lambda _: None,
        )
        self.assertTrue(res.passed)
        self.assertEqual(res.verdict, DailyCoinsVerdict.PASSED)
        self.assertEqual(res.coins, 174)
        self.assertIsNotNone(res.evidence)
        self.assertTrue(res.evidence.is_file())

    def test_check_daily_coins_strictly_requires_greater_than_150(self):
        frame_150 = [
            ("今日已获赠币 150", (43, 174, 220, 30)),
            ("每日阅读领赠币", (60, 960, 200, 30)),
        ]
        client = FakeClient([frame_150, frame_150, frame_150])
        res = check_daily_coins(
            client,
            threshold=150,
            evidence_dir=self.root / "ev",
            sleep=lambda _: None,
        )
        self.assertFalse(res.passed)
        self.assertEqual(res.verdict, DailyCoinsVerdict.BELOW_THRESHOLD)
        self.assertEqual(res.coins, 150)

    def test_check_daily_coins_scrolls_to_top_when_welfare_page_scrolled_down(self):
        scrolled_frame = [
            ("看小视频领好礼", (60, 500, 200, 30)),
            ("每看完1次，获得1个礼物(11/12)", (60, 550, 300, 30)),
        ]
        top_frame = [
            ("今日已获赠币 174", (43, 174, 220, 30)),
            ("每日阅读领赠币", (60, 960, 200, 30)),
        ]
        # frame0: initial captcha check; frame1: goto_reward_page confirms reward;
        # frame2: scrolled down (coins=None) -> swipe; frame3: top (coins=174)
        client = FakeClient([scrolled_frame, scrolled_frame, scrolled_frame, top_frame])
        res = check_daily_coins(client, evidence_dir=self.root / "ev", sleep=lambda _: None)
        self.assertTrue(res.passed)
        self.assertEqual(res.coins, 174)
        self.assertEqual(len(client.swipes), 1)

    def test_check_daily_coins_relaunches_app_after_force_stop(self):
        launcher = [("微信", (100, 300, 60, 30))]
        reward = [("今日已获赠币 174", (43, 174, 220, 30)), ("每日阅读领赠币", (60, 960, 200, 30))]
        # initial check + 2 nav steps fail on launcher + post-fail check -> restart -> reward
        frames = [launcher, launcher, launcher, launcher, reward, reward]
        client = FakeClient(frames)
        res = check_daily_coins(
            client,
            max_nav_steps=2,
            evidence_dir=self.root / "ev",
            sleep=lambda _: None,
        )
        self.assertTrue(res.passed)
        self.assertEqual(res.coins, 174)
        self.assertEqual(client.started, ["com.qq.reader"])

    def test_check_daily_coins_stops_immediately_on_captcha(self):
        captcha = [("安全验证", (200, 300, 120, 40)), ("拖动下方滑块", (200, 500, 160, 40))]
        client = FakeClient([captcha])
        res = check_daily_coins(client, evidence_dir=self.root / "ev", sleep=lambda _: None)
        self.assertFalse(res.passed)
        self.assertEqual(res.verdict, DailyCoinsVerdict.CAPTCHA)
        self.assertEqual(client.clicks, [])
        self.assertEqual(client.started, [])


class DailyCoinsReconcileAndGuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_reconcile_promotes_to_succeeded_when_verified_coins_above_150(self):
        run = _make_run_with_failed_ad()
        reconcile_run(
            run,
            [self.root],
            coins_report={
                "verdict": "PASSED",
                "coins": 174,
                "threshold": 150,
                "passed": True,
                "evidence": str(self.root / "shot.png"),
                "reason": "今日已获赠币 174 > 150",
            },
        )
        self.assertEqual(run.state, FlowRunState.SUCCEEDED)
        self.assertEqual(automation_exit_code(run), 0)
        self.assertTrue(run.assessment.get("accepted_by_daily_coins"))
        self.assertEqual(run.assessment["daily_coins"]["coins"], 174)
        self.assertEqual(run.assessment["missing"], ["DailyAdFlow"])

    def test_reconcile_rejects_150_or_missing_evidence_or_captcha(self):
        run_150 = _make_run_with_failed_ad()
        reconcile_run(
            run_150,
            [self.root],
            coins_report={"verdict": "PASSED", "coins": 150, "threshold": 150, "evidence": "a.png"},
        )
        self.assertEqual(run_150.state, FlowRunState.COMPLETED_WITH_ERRORS)

        run_no_ev = _make_run_with_failed_ad()
        reconcile_run(
            run_no_ev,
            [self.root],
            coins_report={"verdict": "PASSED", "coins": 174, "threshold": 150, "evidence": None},
        )
        self.assertEqual(run_no_ev.state, FlowRunState.COMPLETED_WITH_ERRORS)

        run_captcha = _make_run_with_failed_ad()
        run_captcha.state = FlowRunState.BLOCKED_BY_CAPTCHA
        reconcile_run(
            run_captcha,
            [self.root],
            coins_report={"verdict": "PASSED", "coins": 174, "threshold": 150, "evidence": "a.png"},
        )
        self.assertEqual(run_captcha.state, FlowRunState.BLOCKED_BY_CAPTCHA)

    def test_daily_coins_receipt_respects_business_day_boundary(self):
        self.assertEqual(DAILY_COINS_SUCCESS_THRESHOLD, 150)
        with self.assertRaises(ValueError):
            write_daily_coins_receipt(self.root, 150, evidence="a.png", at=NOW)
        with self.assertRaises(ValueError):
            write_daily_coins_receipt(self.root, 174, evidence="", at=NOW)

        receipt = write_daily_coins_receipt(self.root, 174, evidence="shot.png", at=NOW)
        self.assertTrue(receipt.is_file())
        found = daily_coins_verified_today([self.root], at=NOW)
        self.assertIsNotNone(found)
        self.assertEqual(found["coins"], 174)

        next_day = datetime.fromisoformat("2026-12-06T04:05:00+08:00")
        self.assertIsNone(daily_coins_verified_today([self.root], at=next_day))

    def test_build_daily_coins_check_command(self):
        cmd = build_daily_coins_check_command(
            "python.exe",
            self.root,
            self.root / "cfg.json",
            self.root / "report.json",
            threshold=150,
        )
        self.assertIn("DailyCoinsCheck", cmd)
        self.assertIn("--coins-report", cmd)
        self.assertIn("--coins-threshold", cmd)
        self.assertIn("150", cmd)

    def test_gui_skips_repeat_daily_run_when_today_coins_receipt_verified(self):
        write_daily_coins_receipt(self.root, 174, evidence="shot.png", at=NOW)
        write_success(self.root, "WeeklyReadingFlow", {"verified": True, "screenshot": "w.png"}, at=NOW)
        gui = object.__new__(QQReaderGui)
        gui._prepare_serial = lambda: True
        gui._settings = default_settings()
        apply_daily_preset(gui._settings, formal=True)
        gui._catalog = DEFAULT_TASK_CATALOG
        gui._ordered_catalog = DEFAULT_TASK_CATALOG
        gui._config = SimpleNamespace(machine=SimpleNamespace(record_dir=self.root))
        gui.repo_root = self.root
        gui._cleanup_daily_emulator = Mock(return_value=True)
        gui._start_serial_plan = Mock()
        gui._log = Mock()
        gui._set_status = Mock()
        with (
            patch("qqreader.daily_plan.business_day", return_value=NOW.date()),
            patch("qqreader.tasks.sunday_lottery.is_sunday_business_day", return_value=False),
        ):
            gui._run_serial()
        gui._start_serial_plan.assert_not_called()
        self.assertEqual(gui._automation_exit_code, 0)


if __name__ == "__main__":
    unittest.main()
