import json
import unittest
from pathlib import Path

from qqreader.tasks.external_app import (
    EXTERNAL_APPS,
    external_header_back,
    external_return_point,
    external_overlay_close,
    RETIRED_APP_NAMES,
)

#: 2026-11-08 起百度地图已下线；历史 OCR 帧回归改用占位 app 元组。
BAIDU_APP = ("百度地图", "", "", "com.baidu.BaiduMap")


class ExternalSecondReturnTests(unittest.TestCase):
    def test_real_second_return_uses_verified_bridge_when_ocr_misses_chevron(self):
        frame = json.loads((Path(__file__).parent / 'fixtures/dianping_second_back_20261031.json').read_text(encoding='utf-8'))
        self.assertIsNone(external_header_back(frame))
        self.assertEqual(external_return_point(frame), (35, 70))

    def test_download_offer_without_known_header_is_not_a_return_target(self):
        self.assertIsNone(external_return_point([['立即打开/下载', [252, 1006, 216, 36]]]))

    def test_visible_header_arrow_has_priority(self):
        self.assertEqual(external_return_point([['<', [30, 70, 18, 23]]]), (39, 81))

    def test_retired_baidu_browse_modal_is_never_clicked(self):
        """百度已下线：历史「去浏览10秒」弹窗帧即使完整命中也绝不产生点击。"""
        frame = json.loads((Path(__file__).parent / 'fixtures/baidu_launch_browse_modal_20261031.json').read_text(encoding='utf-8'))
        self.assertIn("百度地图", RETIRED_APP_NAMES)
        self.assertIsNone(external_overlay_close(frame, BAIDU_APP, b''))

    def test_browse_offer_alone_does_not_authorize_header_fallback(self):
        self.assertIsNone(external_overlay_close([['我要减广告时长', [209,792,300,45]]], BAIDU_APP, b''))
