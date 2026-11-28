import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import mvp_ad_flow as flow
import mvp_daily as daily
from qqreader.maa.client import Screenshot

ROWS = json.loads((ROOT / "tests/fixtures/ad_captcha_20261122.json").read_text(encoding="utf-8"))["rows"]

class CaptchaRegressionTests(unittest.TestCase):
    def test_actual_counter_text_already_parses_zero(self):
        self.assertEqual(flow.parse_gift(ROWS), (0, 12))

    def test_raw_ocr_reports_captcha_without_an_inline_solver(self):
        screenshot = Screenshot((ROOT / "tests/fixtures/ad_corner_20261028.png").read_bytes(),720,1280)
        client = SimpleNamespace(_ad_captcha_config=SimpleNamespace(captcha=SimpleNamespace(solver="manual")), screencap=lambda: screenshot, recognize=lambda *args: SimpleNamespace(text_boxes=lambda: ROWS))
        with tempfile.TemporaryDirectory() as tmp, patch.object(flow, "LOG_DIR", Path(tmp)):
            self.assertEqual(flow.ocr_rows(client), ROWS)
            self.assertFalse(list(Path(tmp).glob("*captcha*.png")))

    def test_ad_orchestrator_propagates_captcha_instead_of_36_retries(self):
        reply=SimpleNamespace(returncode=21,stdout=b"BLOCKED_BY_CAPTCHA: manual required",stderr=b"")
        with tempfile.TemporaryDirectory() as tmp, patch.object(daily,"LOG_DIR",Path(tmp)), patch.object(daily,"LOG_FILE",Path(tmp)/"mvp_daily.txt"), patch.object(daily,"_gift_count",return_value=None), patch.object(daily.subprocess,"run",return_value=reply):
            with self.assertRaisesRegex(RuntimeError,"BLOCKED_BY_CAPTCHA"):
                daily.step_ads("python",12,full=True)

    def test_captcha_retains_emulator_for_human_instead_of_shutdown(self):
        from qqreader.gui.app import QQReaderGui
        from qqreader.workflow import FlowRunState
        gui = object.__new__(QQReaderGui)
        gui._daily_cleanup_pending = True
        gui._config = SimpleNamespace(machine=object())
        gui._serial_run = SimpleNamespace(state=FlowRunState.BLOCKED_BY_CAPTCHA)
        gui._log = lambda message: None
        with patch("qqreader.emulator_cleanup.shutdown_emulator") as shutdown:
            self.assertTrue(gui._cleanup_daily_emulator())
            self.assertTrue(gui._cleanup_daily_emulator())
        shutdown.assert_not_called()

    def test_ad_entry_failure_stops_without_fast_retry_burst(self):
        reply=SimpleNamespace(returncode=3,stdout="找不到立即观看".encode("utf-8"),stderr=b"")
        with tempfile.TemporaryDirectory() as tmp, patch.object(daily,"LOG_DIR",Path(tmp)), patch.object(daily,"LOG_FILE",Path(tmp)/"mvp_daily.txt"), patch.object(daily,"_gift_count",return_value=None), patch.object(daily.subprocess,"run",return_value=reply):
            result=daily.step_ads("python",12,full=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["evidence"]["attempts"],1)

if __name__=="__main__":unittest.main()
