"""2026-11-08 等级广告「广告加载失败」弹窗与外部应用白名单收缩的回归测试。

背景：
1) 11-08 两轮 DailyLevelAdFlow 均报「关闭广告后 45 秒仍未确认返回奖励页」。
   截图 level_20261108_112116_coin_failed.png 是纯灰遮罩 + 中央白卡：
   「浏览15秒可获得奖励 / [继续浏览] / 关闭广告」。旧退出链只认
   「放弃奖励 / 放弃领取 / 坚持退出」，一个都不匹配，只能盲点 X 和返回键。
2) 用户要求外部应用只打开大众点评，不再打开百度地图。
"""
import json
import unittest
from pathlib import Path

from qqreader.tasks.level_ad import ad_load_failed_close
from qqreader.tasks import external_app

FIXTURES = Path(__file__).parent / "fixtures"


def boxes(name):
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return [(t, tuple(b)) for t, b in data["boxes"]]


class LevelAdLoadFailedTests(unittest.TestCase):
    def test_real_load_failed_popup_returns_close_ad_button(self):
        frame = boxes("level_ad_load_failed_20261108.json")
        self.assertEqual(ad_load_failed_close(frame), (312, 805, 90, 29))

    def test_real_popup_is_not_the_old_abandon_modals(self):
        """确认旧判据确实认不出这一页（这正是 45 秒超时的原因）。"""
        frame = boxes("level_ad_load_failed_20261108.json")
        labels = [t for t, _ in frame]
        self.assertNotIn("放弃奖励", labels)
        self.assertNotIn("放弃领取", labels)
        self.assertNotIn("坚持退出", labels)
        self.assertNotIn("我要加速", labels)

    def test_requires_all_three_markers(self):
        full = boxes("level_ad_load_failed_20261108.json")
        # 缺「继续浏览」→ 不认（可能是别的浏览奖励页）
        no_continue = [(t, b) for t, b in full if t != "继续浏览"]
        self.assertIsNone(ad_load_failed_close(no_continue))
        # 缺「关闭广告」→ 不认
        no_close = [(t, b) for t, b in full if t != "关闭广告"]
        self.assertIsNone(ad_load_failed_close(no_close))
        # 缺「浏览N秒可获得奖励」→ 不认
        no_offer = [(t, b) for t, b in full if "秒可获得奖励" not in t]
        self.assertIsNone(ad_load_failed_close(no_offer))

    def test_normal_ad_page_is_not_matched(self):
        """正在正常播放的广告页有「跳过」，不应被当成加载失败弹窗。"""
        playing = [
            ("跳过", (620, 40, 60, 40)),
            ("了解详情", (300, 1100, 120, 40)),
        ]
        self.assertIsNone(ad_load_failed_close(playing))

    def test_taobao_skip_page_is_not_matched(self):
        """11-07 的淘宝闪购跳过页（去体验N秒|跳过）不该命中本判据。"""
        taobao = [
            ("去体验15秒可立即领奖跳过", (432, 18, 276, 23)),
            ("<", (41, 54, 21, 30)),
            ("X", (90, 53, 38, 35)),
        ]
        self.assertIsNone(ad_load_failed_close(taobao))


class ExternalAppWhitelistTests(unittest.TestCase):
    def test_only_dianping_remains(self):
        self.assertEqual([a[0] for a in external_app.EXTERNAL_APPS], ["大众点评"])
        self.assertEqual(external_app.EXTERNAL_APP_SKIPS, {})
        self.assertIn("百度地图", external_app.RETIRED_APP_NAMES)

    def test_baidu_branch_no_longer_produces_clicks(self):
        baidu = ("百度地图", "", "", "com.baidu.BaiduMap")
        launch_ad = [
            ("了解详情", (300, 1100, 120, 40)),
            ("免费获取", (300, 1160, 120, 40)),
            ("广告", (22, 1231, 77, 31)),
            ("X", (660, 40, 30, 30)),
        ]
        self.assertIsNone(external_app.external_overlay_close(launch_ad, baidu, b""))

    def test_bridge_still_recognises_retired_title_for_return(self):
        """旧记录里可能出现百度中转页；返回键识别保留，避免卡死在未知页。"""
        frame = (
            ("百度地图", (200, 54, 240, 28)),
            ("打开百度地图", (200, 1100, 300, 40)),
            ("<", (23, 57, 19, 28)),
        )
        self.assertEqual(external_app.bridge_back_button(frame), (23, 57, 19, 28))


if __name__ == "__main__":
    unittest.main()
