"""听书完成后的暂停、定向领奖与页面证据确认。"""
from __future__ import annotations

import re
import time
from pathlib import Path

from ..maa.adb import run_adb
from ..reward.nav import goto_reward_page_result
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


QQ_MEDIA_STATE_RE = re.compile(
    r"package=com\.qq\.reader\b(?:(?!package=)[\s\S])*?state=PlaybackState\s*\{state=(\d+)"
)
_QQ_MEDIA_STATE_RE = QQ_MEDIA_STATE_RE
_BOTTOM_REWARD_MARKERS = ("抽奖回馈", "回到顶部", "本周签满7天", "本月签满10天", "连续签到180天")
_TOP_REWARD_MARKERS = ("今日已获赠币", "每日阅读", "看小视频领好礼", "今日还可领")


def pause_audiobook(client, machine) -> bool:
    # KEYCODE_MEDIA_PAUSE 是幂等暂停，不能用会把已暂停音频重新播放的 toggle。
    for attempt in range(3):
        if attempt > 0:
            run_adb(
                str(machine.adb_path),
                "-s",
                machine.adb_address,
                "shell",
                "input",
                "keyevent",
                "127",
            )
        client.click_key(127)
        time.sleep(1)
        result = run_adb(
            str(machine.adb_path),
            "-s",
            machine.adb_address,
            "shell",
            "dumpsys",
            "media_session",
        )
        if result is None or result.returncode != 0:
            print("[听书暂停] 无法读取设备播放状态", flush=True)
            return False
        session = _QQ_MEDIA_STATE_RE.search(result.stdout or "")
        paused = session is None or session.group(1) != "3"
        if paused:
            print("[听书暂停] 已确认停止播放", flush=True)
            return True
    print("[听书暂停] 仍在播放，暂停未生效", flush=True)
    return False


def _save_reward_shot(client, path: Path) -> Path | None:
    """保存领奖过程截图；写图异常仅告警，不中断领奖流程。"""
    try:
        shot = client.screencap()
        shot.save(path)
        return path
    except Exception as exc:  # noqa: BLE001
        print(f"[听书领取] WARN 截图保存失败 {path.name}: {exc}", flush=True)
        return None


def _save_entry_failure(
    client,
    screenshot_dir: Path,
    stamp: str,
    *,
    outcome: str,
    nav_evidence,
    texts: tuple = (),
) -> None:
    """入口失败留证：before 截图 + OCR 全文 + 可区分的失败原因。

    写证据永远不能改变失败结论：截图/识别/落盘任何一步出错都只告警。
    2026-12-11 08:21 实机里入口失败只打了一行日志，当天没有任何
    ``audiobook_reward_*`` 截图，复盘只能靠猜。
    """
    png = screenshot_dir / f"audiobook_reward_{stamp}_entry_failed.png"
    txt = screenshot_dir / f"audiobook_reward_{stamp}_entry_failed.txt"
    shot = None
    try:
        shot = client.screencap()
    except Exception as exc:  # noqa: BLE001 - 设备截屏故障本身要如实报出
        print(f"[听书领取] 入口失败，且无法截图（设备截屏故障）：{exc}", flush=True)
    if shot is not None:
        try:
            shot.save(png)
        except Exception as exc:  # noqa: BLE001 - 证据失败不得中断
            print(f"[听书领取] WARN 入口失败截图写入失败 {png.name}: {exc}", flush=True)
        try:
            texts = tuple(text for text, _ in client.recognize("OCR", {}, shot).text_boxes())
        except Exception as exc:  # noqa: BLE001
            print(f"[听书领取] WARN 入口失败 OCR 失败：{exc}", flush=True)
    if texts:
        print(f"[听书领取] 入口失败页面文案首行：{texts[0]}", flush=True)
        print("[听书领取] 入口失败页面 OCR：" + " / ".join(texts[:12]), flush=True)
        try:
            txt.write_text(chr(10).join(texts), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"[听书领取] WARN 入口失败 OCR 文本写入失败 {txt.name}: {exc}", flush=True)
    else:
        print("[听书领取] 入口失败页面无任何 OCR 文字（黑屏 / 过渡帧 / 截屏失败）", flush=True)
    print(
        f"[听书领取] 无法确认奖励页入口：{outcome}；导航诊断={nav_evidence}；截图={png}",
        flush=True,
    )


def claim_audiobook_rewards(client, screenshot_dir: Path, *, package: str) -> bool:
    screenshot_dir = Path(screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    nav_diag = screenshot_dir / "nav_diag"
    # 不假设上一流程已回书架；可能仍是播放页、书籍页或奖励页。
    checked_reward_boxes(client)
    nav = goto_reward_page_result(client, diag_dir=nav_diag)
    if not nav.ok:
        # 验证码必须和「未知页耗尽」分开：前者交 CaptchaGuard，后者只是没走到。
        if nav.blocked_by_captcha:
            _save_entry_failure(
                client, screenshot_dir, stamp,
                outcome="验证码阻塞", nav_evidence=nav.evidence, texts=nav.last_ocr,
            )
            raise RewardCaptchaBlocked(
                "听书领奖入口遇到验证码：" + (nav.last_ocr[0] if nav.last_ocr else nav.reason)
            )
        handoff = check_handoff(client, package=package)
        if handoff.verdict is HandoffVerdict.CAPTCHA:
            _save_entry_failure(
                client, screenshot_dir, stamp,
                outcome="交接检查验证码", nav_evidence=handoff.evidence,
                texts=handoff.last_ocr,
            )
            raise RewardCaptchaBlocked(handoff.reason)
        if handoff.verdict is not HandoffVerdict.READY:
            _save_entry_failure(
                client, screenshot_dir, stamp,
                outcome=f"交接未回到书架({handoff.verdict.value})",
                nav_evidence=nav.evidence, texts=nav.last_ocr,
            )
            print("[听书领取] 无法确认奖励页入口", flush=True)
            return False
        nav = goto_reward_page_result(client, diag_dir=nav_diag)
        if not nav.ok:
            _save_entry_failure(
                client, screenshot_dir, stamp,
                outcome=nav.outcome.value, nav_evidence=nav.evidence, texts=nav.last_ocr,
            )
            if nav.blocked_by_captcha:
                raise RewardCaptchaBlocked(
                    "听书领奖入口遇到验证码：" + (nav.last_ocr[0] if nav.last_ocr else nav.reason)
                )
            print("[听书领取] 无法确认奖励页入口", flush=True)
            return False
    clicked = 0
    scroll_up = False
    scrolled_for_clipped_row = False
    for scroll in range(12):
        boxes = checked_reward_boxes(client)
        if audiobook_done(boxes):
            _save_reward_shot(client, screenshot_dir / f"audiobook_reward_{stamp}_after.png")
            print("[听书领取] 每日听书行已确认已领取", flush=True)
            return True
        button = audiobook_claim(boxes)
        if button is not None and clicked < 3:
            _save_reward_shot(client, screenshot_dir / f"audiobook_reward_{stamp}_before.png")
            x, y, width, height = button
            client.click(x + width // 2, y + height // 2)
            clicked += 1
            time.sleep(2)
            continue
        row = audiobook_row(boxes)
        if row is not None:
            if clicked >= 3:
                break
            if row[1] > 1080 and not scrolled_for_clipped_row and scroll < 11:
                scrolled_for_clipped_row = True
                client.swipe(360, 980, 360, 680, 400)
                time.sleep(1)
                continue
            # 时长同步稍慢时退出再进入，只认同一行状态，不能把周任务当成每日奖励。
            time.sleep(5)
            client.click_key(4)
            time.sleep(1)
            retry = goto_reward_page_result(client, diag_dir=nav_diag)
            if not retry.ok:
                if retry.blocked_by_captcha:
                    _save_entry_failure(
                        client, screenshot_dir, stamp,
                        outcome="重进奖励页验证码", nav_evidence=retry.evidence,
                        texts=retry.last_ocr,
                    )
                    raise RewardCaptchaBlocked(
                        "听书领奖重进福利页遇到验证码："
                        + (retry.last_ocr[0] if retry.last_ocr else retry.reason)
                    )
                print(
                    f"[听书领取] 重进福利页失败：{retry.reason}；诊断={retry.evidence}",
                    flush=True,
                )
                break
            scrolled_for_clipped_row = False
        elif scroll < 11:
            at_top = any(
                marker in text for text, _ in boxes for marker in _TOP_REWARD_MARKERS
            )
            at_bottom = (
                not at_top
                and any(
                    marker in text for text, _ in boxes for marker in _BOTTOM_REWARD_MARKERS
                )
            )
            if at_bottom:
                go_top = next(
                    (box for text, box in boxes if text.strip() == "回到顶部"),
                    None,
                )
                if go_top is not None:
                    gx, gy, gw, gh = go_top
                    client.click(gx + gw // 2, gy + gh // 2)
                    scroll_up = False
                else:
                    scroll_up = True
                    client.swipe(360, 380, 360, 1080, 500)
            elif scroll_up and at_top:
                scroll_up = False
                client.swipe(360, 1050, 360, 500, 500)
            elif scroll_up:
                client.swipe(360, 380, 360, 1080, 500)
            else:
                client.swipe(360, 1050, 360, 500, 500)
            time.sleep(1)
    _save_reward_shot(client, screenshot_dir / f"audiobook_reward_{stamp}_unconfirmed.png")
    print("[听书领取] 未确认每日听书奖励已领取，保留截图", flush=True)
    return False
