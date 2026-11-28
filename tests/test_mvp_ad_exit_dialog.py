import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from scripts import mvp_ad_flow as flow


class AdExitDialogTests(unittest.TestCase):
    def test_real_oct29_dialog_is_recognized_and_closed(self):
        rows = json.loads(
            (Path(__file__).parent / "fixtures/ad_exit_dialog_20261029.json")
            .read_text(encoding="utf-8")
        )
        self.assertTrue(flow.has(rows, flow.K_EXIT_DIALOG))
        expected, _ = flow.find(rows, "放弃领取")
        self.assertIsNotNone(expected)
        client = Mock()
        with patch.object(flow, "ocr_rows", side_effect=[rows, [["今日已获赠币120", [0, 0, 10, 10]]]]), \
             patch.object(flow, "activity", return_value="RewardvideoPortraitADActivity"), \
             patch.object(flow, "wait_captcha_after_close", return_value=(False, [])), \
             patch.object(flow.time, "sleep"):
            self.assertTrue(flow.close_ad(client, "adb", "device", rounds=2))
        client.click.assert_called_once_with(*expected)

    def test_original_dialog_remains_supported(self):
        self.assertTrue(flow.has([["现在退出就没有奖励哦", [0, 0, 1, 1]]], flow.K_EXIT_DIALOG))

    def test_ad_description_alone_is_not_an_exit_dialog(self):
        self.assertFalse(flow.has([["点击广告浏览30秒立得奖励", [0, 0, 1, 1]]], flow.K_EXIT_DIALOG))

    def test_nov20_retention_exits_before_probing_activity(self):
        rows = json.loads(
            (Path(__file__).parent / "fixtures/ad_exit_dialog_20261120.json")
            .read_text(encoding="utf-8")
        )
        self.assertFalse(flow.granted_now(rows))
        self.assertIsNone(flow.exit_dialog_button([row for row in rows if "确定要退出" not in row[0]]))
        client = Mock()
        welfare = [["今日已获赠币120", [0, 0, 10, 10]]]
        with patch.object(flow, "ocr_rows", side_effect=[rows, welfare]), \
             patch.object(flow, "activity") as activity, \
             patch.object(flow, "wait_captcha_after_close", return_value=(False, [])), \
             patch.object(flow.time, "sleep"):
            self.assertTrue(flow.close_ad(client, "adb", "device", rounds=2))
        client.click.assert_called_once_with(360, 853)
        client.click_key.assert_not_called()
        activity.assert_not_called()

    def test_captcha_takes_precedence_over_exit_dialog(self):
        # 2026-11-24d 行为变更：验证码是结算前置校验，绝不能再「返回 False 丢掉」。
        # 现在的契约是：先过验证（不点退出弹窗、不按 BACK），过不了就 BLOCKED_BY_CAPTCHA。
        rows = [["安全验证", [5, 10, 30, 20]],
                ["确定要退出吗？", [5, 30, 30, 20]],
                ["坚持退出", [5, 50, 30, 20]]]
        client = Mock()
        with patch.object(flow, "ocr_rows", return_value=rows), \
             patch.object(flow, "step7_captcha",
                          side_effect=flow.AdCaptchaBlocked("BLOCKED_BY_CAPTCHA")), \
             patch.object(flow.time, "sleep"):
            with self.assertRaises(flow.AdCaptchaBlocked):
                flow.close_ad(client, "adb", "device")
        client.click.assert_not_called()
        client.click_key.assert_not_called()

    def test_captcha_welfare_frame_defers_to_step7_without_navigation(self):
        rows = [["安全验证", [5, 10, 30, 20]]]
        client = Mock()
        with patch.object(flow, "ocr_rows", return_value=rows):
            self.assertEqual(flow.goto_welfare(client), rows)
        self.assertEqual(client.mock_calls, [])

    def test_actual_nov22_retention_uses_visible_exit_button(self):
        rows = json.loads((Path(__file__).parent / "fixtures/retention_20261122_C.json").read_text(encoding="utf8"))
        self.assertEqual(flow.exit_dialog_button(rows), (358, 819))
        client = Mock()
        with patch.object(flow, "ocr_rows", side_effect=[rows, [["今日已获赠币90", [0, 0, 100, 30]]]]), \
             patch.object(flow, "wait_captcha_after_close", return_value=(False, [])), \
             patch.object(flow.time, "sleep"):
            self.assertTrue(flow.close_ad(client, "adb", "device", rounds=2))
        client.click.assert_called_once_with(358, 819)

    def test_optional_update_prompt_only_clicks_cancel_before_reading_welfare(self):
        update = json.loads(
            (Path(__file__).parent / "fixtures/ad_update_prompt_20261121.json")
            .read_text(encoding="utf-8")
        )
        welfare = [["看小视频领好礼", [12, 100, 130, 30]]]
        client = Mock()
        with patch.object(flow, "ocr_rows", side_effect=[update, welfare]), \
             patch.object(flow.time, "sleep"):
            self.assertEqual(flow.goto_welfare(client, rounds=2), welfare)
        client.click.assert_called_once_with(540, 1243)
        client.click_key.assert_not_called()

    def test_membership_popup_only_clicks_centered_close_before_navigation(self):
        overlay = [["付费会员专属活动", [221, 280, 276, 37]],
                   ["每月23号超级会员日", [279, 388, 160, 22]],
                   ["立即参与", [292, 796, 131, 41]],
                   ["X", [530, 465, 37, 36]],
                   ["书架", [70, 1250, 38, 26]],
                   ["书城", [251, 1252, 36, 21]]]
        cropped = [["X", [337, 954, 41, 38]]]
        welfare = [["看小视频领好礼", [12, 100, 130, 30]]]
        client = Mock()
        with patch.object(flow, "ocr_rows", side_effect=[overlay, cropped, welfare]) as ocr, \
             patch.object(flow.time, "sleep"):
            self.assertEqual(flow.goto_welfare(client, rounds=2), welfare)
        self.assertEqual(ocr.call_args_list[1].args, (client, {"roi": [300, 915, 120, 115]}))
        client.click.assert_called_once_with(357, 973)
        client.click_key.assert_not_called()
