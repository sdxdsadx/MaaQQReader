import json
from pathlib import Path
import unittest
from unittest.mock import patch

from qqreader.tasks.external_app import bridge_back_button
from qqreader.tasks.level_ad import experience_exit_button, experience_browse_button, ad_login_landing_back


ROOT = Path(__file__).parent / "fixtures"


class ExtraTaskTests(unittest.TestCase):
    def test_real_blank_shop_landing_requires_known_header_and_white_body(self):
        from qqreader.tasks.level_ad import blank_shop_ad_close
        from qqreader.maa.client import Screenshot
        rows = json.loads((ROOT / "level_shop_completed_20261103.json").read_text(encoding="utf-8"))
        shot = Screenshot((ROOT / "level_shop_blank_20261103.png").read_bytes(), 720, 1280)
        self.assertEqual(blank_shop_ad_close(rows, shot), [109, 52, 41, 34])
        self.assertEqual(blank_shop_ad_close([r for r in rows if r[0] != "0"], shot), [109, 52, 41, 34])
        self.assertIsNone(blank_shop_ad_close([r for r in rows if r[0] != "反馈"], shot))
        self.assertIsNone(blank_shop_ad_close([["X", [109, 52, 41, 34]]], shot))
        active = Screenshot((ROOT / "ad_corner_20261028.png").read_bytes(), 720, 1280)
        self.assertIsNone(blank_shop_ad_close(rows, active))

    def test_real_download_bridge_has_known_header_back_fallback(self):
        rows = json.loads((ROOT / "external_bridge_20261029.json").read_text(encoding="utf-8"))
        self.assertEqual(bridge_back_button(rows), (15, 45, 40, 50))
        self.assertIsNone(bridge_back_button([["立即打开/下载", [250, 1000, 200, 40]]]))

    def test_real_experience_popup_selects_skip_not_accelerate(self):
        rows = json.loads((ROOT / "level_experience_20261029.json").read_text(encoding="utf-8"))
        x, y, width, height = experience_exit_button(rows)
        self.assertGreater(x, 600)
        self.assertLess(y, 100)
        self.assertLessEqual(x + width, 720)

    def test_unidentified_advertisement_has_no_experience_exit_action(self):
        self.assertIsNone(experience_exit_button([["我要加速", [301, 726, 115, 34]]]))

    def test_known_fifteen_second_browse_modal_has_a_verified_button(self):
        rows = json.loads((ROOT / "level_experience_20261029.json").read_text(encoding="utf-8"))
        self.assertEqual(experience_browse_button(rows), [301, 726, 115, 34])
        self.assertIsNone(experience_browse_button([["我要加速", [301, 726, 115, 34]]]))

    def test_known_login_landing_only_exposes_header_return(self):
        rows = json.loads((ROOT / "level_login_landing_20261029.json").read_text(encoding="utf-8"))
        self.assertEqual(ad_login_landing_back(rows), (20, 45, 45, 50))
        self.assertIsNone(ad_login_landing_back([["立即登录", [284, 1012, 151, 42]]]))

    def test_daily_ad_entry_uses_the_verified_ads_only_script(self):
        from scripts import run_task
        from types import SimpleNamespace
        args = SimpleNamespace(task="DailyAdFlow", config="configs/custom.json", timeout_minutes=45)
        with patch.object(run_task.subprocess, "Popen") as run:
            run.return_value.wait.return_value = 0
            self.assertEqual(run_task._main(args, object(), object()), 0)
        command = run.call_args.args[0]
        self.assertIn("--ads-full", command)
        self.assertIn("--skip-game", command)
        self.assertEqual(command[command.index("--config") + 1], args.config)

    def test_ad_deadline_stops_only_its_own_process_tree(self):
        import subprocess
        from scripts import run_task
        from types import SimpleNamespace
        args = SimpleNamespace(task="DailyAdFlow", config="configs/custom.json", timeout_minutes=1)
        with patch.object(run_task.subprocess, "Popen") as start, patch.object(run_task.subprocess, "run") as stop:
            start.return_value.pid = 12345
            start.return_value.wait.side_effect = subprocess.TimeoutExpired("ads", 60)
            self.assertEqual(run_task._main(args, object(), object()), 11)
        self.assertIn("12345", stop.call_args.args[0])
