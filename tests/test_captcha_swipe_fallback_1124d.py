"""2026-11-24d：验证码注入兜底（sendevent 无效 → input swipe）的回归。

实机证据（实例 4，13:52–13:54）：
  * sendevent 拟人轨迹跑 6 轮，detect 的 track/slider/dist **字节级一致**（dist 恒 271）
    → 手指没碰到滑块；
  * 同一坐标 `adb shell input swipe 168 819 439 819 700` 一次通过，安全验证消失；
  * 随后账户结算：礼物 (2,12)→(3,12)、赠币 110→120。
"""

import inspect
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import live_captcha_auto as live  # noqa: E402

SOURCE = (ROOT / "scripts" / "live_captcha_auto.py").read_text(encoding="utf-8")


def _det(found=True, center=(168, 819), dist=271):
    return SimpleNamespace(found=found, slider_center=center, distance=dist,
                           slider=(109, 790, 118, 59), track=(75, 807, 567, 26))


def test_slider_moved_detects_ignored_events():
    # 6 轮字节级一致 = 事件没被接收
    assert live.slider_moved(_det(center=(168, 819)), _det(center=(168, 819))) is False
    # 被拒但确实动了（拼图重新随机化）
    assert live.slider_moved(_det(center=(168, 819)), _det(center=(302, 818))) is True


def test_slider_moved_treats_disappeared_puzzle_as_progress():
    assert live.slider_moved(_det(), _det(found=False, center=(0, 0), dist=0)) is True


def test_send_input_swipe_builds_the_command_proven_on_device():
    with patch.object(live.subprocess, "run", return_value=SimpleNamespace(
            returncode=0, stdout="", stderr="")) as run:
        ok = live.send_input_swipe("adb.exe", "127.0.0.1:16512", 168, 819, 271, 700)
    assert ok is True
    args = run.call_args.args[0]
    assert args[:4] == ["adb.exe", "-s", "127.0.0.1:16512", "shell"]
    assert args[4:6] == ["input", "swipe"]
    assert args[6:] == ["168", "819", "439", "819", "700"]


def test_send_input_swipe_reports_failure_without_raising():
    with patch.object(live.subprocess, "run", side_effect=OSError("adb gone")):
        assert live.send_input_swipe("adb", "dev", 1, 2, 3) is False
    with patch.object(live.subprocess, "run", return_value=SimpleNamespace(
            returncode=1, stdout="", stderr="boom")):
        assert live.send_input_swipe("adb", "dev", 1, 2, 3) is False


def test_loop_falls_back_only_when_events_were_not_delivered():
    """结构断言：兜底挂在「滑块没动」分支里，且标注 EVENT_NOT_DELIVERED / _VIA_INPUT_SWIPE。"""
    src = inspect.getsource(live.main)
    assert "if not slider_moved(d, d2):" in src
    assert "send_input_swipe(adb, dev, sx, sy, dx)" in src
    assert "EVENT_NOT_DELIVERED" in src
    assert "_VIA_INPUT_SWIPE" in src
    # 兜底必须在「rejected」判定之前，否则无效事件会被误当答案错
    assert src.index("EVENT_NOT_DELIVERED") < src.index('REJECTED_REDETECT"')
    # 成功判据仍是「验证码文案消失」，没放宽
    assert "if not cap_on3:" in src


def test_captcha_text_detection_unchanged():
    assert live.classify(["安全验证", "拖动下方滑块完成拼图"])[0] is True
    assert live.classify(["今日已获赠币120", "每看完1次，获得1个礼物(3/12)"])[0] is False
    assert "拖动下方滑块" in " ".join(live.CAPTCHA_KEYS)
