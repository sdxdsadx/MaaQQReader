"""2026-11-23 广告死页受控重启兜底回归（用户批准「可以加入，不允许打开」）。

覆盖：
① 正常可退出时不触发重启；
② 死页 X 连点 8 轮 + BACK 都失败后触发 1 次重启；
③ 同一批次第 2 次死页不再重启，判失败退出（EXIT_DEAD_PAGE）；
④ 重启不计礼物、不影响 PASS 判据（PASS 仍只认账户数字增长）；
⑤ 抖音（授权/登录类）页面只识别、绝不点击。
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import mvp_ad_flow as flow  # noqa: E402

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")

DEAD_ROWS = [("再看22秒可得奖励", (100, 800, 400, 40)),
             ("坚持退出", (100, 900, 200, 40))]
WELFARE = [("今日已获赠币174", (10, 100, 200, 30)),
           ("礼物（12/12）", (10, 200, 200, 30))]
DOUYIN_ROWS = [("立即打开抖音", (200, 900, 300, 60)),
               ("抖音登录", (200, 980, 300, 60)),
               ("立即领取", (200, 1080, 300, 60))]
DEAD_ACTIVITY = "com.qq.reader/com.byazt.dv.Stub_Standard_Portrait_Activity"


# --------------------------------------------------------------- ① 正常退出不重启
def test_normal_exit_never_restarts():
    client = Mock()
    hook = Mock(return_value=True)
    with patch.object(flow, "ocr_rows", return_value=WELFARE), \
         patch.object(flow.time, "sleep"):
        assert flow.close_ad(client, "adb", "dev", "t", rounds=2,
                             restart_hook=hook) is True
    hook.assert_not_called()
    client.click_key.assert_not_called()
    client.click.assert_not_called()


def test_normal_exit_without_hook_keeps_old_behaviour():
    client = Mock()
    with patch.object(flow, "ocr_rows", return_value=WELFARE), \
         patch.object(flow.time, "sleep"):
        assert flow.close_ad(client, "adb", "dev", "t", rounds=2) is True


# ------------------------------------------------------- ② 死页 8 轮后重启 1 次
def test_dead_page_after_x_rounds_goes_ladder_then_restarts_once():
    """2026-11-24：8 轮 X 之后先走关页阶梯（左上 < → BACK → HOME），
    阶梯全失败才轮到 dead page 的受控重启。阶梯有独立额度，不烧 deadpage。"""
    client = Mock()
    reasons = []

    def hook(reason):
        reasons.append(reason)
        return True

    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="t", limit=6)
        with patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "home_and_relaunch", return_value=False), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            assert flow.close_ad(client, "adb", "dev", "t", rounds=8,
                                 restart_hook=hook, ladder_budget=ladder) is True
        assert ladder.used() == 1     # 这次死页只花掉 1 次阶梯额度
    assert len(reasons) == 1          # 整轮只重启一次
    # 2026-11-25 契约变更：右上 X 最多 MAX_X_CLICKS(2) 次（原 8 次，X 是素材假按钮）；
    # 阶梯每级同级重试 1 次。click：坚持退出 1 + X 2 + 阶梯①左上 < 2 次 = 5；
    # click_key：阶梯② BACK 2 次 + 阶梯后的兜底 1 次 = 3。
    assert client.click.call_count == 1 + flow.MAX_X_CLICKS + flow.LADDER_TRIES_PER_LEVEL
    assert client.click_key.call_count == flow.LADDER_TRIES_PER_LEVEL + 1


def test_dead_page_hook_refused_returns_false_without_looping_forever():
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
         patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
         patch.object(flow, "home_and_relaunch", return_value=False), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
         patch.object(flow.time, "sleep"):
        assert flow.close_ad(client, "adb", "dev", "t", rounds=8,
                             restart_hook=lambda reason: False) is False


# --------------------------------------------- ③ 同批第 2 次死页：不重启、判失败
def test_restart_budget_allows_exactly_one_per_batch():
    with tempfile.TemporaryDirectory() as tmp:
        budget = flow.RestartBudget(directory=Path(tmp), batch="20261123_dev", limit=1)
        assert budget.claim() is True     # 第 1 次死页：领到额度
        assert budget.used() == 1
        assert budget.claim() is False    # 第 2 次死页：拒绝，不再重启
        assert budget.used() == 1         # 额度没有被「刷新」


def test_budget_token_survives_a_new_process():
    """每次调用都是独立进程，额度必须靠文件而不是内存。"""
    with tempfile.TemporaryDirectory() as tmp:
        # 2026-11-24：deadpage 默认 3 次，这里显式 limit=1 验证「令牌跨进程」
        first = flow.RestartBudget(directory=Path(tmp), batch="20261123_dev",
                                   limit=1)
        assert first.claim() is True
        again = flow.RestartBudget(directory=Path(tmp), batch="20261123_dev",
                                   limit=1)
        assert again.used() == 1
        assert again.claim() is False


def test_second_dead_page_is_denied_and_does_not_restart():
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp:
        budget = flow.RestartBudget(directory=Path(tmp), batch="b", limit=1)
        assert budget.claim() is True
        with patch.object(flow, "restart_app") as restart, \
             patch.object(flow, "goto_welfare", return_value=WELFARE), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow.time, "sleep"), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "RESTART_LEDGER", Path(tmp) / "ledger.jsonl"):
            out = flow.bounded_restart(client, "adb", "dev", reason="死页", budget=budget)
            ledger = [json.loads(line) for line in
                      (Path(tmp) / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    assert out.attempted is False
    assert out.denied is True
    restart.assert_not_called()
    assert ledger[-1]["denied"] is True
    assert ledger[-1]["attempted"] is False


def test_dead_page_exit_code_is_nonzero_only_while_stuck_in_ad():
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "RESTART_LEDGER", Path(tmp) / "ledger.jsonl"), \
             patch.object(flow.subprocess, "run") as stop_run, \
             patch.object(flow.time, "sleep"):
            assert flow._dead_page_exit(client, "adb", "dev", "t", "测试") == flow.EXIT_DEAD_PAGE
        # 2026-11-24：额度用尽必须只 force-stop，不许把 app 留在死页上
        assert stop_run.call_count == 1
        assert "am force-stop com.qq.reader" in " ".join(stop_run.call_args[0][0])
        with patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "ocr_rows", return_value=WELFARE), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "RESTART_LEDGER", Path(tmp) / "ledger.jsonl"), \
             patch.object(flow.subprocess, "run") as stop_run2, \
             patch.object(flow.time, "sleep"):
            assert flow._dead_page_exit(client, "adb", "dev", "t", "测试") is None
        stop_run2.assert_not_called()
    assert flow.EXIT_DEAD_PAGE not in (0, 21)


# --------------------------------- ④ 重启不计礼物、不影响 PASS 判据（不放松）
def test_restart_records_evidence_but_never_counts_as_grant():
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp:
        budget = flow.RestartBudget(directory=Path(tmp), batch="b", limit=1)
        with patch.object(flow, "restart_app") as restart, \
             patch.object(flow, "goto_welfare", return_value=WELFARE), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow.time, "sleep"), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "RESTART_LEDGER", Path(tmp) / "ledger.jsonl"):
            out = flow.bounded_restart(client, "adb", "dev", reason="死页", budget=budget)
            record = json.loads((Path(tmp) / "ledger.jsonl")
                                .read_text(encoding="utf-8").strip())
    assert restart.call_count == 1
    assert out.attempted is True
    assert out.recovered is True          # 只表示「回到福利页」，不是结算
    assert record["counted_as_grant"] is False
    assert record["verdict_effect"] == "none"
    assert record["reason"] == "死页"
    assert record["before_shot"] and record["after_shot"]
    assert record["activity_before"] == DEAD_ACTIVITY


def test_restart_never_touches_the_pass_criterion():
    # 重启分支里不许出现 granted 赋值；PASS 仍只认账户数字增长。
    body = SOURCE.split("def bounded_restart(", 1)[1].split("\ndef ", 1)[0]
    assert "granted" not in body
    assert flow.settlement_verdict(settled_text=True, watched_seconds=35.0,
                                   timing_seen=True, gift_up=False,
                                   coin_up=False) != "PASS"
    assert flow.settlement_verdict(settled_text=False, watched_seconds=0.0,
                                   timing_seen=False, gift_up=False,
                                   coin_up=False) == "FAIL"
    assert flow.settlement_verdict(settled_text=False, watched_seconds=0.0,
                                   timing_seen=False, gift_up=True,
                                   coin_up=False) == "PASS"


# ------------------------------------------------ ⑤ 抖音授权页只识别、绝不点击
def test_douyin_login_page_is_recognised():
    assert flow.third_party_login_required(DOUYIN_ROWS) in ("打开抖音", "抖音登录")
    assert flow.third_party_login_required(WELFARE) == ""


def test_douyin_login_page_is_never_treated_as_a_creative_button():
    # 「立即领取」在创意词表里，但抖音授权页必须整体拒点。
    assert "立即领取" in flow.K_CREATIVE
    assert flow.find_creative(DOUYIN_ROWS) == (None, None)


def test_browse_loop_checks_login_page_before_looking_for_creative():
    body = SOURCE.split('for rnd in range(1, (args.rounds', 1)[1]
    assert body.index("third_party_login_required(rows)") < body.index("find_creative(rows)")


def test_third_party_login_page_goes_to_restart_path_not_click():
    body = SOURCE.split('for rnd in range(1, (args.rounds', 1)[1]
    guard = body.split("login_marker = third_party_login_required(rows)", 1)[1]
    head = guard.split("watch.note_timing(rows)", 1)[0]
    assert "bounded_restart(" in head          # 走重启兜底
    assert "client.click(" not in head         # 页面上什么都不点


# ------------------------------------------------------------------ 批次标识
def test_batch_key_is_per_day_and_device():
    a = flow.default_batch_key("127.0.0.1:16384")
    b = flow.default_batch_key("127.0.0.1:16384")
    c = flow.default_batch_key("127.0.0.1:16416")
    assert a == b
    assert a != c
    assert ":" not in a

# --------------------------- ⑤b 06:00 批次（mvp_daily）遇死页 exit 23 立即停轮
def test_daily_orchestrator_stops_on_dead_page_exit_23():
    from types import SimpleNamespace

    import mvp_daily as daily

    reply = SimpleNamespace(returncode=flow.EXIT_DEAD_PAGE,
                            stdout="VERDICT: FAIL 广告页退不出".encode("utf-8"), stderr=b"")
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(daily, "LOG_DIR", Path(tmp)), \
         patch.object(daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
         patch.object(daily, "_gift_count", return_value=None), \
         patch.object(daily.subprocess, "run", return_value=reply) as run:
        result = daily.step_ads("python", 12, full=True)
        daily_log = (Path(tmp) / "mvp_daily.txt").read_text(encoding="utf-8")
    assert run.call_count == 1              # 不再空转到 36 次
    assert result["ok"] is False
    assert result["rc"] == flow.EXIT_DEAD_PAGE
    assert "exit=23" in daily_log
    assert "不再重试" in daily_log
