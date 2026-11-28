"""2026-11-24 受控重启额度「按用途分账」+ 死页额度用尽只 stop 的回归。

根因（AUTO-MAS 已核实，2026-11-24 实机）：
  10:01:33 启动前清残留吃掉了当天唯一的 1 次重启额度 → 10:03:52 真正撞上
  Stub_Standard_Portrait_Activity 死页时被判 denied → app 被留在死页上 →
  之后每轮都读不出福利页基线（10:30:51 exit=5 BASELINE_UNREADABLE），
  一天连续失败。

覆盖：
  ① residue 认领 1 次后，deadpage 仍可认领 3 次；② deadpage 第 4 次被拒；
  ③ 今日旧的无 scope 令牌只挡 residue、不挡 deadpage；
  ④ 拒绝路径只调 force-stop，不启动 / 不回福利页 / 不点广告；
  ⑤ 重启与 stop 都不写礼物账，settlement_verdict 仍只认数字增长；
  ⑥ mvp_daily 第一轮就带 --bounded-restart。
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import mvp_ad_flow as flow  # noqa: E402

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")
DAILY_SOURCE = (ROOT / "scripts" / "mvp_daily.py").read_text(encoding="utf-8")

BATCH = "20261124_127-0-0-1-16512"
DEAD_ROWS = [("再看22秒可得奖励", (100, 800, 400, 40)),
             ("坚持退出", (100, 900, 200, 40))]
WELFARE = [("今日已获赠币174", (10, 100, 200, 30)),
           ("礼物（12/12）", (10, 200, 200, 30))]
DEAD_ACTIVITY = "com.qq.reader/com.byazt.dv.Stub_Standard_Portrait_Activity"


# ------------------------------------------------- ① residue 不消耗 deadpage 额度
def test_residue_claim_does_not_consume_deadpage_budget():
    with tempfile.TemporaryDirectory() as tmp:
        res = flow.RestartBudget(directory=Path(tmp), batch=BATCH, scope="residue")
        dead = flow.RestartBudget(directory=Path(tmp), batch=BATCH, scope="deadpage")
        assert res.limit == 1
        assert dead.limit == 3
        assert res.claim() is True                  # 启动前清残留用掉唯一 1 次
        assert res.claim() is False
        assert res.used() == 1
        assert dead.used() == 0                     # 完全没被吃
        assert dead.claim() is True                 # 死页仍可认领
        assert dead.claim() is True
        assert dead.claim() is True
        names = sorted(p.name for p in Path(tmp).iterdir())
        assert f"bounded_restart_{BATCH}_residue_1.token" in names
        assert f"bounded_restart_{BATCH}_deadpage_3.token" in names


# ------------------------------------------------------ ② deadpage 第 4 次被拒
def test_deadpage_budget_is_denied_on_the_fourth_claim():
    with tempfile.TemporaryDirectory() as tmp:
        budget = flow.RestartBudget(directory=Path(tmp), batch=BATCH,
                                    scope="deadpage")
        claims = [budget.claim() for _ in range(4)]
        assert claims == [True, True, True, False]
        assert budget.used() == 3


# ------------------------------------- ③ 旧的无 scope 令牌只挡 residue
def test_legacy_unscoped_token_blocks_only_residue():
    with tempfile.TemporaryDirectory() as tmp:
        legacy = Path(tmp) / f"bounded_restart_{BATCH}_1.token"
        legacy.write_text("2026-11-24 10:01:33\n", encoding="utf-8")
        res = flow.RestartBudget(directory=Path(tmp), batch=BATCH, scope="residue")
        dead = flow.RestartBudget(directory=Path(tmp), batch=BATCH, scope="deadpage")
        assert res.used() == 1
        assert res.claim() is False                 # 旧令牌把启动清理挡掉
        assert dead.claim() is True                 # 但绝不挡死页额度
        assert dead.claim() is True
        assert dead.claim() is True
        assert dead.claim() is False
        assert legacy.exists()                      # 不删除用户文件


# ------------------------------- ④ 额度用尽：只 force-stop，不启动、不回福利页
def test_denied_dead_page_stops_app_without_launching_it():
    client = Mock()
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return Mock(returncode=0)

    with tempfile.TemporaryDirectory() as tmp:
        ledger = Path(tmp) / "ledger.jsonl"
        with patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
             patch.object(flow.subprocess, "run", side_effect=fake_run), \
             patch.object(flow, "goto_welfare") as welfare, \
             patch.object(flow, "restart_app") as restart, \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "RESTART_LEDGER", ledger), \
             patch.object(flow.time, "sleep"):
            code = flow._dead_page_exit(client, "adb", "dev", "t",
                                        "步骤7后仍在广告页")
        record = json.loads(ledger.read_text(encoding="utf-8").strip())

    assert code == flow.EXIT_DEAD_PAGE
    assert len(calls) == 1                          # 只发了一条 adb 命令
    flat = " ".join(" ".join(c) for c in calls)
    assert "am force-stop com.qq.reader" in flat
    assert "monkey" not in flat                     # 只停不启
    welfare.assert_not_called()                     # 不回福利页
    restart.assert_not_called()                     # 不走完整重启
    client.click.assert_not_called()                # 一个按钮都不点
    client.click_key.assert_not_called()
    assert record["attempted"] is False
    assert record["denied"] is True
    assert record["app_stopped"] is True
    assert record["scope"] == "deadpage"
    assert record["counted_as_grant"] is False
    assert record["verdict_effect"] == "none"


def test_dead_page_exit_does_nothing_when_already_out_of_the_ad():
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "activity",
                          return_value="com.qq.reader/.MainFlutterActivity"), \
             patch.object(flow.subprocess, "run") as run, \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "RESTART_LEDGER", Path(tmp) / "ledger.jsonl"), \
             patch.object(flow.time, "sleep"):
            assert flow._dead_page_exit(client, "adb", "dev", "t", "x") is None
    run.assert_not_called()


# ------------------------- ⑤ 重启/stop 不写礼物账，判定仍只认数字增长
def test_restart_and_stop_never_touch_gift_or_verdict():
    for fn in ("bounded_restart(", "stop_app_only("):
        body = SOURCE.split("def " + fn, 1)[1].split("\ndef ", 1)[0]
        assert "granted" not in body
        assert "gift" not in body
        assert "settlement_verdict(" not in body
    assert flow.settlement_verdict(settled_text=True, watched_seconds=35.0,
                                   timing_seen=True, gift_up=False,
                                   coin_up=False) == "PARTIAL"
    assert flow.settlement_verdict(settled_text=True, watched_seconds=35.0,
                                   timing_seen=True, gift_up=True,
                                   coin_up=False) == "PASS"
    assert flow.settlement_verdict(settled_text=True, watched_seconds=5.0,
                                   timing_seen=False, gift_up=False,
                                   coin_up=False) == "FAIL"


# -------------------------- ⑥ 06:00 批次第一轮就带 --bounded-restart
def test_daily_step_ads_passes_bounded_restart_from_the_first_round():
    from types import SimpleNamespace

    import mvp_daily as daily

    reply = SimpleNamespace(returncode=0,
                            stdout="礼物增加=True\n礼物：(1,12)\n".encode("utf-8"),
                            stderr=b"")
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(daily, "LOG_DIR", Path(tmp)), \
         patch.object(daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
         patch.object(daily, "_gift_count", return_value=(0, 12)), \
         patch.object(daily.subprocess, "run", return_value=reply) as run:
        result = daily.step_ads("python", 1)
    assert run.call_count == 1
    first_argv = run.call_args_list[0][0][0]
    assert "--bounded-restart" in first_argv
    assert result["ok"] is True
    assert "bounded = True" in DAILY_SOURCE


def test_daily_bounded_flag_is_not_gated_on_dry_streak():
    assert "bounded = dry >= 2 and restarts_used == 0" not in DAILY_SOURCE