"""2026-12-08：验证码检测「过于急躁」的回归（广告步 DailyAdFlow exit=21 的根因）。

实机证据（E:\\MaaQQReader\\runtime\\logs\\daily\\ads.log）：
  * 09:05:35 [r1] OCR_PRE 已看到「安全验证 | 拖动下方滑块完成拼图」；
  * 09:05:37 [r1] detect=未检测到滑块轨道 track=(0,0,0,0) → WAIT_REDETECT
    09:05:38 [r2] 同样 → 「连续 2 轮检测不到轨道 → 放弃」→ rc=2，共用 8.0s；
  * 09:05:41 第二次尝试还是 8.0s → 09:05:53 BLOCKED_BY_CAPTCHA（整批停在这里）；
  * 同一页面 09:13:48 才 detect=FOUND（OCR 命中后约 7s）→ 一次 input swipe 就过。

本文件锁定（不连模拟器，全部打桩）：
  ① 前 3 轮 detect=False、第 4 轮 True → 必须继续滑动并 rc=0（过渡态要等）；
  ② 一直 False → 在第 DETECT_FAIL_STREAK(=4) 轮放弃，verdict 仍是 DETECT_FAIL，rc=2；
  ③ 调用方 mvp_ad_flow 传给子进程的轮数与 live_captcha_auto 默认 6 对齐；
  ④ captcha.solver / max_attempts 语义与 PASS 判据不受影响。
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import live_captcha_auto as live  # noqa: E402
import mvp_ad_flow as flow  # noqa: E402

LIVE_SOURCE = (ROOT / "scripts" / "live_captcha_auto.py").read_text(encoding="utf-8")
FLOW_SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")

CAPTCHA_TEXTS = ["安全验证", "拖动下方滑块完成拼图", "已领取"]
SOLVED_TEXTS = ["今日已获赠币100", "每看完1次，获得1个礼物(1/12)"]


def _missing():
    """09:05:37 那一帧：OCR 有验证码文案，但 detect 什么都没找到。"""
    return SimpleNamespace(found=False, error="未检测到滑块轨道/滑块按钮",
                           track=(0, 0, 0, 0), slider=(0, 0, 0, 0),
                           slider_center=(0, 0), distance=0)


def _found(center=(168, 819), dist=280):
    """09:13:48 那一帧：轨道终于渲染出来（同一个验证码页面）。"""
    return SimpleNamespace(found=True, error=None, track=(75, 807, 567, 26),
                           slider=(109, 790, 118, 59), slider_center=center,
                           distance=dist)


def _puzzle_gone():
    return SimpleNamespace(found=False, error="未检测到滑块轨道/滑块按钮",
                           track=(0, 0, 0, 0), slider=(0, 0, 0, 0),
                           slider_center=(0, 0), distance=0)


class _FakeClient:
    def __init__(self):
        self.closed = False

    def connect(self):
        return None

    def close(self):
        self.closed = True


def _fake_app_config():
    return SimpleNamespace(machine=SimpleNamespace(
        adb_path="adb.exe", adb_address="127.0.0.1:16512", emulator_vm_index=4))


def _run_main(pre_frames, post_frames, max_rounds=6):
    """跑真实的 main() 轮次推进逻辑，只把设备/截图/注入层打桩。

    返回 (rc, 每次 _pre 截图的 tag 顺序, send 的 Mock, send_input_swipe 的 Mock)。
    """
    seen = []

    def fake_snap(client, tag):
        if tag.endswith("_pre"):
            seen.append(tag)
            det, texts = pre_frames[min(len(seen) - 1, len(pre_frames) - 1)]
            return det, texts, b"png"
        det, texts = post_frames[0]
        return det, texts, b"png"

    send = Mock()
    swipe = Mock(return_value=True)
    argv = ["live_captcha_auto.py", "--config", "configs/qqreader.local.json",
            "--max-rounds", str(max_rounds), "--settle", "0"]
    with patch.object(sys, "argv", argv), \
            patch.object(live, "load_config", return_value=_fake_app_config()), \
            patch.object(live, "resolve_device", return_value="127.0.0.1:16512"), \
            patch.object(live, "build_maa_client", return_value=_FakeClient()), \
            patch.object(live, "get_touch_dev", return_value="/dev/input/event4"), \
            patch.object(live, "snap", side_effect=fake_snap), \
            patch.object(live, "device_scale", return_value=(1.0, 1.0)), \
            patch.object(live, "send", send), \
            patch.object(live, "human_track", return_value=[(168, 819, 0)]), \
            patch.object(live, "send_input_swipe", swipe), \
            patch.object(live.time, "sleep", lambda *_a, **_k: None):
        rc = live.main()
    return rc, seen, send, swipe


# --------------------------------------------------------------------- ① 过渡态
def test_three_misses_then_found_keeps_waiting_and_slides(capsys):
    pre = [(_missing(), CAPTCHA_TEXTS)] * 3 + [(_found(), CAPTCHA_TEXTS)]
    rc, seen, send, _swipe = _run_main(pre, [(_puzzle_gone(), SOLVED_TEXTS)])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert seen == ["r1_pre", "r2_pre", "r3_pre", "r4_pre"]
    # 第 4 轮必须真的滑了（sendevent 起点 = 检测到的滑块中心）
    assert send.call_count > 0
    assert any((3, 53, 168) in call.args[3] for call in send.call_args_list)
    assert "WAIT_REDETECT" in out
    assert "SOLVED" in out


def test_the_old_two_round_giveup_is_gone():
    assert live.DETECT_FAIL_STREAK == 4
    assert live.DETECT_RETRY_GAP == 2.0
    assert "redetect_streak >= 2" not in LIVE_SOURCE
    assert "redetect_streak >= DETECT_FAIL_STREAK" in LIVE_SOURCE
    # 单次尝试的纯等待 ≈ (4-1)*2s = 6s，加上 OCR 约 12s
    assert (live.DETECT_FAIL_STREAK - 1) * live.DETECT_RETRY_GAP <= 6.0


# --------------------------------------------------------------- ② 持续失败放弃
def test_persistent_miss_gives_up_at_threshold_with_detect_fail(capsys):
    rc, seen, send, _swipe = _run_main([(_missing(), CAPTCHA_TEXTS)] * 6, [],
                                       max_rounds=6)
    out = capsys.readouterr().out
    assert rc == 2, out
    assert len(seen) == 4, out                     # 不会把 6 轮全耗光
    assert send.call_count == 0                    # 没轨道就绝不乱滑
    assert "连续 4 轮检测不到轨道 → 放弃" in out
    assert "DETECT_FAIL" in out
    assert "'WAIT_REDETECT'" in out


def test_missing_track_still_counts_only_when_captcha_text_is_on_screen(capsys):
    # OCR 说验证码已经消失 → 立刻 ALREADY_GONE，不进入等待分支
    rc, seen, send, _swipe = _run_main([(_missing(), SOLVED_TEXTS)], [])
    out = capsys.readouterr().out
    assert rc == 0 and seen == ["r1_pre"] and send.call_count == 0
    assert "ALREADY_GONE" in out


# --------------------------------------------- ③ 调用方轮数与子进程默认值对齐
def test_caller_rounds_default_to_six():
    assert flow.CAPTCHA_SLIDE_ROUNDS == 6
    assert flow.captcha_slide_rounds(None) == 6
    assert flow.captcha_slide_rounds("no-such-config.json") == 6


def test_caller_rounds_follow_config_when_present():
    cfg = SimpleNamespace(captcha=SimpleNamespace(solver="slide", max_attempts=2,
                                                 slide_rounds=5))
    with patch.object(flow, "load_config", return_value=cfg):
        assert flow.captcha_slide_rounds("cfg.json") == 5
        # solver / max_attempts 语义不变（仍是 2 次尝试，默认 slide）
        assert flow.captcha_solver_settings("cfg.json") == ("slide", 2)


def test_run_captcha_solver_hands_six_rounds_to_the_child():
    calls = []

    def fake_once(cfg, rounds, deadline):
        calls.append(rounds)
        return 0, False, ["[r1] post: CAPTCHA_ON=False → SOLVED"]

    with patch.object(flow, "captcha_solver_settings", return_value=("slide", 2)), \
            patch.object(flow, "_run_solver_once", side_effect=fake_once), \
            patch.object(flow, "ocr_rows",
                         return_value=[("今日已获赠币100", (0, 0, 100, 20))]), \
            patch.object(flow.time, "sleep", lambda *_a, **_k: None):
        ok, _rows, _tail = flow.run_captcha_solver(None, "cfg.json")
    assert ok is True and calls == [6]


def test_max_attempts_and_pass_criteria_are_untouched():
    assert flow.captcha_solver_settings(str(ROOT / "configs" / "qqreader.local.json")) \
        == ("slide", 2)
    assert "settlement_verdict" in FLOW_SOURCE
    # 闸门 / 台账常量一个都没动
    for name in ("CAPTCHA_WATCH_SECONDS", "CAPTCHA_SOLVER_DEADLINE",
                 "CREATIVE_SKIP_MAX_STRIKES"):
        assert hasattr(flow, name)
    assert flow.CAPTCHA_SOLVER_DEADLINE == 180.0
