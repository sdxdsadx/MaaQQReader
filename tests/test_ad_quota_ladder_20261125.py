"""2026-11-25 广告日常「关页 ＋ 额度」回归（pytest / unittest 两头都能跑）。

现场（11-25，台账原文）：
  * 每轮先点 8 次右上 X（素材自画的假按钮，11-24 已实机证实），每轮白烧约 32 秒；
  * 关页阶梯 left_arrow 用固定点 (30,53) ＋ OCR 只定位一次，6 次调用 3 成 3 败；
  * 额度按「日期+设备」整批记账，10:02 前烧光 close_ladder 6/6、deadpage 3/3，
    之后 10:32/10:48/10:59/11:10 重跑全部 denied、attempts=0。

覆盖：
  ① 额度按运行分账：两次运行各自有 close_ladder 3 次 / deadpage 2 次；
  ② 每日总上限生效（close_ladder 18、deadpage 8，2026-12-05 由 12/6 上调），旧批键令牌计入当日上限；
  ③ 右上 X 点击 ≤ MAX_X_CLICKS(2)，台账/日志写 X轮数；
  ④ left_arrow 每次点击前重新定位（uiautomator 优先、OCR 补充），同级重试一次，
     两次都失败才降级 BACK；台账逐次记 activity 前后对照；
  ⑤ 额度被拒时 attempted=false、写明 scope、状态「当天额度已耗尽，需人工重置」；
  ⑥ PASS 判据不变（只认账户数字增长）。

运行：  python -m pytest tests/test_ad_quota_ladder_20261125.py
        python tests/test_ad_quota_ladder_20261125.py        （unittest）
"""

import io
import json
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

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")

BATCH = "20261125_127-0-0-1-16512"
AD_ACT = "mCurrentFocus=Window{2ffab19 u0 com.qq.reader/com.qq.e.tg.ADActivity}"
WELFARE_ACT = ("mCurrentFocus=Window{ec431da u0 com.qq.reader/"
               "com.qq.reader.activity.WebBrowserForFullScreenContents}")
# 11-25 实机单页广告那一帧（ads_daily.log 11:11:51 的 OCR 原文）
SINGLE_PAGE_ROWS = [("11:11", (10, 5, 60, 30)),
                    ("く", (36, 48, 30, 40)),          # 框中心 = (51, 68)
                    ("X", (100, 52, 26, 34)),
                    ("查看内容，获取奖励", (200, 690, 320, 40)),
                    ("点击允许打开微信", (215, 628, 290, 40)),
                    ("已浏览页面15秒，可获得奖励", (400, 55, 280, 30)),
                    ("◆0", (600, 1100, 40, 30))]
WELFARE = [("今日已获赠币120", (10, 100, 200, 30)),
           ("礼物（3/12）", (10, 200, 200, 30))]


def _ladder_patches(tmp, rows_fn, act_fn, uia_fn=None):
    tmp = Path(tmp)
    return [patch.object(flow, "ocr_rows", side_effect=rows_fn),
            patch.object(flow, "activity", side_effect=act_fn),
            patch.object(flow, "uia_left_close_nodes",
                         side_effect=uia_fn or (lambda *a, **k: [])),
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


def _ledger(tmp, name="ladder.jsonl"):
    path = Path(tmp) / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ------------------------------------------------------------ ① 按运行分账
class QuotaPerRunTests(unittest.TestCase):
    def test_two_runs_each_get_their_own_close_ladder_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_a = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                        run_id="100200-1")
            run_b = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                        run_id="103229-2")
            self.assertEqual((run_a.run_limit, run_a.daily_limit), (3, 18))
            self.assertEqual([run_a.claim() for _ in range(4)], [True] * 3 + [False])
            self.assertEqual(run_a.last_denied_scope, "run")      # 卡在本次运行
            # 第二次运行不受第一次运行的影响：照样 3 次
            self.assertEqual([run_b.claim() for _ in range(4)], [True] * 3 + [False])
            self.assertEqual(run_b.last_denied_scope, "run")
            self.assertEqual(run_b.daily_used(), 6)
            names = {p.name for p in Path(tmp).iterdir()}
            self.assertIn(f"close_ladder_{BATCH}_100200-1_3.token", names)
            self.assertIn(f"close_ladder_{BATCH}_103229-2_1.token", names)
            self.assertIn("daily_close_ladder_20261125_6.token", names)
            self.assertNotIn("daily_close_ladder_20261125_7.token", names)

    def test_two_runs_each_get_their_own_deadpage_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_a = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                        run_id="a")
            run_b = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                        run_id="b")
            self.assertEqual((run_a.run_limit, run_a.daily_limit), (2, 8))
            self.assertEqual([run_a.claim() for _ in range(3)], [True, True, False])
            self.assertEqual([run_b.claim() for _ in range(3)], [True, True, False])
            names = {p.name for p in Path(tmp).iterdir()}
            self.assertIn(f"bounded_restart_{BATCH}_a_deadpage_2.token", names)
            self.assertIn("daily_deadpage_20261125_4.token", names)

    def test_close_ladder_and_deadpage_do_not_share_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            dead = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                       run_id="r")
            self.assertEqual([dead.claim() for _ in range(2)], [True, True])
            self.assertEqual(ladder.run_used(), 0)
            self.assertEqual(ladder.daily_used(), 0)
            self.assertTrue(ladder.claim())


# --------------------------------------------------------- ② 每日总上限
class QuotaDailyCapTests(unittest.TestCase):
    def test_daily_close_ladder_cap_of_eighteen_stops_a_fresh_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(6):                      # 6 次运行 × 3 = 18（12-05 由 12 上调）
                run = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                          run_id=f"run{n}")
                self.assertEqual([run.claim() for _ in range(3)], [True] * 3)
            fresh = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                        run_id="run7")
            self.assertFalse(fresh.claim())
            self.assertEqual(fresh.last_denied_scope, "daily")
            self.assertEqual(fresh.run_used(), 0)    # 被每日上限挡住时不白占本次格子
            self.assertEqual(fresh.daily_used(), 18)
            self.assertEqual(flow._quota_note(fresh),
                             ("daily", "当天额度已耗尽，需人工重置"))

    def test_daily_deadpage_cap_of_eight(self):
        with tempfile.TemporaryDirectory() as tmp:
            granted = 0
            for n in range(5):
                run = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                          run_id=f"r{n}")
                granted += sum(run.claim() for _ in range(2))
            self.assertEqual(granted, 8)
            self.assertEqual(run.last_denied_scope, "daily")

    def test_legacy_batch_tokens_count_against_todays_cap(self):
        """11-25 上午旧口径烧掉的 6+3 个令牌是真实尝试，计入当日上限，不删除。"""
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(1, 7):
                (Path(tmp) / f"close_ladder_{BATCH}_{i}.token").write_text("old\n")
            for i in range(1, 4):
                (Path(tmp) / f"bounded_restart_{BATCH}_deadpage_{i}.token").write_text("old\n")
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="x")
            dead = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                       run_id="x")
            self.assertEqual(ladder.daily_used(), 6)
            self.assertEqual(dead.daily_used(), 3)
            self.assertEqual([dead.claim() for _ in range(3)], [True, True, False])
            self.assertEqual(dead.last_denied_scope, "run")
            dead2 = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                        run_id="y")
            # 2026-12-05：每日上限 6 → 8；3 个旧令牌 + 本次 2 个之后还剩 3 个格子
            self.assertEqual([dead2.claim() for _ in range(2)], [True, True])
            self.assertEqual(dead2.daily_used(), 7)
            dead3 = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                        run_id="z")
            self.assertTrue(dead3.claim())                 # 第 8 个（最后一个）格子
            dead4 = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                        run_id="w")
            self.assertFalse(dead4.claim())
            self.assertEqual(dead4.last_denied_scope, "daily")
            self.assertTrue((Path(tmp) / f"close_ladder_{BATCH}_1.token").exists())

    def test_residue_budget_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = flow.RestartBudget(directory=tmp, batch=BATCH, scope="residue")
            self.assertEqual(res.limit, 1)
            self.assertEqual([res.claim(), res.claim()], [True, False])


# ------------------------------------------------------------ ③ X ≤ 2
class XClickCapTests(unittest.TestCase):
    def test_close_ad_clicks_the_corner_x_at_most_twice_then_ladders(self):
        self.assertEqual(flow.MAX_X_CLICKS, 2)
        clicks = []
        client = Mock()
        client.click.side_effect = lambda x, y: clicks.append((x, y))
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            buf = io.StringIO()
            with _Patched(_ladder_patches(tmp, lambda *a, **k: SINGLE_PAGE_ROWS,
                                          lambda *a, **k: AD_ACT)), redirect_stdout(buf):
                ok = flow.close_ad(client, "adb", "dev", "t", rounds=8,
                                   restart_hook=Mock(return_value=False),
                                   ladder_budget=ladder)
            rec = _ledger(tmp)[-1]
        self.assertFalse(ok)
        corner = [c for c in clicks if c[0] > 560 and c[1] < 320]
        self.assertLessEqual(len(corner), 2)          # 右上 X 最多 2 次（旧逻辑 8 次）
        self.assertEqual(rec["x_clicks"], 2)
        self.assertIn("X轮数=2", buf.getvalue())
        self.assertNotIn("8 轮 X 未退出", buf.getvalue())


# ------------------------------------------------- ④ left_arrow 定位与重试
class LeftArrowLadderTests(unittest.TestCase):
    def test_left_arrow_relocates_before_every_click_and_retries_same_level(self):
        state = {"n": 0, "rows": SINGLE_PAGE_ROWS, "act": AD_ACT}
        clicks, ocr_calls_at_click, uia_calls = [], [], []
        ocr_calls = {"n": 0}

        def rows(*a, **k):
            ocr_calls["n"] += 1
            return state["rows"]

        def uia(*a, **k):
            uia_calls.append(1)
            return [{"center": (50, 69), "bounds": [0, 36, 100, 102],
                     "label": "android.widget.ImageView", "hint": False, "area": 6600}]

        def click(x, y):
            clicks.append((x, y))
            ocr_calls_at_click.append(ocr_calls["n"])
            state["n"] += 1
            if state["n"] == 2:                      # 第 1 次点了没反应，第 2 次关掉
                state["rows"], state["act"] = WELFARE, WELFARE_ACT

        client = Mock()
        client.click.side_effect = click
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            with _Patched(_ladder_patches(tmp, rows, lambda *a, **k: state["act"], uia)):
                out = flow.close_ladder(client, "adb", "dev", "t", budget=ladder,
                                        reason="测试", x_clicks=2)
            rec = _ledger(tmp)[-1]
        self.assertTrue(out.success)
        self.assertEqual(out.level, "left_arrow")
        self.assertEqual(len(uia_calls), 2)          # 每次点击前都重新 dump
        self.assertEqual(clicks[0], (50, 69))        # uiautomator bounds 优先
        self.assertEqual(clicks[1], (51, 68))        # 重试换新定位的 OCR 点「く」
        self.assertLess(ocr_calls_at_click[0], ocr_calls_at_click[1])   # 两次点击间重新 OCR
        client.click_key.assert_not_called()         # 同级成功，没降级到 BACK
        self.assertEqual(rec["tries"], 2)
        self.assertEqual(rec["x_clicks"], 2)
        self.assertTrue(rec["attempted"])
        self.assertEqual([s["closed"] for s in rec["steps"]], [False, True])
        self.assertEqual(rec["steps"][0]["activity_before"], AD_ACT)
        self.assertEqual(rec["steps"][0]["activity_after"], AD_ACT)
        self.assertIn("未变化", rec["steps"][0]["reason"])
        self.assertEqual(rec["steps"][1]["activity_after"], WELFARE_ACT)
        self.assertEqual(rec["steps"][1]["source"], "OCR")

    def test_back_only_after_two_failed_left_arrow_tries(self):
        order = []
        state = {"rows": SINGLE_PAGE_ROWS, "act": AD_ACT}
        client = Mock()
        client.click.side_effect = lambda x, y: order.append(("click", x, y))

        def back(key):
            order.append(("key", key))
            if sum(1 for o in order if o[0] == "key") == 2:   # 第 2 次 BACK 才退出
                state["rows"], state["act"] = WELFARE, WELFARE_ACT

        client.click_key.side_effect = back
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            with _Patched(_ladder_patches(tmp, lambda *a, **k: state["rows"],
                                          lambda *a, **k: state["act"])):
                out = flow.close_ladder(client, "adb", "dev", "t", budget=ladder)
            rec = _ledger(tmp)[-1]
        self.assertTrue(out.success)
        self.assertEqual(out.level, "back")
        kinds = [o[0] for o in order]
        self.assertEqual(kinds, ["click", "click", "key", "key"])
        self.assertEqual(order[0][1:], (51, 68))     # 无 uiautomator → OCR「く」
        self.assertEqual(order[1][1:], flow.LEFT_BACK)   # 重试换候选：固定点兜底
        self.assertEqual([s["level"] for s in rec["steps"]],
                         ["left_arrow", "left_arrow", "back", "back"])
        self.assertEqual(rec["attempts"], 2)

    def test_captcha_after_leaving_the_ad_counts_as_closed_and_is_not_backed_away(self):
        state = {"rows": SINGLE_PAGE_ROWS, "act": AD_ACT}
        captcha_rows = [("安全验证", (260, 400, 200, 40)),
                        ("拖动下方滑块完成拼图", (200, 460, 320, 40))]

        def click(x, y):
            state["rows"], state["act"] = captcha_rows, WELFARE_ACT

        client = Mock()
        client.click.side_effect = click
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            with _Patched(_ladder_patches(tmp, lambda *a, **k: state["rows"],
                                          lambda *a, **k: state["act"])):
                out = flow.close_ladder(client, "adb", "dev", "t", budget=ladder)
        self.assertTrue(out.success)
        self.assertEqual(out.level, "left_arrow")
        client.click_key.assert_not_called()         # 绝不 BACK 丢掉结算前置验证

    def test_captcha_while_still_in_the_ad_is_not_a_close(self):
        captcha_rows = [("安全验证", (260, 400, 200, 40))]
        client = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            with _Patched(_ladder_patches(tmp, lambda *a, **k: captcha_rows,
                                          lambda *a, **k: AD_ACT)):
                step = flow._ladder_try(client, "adb", "dev", "left_arrow", 1,
                                        lambda: None, point=(51, 68), source="OCR")
        self.assertFalse(step["closed"])

    def test_uiautomator_dump_parsing_picks_the_top_left_back_control(self):
        xml = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
            "<hierarchy rotation=\"0\">"
            "<node index=\"0\" class=\"android.widget.FrameLayout\" clickable=\"false\""
            " bounds=\"[0,0][1080,1920]\">"
            "<node index=\"0\" class=\"android.widget.LinearLayout\" clickable=\"true\""
            " bounds=\"[0,54][1080,153]\" />"
            "<node index=\"1\" class=\"android.widget.ImageView\" clickable=\"true\""
            " content-desc=\"\" bounds=\"[0,54][150,153]\" />"
            "<node index=\"2\" class=\"android.widget.ImageView\" clickable=\"true\""
            " content-desc=\"关闭\" bounds=\"[130,54][210,153]\" />"
            "<node index=\"3\" class=\"android.webkit.WebView\" clickable=\"true\""
            " bounds=\"[0,153][1080,1920]\" />"
            "</node></hierarchy>")
        nodes = flow.parse_uia_left_close_nodes("UI hierchary dumped to: x\n" + xml)
        self.assertEqual(len(nodes), 1)              # 整行标题栏、×、WebView 都排除
        self.assertEqual(nodes[0]["center"], (50, 69))   # 1080 → 720 坐标换算
        self.assertEqual(flow.parse_uia_left_close_nodes("ERROR: null root node"), [])

    def test_ocr_reads_hiragana_ku_as_the_back_arrow(self):
        self.assertEqual(flow.find_back_button([("く", (36, 48, 30, 40))]),
                         ((51, 68), "く"))


# ------------------------------------------------ ⑤ denied → attempted=false
class DeniedTests(unittest.TestCase):
    def test_denied_ladder_writes_scope_and_attempted_false_and_touches_nothing(self):
        client = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(1, 19):
                (Path(tmp) / f"daily_close_ladder_20261125_{i}.token").write_text("x\n")
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r")
            buf = io.StringIO()
            with _Patched(_ladder_patches(tmp, lambda *a, **k: SINGLE_PAGE_ROWS,
                                          lambda *a, **k: AD_ACT)), redirect_stdout(buf):
                out = flow.close_ladder(client, "adb", "dev", "t", budget=ladder,
                                        x_clicks=2)
            rec = _ledger(tmp)[-1]
        self.assertTrue(out.denied)
        self.assertFalse(rec["attempted"])
        self.assertEqual(rec["budget_scope"], "daily")
        self.assertEqual(rec["status"], "当天额度已耗尽，需人工重置")
        self.assertEqual(rec["x_clicks"], 2)
        self.assertIn("当天额度已耗尽，需人工重置", buf.getvalue())
        client.click.assert_not_called()
        client.click_key.assert_not_called()

    def test_denied_ladder_on_run_scope(self):
        client = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            ladder = flow.RunDailyBudget("close_ladder", directory=tmp, batch=BATCH,
                                         run_id="r", run_limit=1)
            self.assertTrue(ladder.claim())
            with _Patched(_ladder_patches(tmp, lambda *a, **k: SINGLE_PAGE_ROWS,
                                          lambda *a, **k: AD_ACT)):
                flow.close_ladder(client, "adb", "dev", "t", budget=ladder)
            rec = _ledger(tmp)[-1]
        self.assertFalse(rec["attempted"])
        self.assertEqual(rec["budget_scope"], "run")
        client.click.assert_not_called()

    def test_denied_deadpage_restart_records_scope_and_never_restarts(self):
        client = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(1, 9):
                (Path(tmp) / f"daily_deadpage_20261125_{i}.token").write_text("x\n")
            dead = flow.RunDailyBudget("deadpage", directory=tmp, batch=BATCH,
                                       run_id="r")
            with _Patched(_ladder_patches(tmp, lambda *a, **k: SINGLE_PAGE_ROWS,
                                          lambda *a, **k: AD_ACT)), \
                    patch.object(flow, "restart_app") as restart:
                out = flow.bounded_restart(client, "adb", "dev", reason="测试",
                                           tag="t", budget=dead, scope="deadpage")
            rec = _ledger(tmp, "restart.jsonl")[-1]
        self.assertTrue(out.denied)
        restart.assert_not_called()
        self.assertFalse(rec["attempted"])
        self.assertEqual(rec["budget_scope"], "daily")
        self.assertEqual(rec["status"], "当天额度已耗尽，需人工重置")
        self.assertEqual(rec["run_id"], "r")


# ------------------------------------------------- ⑥ 判据与参数
class VerdictAndCliTests(unittest.TestCase):
    def test_pass_still_requires_account_numbers(self):
        self.assertNotEqual(flow.settlement_verdict(settled_text=True, watched_seconds=99.0,
                                                    timing_seen=True, gift_up=False,
                                                    coin_up=False), "PASS")
        self.assertEqual(flow.settlement_verdict(settled_text=False, watched_seconds=0.0,
                                                 timing_seen=False, gift_up=False,
                                                 coin_up=True), "PASS")

    def test_ledger_dir_argument_redirects_tokens_and_ledgers(self):
        main_body = SOURCE.split("def _main()", 1)[1]
        self.assertIn('"--ledger-dir"', main_body)
        self.assertIn('RESTART_LEDGER = ledger_dir / "bounded_restart_ledger.jsonl"', main_body)
        self.assertIn('CLOSE_LADDER_LEDGER = ledger_dir / "close_ladder_ledger.jsonl"', main_body)
        self.assertIn('RunDailyBudget("close_ladder", directory=ledger_dir', main_body)
        self.assertIn('RunDailyBudget("deadpage", directory=ledger_dir', main_body)


if __name__ == "__main__":
    unittest.main()
