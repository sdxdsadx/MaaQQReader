"""2026-11-27：无二次计时的「邀好友助力」落地页 → 可复用签名 + strike + 提前收敛。

实机背景（runtime/logs/daily/ads_daily.log，09:47:57→10:32:58，exit=11 独立超时）：
每一轮都是同一形态——点「立即观看」后焦点落在
com.qq.reader.activity.WebBrowserForFullScreenContents（不是 com.qq.e.tg.ADActivity），
再点「立即参与」落到「得10天 再得10天 / 邀朋友,最高得 / 300天会员」这页，二次计时
从未启动；等满 40 秒后回福利页，礼物 (0,12)→(0,12)、赠币 90→90，连着 29 次，最后
被包装器按 45 分钟停掉。

根因：这类页面既没有计时行也没有单页浏览标记，旧记账链拿不到创意签名，每轮都是
「素材记账：none（no_creative_signature）strikes=0 skip=False」——既不记 strike 也不
进跳过名单，于是同一条素材无限空转。

本文件锁死：
  ① 用今天的实机 OCR 原文能认出这类落地页，福利容器页和普通视频广告认不出来；
  ② 签名对「天数/名次」这类抖动稳定（同一素材不同轮 → 同一个 sig）；
  ③ 连续 CREATIVE_SKIP_MAX_STRIKES 次「关页链路正常 + 账户没涨」后进当日跳过名单，
     下一轮认出签名就当场收敛（源码顺序：收敛判定在 40 秒等待之前）；
  ④ verdict 写 AD_INVENTORY_UNAVAILABLE，返回码仍是 4（不是 PASS），这类落地页
     不算礼物、不放宽任何判据。
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

import mvp_ad_flow as flow  # noqa: E402

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")

ACT = ("mCurrentFocus=Window{2bb712b u0 com.qq.reader/"
       "com.qq.reader.activity.WebBrowserForFullScreenContents}")

# 2026-11-27 10:30:55 实机二次计时未启动时的 OCR（原文摘录）
LANDING = [
    ("10:30", (312, 40, 62, 22)),
    ("得10天", (240, 300, 90, 26)),
    ("再得10天", (240, 340, 110, 26)),
    ("第1位", (240, 400, 70, 26)),
    ("300天会员", (240, 440, 120, 26)),
    ("邀朋友,最高得", (240, 480, 160, 26)),
    ("朋友使用新设备新账号登录QQ阅读App，即邀请成功，上限30位", (60, 620, 600, 26)),
]
# 2026-11-27 10:32:06 实机福利容器页（自己也写着「邀好友助力」）
WELFARE = [
    ("每邀1位新朋友得300赠币", (60, 300, 300, 26)),
    ("待邀请", (400, 300, 80, 26)),
    ("已邀请0位；已得0赠币", (60, 340, 300, 26)),
    ("邀好友助力，最高得300天会员", (60, 520, 380, 26)),
    ("看小视频领好礼", (60, 1100, 260, 50)),
    ("立即观看", (593, 977, 120, 40)),
]
# 普通激励视频广告帧
VIDEO_AD = [
    ("浏览15秒可获得奖励", (300, 40, 300, 26)),
    ("继续浏览", (300, 1100, 120, 40)),
    ("关闭广告", (60, 1100, 120, 40)),
]


def test_real_invite_landing_frame_is_recognised():
    assert flow.invite_landing_page(LANDING) is True
    rules = flow.NO_TIMED_INVITE_MARKERS
    hits = [m for m in rules if m in flow.texts(LANDING)]
    assert len(hits) >= flow.NO_TIMED_INVITE_MIN_MARKERS, hits


def test_welfare_container_is_not_mistaken_for_a_creative():
    # 容器页也有「邀好友助力」，必须先排除福利页特征
    assert flow.invite_landing_page(WELFARE) is False
    assert flow.invite_landing_page(VIDEO_AD) is False
    assert flow.invite_landing_page([]) is False


def test_signature_survives_rotating_day_counters():
    shifted = [(t.replace("得10天", "得12天").replace("第1位", "第3位")
                .replace("300天会员", "301天会员"), box) for t, box in LANDING]
    assert flow.creative_signature(LANDING, ACT) == flow.creative_signature(shifted, ACT)
    assert flow.creative_signature(LANDING, ACT) != flow.creative_signature(VIDEO_AD, ACT)


def test_two_clean_strikes_then_the_signature_converges_early():
    sig = flow.creative_signature(LANDING, ACT)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            first = flow.finalize_creative_accounting(
                sig, act=ACT, sample=flow.texts(LANDING),
                close_chain_ok=True, captcha_clear=True, account_checked=True)
            assert first["action"] == "strike" and first["strikes"] == 1
            assert first["skip"] is False and flow.is_creative_skipped(sig) is False

            second = flow.finalize_creative_accounting(
                sig, act=ACT, sample=flow.texts(LANDING),
                close_chain_ok=True, captcha_clear=True, account_checked=True)
            assert second["action"] == "strike" and second["strikes"] == 2
            assert second["skip"] is True and flow.is_creative_skipped(sig) is True

            # 第三轮：主循环认出签名 → 当场 break，不再等 40 秒、也不再记 strike
            entry = flow.load_creative_skips()["creatives"][sig]
            assert entry["strikes"] == flow.CREATIVE_SKIP_MAX_STRIKES


def test_growth_still_wins_over_the_skip_list():
    sig = flow.creative_signature(LANDING, ACT)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            for _ in range(2):
                flow.finalize_creative_accounting(
                    sig, act=ACT, close_chain_ok=True,
                    captcha_clear=True, account_checked=True)
            assert flow.is_creative_skipped(sig) is True
            book = flow.finalize_creative_accounting(
                sig, act=ACT, gift_up=True, close_chain_ok=True,
                captcha_clear=True, account_checked=True)
            assert book["action"] == "settled" and book["skip"] is False
            assert flow.is_creative_skipped(sig) is False


def test_dirty_close_chain_never_blacklists_the_material():
    sig = flow.creative_signature(LANDING, ACT)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            for _ in range(3):
                book = flow.finalize_creative_accounting(
                    sig, act=ACT, close_chain_ok=False,
                    captcha_clear=True, account_checked=True)
                assert book["action"] == "none"
            assert flow.is_creative_skipped(sig) is False


def test_convergence_happens_before_the_forty_second_wait():
    i_converge = SOURCE.index("该素材已连续 {CREATIVE_SKIP_MAX_STRIKES} 次无结算 → 当场收敛")
    i_wait = SOURCE.index("计时未启动 → 先等视频自然播完")
    assert i_converge < i_wait
    # 邀请类落地页与单页浏览型共用同一套签名入口
    assert SOURCE.count("creative_skip_sig = creative_signature(") == 2


def test_no_timed_branch_never_counts_as_a_gift_and_keeps_exit_code_four():
    start = SOURCE.index("无二次计时 + 邀请类落地页 → 这条素材永远不会结算")
    end = SOURCE.index("计时未启动 → 先等视频自然播完")
    block = SOURCE[start:end]
    assert "granted = True" not in block
    i_pass = SOURCE.index('if verdict == "PASS":')
    i_verdict = SOURCE.index("if no_timer_landing:")
    assert i_pass < i_verdict
    assert 'VERDICT_NO_TIMED_CREATIVE = "AD_INVENTORY_UNAVAILABLE"' in SOURCE
    tail = SOURCE[i_verdict:SOURCE.index("if creative_side_no_settle:", i_verdict)]
    assert "return 4" in tail and "return 0" not in tail


def test_no_timed_patch_symbols_present_in_source():
    # 回滚现已由 Git 分支与提交历史管理（不再在工作区保留 .bak 文件）。
    assert "NO_TIMED_INVITE_MARKERS" in SOURCE
    assert 'VERDICT_NO_TIMED_CREATIVE = "AD_INVENTORY_UNAVAILABLE"' in SOURCE
