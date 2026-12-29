# -*- coding: utf-8 -*-
"""2026-12-01：真实广告位的素材签名 + strike 闸门放宽。

实机背景（runtime/logs/daily/ads_daily.log，AUTO-MAS 核过原始日志）：
2026-11-30 与 2026-12-01 连续两天，主广告 DailyAdFlow 各 2 次
「创意侧二次计时不启动 → X 是素材假按钮 → 关页阶梯①左上②BACK③HOME+am start
三级全失败 → 受控重启拉回福利页」（11-30 09:46:24 / 09:49:13，
12-01 09:23:10 / 09:27:52，均 recovered_welfare=true、counted_as_grant=false），
每天烧掉受控重启额度 2/6。但每一轮的总结都是同一句：

    素材记账：none（no_creative_signature） strikes=0 skip=False sig=n/a

根因两条：
  ① 签名只在「单页浏览型」「邀请类落地页」两处计算，真实广告位
     （com.qq.e.tg.RewardvideoPortraitADActivity 与它的
     com.byazt.dv.Stub_Standard_Portrait_Activity 落地页）走的是
     「计时已启动 / 计时未启动」两条链，永远拿不到签名 → 跳过名单学不到东西；
  ② 就算拿到了签名，`close_chain_ok` 硬要求「本轮受控重启 == 0」，
     而这类轮次必然走兜底重启 → 闸门永远不放行，strike 永远记不上。

本文件锁死（全程不碰设备、不跑广告、不动任何令牌）：
  ① 用 12-01 实机 OCR 原文，真实广告位能算出签名；同一素材跨轮（时间、倒计时、
     库存、价格抖动）签名一致，不同素材签名不同；
  ② 整屏只有视频、没有任何可用字形的帧 → 不硬造签名（避免把整类视频广告算成一条）；
  ③ 签名可用时素材记账正常落盘 ad_creative_skip_<YYYYMMDD>.json，
     累计到 CREATIVE_SKIP_MAX_STRIKES 才 skip；
  ④ 已结算（settled_at）的创意恒 strikes=0 / skip=False，绝不被标记跳过
     （2026-11-24e 那条回归继续被覆盖）；
  ⑤ 「受控重启后回到福利页 + 验证码已清 + 账户数字复核未涨」→ 记 strike；
     「没回到福利页」/「验证码未清」/「账户未复核」→ 一律不记、不落盘。
"""

import inspect
import json
import re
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

ACT_STUB = ("mCurrentFocus=Window{6b76b1d u0 com.qq.reader/"
            "com.byazt.dv.Stub_Standard_Portrait_Activity}")
ACT_TG = ("mCurrentFocus=Window{82bb1b8 u0 com.qq.reader/"
          "com.qq.e.tg.RewardvideoPortraitADActivity}")
ACT_WEB = ("mCurrentFocus=Window{ff91509 u0 com.qq.reader/"
           "com.qq.reader.activity.WebBrowserForFullScreenContents}")

# 2026-12-01 09:21:18 实机帧（Stub_Standard_Portrait_Activity，二次计时未启动，
# 之后阶梯三级全失败 → 09:23:10 受控重启拉回福利页；日志第 16 行原文）
FRAME_TAOBAO = [
    ("小广告", (60, 40, 90, 26)),
    ("天猫", (300, 200, 60, 30)),
    ("反馈", (660, 200, 50, 26)),
    ("淘宝app，超多惊喜，等你来选！", (120, 620, 480, 30)),
    ("淘宝热卖", (300, 700, 120, 30)),
    ("上滑或点击领取", (300, 1150, 160, 30)),
    ("跳转至详情页或第三方应用", (240, 1200, 240, 24)),
    ("具体情况以APP内为准", (240, 1230, 240, 24)),
    ("惊喜福利", (80, 880, 100, 26)),
    ("恭喜获得奖励", (80, 920, 120, 26)),
    ("以实际活动为准", (80, 950, 120, 26)),
]

# 2026-12-01 09:25:43 实机帧（RewardvideoPortraitADActivity 落地页，同样未起计时，
# 09:27:52 又是受控重启；日志第 165 行原文）
FRAME_PVC = [
    ("9:25", (312, 40, 62, 22)),
    ("四季柔软 耐油耐酸碱", (200, 300, 300, 26)),
    ("工厂店", (200, 340, 80, 26)),
    ("PVC钢丝软管", (200, 380, 140, 28)),
    ("< ×", (30, 53, 60, 30)),
    ("源头厂家", (400, 300, 100, 26)),
    ("自研专利品供应", (400, 340, 140, 26)),
    ("零下16度不发硬", (200, 420, 160, 26)),
    ("双冠塑胶", (200, 460, 100, 26)),
    ("闪电报价", (500, 460, 100, 26)),
    ("10条产线", (200, 500, 90, 26)),
    ("日产5W米", (350, 500, 90, 26)),
    ("高效定制", (500, 500, 100, 26)),
]

# 同一条素材的下一帧（10 秒后）：状态栏时间、温度、产线数、日产量、价格全在抖
FRAME_PVC_LATER = [
    ("9:26", (312, 40, 62, 22)),
    ("四季柔软 耐油耐酸碱", (200, 300, 300, 26)),
    ("工厂店", (200, 340, 80, 26)),
    ("PVC钢丝软管", (200, 380, 140, 28)),
    ("< ×", (30, 53, 60, 30)),
    ("源头厂家", (400, 300, 100, 26)),
    ("自研专利品供应", (400, 340, 140, 26)),
    ("零下18度不发硬", (200, 420, 160, 26)),
    ("双冠塑胶", (200, 460, 100, 26)),
    ("闪电报价", (500, 460, 100, 26)),
    ("9条产线", (200, 500, 90, 26)),
    ("日产6W米", (350, 500, 90, 26)),
    ("高效定制", (500, 500, 100, 26)),
    ("¥3.13", (200, 540, 90, 26)),
    ("库存：9996043", (400, 540, 160, 26)),
]

# 2026-11-27 邀请类落地页（无二次计时）
FRAME_INVITE = [
    ("10:30", (312, 40, 62, 22)),
    ("得10天", (240, 300, 90, 26)),
    ("再得10天", (240, 340, 110, 26)),
    ("第1位", (240, 400, 70, 26)),
    ("300天会员", (240, 440, 120, 26)),
    ("邀朋友,最高得", (240, 480, 160, 26)),
    ("朋友使用新设备新账号登录QQ阅读App，即邀请成功，上限30位", (60, 620, 600, 26)),
]

# 2026-12-01 09:24:10 实机帧：整屏在播视频，只有一个时钟和两个箭头符号
FRAME_VIDEO_ONLY = [
    ("9:24", (312, 40, 62, 22)),
    ("< ×", (30, 53, 60, 30)),
    ("à", (400, 700, 20, 20)),
]


def _payload(tmp):
    files = list(Path(tmp).glob("ad_creative_skip_*.json"))
    assert len(files) == 1, files
    return json.loads(files[0].read_text(encoding="utf-8"))


# ------------------------------------------------- ① 真实广告位有稳定签名
def test_real_ad_slot_frames_yield_a_signature_at_all():
    for rows, act in ((FRAME_TAOBAO, ACT_STUB), (FRAME_PVC, ACT_WEB),
                      (FRAME_PVC, ACT_TG), (FRAME_INVITE, ACT_WEB)):
        sig = flow.creative_signature(rows, act)
        assert re.fullmatch(r"[0-9a-f]{16}", sig), (sig, act)
        assert flow._creative_tokens(rows), rows[:1]


def test_same_creative_is_stable_across_rounds():
    """同一条素材：时间 / 温度 / 产线数 / 日产量 / 价格抖动 → 同一个 sig。"""
    assert flow.creative_signature(FRAME_PVC, ACT_TG) == \
        flow.creative_signature(FRAME_PVC_LATER, ACT_TG)


def test_signature_does_not_look_at_the_clock_or_the_day():
    """签名是纯函数：不读时间、不带日期 → 跨轮跨日同一素材必然同一 sig。"""
    body = inspect.getsource(flow.creative_signature)
    assert "time." not in body
    assert "strftime" not in body
    assert flow.creative_signature(FRAME_PVC, ACT_TG) == \
        flow.creative_signature(FRAME_PVC, ACT_TG)


def test_different_materials_get_different_signatures():
    sig_taobao = flow.creative_signature(FRAME_TAOBAO, ACT_STUB)
    sig_pvc = flow.creative_signature(FRAME_PVC, ACT_TG)
    sig_invite = flow.creative_signature(FRAME_INVITE, ACT_WEB)
    assert len({sig_taobao, sig_pvc, sig_invite}) == 3


def test_container_activity_and_package_are_part_of_the_signature():
    same_text = flow.creative_signature(FRAME_PVC, ACT_TG)
    other_activity = flow.creative_signature(FRAME_PVC, ACT_STUB)
    other_package = flow.creative_signature(
        FRAME_PVC, "mCurrentFocus=Window{1 u0 com.other.pkg/SomeAdActivity}")
    assert len({same_text, other_activity, other_package}) == 3
    assert flow._act_pkg(ACT_TG) == "com.qq.reader"
    assert flow._act_class(ACT_TG) == "com.qq.e.tg.RewardvideoPortraitADActivity"


# --------------------------------- ② 没有可用字形的帧不许硬造签名
def test_video_only_frame_produces_no_tokens():
    assert flow._creative_tokens(FRAME_VIDEO_ONLY) == []
    assert flow._normalize_creative_text("9:24") == ""
    assert flow._normalize_creative_text("< ×") == ""
    assert flow._has_glyph("< ×") is False
    assert flow._has_glyph("淘宝热卖") is True


# --------------------------------- ③ 签名可用 → 记账落盘、达阈值才 skip
def test_real_ad_signature_lands_in_the_skip_list():
    sig = flow.creative_signature(FRAME_PVC, ACT_TG)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            first = flow.finalize_creative_accounting(
                sig, act=ACT_TG, sample=flow.texts(FRAME_PVC),
                close_chain_ok=True, captcha_clear=True, account_checked=True)
            assert first["action"] == "strike" and first["strikes"] == 1
            assert first["skip"] is False
            payload = _payload(tmp)
            assert payload["creatives"][sig]["strikes"] == 1
            assert payload["creatives"][sig]["skip"] is False
            assert payload["day"] == flow.time.strftime("%Y%m%d")
            assert payload["creatives"][sig]["activity"] == \
                "com.qq.e.tg.RewardvideoPortraitADActivity"

            second = flow.finalize_creative_accounting(
                sig, act=ACT_TG, sample=flow.texts(FRAME_PVC),
                close_chain_ok=True, captcha_clear=True, account_checked=True)
            assert second["strikes"] == flow.CREATIVE_SKIP_MAX_STRIKES
            assert second["skip"] is True
            assert flow.is_creative_skipped(sig) is True


# --------------------------------- ④ 已结算的创意恒不跳过（1124e 回归）
def test_settled_creative_with_a_real_signature_is_never_skipped():
    sig = flow.creative_signature(FRAME_PVC, ACT_TG)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            flow.note_creative_settled(sig, ACT_TG, flow.texts(FRAME_PVC))
            for _ in range(flow.CREATIVE_SKIP_MAX_STRIKES + 3):
                entry = flow.note_creative_strike(sig, ACT_TG, flow.texts(FRAME_PVC))
            assert entry["strikes"] == 0 and entry["skip"] is False
            book = flow.finalize_creative_accounting(
                sig, act=ACT_TG, close_chain_ok=True,
                captcha_clear=True, account_checked=True)
            assert book["strikes"] == 0 and book["skip"] is False
            assert flow.is_creative_skipped(sig) is False
            assert _payload(tmp)["creatives"][sig]["skip"] is False
            assert _payload(tmp)["creatives"][sig]["settled_at"]


# --------------------------------- ⑤ strike 闸门：放宽后的口径
def test_restart_that_recovered_the_welfare_page_still_records_a_strike():
    """12-01 09:23:10 那一轮：阶梯全失败 → 受控重启回福利页 → 账户没涨 → 记 strike。"""
    assert flow.creative_close_chain_ok(page_back_on_welfare=True,
                                        exiting=False, restarts_in_run=1) is True
    assert flow.creative_close_chain_ok(page_back_on_welfare=True,
                                        exiting=True, restarts_in_run=2) is True
    sig = flow.creative_signature(FRAME_TAOBAO, ACT_STUB)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            book = flow.finalize_creative_accounting(
                sig, act=ACT_STUB, sample=flow.texts(FRAME_TAOBAO),
                close_chain_ok=flow.creative_close_chain_ok(
                    page_back_on_welfare=True, exiting=True, restarts_in_run=1),
                captcha_clear=True, account_checked=True)
            assert book["action"] == "strike" and book["strikes"] == 1
            assert book["skip"] is False


def test_unrecovered_dead_page_does_not_record_a_strike():
    assert flow.creative_close_chain_ok(page_back_on_welfare=False,
                                        exiting=False, restarts_in_run=1) is False
    sig = flow.creative_signature(FRAME_TAOBAO, ACT_STUB)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            book = flow.finalize_creative_accounting(
                sig, act=ACT_STUB, close_chain_ok=False,
                captcha_clear=True, account_checked=True)
            assert book["action"] == "none"
            assert book["reason"] == "close_chain_not_clean"
            assert not list(Path(tmp).glob("ad_creative_skip_*.json"))


def test_captcha_left_or_account_unchecked_blocks_the_strike():
    for kwargs in ({"captcha_clear": False, "account_checked": True},
                   {"captcha_clear": True, "account_checked": False},
                   {"captcha_clear": False, "account_checked": False}):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
                book = flow.finalize_creative_accounting(
                    "abcdabcdabcdabcd", act=ACT_TG,
                    close_chain_ok=flow.creative_close_chain_ok(
                        page_back_on_welfare=True, exiting=False,
                        restarts_in_run=1),
                    **kwargs)
                assert book["action"] == "none", kwargs
                assert book["reason"] in ("captcha_left_unpassed", "account_not_available")
                assert not list(Path(tmp).glob("ad_creative_skip_*.json")), kwargs


def test_growth_beats_the_gate_even_with_a_restart():
    sig = flow.creative_signature(FRAME_PVC, ACT_TG)
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            book = flow.finalize_creative_accounting(
                sig, act=ACT_TG, gift_up=True, coin_up=False,
                close_chain_ok=flow.creative_close_chain_ok(
                    page_back_on_welfare=True, exiting=False,
                    restarts_in_run=1),
                captcha_clear=True, account_checked=True)
            assert book["action"] == "settled" and book["skip"] is False


# --------------------------------- ⑥ 主循环接线（源码顺序，防回归）
def test_signature_is_computed_right_after_the_landing_frame():
    i_frame = SOURCE.index("rows2 = ocr_rows(client)")
    i_sig = SOURCE.index("素材签名（落地帧）")
    i_branch = SOURCE.index("sp_marker = single_page_ad(rows2)")
    assert i_frame < i_sig < i_branch
    assert "_frame_sig = creative_signature(rows2, act_frame)" in SOURCE


def test_close_chain_no_longer_demands_zero_restarts():
    assert "and restarts_in_run == 0" not in SOURCE
    assert "close_chain_ok = creative_close_chain_ok(" in SOURCE


def test_skip_list_convergence_happens_before_the_forty_second_wait():
    i_converge = SOURCE.index("该素材当日已记满")
    i_wait = SOURCE.index("计时未启动 → 先等视频自然播完")
    assert i_converge < i_wait
    block = SOURCE[i_converge:i_wait]
    assert "granted = True" not in block          # 不放宽 PASS / 不算礼物
    assert "close_skipped_creative(client, adb, dev, args.tag)" in block


def test_single_page_and_invite_branches_keep_their_own_signature_calls():
    # 1124e / 1127 的源码不变量：仍只有那两处 `creative_skip_sig = creative_signature(`
    assert SOURCE.count("creative_skip_sig = creative_signature(") == 2
    assert "def _creative_tokens(rows) -> list:" in SOURCE
    assert "def creative_close_chain_ok(" in SOURCE


def test_pass_criteria_and_quota_wording_untouched():
    assert 'log("VERDICT: PASS 奖励实际到账（账户数字增长）")' in SOURCE
    i_pass = SOURCE.index('if verdict == "PASS":')
    i_verdict = SOURCE.index("if no_timer_landing:")
    assert i_pass < i_verdict
    assert "MAX_X_CLICKS = 2" in SOURCE
    assert "CLOSE_LADDER_RUN_MAX = 3" in SOURCE
    assert "DEADPAGE_DAILY_MAX = 8" in SOURCE
