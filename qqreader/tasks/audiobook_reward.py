"""听书完成后的暂停、定向领奖与页面证据确认。"""
from __future__ import annotations

import re
import time
from pathlib import Path

from ..maa.adb import run_adb
from ..reward.nav import goto_reward_page
from ..runner.handoff import HandoffVerdict, check_handoff
from .reading_reward import RewardCaptchaBlocked, checked_reward_boxes


def audiobook_row(boxes):
    return next((box for text, box in boxes if "每日听书" in text), None)


def audiobook_claim(boxes):
    row = audiobook_row(boxes)
    if row is None:
        return None
    return next((box for text, box in boxes
                 if text.strip() in {"立即领取", "领取"}
                 and box[0] >= 480 and abs(box[1] - row[1]) <= 80), None)


def audiobook_done(boxes):
    row = audiobook_row(boxes)
    if row is None:
        return False
    return any((re.fullmatch(r"已领\s*20\s*赠币", text.strip())
                or text.strip() in {"明日再来", "已领取", "今日已完成"})
               and abs(box[1] - row[1]) <= 80 for text, box in boxes)


def pause_audiobook(client, machine) -> bool:
    # KEYCODE_MEDIA_PAUSE 是幂等暂停，不能用会把已暂停音频重新播放的 toggle。
    client.click_key(127)
    time.sleep(1)
    result = run_adb(str(machine.adb_path), "-s", machine.adb_address,
                     "shell", "dumpsys", "media_session")
    if result is None or result.returncode != 0:
        print("[听书暂停] 无法读取设备播放状态", flush=True)
        return False
    session = re.search(r"package=com\.qq\.reader\b.*?state=PlaybackState\s*\{state=(\d+)",
                        result.stdout, re.S)
    paused = session is None or session.group(1) != "3"
    print("[听书暂停] " + ("已确认停止播放" if paused else "仍在播放，暂停未生效"), flush=True)
    return paused


def claim_audiobook_rewards(client, screenshot_dir: Path, *, package: str) -> bool:
    screenshot_dir = Path(screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    # 不假设上一流程已回书架；可能仍是播放页、书籍页或奖励页。
    checked_reward_boxes(client)
    if not goto_reward_page(client):
        handoff = check_handoff(client, package=package)
        if handoff.verdict is HandoffVerdict.CAPTCHA:
            raise RewardCaptchaBlocked(handoff.reason)
        if handoff.verdict is not HandoffVerdict.READY or not goto_reward_page(client):
            print("[听书领取] 无法确认奖励页入口", flush=True)
            return False
    stamp = time.strftime("%Y%m%d_%H%M%S")
    clicked = 0
    for scroll in range(9):
        boxes = checked_reward_boxes(client)
        if audiobook_done(boxes):
            client.screencap().save(screenshot_dir / f"audiobook_reward_{stamp}_after.png")
            print("[听书领取] 每日听书行已确认已领取", flush=True)
            return True
        button = audiobook_claim(boxes)
        if button is not None and clicked < 3:
            client.screencap().save(screenshot_dir / f"audiobook_reward_{stamp}_before.png")
            x, y, width, height = button
            client.click(x + width // 2, y + height // 2)
            clicked += 1
            time.sleep(2)
            continue
        if audiobook_row(boxes) is not None:
            if clicked >= 3:
                break
            # 时长同步稍慢时退出再进入，只认同一行状态，不能把周任务当成每日奖励。
            time.sleep(5)
            client.click_key(4)
            time.sleep(1)
            if not goto_reward_page(client):
                break
        elif scroll < 8:
            client.swipe(360, 1050, 360, 500, 500)
            time.sleep(1)
    client.screencap().save(screenshot_dir / f"audiobook_reward_{stamp}_unconfirmed.png")
    print("[听书领取] 未确认每日听书奖励已领取，保留截图", flush=True)
    return False
