import json
import unittest
from pathlib import Path

from qqreader.tasks.external_app import (
    EXTERNAL_APPS,
    external_overlay_close,
    external_home_visible,
    RETIRED_APP_NAMES,
)
from qqreader.reward.nav import goto_reward_page
from qqreader.maa.client import RecoResult
from types import SimpleNamespace
from unittest.mock import Mock

FIXTURES = Path(__file__).parent / "fixtures"
FRAMES = json.loads((FIXTURES / "external_popups_20261030.json").read_text(encoding="utf-8"))

#: 2026-11-08 起百度地图已下线；用这个占位 app 元组驱动历史 OCR 帧回归。
BAIDU_APP = ("百度地图", "", "", "com.baidu.BaiduMap")


class ExternalLaunchOverlayTests(unittest.TestCase):
    def test_real_dianping_upgrade_selects_close_and_never_upgrade(self):
        frame = FRAMES["0_大众点评_settled.png"]
        self.assertEqual(external_overlay_close(frame, EXTERNAL_APPS[0], b""), (557, 436))
        self.assertFalse(external_home_visible(frame, EXTERNAL_APPS[0]))

    def test_retired_baidu_launch_ad_is_never_clicked(self):
        """百度已下线：历史开屏广告帧即使完整命中也绝不产生点击。"""
        frame = FRAMES["1_百度地图_settled.png"]
        png = (FIXTURES / "external_launch_ad_20261030.png").read_bytes()
        self.assertIn("百度地图", RETIRED_APP_NAMES)
        self.assertIsNone(external_overlay_close(frame, BAIDU_APP, png))
        self.assertFalse(external_home_visible(frame, BAIDU_APP))

    def test_unknown_offer_does_not_expose_a_close_action(self):
        frame = [["立即升级", [300, 800, 100, 30]], ["X", [545, 425, 25, 22]]]
        self.assertIsNone(external_overlay_close(frame, EXTERNAL_APPS[0], b""))
        self.assertIsNone(external_overlay_close([["广告", [22, 1231, 77, 31]]], BAIDU_APP, b""))

    def test_real_audio_bookstore_uses_shelf_icon_then_confirms_reward_page(self):
        frame = json.loads((FIXTURES / 'bookstore_audio_20261030.json').read_text(encoding='utf-8'))
        client = Mock()
        client.recognize.side_effect = [RecoResult('OCR', True, detail={'all': [
            {'text': t, 'box': b, 'score': 1} for t,b in frame]}),
            RecoResult('OCR', True, detail={'all': [{'text': '今日已获赠币154', 'box': [200, 50, 200, 30], 'score': 1}]})]
        self.assertTrue(goto_reward_page(client, sleep=lambda _:None))
        client.click.assert_called_once_with(91, 1226)


if __name__ == "__main__":
    unittest.main()
