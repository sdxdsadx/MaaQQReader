"""2026-11-08 手动模拟得出的「正常广告领奖链」回归测试。

实机手动走通（MuMu 实例4 qq阅读，points 行）后逐帧固化：
    等级页 → 点「看小视频」
    → 京东广告页「去浏览15秒/免看此广告/我要加速」→ 点「我要加速」
    → 京东 WebView 体验页（只剩 反馈/< /X + 商品文案）→ 停8秒 → 点页头X
    → 广告页页头变「奖励已领取|跳过」→ 点右端跳过
    → 回到等级页，points 行「今日已完成」

关键反证（实测）：
  * 原地等 22 秒，页面纹丝不动 —— 「浏览15秒」不是自动倒计时；
  * 「跳过」先于「加速」点，会弹「确定要退出吗」放弃奖励。
"""
import json
import unittest
from pathlib import Path

from qqreader.tasks.level_ad import (
    experience_browse_button,
    experience_skip_button,
    experience_skip_button_legacy,
    is_level_page,
    jd_accel_webview,
    level_row,
    level_row_button,
    level_row_done,
    webview_browse_landing,
    webview_landing_close,
    coin_card_removed,
)

FIXTURES = Path(__file__).parent / "fixtures"
CHAINS = json.loads(
    (FIXTURES / "level_ad_manual_chain_20261108.json").read_text(encoding="utf-8")
)["frames"]


def frame(name):
    return [(t, tuple(b)) for t, b in CHAINS[name]["boxes"]]


class ManualChainStepTests(unittest.TestCase):
    """逐帧验证：每一步都被正确识别，且给出实机验证过的点击点。"""

    def test_step1_level_page_finds_points_row_and_button(self):
        boxes = frame("1_level_page_dongjing_row")
        text = "".join(t for t, _ in boxes)
        self.assertTrue(is_level_page(text))
        self.assertEqual(level_row(boxes, "points"), (34, 916, 182, 22))
        self.assertEqual(level_row_button(boxes, "points"), (577, 918, 84, 28))
        self.assertFalse(level_row_done(boxes, "points"))

    def test_step2_jd_ad_page_requires_acceleration(self):
        boxes = frame("2_jd_ad_page")
        text = "".join(t for t, _ in boxes)
        # 广告页本体：加速分支必须命中，「我要加速」在 (301,726,115,34)
        self.assertEqual(experience_browse_button(boxes), (301, 726, 115, 34))
        # 这不是等级页，也不是 webview 落地页
        self.assertFalse(is_level_page(text))
        self.assertFalse(webview_browse_landing(boxes))
        self.assertFalse(jd_accel_webview(boxes))

    def test_step3_jd_accel_webview_detected_by_new_criterion(self):
        """旧判据认不出这一帧（这是今天空转到超时的死因），新判据必须认。"""
        boxes = frame("3_jd_accel_webview")
        self.assertFalse(webview_browse_landing(boxes))  # 旧判据：确实是漏网
        self.assertTrue(jd_accel_webview(boxes))
        # 页头 X 取最右的 (107,49)，不是左侧 < (31,54)
        self.assertEqual(webview_landing_close(boxes), (107, 49, 46, 40))
        x, y, w, h = webview_landing_close(boxes)
        self.assertEqual((x + w // 2, y + h // 2), (130, 69))  # 实机点这里成功返回

    def test_step4_rewarded_header_skip_is_recognized(self):
        """页头变「奖励已领取|跳过」后旧判据失效，新判据必须认。"""
        boxes = frame("4_reward_claimed_skip")
        self.assertIsNone(experience_skip_button_legacy(boxes))  # 旧判据漏网
        skip = experience_skip_button(boxes)
        self.assertIsNotNone(skip)
        x, y, w, h = skip
        self.assertEqual((x + w // 2, y + h // 2), (682, 27))  # 实机点这里成功返回

    def test_step5_skip_before_accel_would_abandon_reward(self):
        """证明「跳过」不能先点：广告页本体上会弹挽留框，走 experience_exit_button。"""
        boxes = frame("5_dialog_confirm_exit")
        labels = [t for t, _ in boxes]
        self.assertIn("确定要退出吗?", labels)
        self.assertIn("坚持退出", labels)
        # 此时跳过判据仍会命中页头（所以顺序必须靠 browse 在前来保证）
        self.assertIsNotNone(experience_skip_button(boxes))

    def test_step6_points_marked_done(self):
        boxes = frame("6_level_page_points_done")
        self.assertTrue(level_row_done(boxes, "points"))
        self.assertIsNone(level_row_button(boxes, "points"))
        self.assertTrue(coin_card_removed(boxes))
        # 注意：完成帧里 status bar 的 X 会被 webview_landing_close 误判，
        # 因此 watch() 必须先判 is_level_page 再判 webview 分支。
        text = "".join(t for t, _ in boxes)
        self.assertTrue(is_level_page(text))


class OrderingGuardTests(unittest.TestCase):
    """顺序纪律：watch() 必须先加速后跳过。"""

    def test_accel_branch_precedes_skip_branch_in_source(self):
        source = (Path(__file__).parent.parent / "qqreader/tasks/level_ad.py").read_text(
            encoding="utf-8"
        )
        # 只看 watch() 内部，避免被 helper 定义干扰
        watch = source.split("def watch():", 1)[1].split("for kind in", 1)[0]
        accel = watch.index("experience_browse_button(fresh)")
        skip = watch.index("experience_skip_button(fresh)")
        self.assertLess(accel, skip, "加速分支必须排在跳过分支之前，否则会放弃奖励")

    def test_jd_accel_branch_precedes_skip_branch(self):
        source = (Path(__file__).parent.parent / "qqreader/tasks/level_ad.py").read_text(
            encoding="utf-8"
        )
        watch = source.split("def watch():", 1)[1].split("for kind in", 1)[0]
        self.assertLess(watch.index("jd_accel_webview(fresh)"),
                        watch.index("experience_skip_button(fresh)"))


if __name__ == "__main__":
    unittest.main()
