"""周日固定轮盘抽奖：仅操作「本周签满7天（×2）」与「每周5天听书30分钟（×1）」。

2026-12-22 实机探测确认：
福利页最底部「抽奖回馈礼献不停」（8 宫格奖品卡）内同时列出：
- 本周签满7天，抽奖机会+2（未达标：「再签N天」+灰「抽奖」；达标：「抽奖(0/2)」）
- 本月签满10天，抽奖机会+1（严禁点击）
- 每周5天听书30分钟，抽奖机会+1（未达标：「再听N天」+灰「今日已听」/上卡「查看奖品」）
- 连续签到180天，抽奖机会+2（严禁点击）
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from ..maa.client import Box, MaaClient
from ..page.blocking_popup import find_blocking_popup
from ..page.captcha_markers import has_captcha_boxes
from ..reward.nav import ensure_reward_page, save_screenshot_safe
from ..workflow import CHINA_TIMEZONE, business_day
from .reading_reward import RewardCaptchaBlocked, checked_reward_boxes

OcrBox = Tuple[str, Box]
Sleep = Callable[[float], None]

_BUTTON_MIN_X = 460
_ROW_TOP_MARGIN = 30
_ROW_BOTTOM_MARGIN = 95

_CHECKIN_7D_TITLE_RE = re.compile(r"本周签满\s*7\s*天")
_AUDIO_5D_TITLE_RE = re.compile(r"每周\s*5\s*天听书")
_CHECKIN_REMAINING_RE = re.compile(r"再签\s*\d+\s*天")
_AUDIO_REMAINING_RE = re.compile(r"再听\s*\d+\s*天")
_AUDIO_DONE_DAYS_RE = re.compile(r"已听\s*([5-9]|\d{2,})\s*天")
_COUNT_BTN_RE = re.compile(r"^抽奖\s*\(\s*(\d+)\s*/\s*(\d+)\s*\)$")

_FORBIDDEN_ROW_MARKERS = ("本月签满10天", "连续签到180天", "本周签满5天")
_ANY_LOTTERY_ROW_MARKERS = ("本周签满7天", "本月签满10天", "每周5天听书", "连续签到180天")
_DONE_BUTTONS = frozenset(("已抽奖", "下周再来", "已抽完", "已完成"))
_AUDIO_NOT_ELIGIBLE_BUTTONS = frozenset(("今日已听", "查看奖品"))
_SPIN_BUTTONS = frozenset(("抽奖", "去抽奖", "立即抽奖"))

_PRIZE_POPUP_MARKERS = ("恭喜获得", "恭喜中奖", "开心收下", "收下奖励", "已获得奖品", "抽中了")
_PRIZE_CONFIRM_LABELS = ("开心收下", "收下奖励", "收下", "我知道了", "知道了", "确定", "关闭")


@dataclass(frozen=True)
class LotteryRowStatus:
    """单个白名单抽奖目标行的解析状态。"""

    key: str
    found: bool
    state: str  # READY / ALREADY_DONE / NOT_ELIGIBLE / UNKNOWN / NOT_FOUND
    remaining_spins: int = 0
    button: Optional[OcrBox] = None
    row_y: Optional[int] = None
    row_texts: Tuple[str, ...] = ()


@dataclass(frozen=True)
class LotteryItemResult:
    """单个白名单抽奖目标的执行结果。"""

    key: str
    label: str
    status: str  # SPUN / ALREADY_DONE / NOT_ELIGIBLE / FAILED / NOT_FOUND
    spins_done: int = 0
    spins_target: int = 0
    reason: str = ""
    screenshot: Optional[Path] = None


@dataclass(frozen=True)
class SundayLotteryResult:
    """周日固定轮盘抽奖任务整体结果。"""

    succeeded: bool
    all_complete: bool
    reason: str
    items: Tuple[LotteryItemResult, ...] = ()
    screenshot: Optional[Path] = None


def is_sunday_business_day(at: Optional[datetime] = None) -> bool:
    """按北京时间 04:00 业务日判断当前是否为周日。"""
    return business_day(at or datetime.now(CHINA_TIMEZONE)).weekday() == 6


def _norm(text: str) -> str:
    return text.replace(" ", "").replace("（", "(").replace("）", ")")


def _extract_row_items(boxes: Sequence[OcrBox], title_re: re.Pattern[str]) -> Tuple[Optional[int], List[OcrBox]]:
    anchor: Optional[OcrBox] = None
    for item in boxes:
        norm = _norm(item[0])
        if any(bad in norm for bad in _FORBIDDEN_ROW_MARKERS):
            continue
        if title_re.search(norm):
            anchor = item
            break
    if anchor is None:
        return None, []
    row_y = anchor[1][1]
    next_row_y = min(
        (
            b[1]
            for t, b in boxes
            if b[1] > row_y + 20 and any(m in _norm(t) for m in _ANY_LOTTERY_ROW_MARKERS)
        ),
        default=None,
    )
    prev_row_y = max(
        (
            b[1]
            for t, b in boxes
            if b[1] < row_y - 20 and any(m in _norm(t) for m in _ANY_LOTTERY_ROW_MARKERS)
        ),
        default=None,
    )
    top = max(row_y - _ROW_TOP_MARGIN, prev_row_y + 40) if prev_row_y is not None else row_y - _ROW_TOP_MARGIN
    bottom = min(row_y + _ROW_BOTTOM_MARGIN, next_row_y - 8) if next_row_y is not None else row_y + _ROW_BOTTOM_MARGIN
    items: List[OcrBox] = []
    for text, box in boxes:
        if not (top <= box[1] <= bottom):
            continue
        norm = _norm(text)
        if any(bad in norm for bad in _FORBIDDEN_ROW_MARKERS):
            continue
        items.append((text, box))
    return row_y, items


def _right_button(items: Sequence[OcrBox], row_y: Optional[int] = None) -> Optional[OcrBox]:
    candidates = [item for item in items if item[1][0] >= _BUTTON_MIN_X]
    if not candidates:
        return None
    if row_y is not None:
        candidates.sort(key=lambda item: abs(item[1][1] - row_y))
    # 同行右侧可能偶现噪音字符，优先取可识别的按钮文案。
    for item in candidates:
        norm = _norm(item[0])
        if (
            norm in _DONE_BUTTONS
            or norm in _SPIN_BUTTONS
            or norm in _AUDIO_NOT_ELIGIBLE_BUTTONS
            or _COUNT_BTN_RE.fullmatch(norm)
        ):
            return item
    return None


def parse_checkin_7d_row(boxes: Sequence[OcrBox]) -> LotteryRowStatus:
    """解析「本周签满7天，抽奖机会+2」行（绝不串入「本月签满10天」）。"""
    row_y, items = _extract_row_items(boxes, _CHECKIN_7D_TITLE_RE)
    if row_y is None:
        return LotteryRowStatus(key="checkin_7d", found=False, state="NOT_FOUND")
    row_texts = tuple(t for t, _ in items)
    joined = " ".join(_norm(t) for t in row_texts)
    btn = _right_button(items, row_y=row_y)
    btn_norm = _norm(btn[0]) if btn is not None else ""

    if btn_norm in _DONE_BUTTONS or "已抽完" in joined or "已抽奖" in joined:
        return LotteryRowStatus("checkin_7d", True, "ALREADY_DONE", 0, btn, row_y, row_texts)

    count_match = _COUNT_BTN_RE.fullmatch(btn_norm)
    if count_match:
        used, total = int(count_match.group(1)), int(count_match.group(2))
        if used >= total:
            return LotteryRowStatus("checkin_7d", True, "ALREADY_DONE", 0, btn, row_y, row_texts)
        return LotteryRowStatus("checkin_7d", True, "READY", total - used, btn, row_y, row_texts)

    if _CHECKIN_REMAINING_RE.search(joined):
        return LotteryRowStatus("checkin_7d", True, "NOT_ELIGIBLE", 0, btn, row_y, row_texts)

    if btn is not None and btn_norm in _SPIN_BUTTONS and "已获得抽奖机会" in joined:
        return LotteryRowStatus("checkin_7d", True, "READY", 2, btn, row_y, row_texts)

    return LotteryRowStatus("checkin_7d", True, "UNKNOWN", 0, btn, row_y, row_texts)


def parse_audiobook_5d_row(boxes: Sequence[OcrBox]) -> LotteryRowStatus:
    """解析「每周5天听书30分钟，抽奖机会+1」行（兼容底卡与上卡文案）。"""
    row_y, items = _extract_row_items(boxes, _AUDIO_5D_TITLE_RE)
    if row_y is None:
        return LotteryRowStatus(key="audiobook_5d", found=False, state="NOT_FOUND")
    row_texts = tuple(t for t, _ in items)
    joined = " ".join(_norm(t) for t in row_texts)
    btn = _right_button(items, row_y=row_y)
    btn_norm = _norm(btn[0]) if btn is not None else ""

    if btn_norm in _DONE_BUTTONS or "已抽奖" in joined or "已抽完" in joined:
        return LotteryRowStatus("audiobook_5d", True, "ALREADY_DONE", 0, btn, row_y, row_texts)

    if _AUDIO_REMAINING_RE.search(joined) or btn_norm in _AUDIO_NOT_ELIGIBLE_BUTTONS:
        return LotteryRowStatus("audiobook_5d", True, "NOT_ELIGIBLE", 0, btn, row_y, row_texts)

    count_match = _COUNT_BTN_RE.fullmatch(btn_norm)
    if count_match:
        used, total = int(count_match.group(1)), int(count_match.group(2))
        if used >= total:
            return LotteryRowStatus("audiobook_5d", True, "ALREADY_DONE", 0, btn, row_y, row_texts)
        return LotteryRowStatus("audiobook_5d", True, "READY", total - used, btn, row_y, row_texts)

    if btn is not None and btn_norm in _SPIN_BUTTONS and (
        _AUDIO_DONE_DAYS_RE.search(joined)
        or "可抽奖" in joined
        or "已获得抽奖" in joined
        or "清零" in joined
    ):
        return LotteryRowStatus("audiobook_5d", True, "READY", 1, btn, row_y, row_texts)

    return LotteryRowStatus("audiobook_5d", True, "UNKNOWN", 0, btn, row_y, row_texts)


def _save_shot(client: MaaClient, path: Path) -> Optional[Path]:
    return save_screenshot_safe(client, path, tag="sunday-lottery")


def _has_captcha(boxes: Sequence[OcrBox]) -> bool:
    return has_captcha_boxes(boxes)


def _read_raw_boxes(client: MaaClient) -> Tuple[OcrBox, ...]:
    shot = client.screencap()
    boxes = tuple(client.recognize("OCR", {}, shot).text_boxes())
    if _has_captcha(boxes):
        raise RewardCaptchaBlocked("周日抽奖遇到验证码，停止点击并保留现场")
    return boxes


def _prize_popup_visible(boxes: Sequence[OcrBox]) -> bool:
    joined = " ".join(_norm(t) for t, _ in boxes)
    return any(marker in joined for marker in _PRIZE_POPUP_MARKERS)


def _dismiss_prize_popup(client: MaaClient, boxes: Sequence[OcrBox]) -> bool:
    for label in _PRIZE_CONFIRM_LABELS:
        target = next((b for t, b in boxes if _norm(t) == label and 120 <= b[1] <= 1160), None)
        if target is not None:
            client.click(target[0] + target[2] // 2, target[1] + target[3] // 2)
            return True
    popup = find_blocking_popup(boxes)
    if popup is not None:
        client.click(*popup[1])
        return True
    return False


def _navigate_to_lottery_card(
    client: MaaClient,
    screenshot_dir: Path,
    *,
    package: str = "com.qq.reader",
    max_scrolls: int = 12,
    sleep: Sleep = time.sleep,
) -> Tuple[bool, Tuple[OcrBox, ...]]:
    nav = ensure_reward_page(
        client,
        package=package,
        diag_dir=screenshot_dir / "nav_diag",
        initial_steps=6,
        retry_steps=12,
        start_wait=3.5,
        sleep=sleep,
    )
    if not nav.ok:
        if nav.blocked_by_captcha:
            raise RewardCaptchaBlocked(
                "周日抽奖导航遇到验证码：" + (nav.last_ocr[0] if nav.last_ocr else nav.reason)
            )
        raise RuntimeError(f"无法进入福利页：{nav.reason}（诊断={nav.evidence}）")

    last_boxes: Tuple[OcrBox, ...] = ()
    view_prizes_clicked = False
    for _ in range(max_scrolls):
        boxes = checked_reward_boxes(client)
        last_boxes = boxes
        joined = " ".join(_norm(t) for t, _ in boxes)
        c_row = parse_checkin_7d_row(boxes)
        a_row = parse_audiobook_5d_row(boxes)
        both_in_view = (
            c_row.found
            and a_row.found
            and (c_row.row_y or 0) <= 1160
            and (a_row.row_y or 0) <= 1160
        )
        at_bottom_partial = "抽奖回馈" in joined and "回到顶部" in joined and (c_row.found or a_row.found)
        if both_in_view or at_bottom_partial:
            return True, boxes
        # 「查看奖品」可直达底部「抽奖回馈礼献不停」卡片（2026-12-22 实机确认）；
        # 仅点击一次，若页面未跳转则降级为下滑定位，避免耗尽循环。
        view_prizes = (
            None
            if view_prizes_clicked
            else next(
                (
                    b
                    for t, b in boxes
                    if _norm(t) == "查看奖品" and b[0] >= 460 and 200 <= b[1] <= 800
                ),
                None,
            )
        )
        if view_prizes is not None:
            view_prizes_clicked = True
            client.click(view_prizes[0] + view_prizes[2] // 2, view_prizes[1] + view_prizes[3] // 2)
            sleep(2.0)
            continue
        client.swipe(360, 1080, 360, 360, 500)
        sleep(1.2)
    return False, last_boxes


def _execute_target_spins(
    client: MaaClient,
    screenshot_dir: Path,
    stamp: str,
    *,
    key: str,
    label: str,
    parser: Callable[[Sequence[OcrBox]], LotteryRowStatus],
    max_spins: int,
    spin_wait_seconds: float = 15.0,
    poll_interval: float = 1.2,
    sleep: Sleep = time.sleep,
    initial_boxes: Optional[Sequence[OcrBox]] = None,
) -> LotteryItemResult:
    boxes = tuple(initial_boxes) if initial_boxes is not None else checked_reward_boxes(client)
    status = parser(boxes)
    if not status.found:
        return LotteryItemResult(key, label, "NOT_FOUND", 0, max_spins, f"未在抽奖区找到「{label}」行")
    if status.state == "ALREADY_DONE":
        shot = _save_shot(client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_done.png")
        return LotteryItemResult(key, label, "ALREADY_DONE", 0, max_spins, f"{label} 本周已抽完", shot)
    if status.state == "NOT_ELIGIBLE":
        shot = _save_shot(client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_ineligible.png")
        return LotteryItemResult(
            key,
            label,
            "NOT_ELIGIBLE",
            0,
            max_spins,
            f"{label} 未达标，不点击（{' / '.join(status.row_texts)}）",
            shot,
        )
    if status.state != "READY" or status.button is None:
        shot = _save_shot(client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_unknown.png")
        return LotteryItemResult(
            key,
            label,
            "FAILED",
            0,
            max_spins,
            f"{label} 状态无法确认（{' / '.join(status.row_texts)}）",
            shot,
        )

    spins_to_run = min(max_spins, max(0, status.remaining_spins))
    spins_done = 0
    last_shot: Optional[Path] = None
    for spin_idx in range(1, spins_to_run + 1):
        if spin_idx == 1:
            before_status = status
        else:
            boxes = checked_reward_boxes(client)
            before_status = parser(boxes)
        if before_status.state == "ALREADY_DONE":
            break
        if before_status.state != "READY" or before_status.button is None:
            last_shot = _save_shot(
                client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_spin{spin_idx}_missing.png"
            )
            return LotteryItemResult(
                key,
                label,
                "FAILED",
                spins_done,
                spins_to_run,
                f"{label} 第 {spin_idx} 次抽奖前按钮消失或状态异常（{' / '.join(before_status.row_texts)}）",
                last_shot,
            )

        last_shot = _save_shot(
            client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_spin{spin_idx}_before.png"
        )
        _btn_text, (bx, by, bw, bh) = before_status.button
        client.click(bx + bw // 2, by + bh // 2)

        prize_seen = False
        slept = 0.0
        wait_start = time.monotonic()
        while slept < spin_wait_seconds and (time.monotonic() - wait_start) < spin_wait_seconds:
            sleep(poll_interval)
            slept += poll_interval
            poll_boxes = _read_raw_boxes(client)
            if _prize_popup_visible(poll_boxes):
                prize_seen = True
                last_shot = _save_shot(
                    client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_spin{spin_idx}_prize.png"
                )
                _dismiss_prize_popup(client, poll_boxes)
                sleep(1.5)
                break
            mid_status = parser(poll_boxes)
            if mid_status.found and (
                mid_status.state == "ALREADY_DONE"
                or (
                    mid_status.state == "READY"
                    and mid_status.remaining_spins < before_status.remaining_spins
                )
            ):
                sleep(min(2.5, poll_interval * 2))
                break

        after_boxes = checked_reward_boxes(client)
        if _prize_popup_visible(after_boxes):
            prize_seen = True
            last_shot = _save_shot(
                client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_spin{spin_idx}_prize.png"
            )
            _dismiss_prize_popup(client, after_boxes)
            sleep(1.2)
            after_boxes = checked_reward_boxes(client)

        after_status = parser(after_boxes)
        last_shot = _save_shot(
            client, screenshot_dir / f"sunday_lottery_{stamp}_{key}_spin{spin_idx}_after.png"
        )
        count_dropped = (
            after_status.found
            and (
                after_status.state == "ALREADY_DONE"
                or (
                    after_status.state == "READY"
                    and after_status.remaining_spins < before_status.remaining_spins
                )
            )
        )
        if not prize_seen and not count_dropped:
            return LotteryItemResult(
                key,
                label,
                "FAILED",
                spins_done,
                spins_to_run,
                (
                    f"{label} 第 {spin_idx} 次点击后既无中奖弹窗也无次数减少，"
                    f"拒绝假绿（after={after_status.state}/{after_status.remaining_spins}）"
                ),
                last_shot,
            )
        spins_done += 1

    return LotteryItemResult(
        key,
        label,
        "SPUN",
        spins_done,
        spins_to_run,
        f"{label} 完成 {spins_done}/{spins_to_run} 次抽奖",
        last_shot,
    )


def run_sunday_lottery(
    client: MaaClient,
    screenshot_dir: Path,
    *,
    package: str = "com.qq.reader",
    force_any_day: bool = False,
    at: Optional[datetime] = None,
    spin_wait_seconds: float = 15.0,
    poll_interval: float = 1.2,
    sleep: Sleep = time.sleep,
) -> SundayLotteryResult:
    """执行周日固定轮盘抽奖（白名单：每周5天听书×1 + 本周签满7天×2）。"""
    now = at or datetime.now(CHINA_TIMEZONE)
    if not force_any_day and not is_sunday_business_day(now):
        return SundayLotteryResult(
            succeeded=True,
            all_complete=False,
            reason=f"非周日业务日（{business_day(now).isoformat()}），跳过周日抽奖",
            items=(),
        )

    screenshot_dir = Path(screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")

    found_card, boxes = _navigate_to_lottery_card(
        client, screenshot_dir, package=package, sleep=sleep
    )
    card_shot = _save_shot(client, screenshot_dir / f"sunday_lottery_{stamp}_card.png")
    if not found_card:
        return SundayLotteryResult(
            succeeded=False,
            all_complete=False,
            reason="福利页未定位到「抽奖回馈礼献不停」卡片",
            screenshot=card_shot,
        )

    results: List[LotteryItemResult] = []
    for idx, (key, label, parser, max_spins) in enumerate((
        ("audiobook_5d", "每周5天听书30分钟", parse_audiobook_5d_row, 1),
        ("checkin_7d", "本周签满7天", parse_checkin_7d_row, 2),
    )):
        results.append(
            _execute_target_spins(
                client,
                screenshot_dir,
                stamp,
                key=key,
                label=label,
                parser=parser,
                max_spins=max_spins,
                spin_wait_seconds=spin_wait_seconds,
                poll_interval=poll_interval,
                sleep=sleep,
                initial_boxes=boxes if idx == 0 else None,
            )
        )

    failed = [item for item in results if item.status in ("FAILED", "NOT_FOUND")]
    all_complete = all(item.status in ("SPUN", "ALREADY_DONE") for item in results)
    summary = "；".join(f"{item.label}:{item.status}({item.spins_done}/{item.spins_target})" for item in results)
    return SundayLotteryResult(
        succeeded=not failed,
        all_complete=all_complete,
        reason=summary,
        items=tuple(results),
        screenshot=card_shot or next((i.screenshot for i in reversed(results) if i.screenshot), None),
    )


__all__ = [
    "LotteryItemResult",
    "LotteryRowStatus",
    "SundayLotteryResult",
    "is_sunday_business_day",
    "parse_audiobook_5d_row",
    "parse_checkin_7d_row",
    "run_sunday_lottery",
]
