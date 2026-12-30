"""2026-12-23 QQ阅读福利页与等级页「完成小视频任务 / 去完成」新版文案回归测试。"""
from __future__ import annotations

import unittest

from qqreader.tasks.level_ad import level_row, level_row_button, level_row_done
from scripts import mvp_ad_flow as flow


class AdUiCopy20261223Tests(unittest.TestCase):
    def test_find_watch_button_anchors_video_card_and_ignores_top_limited_task(self) -> None:
        rows = [
            ["限时任务领赠币", [40, 560, 200, 32]],
            ["去完成", [570, 565, 110, 42]],
            ["完成小视频任务领好礼", [45, 1185, 290, 34]],
            ["每看完1次，获得1个礼物 (0/12)", [45, 1225, 340, 28]],
            ["去完成", [565, 1190, 115, 42]],
        ]
        pt, label = flow.find_watch_button(rows)
        self.assertEqual(label, "去完成")
        self.assertEqual(pt, (622, 1211))

    def test_find_watch_button_does_not_click_limited_task_when_video_row_absent(self) -> None:
        rows = [
            ["限时任务领赠币", [40, 560, 200, 32]],
            ["去完成", [570, 565, 110, 42]],
        ]
        pt, label = flow.find_watch_button(rows)
        self.assertIsNone(pt)
        self.assertIsNone(label)

    def test_find_watch_button_keeps_legacy_watch_label(self) -> None:
        rows = [
            ["看小视频领好礼", [45, 1185, 220, 34]],
            ["立即观看", [565, 1190, 115, 42]],
        ]
        pt, label = flow.find_watch_button(rows)
        self.assertEqual(label, "立即观看")
        self.assertEqual(pt, (622, 1211))

    def test_level_points_row_matches_new_and_legacy_copy(self) -> None:
        new_boxes = [
            ("完成小视频任务，+5积分", (35, 725, 280, 30)),
            ("去完成", (560, 720, 110, 42)),
        ]
        self.assertEqual(level_row(new_boxes, "points"), (35, 725, 280, 30))
        self.assertEqual(level_row_button(new_boxes, "points"), (560, 720, 110, 42))
        self.assertFalse(level_row_done(new_boxes, "points"))

        done_boxes = [
            ("完成小视频任务，+5积分", (35, 725, 280, 30)),
            ("已完成", (560, 720, 110, 42)),
        ]
        self.assertTrue(level_row_done(done_boxes, "points"))
        self.assertIsNone(level_row_button(done_boxes, "points"))

    def test_enable_auto_read_skips_blind_taps_without_win_capture(self) -> None:
        from unittest import mock
        from scripts import auto_read_30min as arm

        with (
            mock.patch.object(arm, "_win_capture", return_value=None),
            mock.patch.object(arm, "tap_frac") as tap_frac_mock,
            mock.patch.object(arm, "log"),
        ):
            self.assertFalse(arm.enable_auto_read())
            tap_frac_mock.assert_not_called()

    def test_recover_reader_page_backs_out_of_book_reward_flutter_when_uncapturable(self) -> None:
        from unittest import mock
        from scripts import auto_read_30min as arm

        reward_focus = (
            "  mCurrentFocus=Window{6c80a6c u0 com.qq.reader/"
            "com.qq.reader.activity.flutter.BookRewardFlutterActivity}"
        )
        reader_focus = (
            "  mCurrentFocus=Window{abc u0 com.qq.reader/"
            "com.qq.reader.activity.ReaderPageActivity}"
        )
        client = mock.Mock()
        with (
            mock.patch.object(arm, "_adb_path", "adb.exe"),
            mock.patch.object(arm, "_client", client),
            mock.patch.object(arm, "reader_focus", return_value=reward_focus),
            mock.patch.object(arm, "capture_available", return_value=False),
            mock.patch.object(arm, "press_back") as press_back_mock,
            mock.patch.object(arm, "reader_is_foreground", side_effect=[True]),
            mock.patch.object(arm.time, "sleep"),
            mock.patch.object(arm, "log"),
        ):
            arm.recover_reader_page(1)
            press_back_mock.assert_called_once_with()
            client.screencap.assert_not_called()

    def test_ensure_capture_ready_backs_out_of_reader_activity_before_force_stop(self) -> None:
        from unittest import mock
        from qqreader.maa import adb

        calls = []

        def fake_run_adb(_path: str, *args: str, **_kw):
            calls.append(args)
            return None

        with (
            mock.patch.object(adb, "capture_ready", side_effect=[False, True]),
            mock.patch.object(
                adb,
                "current_focus",
                return_value="mCurrentFocus=Window{20b u0 com.qq.reader/com.qq.reader.activity.ReaderPageActivity}",
            ),
            mock.patch.object(adb, "run_adb", side_effect=fake_run_adb),
            mock.patch.object(adb.time, "sleep"),
        ):
            ok, detail = adb.ensure_capture_ready("adb.exe", "127.0.0.1:16512")

        self.assertTrue(ok)
        self.assertIn("返回键", detail)
        self.assertEqual(calls, [("-s", "127.0.0.1:16512", "shell", "input", "keyevent", "4")])

    def test_goto_reward_page_switches_from_anniversary_bookstore_tab_to_shelf(self) -> None:
        from qqreader.reward.nav import NavOutcome, goto_reward_page_result
        from tests.test_reward_nav_diag_20261211 import FakeClient, REWARD_WITH_PAGE_CLOSE, SHELF

        bookstore_16th = [
            ("同人 女生", (25, 45, 160, 30)),
            ("出版", (200, 45, 70, 30)),
            ("16周年", (360, 45, 90, 30)),
            ("听书 免费", (470, 45, 150, 30)),
            ("山海奇缘", (150, 220, 400, 90)),
            ("书架", (68, 1250, 48, 24)),
            ("书城", (246, 1250, 48, 24)),
            ("发现", (425, 1250, 48, 24)),
            ("我的", (604, 1250, 48, 24)),
        ]
        client = FakeClient([bookstore_16th, SHELF, REWARD_WITH_PAGE_CLOSE])
        res = goto_reward_page_result(client, max_steps=6, diag_dir=None, sleep=lambda _: None)

        self.assertIs(res.outcome, NavOutcome.OK)
        self.assertEqual(res.steps[0].page, "书城")
        self.assertGreaterEqual(len(client.clicks), 2)
        self.assertEqual(client.clicks[0], (92, 1222))
