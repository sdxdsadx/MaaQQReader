"""2026-11-24b：广告「单页浏览型」素材 + 关页阶梯 的回归。

实机背景（\u5b9e\u4f8b 4，12:24–12:33，连跑 4 次全 0 收益）：
  落地页只有「查看内容，获取奖励」「浏览广告8秒 可获得奖励」，十几秒后变成
  「已浏览页面15秒，可获得奖励」，但页面计数 ◆0、赠币 110→110 不动；
  旧逻辑只认视频二次计时 → 等 40s 白等 → 8 轮点右上 X（创意里画的假按钮）
  全落空 → 烧掉一个 deadpage 重启额度仍然 0 收益。

覆盖：
  ① 单页浏览型识别（含不该误判的视频页）；
  ② 单页分支：轮询结算信号（文案 / ◆N>0）、自行关闭、到点未结算**不是死页**；
  ③ 单页分支与关页阶梯**一个按钮都不点微信**（不拉起微信、不登录第三方）；
  ④ 关页阶梯三级（左上 < → BACK → HOME+am start）各自能关掉页面，全失败才死页；
  ⑤ 阶梯额度整批 6 次、与 deadpage 的 3 个令牌**完全分账**；
  ⑥ 阶梯/refork 不写礼物账，PASS 判据仍只认账户数字增长；
  ⑦ mvp_daily 用页面实时礼物数，读不到不再默认 12。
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
DAILY_SOURCE = (ROOT / "scripts" / "mvp_daily.py").read_text(encoding="utf-8")

BATCH = "20261124_127-0-0-1-16512"


@pytest.fixture(autouse=True)
def _no_captcha_settle_window(monkeypatch):
    """本文件只验关页阶梯与额度分账：关页后的 30s 安全验证窗口由
    tests/test_ad_captcha_settle_1124d.py 专门覆盖，这里跳过（免得拖慢、吃掉 OCR 序列）。"""
    monkeypatch.setattr(flow, "wait_captcha_after_close", lambda *a, **k: (False, []))

# 实机 OCR（12:32 那一帧，顺序照搬）
SINGLE_PAGE_ROWS = [
    ("12:32", (600, 20, 80, 30)),
    ("<", (30, 45, 40, 30)),
    ("X", (660, 45, 40, 30)),
    ("查看内容，获取奖励", (200, 700, 320, 40)),
    ("点击允许打开微信", (200, 760, 320, 40)),
    ("浏览广告8秒 可获得奖励", (150, 900, 420, 40)),
    ("◆0", (330, 1000, 60, 30)),
]
SINGLE_PAGE_REWARD_ROWS = SINGLE_PAGE_ROWS[:5] + [
    ("已获得奖励", (150, 900, 420, 40)),
    ("◆1", (330, 1000, 60, 30)),
]
WELFARE = [("今日已获赠币110", (10, 100, 200, 30)),
           ("礼物（2/12）", (10, 200, 200, 30))]
DEAD_ROWS = [("再看22秒可得奖励", (100, 800, 400, 40)),
             ("坚持退出", (100, 900, 200, 40))]
DEAD_ACTIVITY = "com.qq.reader/com.byazt.dv.Stub_Standard_Portrait_Activity"


def _seq(*rows_list):
    """按顺序吐 OCR 行，用完一直给最后一份。"""
    box = {"i": 0}

    def reader(*_a, **_k):
        i = min(box["i"], len(rows_list) - 1)
        box["i"] += 1
        return rows_list[i]
    return reader


def _clock(step=3.0):
    """假时钟：每次读 time() 前进 step 秒，sleep 也推进。"""
    box = {"t": 0.0}

    def now():
        box["t"] += step
        return box["t"]

    def sleep(s):
        box["t"] += float(s)

    return now, sleep


# ---------------------------------------------------------------- ① 识别
def test_single_page_ad_is_recognised_from_real_ocr():
    assert flow.single_page_ad(SINGLE_PAGE_ROWS) == "查看内容，获取奖励"
    # 只有计时行也能认出来（创意文案可能被 OCR 拆开）
    assert flow.single_page_ad([("浏览广告8秒 可获得奖励", (0, 900, 400, 40))])
    assert flow.single_page_ad([("已浏览页面15秒，可获得奖励", (0, 900, 400, 40))])


def test_normal_video_page_is_not_single_page():
    video = [("广告", (10, 40, 60, 30)), ("继续浏览 15 秒可获得奖励", (100, 1100, 400, 40))]
    assert flow.single_page_ad(video) == ""
    assert flow.single_page_ad(WELFARE) == ""


# ------------------------------------------------- ② 轮询结算 / 未结算 ≠ 死页
def test_single_page_settled_by_reward_text_and_counter():
    ok, why = flow.single_page_settled(SINGLE_PAGE_REWARD_ROWS)
    assert ok and why.startswith("settle_text:")
    ok2, why2 = flow.single_page_settled([("◆3", (330, 1000, 60, 30))])
    assert ok2 and why2 == "counter:3"
    ok3, _ = flow.single_page_settled(SINGLE_PAGE_ROWS)      # ◆0 不算
    assert ok3 is False


def test_watch_single_page_settles_on_reward_text():
    now, sleep = _clock()
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", side_effect=_seq(SINGLE_PAGE_ROWS,
                                                          SINGLE_PAGE_REWARD_ROWS)), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        out = flow.watch_single_page(client, limit=25.0, gap=2.5, tag="t")
    assert out.seen and out.settled
    assert out.settle_reason.startswith("settle_text:")
    client.click.assert_not_called()
    client.click_key.assert_not_called()


def test_watch_single_page_auto_close_marks_left_page():
    now, sleep = _clock()
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", side_effect=_seq(SINGLE_PAGE_ROWS, WELFARE)), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        out = flow.watch_single_page(client, limit=25.0, gap=2.5, tag="t")
    assert out.left_page is True
    assert out.settled is False          # 没结算文案 = 没拿到，账户数字另行复核
    client.click.assert_not_called()


def test_watch_single_page_unsettled_is_not_a_dead_page():
    now, sleep = _clock()
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", return_value=SINGLE_PAGE_ROWS), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        out = flow.watch_single_page(client, limit=25.0, gap=2.5, tag="t")
    assert out.seen is True
    assert out.settled is False
    assert out.left_page is False
    assert out.polls >= 1
    # 关键：这条路径不碰 deadpage 任何东西 —— 它压根不调 close_ad / bounded_restart
    assert "bounded_restart(" not in SOURCE.split("def watch_single_page(", 1)[1].split("\ndef ", 1)[0]


# --------------------------------------------- ③ 绝不点「允许打开微信」
def test_wechat_open_button_is_never_a_creative_button():
    rows = [("点击允许打开微信", (200, 1000, 320, 60))]
    assert flow.find_creative(rows) == (None, None)
    # 真实那一帧里，兜底创意池也不许挑到「◆0」这种计数
    point, label = flow.find_creative(SINGLE_PAGE_ROWS)
    assert "微信" not in (label or "")
    assert "◆" not in (label or "")


def test_watch_single_page_records_wechat_button_but_never_taps_it():
    now, sleep = _clock()
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", return_value=SINGLE_PAGE_ROWS), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        out = flow.watch_single_page(client, limit=6.0, gap=2.5, tag="t")
    assert out.wechat_button_seen is True
    client.click.assert_not_called()
    client.click_key.assert_not_called()


# ------------------------------------------------------------- ④ 关页阶梯
def _ladder_case(close_at):
    """跑一次「X 点不动 → 阶梯 → 是否重启」并返回 (ok, ladder, dead, hook, client, tmp_ledger)."""
    raise AssertionError("unused")


def test_ladder_left_arrow_closes_without_touching_deadpage():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        dead = flow.RestartBudget(directory=Path(tmp), batch="b", scope="deadpage")
        hook = Mock(return_value=True)
        state = {"rows": DEAD_ROWS}

        def click(x, y):
            if (x, y) == flow.LEFT_BACK:
                state["rows"] = WELFARE

        client = Mock()
        client.click.side_effect = click
        with patch.object(flow, "ocr_rows", side_effect=lambda *a, **k: state["rows"]), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "home_and_relaunch", return_value=False), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            ok = flow.close_ad(client, "adb", "dev", "t", rounds=1,
                               restart_hook=hook, ladder_budget=ladder)
        ledger = [json.loads(line) for line in
                  (Path(tmp) / "ladder.jsonl").read_text(encoding="utf-8").splitlines()]
        ladder_used, dead_used = ladder.used(), dead.used()
    assert ok is True
    hook.assert_not_called()
    assert dead_used == 0            # deadpage 令牌一个没动
    assert ladder_used == 1
    assert ledger[-1]["level"] == "left_arrow"
    assert ledger[-1]["success"] is True
    assert ledger[-1]["counted_as_grant"] is False
    assert ledger[-1]["deadpage_tokens_touched"] is False


def test_ladder_left_arrow_retries_the_fixed_corner_when_ocr_point_fails():
    """实机 13:19：OCR 给的 `<` 框中心点了没反应，固定点 (30,53) 才有效。"""
    ocr_rows_frame = [("<", (36, 48, 30, 40)),           # 框中心 = (51, 68)
                      ("X", (660, 45, 40, 30)),
                      ("已浏览页面15秒，可获得奖励", (150, 900, 420, 40))]
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        state = {"rows": ocr_rows_frame}
        clicked = []

        def click(x, y):
            clicked.append((x, y))
            if (x, y) == flow.LEFT_BACK:
                state["rows"] = WELFARE

        client = Mock()
        client.click.side_effect = click
        with patch.object(flow, "ocr_rows", side_effect=lambda *a, **k: state["rows"]), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "home_and_relaunch", return_value=False), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            ok = flow.close_ad(client, "adb", "dev", "t", rounds=1,
                               restart_hook=Mock(return_value=False),
                               ladder_budget=ladder)
            used = ladder.used()
    assert ok is True
    assert flow.find_back_button(ocr_rows_frame)[0] == (51, 68)   # OCR 框中心
    assert flow.LEFT_BACK == (30, 53)                             # 用处：固定实战点
    assert clicked[-1] == flow.LEFT_BACK       # 同级重试换到固定实战点，关掉
    # 2026-11-25 契约变更（每次点击前重新 OCR 定位，不再固定点优先）：先点新定位的
    # OCR 点，没退出再在同一级换固定点重试一次。
    assert clicked[-2:] == [(51, 68), flow.LEFT_BACK]   # 前面那次是 rounds=1 的右上 X
    assert used == 1


def test_ladder_back_steps_in_when_left_arrow_fails():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        state = {"rows": DEAD_ROWS}

        def click_key(key):
            state["rows"] = WELFARE

        client = Mock()
        client.click_key.side_effect = click_key
        with patch.object(flow, "ocr_rows", side_effect=lambda *a, **k: state["rows"]), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "home_and_relaunch", return_value=False), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            ok = flow.close_ad(client, "adb", "dev", "t", rounds=1,
                               restart_hook=Mock(return_value=True),
                               ladder_budget=ladder)
        ledger = [json.loads(line) for line in
                  (Path(tmp) / "ladder.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ok is True
    assert ledger[-1]["level"] == "back"


def test_ladder_home_relaunch_steps_in_when_back_fails():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        client = Mock()
        with patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "home_and_relaunch", return_value=True), \
             patch.object(flow, "goto_welfare", return_value=WELFARE), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            ok = flow.close_ad(client, "adb", "dev", "t", rounds=1,
                               restart_hook=Mock(return_value=False),
                               ladder_budget=ladder)
        ledger = [json.loads(line) for line in
                  (Path(tmp) / "ladder.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ok is True
    assert ledger[-1]["level"] == "home_restart"


def test_ladder_all_levels_fail_then_dead_page_restart():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        hook = Mock(return_value=True)
        client = Mock()
        with patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow, "home_and_relaunch", return_value=False), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            ok = flow.close_ad(client, "adb", "dev", "t", rounds=2,
                               restart_hook=hook, ladder_budget=ladder)
        ledger = [json.loads(line) for line in
                  (Path(tmp) / "ladder.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ok is True
    assert hook.call_count == 1
    assert ledger[-1]["level"] == "none"
    assert ledger[-1]["success"] is False
    assert ledger[-1]["attempts"] == 3      # 三级都试过


# --------------------- ④b 阶梯③ 真能拉回前台 / 不在本包不烧额度（2026-11-24 12:57）
def test_home_and_relaunch_falls_back_to_launcher_intent():
    """am start 拉不回前台时，用 launcher intent 兜底；仍然不 force-stop。"""
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return Mock(returncode=0)

    # 两次 activity() 读取：am start 后仍是桌面 → 走兜底；兜底后回到 QQ阅读
    seq = iter(["mCurrentFocus=app.lawnchair/.Launcher",
                "mCurrentFocus=com.qq.reader/.activity.MainFlutterActivity"])
    with patch.object(flow.subprocess, "run", side_effect=fake_run), \
         patch.object(flow, "activity", side_effect=lambda *a, **k: next(seq)), \
         patch.object(flow.time, "sleep"):
        assert flow.home_and_relaunch("adb", "dev") is True
    flat = " ".join(" ".join(c) for c in calls)
    assert "am start -n com.qq.reader/com.qq.reader.activity.MainFlutterActivity" in flat
    assert "monkey -p com.qq.reader" in flat
    assert "force-stop" not in flat          # 只热启 Activity，绝不 force-stop


def test_ladder_is_skipped_and_costs_nothing_when_app_is_not_foreground():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        client = Mock()
        with patch.object(flow, "activity",
                          return_value="mCurrentFocus=app.lawnchair/.Launcher"), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            out = flow.close_ladder(client, "adb", "dev", "t", budget=ladder,
                                    reason="测试")
        ledger = [json.loads(line) for line in
                  (Path(tmp) / "ladder.jsonl").read_text(encoding="utf-8").splitlines()]
        used = ladder.used()
    assert out.success is False
    assert out.level == "skipped_not_foreground"
    assert used == 0                        # 一个额度都没领
    assert ledger[-1]["denied"] is False
    client.click.assert_not_called()
    client.click_key.assert_not_called()


def test_close_ad_gives_up_instead_of_hammering_back_on_the_launcher():
    """人已经在桌面：拉回一次前台，拉不回来立刻返回，不空按 BACK、不烧阶梯。"""
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b")
        client = Mock()
        with patch.object(flow, "activity",
                          return_value="mCurrentFocus=app.lawnchair/.Launcher"), \
             patch.object(flow, "ocr_rows", return_value=DEAD_ROWS), \
             patch.object(flow, "bring_pkg_to_front", return_value=False), \
             patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow.time, "sleep"):
            ok = flow.close_ad(client, "adb", "dev", "t", rounds=8,
                               restart_hook=Mock(return_value=True),
                               ladder_budget=ladder)
        used = ladder.used()
    assert ok is False
    assert client.click_key.call_count == 0     # 不再 8 次空按 BACK
    assert client.click.call_count == 0
    assert used == 0


# --------------------------------------- ⑤ 阶梯额度 6 次 / 与 deadpage 分账
def test_ladder_budget_is_six_per_batch_and_separate_from_deadpage():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch=BATCH)
        dead = flow.RestartBudget(directory=Path(tmp), batch=BATCH, scope="deadpage")
        assert ladder.limit == 6
        assert dead.limit == 3
        claims = [ladder.claim() for _ in range(7)]
        assert claims == [True] * 6 + [False]
        assert ladder.used() == 6
        assert dead.used() == 0                  # 一次都没被吃
        assert dead.claim() is True
        names = sorted(p.name for p in Path(tmp).iterdir())
        assert f"close_ladder_{BATCH}_6.token" in names
        assert f"bounded_restart_{BATCH}_deadpage_1.token" in names


def test_deadpage_claims_do_not_consume_the_ladder():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch=BATCH)
        dead = flow.RestartBudget(directory=Path(tmp), batch=BATCH, scope="deadpage")
        assert [dead.claim() for _ in range(3)] == [True, True, True]
        assert ladder.used() == 0
        assert ladder.claim() is True


def test_ladder_denied_when_budget_exhausted_touches_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        ladder = flow.CloseLadderBudget(directory=Path(tmp), batch="b", limit=1)
        assert ladder.claim() is True
        client = Mock()
        with patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "CLOSE_LADDER_LEDGER", Path(tmp) / "ladder.jsonl"), \
             patch.object(flow, "activity", return_value=DEAD_ACTIVITY), \
             patch.object(flow.time, "sleep"):
            out = flow.close_ladder(client, "adb", "dev", "t", budget=ladder,
                                    reason="测试")
    assert out.denied is True
    assert out.success is False
    client.click.assert_not_called()
    client.click_key.assert_not_called()


# ------------------------------------------------- ⑥ PASS 判据不放松
def test_settlement_verdict_still_only_counts_account_numbers():
    assert flow.settlement_verdict(settled_text=True, watched_seconds=99.0,
                                   timing_seen=True, gift_up=False,
                                   coin_up=False) != "PASS"
    assert flow.settlement_verdict(settled_text=False, watched_seconds=0.0,
                                   timing_seen=False, gift_up=True,
                                   coin_up=False) == "PASS"
    for fn in ("close_ladder(", "watch_single_page("):
        body = SOURCE.split("def " + fn, 1)[1].split("\ndef ", 1)[0]
        assert "settlement_verdict(" not in body


def test_single_page_branch_runs_before_the_video_wait():
    body = SOURCE.split('for rnd in range(1, (args.rounds', 1)[1]
    assert body.index("single_page_ad(rows2)") < body.index("计时未启动 → 先等视频自然播完")


def test_single_page_strong_marker_beats_the_timing_gate():
    """实机 12:50：「浏览广告9秒可获得奖励」命中 K_TIMING，单页分支必须仍能进。"""
    assert flow.timing_started([("浏览广告9秒可获得奖励", (0, 900, 400, 40))]) is True
    assert flow.single_page_strong("查看内容，获取奖励") is True
    assert flow.single_page_strong("已浏览页面15秒") is True
    assert flow.single_page_strong("浏览广告9秒") is False   # 单凭它不算独占
    body = SOURCE.split('for rnd in range(1, (args.rounds', 1)[1]
    assert body.index("single_page_ad(rows2)") < body.index("补点底部按钮")
    assert "single_page_strong(sp_marker)" in body


# --------------------------------------------- ⑦ mvp_daily 用页面实时礼物数
def test_daily_step_ads_reads_live_gift_count():
    from types import SimpleNamespace

    import mvp_daily as daily

    reply = SimpleNamespace(returncode=flow.EXIT_DEAD_PAGE,
                            stdout="".encode("utf-8"), stderr=b"")
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(daily, "LOG_DIR", Path(tmp)), \
         patch.object(daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
         patch.object(daily, "live_gift_count", return_value=(2, 12)), \
         patch.object(daily.subprocess, "run", return_value=reply):
        daily.step_ads("python", 12, full=True, client=Mock())
        day = (Path(tmp) / "mvp_daily.txt").read_text(encoding="utf-8")
    assert "起始礼物=(2, 12)" in day
    assert "刷满上限（2/12）" in day          # 页面实数 2/12，不是 0/12


def test_daily_step_ads_never_defaults_to_twelve():
    from types import SimpleNamespace

    import mvp_daily as daily

    reply = SimpleNamespace(returncode=flow.EXIT_DEAD_PAGE,
                            stdout="".encode("utf-8"), stderr=b"")
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(daily, "LOG_DIR", Path(tmp)), \
         patch.object(daily, "LOG_FILE", Path(tmp) / "mvp_daily.txt"), \
         patch.object(daily, "live_gift_count", return_value=None), \
         patch.object(daily.subprocess, "run", return_value=reply):
        daily.step_ads("python", 1, client=Mock())
        day = (Path(tmp) / "mvp_daily.txt").read_text(encoding="utf-8")
    assert "不再默认 12/0" in day
    assert "起始礼物=None" in day


def test_daily_source_no_longer_hardcodes_twelve():
    assert "cur[1] if cur else 12" not in DAILY_SOURCE
    assert "_gift_count(client=client)" in DAILY_SOURCE
    assert "config_path=args.config, client=client" in DAILY_SOURCE


# ------------- ⑧ 2026-11-24b 补丁 5：退出确认弹窗 / 阶梯③假绿 / 下滑浏览型
LIVE_ROWS = [
    ("广告", (10, 40, 60, 30)),
    ("直播中", (70, 40, 70, 30)),
    ("X", (660, 45, 40, 30)),
    ("需要下滑浏览更多才能领取奖励哦", (100, 700, 520, 40)),
    ("进入直播间", (200, 1050, 300, 40)),
    ("24秒", (600, 1050, 80, 40)),
]
EXIT_DIALOG_ROWS = [
    ("再看24秒可得奖励", (100, 800, 400, 40)),
    ("继续观看", (60, 900, 200, 40)),
    ("坚持退出", (420, 900, 200, 40)),
]


def test_exit_dialog_button_keeps_text_only_semantics():
    # 实机 13:08：弹窗只有「继续观看 / 坚持退出」，**没有**退出文案。
    # exit_dialog_button 的语义保持原样（只认退出文案），按钮兜底由 close_ad 负责
    # （见 test_close_ad_taps_the_exit_confirm_instead_of_hammering_x）。
    assert flow.exit_dialog_button(EXIT_DIALOG_ROWS) is None
    assert flow.exit_dialog_button(LIVE_ROWS) is None


def test_close_ad_taps_the_exit_confirm_instead_of_hammering_x():
    client = Mock()
    with patch.object(flow, "ocr_rows", side_effect=_seq(EXIT_DIALOG_ROWS, WELFARE)), \
         patch.object(flow.time, "sleep", lambda s: None), \
         patch.object(flow, "activity", lambda *a, **k: DEAD_ACTIVITY):
        ok = flow.close_ad(client, "adb", "dev", tag="t", rounds=3, ladder_budget=None)
    assert ok is True
    client.click.assert_called_once_with(520, 920)


def test_home_and_relaunch_does_not_fake_success_on_in_app_ad_activity():
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(" ".join(argv))
        return Mock(returncode=0, stdout="", stderr="")

    ad_act = "mCurrentFocus=Window{1 u0 " + DEAD_ACTIVITY + "}"
    with patch.object(flow.subprocess, "run", side_effect=fake_run), \
         patch.object(flow, "activity", lambda *a, **k: ad_act), \
         patch.object(flow.time, "sleep", lambda s: None):
        assert flow.home_and_relaunch("adb", "dev") is False
    # 仍要用 CLEAR_TASK 试一级（不 force-stop）
    assert any("0x10008000" in c for c in calls)


def test_home_and_relaunch_accepts_the_main_activity():
    main_act = "mCurrentFocus=Window{1 u0 com.qq.reader/com.qq.reader.activity.MainFlutterActivity}"
    with patch.object(flow.subprocess, "run", return_value=Mock(returncode=0)), \
         patch.object(flow, "activity", lambda *a, **k: main_act), \
         patch.object(flow.time, "sleep", lambda s: None):
        assert flow.home_and_relaunch("adb", "dev") is True


def test_needs_swipe_detects_the_live_room_ad():
    assert flow.needs_swipe(LIVE_ROWS) is True
    assert flow.needs_swipe(SINGLE_PAGE_ROWS) is False
    assert flow.needs_swipe(WELFARE) is False


def test_watch_swipe_ad_settles_without_tapping_anything():
    client = Mock()
    reward = LIVE_ROWS + [("已获得奖励", (150, 900, 420, 40))]
    now, sleep = _clock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", side_effect=_seq(LIVE_ROWS, reward)), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        out = flow.watch_swipe_ad(client, "", "dev", tag="t")
    assert out.settled and out.settle_reason.startswith("settle_text:")
    client.click.assert_not_called()
    client.click_key.assert_not_called()


def test_watch_swipe_ad_unsettled_is_not_a_dead_page():
    client = Mock()
    now, sleep = _clock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "ocr_rows", side_effect=_seq(LIVE_ROWS)), \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        out = flow.watch_swipe_ad(client, "", "dev", tag="t", limit=9.0)
    assert out.settled is False and out.left_page is False
    client.click.assert_not_called()


def test_swipe_branch_runs_before_the_plain_video_wait():
    assert SOURCE.index("if needs_swipe(rows2):") < SOURCE.index(
        "计时未启动 → 先等视频自然播完")
