import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace
import tempfile
from qqreader.tasks.external_app import EXTERNAL_APPS, external_overlay_close
from qqreader.reward.nav import goto_reward_page
from qqreader.maa.client import RecoResult

FIXTURES = Path(__file__).parent / "fixtures"

class ExternalFailureTests(unittest.TestCase):
    def test_external_flow_runs_dianping_only(self):
        """2026-11-08起白名单只有大众点评；不再有百度地图SKIPPED条目。"""
        from qqreader.tasks.external_app import run_external_apps
        boxes = [("今日已获赠币100", (100,50,250,30)),
                 ("去大众点评发现好去处", (30,400,350,30)),
                 ("明日再来", (500,400,150,30))]
        client = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            machine = SimpleNamespace(screenshot_dir=tmp, package_name="com.qq.reader")
            with patch("qqreader.tasks.external_app.checked_reward_boxes", return_value=boxes), patch(
                    "qqreader.tasks.external_app._foreground", return_value="com.qq.reader/Main"):
                ok, message, results = run_external_apps(client, machine)
        self.assertTrue(ok)
        self.assertEqual([r["app"] for r in results], ["大众点评"])
        self.assertNotIn("百度地图", message)
        client.click.assert_not_called()
        client.start_app.assert_not_called()

    def test_real_baidu_experience_modal_selects_only_top_right_skip(self):
        boxes = json.loads((FIXTURES / "baidu_experience_skip_20261101.json").read_text(encoding="utf-8"))
        # 2026-11-08: 百度分支已删除，历史 OCR 帧不再产生任何点击。
        self.assertIsNone(external_overlay_close(boxes, ("百度地图", "", "", "com.baidu.BaiduMap"), b""))
        self.assertIsNone(external_overlay_close(boxes, EXTERNAL_APPS[0], b""))

    def test_acceleration_offer_without_verified_skip_does_not_click(self):
        self.assertIsNone(external_overlay_close([
            ["免看此广告", [360,458,175,38]], ["我要加速", [303,745,113,32]]
        ], ("百度地图", "", "", "com.baidu.BaiduMap"), b""))

    def test_real_retry_shelf_ocr_enters_reward_then_requires_confirmation(self):
        boxes = json.loads((FIXTURES / "shelf_external_retry_20261101.json").read_text(encoding="utf-8"))
        client = Mock()
        def result(frame):
            return RecoResult("OCR", True, detail={"all":[{"text":t,"box":b,"score":1} for t,b in frame]})
        client.recognize.side_effect = [result(boxes), result([("今日已获赠币160", [180,50,260,30])])]
        self.assertTrue(goto_reward_page(client, settle_seconds=0))
        client.click.assert_called_once_with(605, 193)

    def test_reward_navigation_unknown_frame_does_not_click(self):
        client = Mock()
        client.recognize.return_value = RecoResult("OCR", True, detail={"all":[]})
        self.assertFalse(goto_reward_page(client, settle_seconds=0))
        client.click.assert_not_called()

if __name__ == "__main__":
    unittest.main()
