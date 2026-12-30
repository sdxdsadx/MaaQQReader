"""滑块验证码自动求解（活体闭环，2026-09-12 活体迭代实证）。

对当前模拟器屏幕循环执行「截图 → detect_slide → sendevent 拟人滑动 →
等待 → OCR 复查」，直到验证码消失。可重复使用：

    D:/python/python.exe scripts/live_captcha_auto.py [--max-rounds 6]

循环节奏（全部来自活体实证，与 qqreader/captcha/slide.py solve 一致）：

* 每轮都在**新鲜截图**上重检测。滑动被行为校验拒绝后拼图会重新随机化
  （实测 dist 244→340），旧坐标盲补必败；
* 滑动注入复用 scripts/live_sendevent.py 的 sendevent 路径：触屏设备
  getevent -pl 自动探测，B 协议（TRACKING_ID/X/Y/BTN_TOUCH/SYN），
  ease-out 变速 + y 抖动 + 过冲微回调轨迹（匀速直线会被指纹识别回弹）；
* 滑后等 settle(2.5s) 让校验动画走完再复查；
* 检测不到轨道时等 2s 重截图再试（弹窗过渡态；2026-12-08 实测轨道约在 OCR
  命中验证码文案 **7 秒后**才渲染出来），连续 DETECT_FAIL_STREAK(=4) 轮
  检测不到才判 DETECT_FAIL；
* 成功判据：OCR 无验证码文案（安全验证/拖动滑块/完成拼图），且出现
  奖励页特征（看小视频领好礼/今日已获赠币/玩游戏领赠币等）；
* 注入兜底（2026-11-24 实机）：MuMu 的「Xiaomi Input」**不接收** sendevent 的
  MT 协议——6 轮检测结果字节级一致（滑块纹丝不动），而同一坐标用
  `adb shell input swipe` 一次就过。所以每轮滑完都判断「滑块有没有真的动」，
  没动就说明事件没被接收，立刻用 input swipe 重试同一目标；
* 求解成功后**只做观测，不点任何业务按钮**。
"""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

# 复用 live_sendevent.py 已验证的 sendevent 注入路径与拟人轨迹。
from live_sendevent import get_touch_dev, human_track, send  # noqa: E402

from adb_guard import ensure_device, resolve_device  # noqa: E402

from qqreader.captcha.slide import detect_slide  # noqa: E402
from qqreader.config import load_config  # noqa: E402
from qqreader.maa.factory import build_maa_client  # noqa: E402

OUT = _ROOT / "runtime" / "screenshots" / "captcha_live" / time.strftime("%Y%m%d_%H%M%S")

CAPTCHA_KEYS = ("安全验证", "拖动下方滑块", "拖动滑块", "滑动验证", "完成拼图")
REWARD_KEYS = ("今日已获赠币", "看小视频领好礼", "玩游戏领赠币", "获奖记录", "明日再来")

# 检测容忍（2026-12-08 实机，runtime/logs/daily/ads.log）：验证弹窗有约 7s 的渲染/过渡
# 时间——OCR 早就看到「安全验证 / 拖动下方滑块完成拼图」，轨道却还没画出来：
#   09:05:35 [r1] OCR 命中 → 09:05:37 [r1] track=(0,0,0,0) → 09:05:38 [r2] 同样
#   → 「连续 2 轮检测不到轨道 → 放弃」，rc=2 只用 8.0s；两次共 16s 就
#   BLOCKED_BY_CAPTCHA。同一页面 09:13:48 才 detect=FOUND（OCR 后约 7s）。
# 因此把「连续检测不到即放弃」的阈值从 2 提到 4（每轮仍等 DETECT_RETRY_GAP=2s，
# 纯等待上限 (4-1)*2=6s，加 OCR 耗时单次尝试约 12s），verdict 语义不变。
DETECT_FAIL_STREAK = 4
DETECT_RETRY_GAP = 2.0


def ocr_texts(client, shot) -> list:
    ocr = client.recognize("OCR", {}, shot)
    dd = ocr.detail if isinstance(ocr.detail, dict) else {}
    items = dd.get("all") or dd.get("boxes") or dd.get("items") or []
    return [str(i.get("text", "")) for i in items if isinstance(i, dict)]


def snap(client, tag: str):
    """截图 → 保存 → detect_slide → OCR。返回 (detection, texts)。"""
    s = client.screencap()
    # Maa Screenshot.data 在部分运行时是 RGBA 裸像素，不能直接交给
    # cv2.imdecode。统一走 Screenshot.save() 让运行时编码成 PNG，再读回
    # 字节；同时保留一份轮次截图，便于失败后复盘。
    with tempfile.TemporaryDirectory(prefix="qqreader-captcha-") as temp_dir:
        temp_path = Path(temp_dir) / f"autocap_{tag}.png"
        s.save(str(temp_path))
        png = temp_path.read_bytes()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"autocap_{tag}.png").write_bytes(png)
    print(f"[screenshot] {OUT / f'autocap_{tag}.png'}", flush=True)
    return detect_slide(png), ocr_texts(client, s), png


def device_scale(adb: str, dev: str, png: bytes) -> tuple:
    """截图坐标 → 设备坐标的换算系数。

    活体实证（2026-10-25）：`detect_slide` 吃的是 Maa 截图 720x1280，返回的
    slider_center 也是 720 空间；但 `sendevent`/`input` 只认设备原生 900x1600。
    直接把 720 坐标喂给 sendevent，手指会落在 (206,784) 而不是 (258,980)——差了
    近百像素，落在滑块上方空白处，于是 6 轮检测结果字节级一致（拼图连重新
    随机化都没有，说明事件根本没碰到滑块），全部被误判成「滑动被拒」。
    """
    import subprocess as _sp
    import cv2
    import numpy as _np

    img = cv2.imdecode(_np.frombuffer(png, _np.uint8), cv2.IMREAD_COLOR)
    shot_w = int(img.shape[1]) if img is not None else 0
    shot_h = int(img.shape[0]) if img is not None else 0
    out = _sp.run([adb, "-s", dev, "shell", "wm", "size"],
                  capture_output=True, text=True, timeout=20).stdout or ""
    import re as _re
    m = _re.search(r"(\d+)x(\d+)", out)
    if not m or shot_w == 0:
        return (1.0, 1.0)
    dev_w, dev_h = int(m.group(1)), int(m.group(2))
    return (dev_w / shot_w, dev_h / shot_h)


def classify(texts: list) -> tuple:
    joined = " ".join(texts)
    return (
        any(k in joined for k in CAPTCHA_KEYS),
        any(k in joined for k in REWARD_KEYS),
    )


def send_input_swipe(adb: str, dev: str, sx: int, sy: int, dx: int,
                     duration_ms: int = 700) -> bool:
    """`adb shell input swipe` 兜底滑动（MuMu 对 sendevent MT 协议不响应时用它）。

    2026-11-24 13:54 实测：同一坐标 (168,819)+271px，sendevent 6 轮全无反应，
    input swipe 一次就把滑块拖到位、安全验证消失、账户随后结算。
    """
    try:
        proc = subprocess.run(
            [adb, "-s", dev, "shell", "input", "swipe",
             str(int(sx)), str(int(sy)), str(int(sx + dx)), str(int(sy)),
             str(int(duration_ms))],
            capture_output=True, text=True, errors="replace", timeout=60)
        ok = proc.returncode == 0
        if not ok:
            print(f"[swipe] input swipe rc={proc.returncode} "
                  f"{(proc.stderr or '').strip()[:120]}", flush=True)
        return ok
    except Exception as exc:  # noqa: BLE001
        print(f"[swipe] input swipe 失败：{type(exc).__name__}: {exc}", flush=True)
        return False


def slider_moved(before, after, tol: int = 2) -> bool:
    """滑块有没有真的动。检测不到滑块（found=False）视为界面已变（多半已通过）。"""
    if after is None or not getattr(after, "found", False):
        return True
    bx, by = before.slider_center
    ax, ay = after.slider_center
    return abs(ax - bx) > tol or abs(ay - by) > tol


def main() -> int:
    parser = argparse.ArgumentParser(description="活体滑块验证码自动求解")
    parser.add_argument("--config", default="configs/qqreader.local.json")
    parser.add_argument("--max-rounds", type=int, default=6)
    parser.add_argument("--settle", type=float, default=2.5)
    args = parser.parse_args()

    config = load_config(args.config)
    adb = config.machine.adb_path
    dev = config.machine.adb_address
    # Maa 之前必须先确保设备在线（否则 connect 直接 4000）。
    # resolve_device 会自愈，并在 MuMu 换端口时返回真实 serial。
    real = resolve_device(adb, dev, vm_index=getattr(config.machine, "emulator_vm_index", None))
    if real is None:
        return 2
    if real != dev:
        print(f"[init] 配置 adb_address={dev} 已失效，改用 {real}")
        dev = real
    client = build_maa_client(config)
    client.connect()
    history = []
    try:
        tdev = get_touch_dev(adb, dev)
        print(f"[init] 触屏设备: {tdev}")
        if not tdev:
            return 1

        redetect_streak = 0
        for round_no in range(1, args.max_rounds + 1):
            d, texts, png = snap(client, f"r{round_no}_pre")
            print(f"[r{round_no}] OCR_PRE={' | '.join(texts)}", flush=True)
            cap_on, reward_on = classify(texts)
            print(
                f"[r{round_no}] detect={'FOUND' if d.found else d.error}"
                f" track={d.track} slider={d.slider} center={d.slider_center}"
                f" dist={d.distance} | CAPTCHA_ON={cap_on} REWARD={reward_on}"
            )
            if not cap_on:
                print(f"[r{round_no}] 验证码文案已消失，无需滑动")
                history.append((round_no, 0, "ALREADY_GONE"))
                break
            if not d.found:
                # 过渡态（2026-12-08）：能走到这里说明 OCR 仍判 CAPTCHA_ON=True，只是
                # 轨道还没渲染出来 → 等 2s 重截图再试；连续 DETECT_FAIL_STREAK 轮
                # 检测不到才放弃（WAIT_REDETECT=继续等、DETECT_FAIL=放弃，语义不变）。
                redetect_streak += 1
                if redetect_streak >= DETECT_FAIL_STREAK:
                    print(f"[r{round_no}] 连续 {redetect_streak} 轮检测不到轨道 → 放弃")
                    history.append((round_no, 0, "DETECT_FAIL"))
                    break
                print(f"[r{round_no}] 过渡态：第 {redetect_streak}/{DETECT_FAIL_STREAK} 轮"
                      f"未检测到轨道（CAPTCHA_ON=True）→ {DETECT_RETRY_GAP:g}s 后重截图",
                      flush=True)
                time.sleep(DETECT_RETRY_GAP)
                history.append((round_no, 0, "WAIT_REDETECT"))
                continue
            redetect_streak = 0

            sx, sy = d.slider_center
            dx = d.distance
            kx, ky = device_scale(adb, dev, png)
            if (kx, ky) != (1.0, 1.0):
                sx, sy = int(round(sx * kx)), int(round(sy * ky))
                dx = int(round(dx * kx))
                print(f"[r{round_no}] 坐标换算 截图→设备 x{kx:.3f}/y{ky:.3f}"
                      f" → 起点({sx},{sy}) 位移{dx}px")
            print(f"[r{round_no}] sendevent 拟人滑动: ({sx},{sy}) + {dx}px")
            send(adb, dev, tdev, [(3, 57, 0), (3, 53, sx), (3, 54, sy), (1, 330, 1), (0, 0, 0)])
            time.sleep(0.05)
            last_x, last_y = sx, sy
            for x, y, dt in human_track(sx, sy, dx):
                send(adb, dev, tdev, [(3, 53, x), (3, 54, y), (0, 0, 0)])
                last_x, last_y = x, y
                time.sleep(dt / 1000.0)
            time.sleep(random.uniform(0.08, 0.2))
            send(adb, dev, tdev, [(3, 57, -1), (1, 330, 0), (0, 0, 0)])
            print(f"[r{round_no}] MOTION start=({sx},{sy}) end=({last_x},{last_y}) distance={last_x-sx}px", flush=True)
            time.sleep(args.settle)

            d2, texts2, _ = snap(client, f"r{round_no}_post")
            print(f"[r{round_no}] OCR_POST={' | '.join(texts2)}", flush=True)
            cap_on2, reward_on2 = classify(texts2)
            if not cap_on2:
                verdict = "SOLVED" if reward_on2 else "SOLVED_NO_REWARD_TEXT"
                history.append((round_no, dx, verdict))
                print(f"[r{round_no}] post: CAPTCHA_ON=False REWARD={reward_on2} → {verdict}")
                break
            # 事件到底有没有被接收？滑块没动 = 注入无效（不是答案错），换 input swipe。
            if not slider_moved(d, d2):
                print(f"[r{round_no}] 事件未生效：滑块仍停在 {d2.slider_center}"
                      f"（与滑动前 {d.slider_center} 一致）→ 改用 input swipe 重试", flush=True)
                history.append((round_no, dx, "EVENT_NOT_DELIVERED"))
                if send_input_swipe(adb, dev, sx, sy, dx):
                    time.sleep(args.settle)
                    d3, texts3, _ = snap(client, f"r{round_no}_post_swipe")
                    print(f"[r{round_no}] OCR_POST_SWIPE={' | '.join(texts3)}", flush=True)
                    cap_on3, reward_on3 = classify(texts3)
                    if not cap_on3:
                        verdict = "SOLVED" if reward_on3 else "SOLVED_NO_REWARD_TEXT"
                        history.append((round_no, dx, verdict + "_VIA_INPUT_SWIPE"))
                        print(f"[r{round_no}] post(input swipe): CAPTCHA_ON=False "
                              f"REWARD={reward_on3} → {verdict}_VIA_INPUT_SWIPE", flush=True)
                        break
                    history.append((round_no, dx, "REJECTED_INPUT_SWIPE"))
                    print(f"[r{round_no}] post(input swipe): 验证码仍在 → 下一轮", flush=True)
                    continue
            history.append((round_no, dx, "REJECTED_REDETECT"))
            print(f"[r{round_no}] post: 验证码仍在 → 拼图已重新随机化，下一轮重检测")
        else:
            print(f"[done] {args.max_rounds} 轮用尽，验证码仍在")

        print("\n===== 轮次汇总 (round, distance_px, verdict) =====")
        for row in history:
            print("   ", row)
        solved = bool(history) and (
            str(history[-1][2]).startswith("SOLVED") or history[-1][2] == "ALREADY_GONE"
        )
        print(f"[result] {'✅ 验证码已消失' if solved else '❌ 未通过'}")
        return 0 if solved else 2
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
