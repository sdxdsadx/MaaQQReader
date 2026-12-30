"""2026-12-05 关页阶梯「当日额度」用尽后不再空转（pytest / unittest 两头都能跑）。

现场（12-05 台账原文）：
  * close_ladder_ledger.jsonl 09:20–09:36 共 7 条 denied、budget_scope=daily、
    attempted=false、status=当天额度已耗尽；
  * bounded_restart_ledger.jsonl 09:21–09:35 六次受控重启全部 attempted=true、
    recovered_welfare=true，09:35:15 后当日 6/6 用尽；
  * 结果礼物 (11,12)→(11,12)、赠币 174→174 零增长，09:29:02 exit=11（广告独立超时 30 分钟）。

覆盖：
  ① 阶梯当日额度用尽 + 本轮未结算 → 本次运行 ≤2 次尝试内结束，退出码仍是专用码
     EXIT_DEAD_PAGE(23)，不再调受控重启；
  ② 阶梯「本次运行」额度用尽（run）与旧整批口径（batch）不走这条短路，行为不变；
  ③ 本轮已结算（settled=True）时仍允许兜底重启，只为回福利页读数；
  ④ 每日上限新值：close_ladder 18、deadpage 8（每次运行 3 / 2 不变）。

运行：  python -m pytest tests/test_ad_ladder_daily_early_exit_20261205.py
        python tests/test_ad_ladder_daily_early_exit_20261205.py   （unittest）
"""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import mvp_ad_flow as flow  # noqa: E402

BATCH = "20261205_127-0-0-1-16512"
AD_ACT = "mCurrentFocus=Window{2ffab19 u0 com.qq.reader/com.qq.e.tg.ADActivity}"
# 12-05 单页广告那一帧（ads_daily.log 09:20 前后的 OCR 原文）：右上 X 是素材假按钮
SINGLE_PAGE_ROWS = [("11:11", (10, 5, 60, 30)),
                    ("く", (36, 48, 30, 40)),          # 框中心 = (51, 68)
                    ("X", (100, 52, 26, 34)),
                    ("查看内容，获取奖励", (200, 690, 320, 40)),
                    ("点击允许打开微信", (215, 628, 290, 40)),
                    ("已浏览页面15秒，可获得奖励", (400, 55, 280, 30)),
                    ("◆0", (600, 1100, 40, 30))]


def _patches(tmp):
    tmp = Path(tmp)
    return [patch.object(flow, "ocr_rows", side_effect=lambda *a, **k: SINGLE_PAGE_ROWS),
            patch.object(flow, "activity", side_effect=lambda *a, **k: AD_ACT),
            patch.object(flow, "uia_left_close_nodes", side_effect=lambda *a, **k: []),
            patch.object(flow, "home_and_relaunch", return_value=False),
            patch.object(flow, "goto_welfare", return_value=[]),
            patch.object(flow, "wait_captcha_after_close", return_value=(False, [])),
            patch.object(flow, "LOG_DIR", tmp),
            patch.object(flow, "CLOSE_LADDER_LEDGER", tmp / "ladder.jsonl"),
            patch.object(flow, "RESTART_LEDGER", tmp / "restart.jsonl"),
            patch.object(flow.time, "sleep")]


class _Patched:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        return False


def _exhausted_ladder(tmp, **kwargs):
    """把当日 18 次关页阶梯全部烧掉（denied / scope=daily）。"""
    for i in range(1, 19):
        (Path(tmp) / f"daily_close_ladder_20261205_{i}.token").write_text("x\n")
    return flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                               run_id="0920-1", **kwargs)


class DailyLadderEarlyExitTests(unittest.TestCase):
    def test_daily_ladder_exhausted_ends_run_within_two_attempts(self):
        """① 阶梯当日额度用尽 + 未结算 → ≤2 次尝试内结束，且不调受控重启。"""
        clicks, keys = [], []
        client = Mock()
        client.click.side_effect = lambda x, y: clicks.append((x, y))
        client.click_key.side_effect = lambda k: keys.append(k)
        restart_hook = Mock(return_value=True)
        with tempfile.TemporaryDirectory() as tmp:
            ladder = _exhausted_ladder(tmp)
            buf = io.StringIO()
            with _Patched(_patches(tmp)), redirect_stdout(buf):
                with self.assertRaises(flow.LadderDailyQuotaExhausted):
                    flow.close_ad(client, "adb", "dev", "t", rounds=8,
                                  restart_hook=restart_hook, ladder_budget=ladder)
        out = buf.getvalue()
        restart_hook.assert_not_called()                    # 不再受控重启
        self.assertLessEqual(len(clicks), 2)                # 本次运行 ≤2 次尝试
        self.assertEqual(len(clicks), flow.MAX_X_CLICKS)    # 只有 X 的 2 次探测
        self.assertEqual(keys, [])                          # 也没按 BACK 空转
        self.assertIn("QUOTA_EXHAUSTED kind=close_ladder scope=daily", out)
        self.assertIn("当天额度已耗尽", out)
        self.assertIn("不再受控重启，直接结束本次广告运行", out)

    def test_exhaustion_maps_to_the_dedicated_exit_code(self):
        """① 退出码仍是专用码 EXIT_DEAD_PAGE(23)，不改判 SUCCESS。"""
        with patch.object(flow, "_main",
                          side_effect=flow.LadderDailyQuotaExhausted("关页阶梯当日额度已用尽")):
            code = flow.main()
        self.assertEqual(code, flow.EXIT_DEAD_PAGE)
        self.assertEqual(code, 23)
        self.assertNotEqual(code, 0)

    def test_run_scope_denied_still_falls_through_to_restart_hook(self):
        """② 本次运行额度用尽（run）行为不变：仍交给受控重启兜底。"""
        client = Mock()
        restart_hook = Mock(return_value=True)
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r", run_limit=1)
            self.assertTrue(ladder.claim())
            with _Patched(_patches(tmp)), redirect_stdout(io.StringIO()):
                ok = flow.close_ad(client, "adb", "dev", "t", rounds=8,
                                   restart_hook=restart_hook, ladder_budget=ladder)
        self.assertTrue(ok)
        restart_hook.assert_called_once()

    def test_legacy_batch_scope_denied_keeps_old_behaviour(self):
        """② 旧整批口径（CloseLadderBudget → scope=batch）同样不变。"""
        client = Mock()
        restart_hook = Mock(return_value=True)
        with tempfile.TemporaryDirectory() as tmp:
            batch_budget = flow.CloseLadderBudget(directory=tmp, batch=BATCH, limit=1)
            self.assertTrue(batch_budget.claim())
            with _Patched(_patches(tmp)), redirect_stdout(io.StringIO()):
                ok = flow.close_ad(client, "adb", "dev", "t", rounds=8,
                                   restart_hook=restart_hook, ladder_budget=batch_budget)
        self.assertTrue(ok)
        restart_hook.assert_called_once()

    def test_settled_run_still_gets_the_restart_fallback(self):
        """③ 本轮已结算时允许兜底重启，先把页面拉回福利页读数字。"""
        client = Mock()
        restart_hook = Mock(return_value=True)
        with tempfile.TemporaryDirectory() as tmp:
            ladder = _exhausted_ladder(tmp)
            with _Patched(_patches(tmp)), redirect_stdout(io.StringIO()):
                ok = flow.close_ad(client, "adb", "dev", "t", rounds=8,
                                   restart_hook=restart_hook, ladder_budget=ladder,
                                   settled=True)
        self.assertTrue(ok)
        restart_hook.assert_called_once()


class DailyCapValueTests(unittest.TestCase):
    def test_daily_caps_are_eighteen_and_eight(self):
        """④ 每日上限 18 / 8，每次运行 3 / 2 不变。"""
        self.assertEqual(flow.CLOSE_LADDER_DAILY_MAX, 18)
        self.assertEqual(flow.DEADPAGE_DAILY_MAX, 8)
        self.assertEqual(flow.CLOSE_LADDER_RUN_MAX, 3)
        self.assertEqual(flow.DEADPAGE_RUN_MAX, 2)
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            dead = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                       run_id="r")
            self.assertEqual((ladder.run_limit, ladder.daily_limit), (3, 18))
            self.assertEqual((dead.run_limit, dead.daily_limit), (2, 8))
        source = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")
        self.assertIn("CLOSE_LADDER_DAILY_MAX = 18", source)
        self.assertIn("DEADPAGE_DAILY_MAX = 8", source)
        self.assertIn("class LadderDailyQuotaExhausted", source)


if __name__ == "__main__":
    unittest.main()
