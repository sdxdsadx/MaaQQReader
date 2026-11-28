"""10-28 完整实机批次的真实 OCR 回归，使用标准库即可运行。"""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from qqreader.maa.client import RecoResult
from qqreader.runtime.clock import CancellationToken, FakeClock
from qqreader.runtime.context import TaskContext
from qqreader.tasks.ad import AdTaskAdapter, build_ad_contract
from qqreader.tasks.ad_corner import png_corner_x
from qqreader.tasks.level_ad import coin_card_removed, is_level_page, level_row_button, level_row_done, read_level_boxes
from qqreader.tasks.audiobook_reward import audiobook_claim, audiobook_done, pause_audiobook
from qqreader.tasks.reading_reward import RewardCaptchaBlocked, checked_reward_boxes
from scripts.run_task import _apply_level_ad_runtime_overrides

FRAMES = json.loads((Path(__file__).parent / "fixtures/daily_failure_ocr_20261028.json").read_text(encoding="utf-8"))


def boxes(name):
    return tuple((item["text"], tuple(item["box"])) for item in FRAMES[name])


def raw(text):
    return [{"text": text, "box": [20, 200, 200, 30], "score": 1.0}]


class Client:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.clicks = []
        self.keys = []

    def screencap(self):
        return next(self.frames)

    def recognize(self, _kind, _param, shot):
        return RecoResult("OCR", True, detail={"all": shot})

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def click_key(self, key):
        self.keys.append(key)
        return True


class DailyFailures(unittest.TestCase):
    def test_reading_closes_logged_popup_before_returning_background_card(self):
        client = Client([FRAMES["reading_popup"], raw("每日阅读领赠币")])
        with patch("qqreader.tasks.reading_reward.time.sleep"):
            result = checked_reward_boxes(client)
        self.assertEqual(result[0][0], "每日阅读领赠币")
        label = next(box for text, box in boxes("reading_popup") if text == "我知道了")
        self.assertEqual(client.clicks, [(label[0] + label[2] // 2, label[1] + label[3] // 2)])

    def test_reward_captcha_never_clicks_popup_or_back(self):
        client = Client([FRAMES["reading_popup"] + raw("安全验证")])
        with self.assertRaises(RewardCaptchaBlocked):
            checked_reward_boxes(client)
        self.assertEqual(client.clicks + client.keys, [])

    def test_audio_35_minutes_is_ready_but_does_not_prove_claimed(self):
        frame = boxes("audiobook_ready")
        self.assertIsNotNone(audiobook_claim(frame))
        self.assertFalse(audiobook_done(frame))
        self.assertIsNone(audiobook_claim(boxes("audiobook_post_page")))

    def test_pause_uses_pause_key_and_verifies_media_session(self):
        client = Client([])
        machine = SimpleNamespace(adb_path="adb", adb_address="device")
        with patch("qqreader.tasks.audiobook_reward.time.sleep"), patch(
            "qqreader.tasks.audiobook_reward.run_adb", return_value=SimpleNamespace(
                returncode=0, stdout="package=com.qq.reader\nstate=PlaybackState {state=2}")):
            self.assertTrue(pause_audiobook(client, machine))
        self.assertEqual(client.keys, [127])

    def test_my_tab_uses_icon_above_logged_navigation_edge_and_retries(self):
        frame = boxes("level_shelf")
        my = next(box for text, box in frame if text == "我的")
        data = {"LevelClickMyTab": {"recognition": "OCR", "expected": "^我的$", "action": "Click"}}
        _apply_level_ad_runtime_overrides(data)
        self.assertLess(data["LevelClickMyTab"]["target"][1], my[1])
        self.assertIn("LevelClickMyTabAgain", data["LevelClickMyTab"]["next"])
        self.assertEqual(data["LevelClickMyTabAgain"]["max_hit"], 3)

    def test_level_ad_requires_both_own_rows_not_signin_completion(self):
        frame = boxes("level_rows")
        self.assertIsNotNone(level_row_button(frame, "coin"))
        self.assertIsNotNone(level_row_button(frame, "points"))
        self.assertFalse(level_row_done(frame, "coin"))
        self.assertFalse(level_row_done(frame, "points"))

    def test_expanded_level_benefits_page_is_a_valid_level_start(self):
        self.assertTrue(is_level_page("".join(text for text, _ in boxes("level_page_top"))))
        self.assertFalse(is_level_page("我的账户 等级 浏览历史"))

    def test_coin_card_removed_requires_full_level_view_not_offscreen_card(self):
        frame = boxes("level_coin_removed")
        self.assertTrue(coin_card_removed(frame))
        self.assertFalse(coin_card_removed(boxes("level_rows")))
        self.assertFalse(coin_card_removed(tuple((t,b) for t,b in frame if t != "等级福利")))

    def test_cash_retention_only_cancels_confirmed_dialog(self):
        from qqreader.tasks.level_ad import cash_exit_button
        frame = boxes("cash_exit_popup")
        self.assertEqual(cash_exit_button(frame), (161, 990, 139, 43))
        self.assertIsNone(cash_exit_button(tuple((t,b) for t,b in frame if "退出后将失去" not in t)))
        self.assertIsNone(cash_exit_button(boxes("level_rows")))

    def test_real_external_rows_only_select_two_allowed_apps(self):
        from qqreader.tasks.external_app import EXTERNAL_APPS, external_button, external_row
        frame = boxes("external_tasks")
        # 2026-11-08 用户要求：白名单只保留大众点评，百度地图整体下线。
        self.assertEqual([a[0] for a in EXTERNAL_APPS], ["大众点评"])
        for app in EXTERNAL_APPS:
            self.assertIsNotNone(external_row(frame, app))
            self.assertIsNone(external_button(frame, app, completed=True))
        self.assertEqual(external_button(frame, EXTERNAL_APPS[0]), (541, 766, 103, 24))

    def test_external_completion_does_not_use_other_task_rows(self):
        from qqreader.tasks.external_app import EXTERNAL_APPS, external_button
        frame = boxes("external_tasks") + (("明日再来", (550,465,83,24)),)
        for app in EXTERNAL_APPS:
            self.assertIsNone(external_button(frame, app, completed=True))

    def test_real_baidu_bridge_returns_by_page_arrow_not_status_bar_x(self):
        from qqreader.tasks.external_app import bridge_back_button
        frame = boxes("external_baidu_bridge")
        self.assertEqual(bridge_back_button(frame), (23,57,19,28))
        self.assertIsNone(bridge_back_button(boxes("external_tasks")))
        self.assertIsNone(bridge_back_button(tuple((t,b) for t,b in frame if t != '打开百度地图')))

    def test_external_login_guard_preserves_login_and_sms_pages(self):
        from qqreader.tasks.external_app import login_required
        self.assertTrue(login_required(['手机验证码登录','请输入手机号','获取验证码']))
        self.assertTrue(login_required(['登录后才能继续操作','手机验证码登录']))
        self.assertTrue(login_required(['请输入验证码','52秒后重新发送']))
        self.assertFalse(login_required(['首页','登录领金币']))

    def test_external_scroll_recovers_earlier_cards_above_current_view(self):
        from qqreader.tasks.external_app import EXTERNAL_APPS, external_scroll_toward_top
        frame = boxes('external_tasks')
        lower = tuple((t,b) for t,b in frame if '大众点评' not in t)
        # 2026-11-08: 白名单只剩大众点评一项，目标行不可见时没有其它行做方向
        # 线索 → 返回 False 走默认向下滚动；overshoot 场景由 find() 里
        # 优先的「回到顶部」按钮分支兜底。行可见但贴顶(裁切)时仍向上滚。
        self.assertFalse(external_scroll_toward_top(lower, EXTERNAL_APPS[0]))
        clipped = tuple((t, b) for t, b in frame
                        if '大众点评' not in t) + (("去大众点评发现好去处", (30, 100, 350, 30)),)
        self.assertTrue(external_scroll_toward_top(clipped, EXTERNAL_APPS[0]))
        self.assertFalse(external_scroll_toward_top(frame, EXTERNAL_APPS[0]))

    def test_baidu_is_retired_and_has_no_runnable_entry(self):
        """百度地图已下线：不在白名单、无跳过表项、百度开屏分支不再命中。"""
        from qqreader.tasks import external_app
        self.assertNotIn("百度地图", [a[0] for a in external_app.EXTERNAL_APPS])
        self.assertEqual(external_app.EXTERNAL_APP_SKIPS, {})
        # 旧百度开屏弹窗即使 OCR 全命中也不再返回任何关闭点。
        baidu_frame = [
            ("免看此广告", [360,458,175,38]),
            ("我要加速", [303,745,113,32]),
            ("去体验15秒可立即领奖跳过", [432,18,276,23]),
        ]
        self.assertIsNone(external_app.external_overlay_close(
            baidu_frame, ("百度地图", "", "", "com.baidu.BaiduMap"), b""))
        # 但 QQ 中转页标题识别仍认得旧百度标题（返回键兜底用）。
        bridge = (("百度地图", (200,54,240,28)), ("打开百度地图", (200,1100,300,40)), ("<", (23,57,19,28)))
        self.assertIsNotNone(external_app.bridge_back_button(bridge))

    def test_removed_apps_cannot_be_recognized_as_supported_bridges(self):
        from qqreader.tasks.external_app import bridge_back_button
        for name in ("携程旅行", "虎牙直播", "京东金融"):
            frame = ((name,(200,54,240,28)), ("打开"+name,(200,1100,300,40)), ("<",(23,57,19,28)))
            self.assertIsNone(bridge_back_button(frame))

    def test_level_manual_guard_preserves_captcha_without_input(self):
        from qqreader.captcha.guard import ManualCaptchaGuard
        client = Client([raw("安全验证")])
        with self.assertRaises(RewardCaptchaBlocked):
            read_level_boxes(client, ManualCaptchaGuard(), object())
        self.assertEqual(client.clicks + client.keys, [])

    def test_level_solver_success_is_rechecked_before_business_input(self):
        client = Client([raw("安全验证"), raw("安全验证")])
        guard = SimpleNamespace(handle=lambda _ctx: SimpleNamespace(solved=True, detail="已提交"))
        with self.assertRaises(RewardCaptchaBlocked):
            read_level_boxes(client, guard, object())
        self.assertEqual(client.clicks + client.keys, [])

    def test_real_corner_x_is_detected_without_opencv_and_mute_is_not_x(self):
        root = Path(__file__).parent / "fixtures"
        x, y = png_corner_x((root / "ad_corner_20261028.png").read_bytes())
        self.assertTrue(670 <= x <= 685 and 115 <= y <= 130)
        self.assertIsNone(png_corner_x((root / "ad_mute_only_20261028.png").read_bytes()))

    def test_logged_browse_ad_opens_only_details_then_waits_and_returns(self):
        client = Client([FRAMES["browse_ad"]] + [raw("商品详情")] * 9)
        adapter = object.__new__(AdTaskAdapter)
        adapter._navigation_client = client
        context = TaskContext(build_ad_contract(), FakeClock(), CancellationToken(), 0)
        adapter._browse_reward_ad(context)
        button = next(box for text, box in boxes("browse_ad") if text == "了解详情")
        self.assertEqual(client.clicks, [(button[0] + button[2] // 2, button[1] + button[3] // 2)])
        self.assertEqual(client.keys, [4])
        self.assertGreaterEqual(context.now, 35)
        self.assertTrue(context.get("ad_browse_finished"))

    def test_browse_landing_captcha_stops_without_return(self):
        client = Client([FRAMES["browse_ad"], raw("安全验证")])
        adapter = object.__new__(AdTaskAdapter)
        adapter._navigation_client = client
        context = TaskContext(build_ad_contract(), FakeClock(), CancellationToken(), 0)
        with self.assertRaises(RewardCaptchaBlocked):
            adapter._browse_reward_ad(context)
        self.assertEqual(client.keys, [])

    def test_purchase_only_browse_ad_is_closed_without_clicking_purchase(self):
        from qqreader.tasks.plan import Action
        client = Client([FRAMES["purchase_ad"]])
        adapter = object.__new__(AdTaskAdapter)
        adapter._navigation_client = client
        close = Action.tap_point(677, 121)
        adapter._visible_corner_close = lambda _context: close
        adapter._execute = Mock()
        context = TaskContext(build_ad_contract(), FakeClock(), CancellationToken(), 0)
        adapter._browse_reward_ad(context)
        self.assertEqual(client.clicks, [])
        adapter._execute.assert_called_once_with(close, context)
        self.assertTrue(context.get("ad_browse_skipped"))


if __name__ == "__main__":
    unittest.main()
