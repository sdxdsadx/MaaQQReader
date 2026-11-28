"""2026-11-23 广告段早退回归：广告创意自带结算文案，不得据此结束浏览。

背景（GameFlow run 1574，实例 4 实测）：
- 第 1 次：点「立即观看」7 秒后就判「已出现结算文案 → 结束浏览」，计费没跑完，
  礼物 (0,12)→(0,12)、赠币 50→50。
- 第 3 次停下来的那条广告：左上角角标与底部面板都写着「恭喜已获得奖励」，
  中间是创意「超值优惠 / 好物惊喜购 / 惊喜福利送不停」——创意文案本身就
  原样包含结算句。
- 第 2 次画面是「恭喜发财大吉大利」。

因此：结算文案只能当候选信号；必须累计浏览满计费窗口（≥30 秒）且有二次
计时证据（继续浏览 N 秒 / 剩余 N）才允许离开浏览，是否到账只看回福利页后
礼物/赠币的真实增长。
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import mvp_ad_flow as flow

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")


# 2026-11-23 实机停在的广告页（左上角角标 + 底部面板 + 创意区）。
CREATIVE_GRANTED_ROWS = [
    ("恭喜已获得奖励", (12, 40, 180, 34)),
    ("超值优惠", (120, 420, 200, 40)),
    ("好物惊喜购", (120, 470, 220, 40)),
    ("惊喜福利送不停", (120, 520, 240, 40)),
    ("恭喜已获得奖励", (60, 980, 240, 36)),
    ("淘宝热卖", (60, 1030, 160, 30)),
    ("没有任何套路，就是超值！", (60, 1070, 300, 30)),
    ("了解更多", (280, 1180, 160, 40)),
]

# 同一天第 2 次尝试的画面文案。
CREATIVE_FORTUNE_ROWS = [
    ("恭喜发财大吉大利", (100, 300, 300, 40)),
    ("惊喜福利送不停", (100, 360, 240, 40)),
    ("立即下载", (280, 1180, 160, 40)),
]

TIMING_ROWS = [
    ("继续浏览 12 秒可获得奖励", (60, 900, 420, 30)),
    ("剩余 12", (60, 940, 120, 30)),
]


def test_charge_window_is_at_least_thirty_seconds():
    assert flow.WATCH_MIN_SECONDS >= 30.0


def test_grant_copy_is_still_recognised_but_only_as_candidate():
    # 文案层仍能命中（否则连候选信号都没有），但它只是候选，不是结算。
    assert flow.granted_now(CREATIVE_GRANTED_ROWS) is True
    assert flow.granted_now(CREATIVE_FORTUNE_ROWS) is False


@pytest.mark.parametrize("rows", [CREATIVE_GRANTED_ROWS, CREATIVE_FORTUNE_ROWS])
def test_grant_copy_alone_never_ends_browse(rows):
    watch = flow.WatchProgress()
    watch.note_timing(rows)          # 创意页没有计时器，也不该被当成有
    ok, why = watch.may_end_browse(rows)
    assert ok is False
    assert watch.charge_window_met() is False
    assert watch.timing_seen is False


def test_seven_second_exit_is_refused():
    # 今天第 1 次的死法：7 秒就判结算。
    watch = flow.WatchProgress()
    watch.add(7.0)
    watch.timing_seen = True
    ok, why = watch.may_end_browse(CREATIVE_GRANTED_ROWS)
    assert ok is False
    assert why.startswith("settle_text_before_30s")


@pytest.mark.parametrize("rows", [CREATIVE_GRANTED_ROWS, CREATIVE_FORTUNE_ROWS])
def test_full_window_without_timer_evidence_is_still_refused(rows):
    watch = flow.WatchProgress()
    watch.add(35.0)
    ok, why = watch.may_end_browse(rows)
    assert ok is False


def test_full_window_with_timer_evidence_allows_leaving_browse():
    watch = flow.WatchProgress()
    watch.add(31.0)
    assert watch.note_timing(TIMING_ROWS) is True
    ok, why = watch.may_end_browse(CREATIVE_GRANTED_ROWS)
    assert ok is True
    assert why == "settle_text_after_full_watch"


def test_timing_needs_secondary_countdown_not_the_pre_click_hint():
    assert flow.timing_started([("看30秒", (0, 0, 100, 20))]) is False
    assert flow.timing_started([("立即观看", (0, 0, 100, 20))]) is False
    assert flow.timing_started(TIMING_ROWS) is True


@pytest.mark.parametrize("rows", [CREATIVE_GRANTED_ROWS, CREATIVE_FORTUNE_ROWS])
def test_verdict_never_passes_on_copy_without_counter_growth(rows):
    # 文案在、时间短 → 未结算
    assert flow.settlement_verdict(
        settled_text=flow.granted_now(rows), watched_seconds=7.0,
        timing_seen=False, gift_up=False, coin_up=False) == "FAIL"
    # 文案在、时间够、有计时，但账户没涨 → 只能是未结算（PARTIAL 也不许算 PASS）
    assert flow.settlement_verdict(
        settled_text=flow.granted_now(rows), watched_seconds=35.0,
        timing_seen=True, gift_up=False, coin_up=False) in ("FAIL", "PARTIAL")
    assert flow.settlement_verdict(
        settled_text=flow.granted_now(rows), watched_seconds=35.0,
        timing_seen=True, gift_up=False, coin_up=False) != "PASS"


def test_pass_requires_real_counter_growth():
    assert flow.settlement_verdict(
        settled_text=True, watched_seconds=35.0, timing_seen=True,
        gift_up=True, coin_up=False) == "PASS"
    assert flow.settlement_verdict(
        settled_text=False, watched_seconds=35.0, timing_seen=False,
        gift_up=False, coin_up=True) == "PASS"


def test_browse_loop_no_longer_exits_on_copy_alone():
    # 旧的早退语句必须消失，且浏览循环里必须经过 may_end_browse 判定。
    assert "已出现结算文案 → 结束浏览" not in SOURCE
    assert SOURCE.count("watch.may_end_browse(") >= 4
    assert "settlement_verdict(" in SOURCE