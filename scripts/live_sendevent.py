"""sendevent 原始触摸注入（scripts/live_captcha_auto.py 的依赖，原文件已丢失）。

算法与 ``qqreader/captcha/slide.py`` 内联的 ``_sendevent_track`` /
``_human_track`` **完全一致**，改写成独立函数供脚本层复用。

## 为什么必须用 sendevent 而不是 adb input swipe

活体实验（runtime/logs live_sendevent，2026-09-11）实证：MAA / adb
``input swipe`` 的**匀速直线**轨迹会被 QQ 阅读验证码的行为指纹识别拒绝
（滑块回弹到起点）；用 sendevent 注入「ease-out 变速 + y 抖动 + 过冲
微回调」的原始 B 协议事件流，一次通过。

## B 协议事件

    EV_ABS(3) ABS_MT_TRACKING_ID(57)  -> 触摸点 id，-1 = 抬起
    EV_ABS(3) ABS_MT_POSITION_X(53)   -> 绝对 x
    EV_ABS(3) ABS_MT_POSITION_Y(54)   -> 绝对 y
    EV_KEY(1) BTN_TOUCH(330)          -> 1 按下 / 0 抬起
    EV_SYN(0) SYN_REPORT(0)           -> 帧结束
"""

from __future__ import annotations

import random
import re
import subprocess


def get_touch_dev(adb: str, dev: str) -> str | None:
    """从 ``getevent -pl`` 找出带 ABS_MT_POSITION_X 的触摸屏设备节点。"""
    try:
        proc = subprocess.run(
            [adb, "-s", dev, "shell", "getevent", "-pl"],
            capture_output=True, text=True, timeout=20,
        )
    except Exception:  # noqa: BLE001 - 探测失败按无触屏处理
        return None
    current = None
    for line in proc.stdout.splitlines():
        match = re.search(r"add device \d+: (/dev/input/event\d+)", line)
        if match:
            current = match.group(1)
        if current and "ABS_MT_POSITION_X" in line:
            return current
    return None


def human_track(sx: int, sy: int, dx: int) -> list[tuple[int, int, int]]:
    """生成 ease-out 变速轨迹 ``[(abs_x, abs_y, dt_ms), ...]``。

    末两点是「过冲后回调」，对齐 slide.py 里 ``over`` / ``-over`` 的行为：
    真实手指松手前会有几像素的惯性过冲再回弹。
    """
    n = max(12, min(40, abs(dx) // 6))
    over = random.randint(4, 9) * (1 if dx > 0 else -1)
    points: list[tuple[int, int, int]] = []
    for index in range(1, n + 1):
        frac = index / n
        ease = 1 - (1 - frac) ** 2
        x = sx + int(dx * ease)
        points.append((x, sy + random.randint(-2, 2), random.randint(14, 34)))
    points.append((sx + dx + over, sy + random.randint(-2, 2), random.randint(20, 40)))
    points.append((sx + dx, sy + random.randint(-2, 2), random.randint(25, 50)))
    return points


def send(adb: str, dev: str, touch_dev: str, events: list[tuple[int, int, int]]) -> None:
    """把一批事件拼成单条 shell 命令下发（带一次重试）。"""
    script = "".join(f"sendevent {touch_dev} {t} {c} {v}; " for t, c, v in events)
    last_error = None
    for _ in range(2):
        try:
            proc = subprocess.run(
                [adb, "-s", dev, "shell", script],
                capture_output=True, timeout=20,
            )
            if proc.returncode == 0:
                return
            last_error = RuntimeError(f"sendevent 返回码 {proc.returncode}")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError("sendevent 批量事件写入失败") from last_error
