"""每周阅读 600 分钟 +100 赠币：解析、智能配额、阅读核验与领奖。"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from ..maa.client import Box, MaaClient
from ..reward.nav import ensure_reward_page, save_screenshot_safe
from ..workflow import CHINA_TIMEZONE, business_day
from .reading_reward import RewardCaptchaBlocked, checked_reward_boxes, parse_coin_total

OcrBox = Tuple[str, Box]
Sleep = Callable[[float], None]

WEEKLY_ROW_TITLE_RE = re.compile(r"每周阅读\s*600\s*分钟")
WEEKLY_REMAINING_RE = re.compile(r"(?:再读|还需|还差|剩余)\s*(\d+(?:\.\d+)?)\s*分钟")
WEEKLY_CLAIM_BTN_RE = re.compile(r"^(?:领取|立即领取|领\s*\d+\s*赠币)[>＞›]?$")
WEEKLY_CLAIMED_AMOUNT_RE = re.compile(r"已领\s*100\s*赠币")

_ROW_TOP_MARGIN = 30
_ROW_BOTTOM_MARGIN = 100
_BUTTON_MIN_X = 460
_NEIGHBOR_ROW_MARKERS = ("每日听书", "每日阅读领", "每周5天听书", "看小视频领好礼")
_CLAIMED_LABELS = frozenset(("已领取", "下周再来", "本周已完成"))
_BOTTOM_MARKERS = ("抽奖回馈", "回到顶部", "本月签满10天", "连续签到180天")


@dataclass(frozen=True)
class WeeklyReadingRowStatus:
    """福利页「每周阅读600分钟 +100赠币」行解析结果。"""

    found: bool
    remaining_minutes: Optional[int] = None
    claim_button: Optional[OcrBox] = None
    claimed: bool = False
    row_y: Optional[int] = None
    row_texts: Tuple[str, ...] = ()


@dataclass(frozen=True)
class WeeklyReadingResult:
    """单次每周阅读任务执行结论。"""

    succeeded: bool
    status: str
    reason: str
    planned_minutes: int = 0
    before_remaining: Optional[int] = None
    after_remaining: Optional[int] = None
    weekly_claimed: bool = False
    truncated_by_explicit_cap: bool = False
    exit_code: int = 0
    before_screenshot: Optional[Path] = None
    after_screenshot: Optional[Path] = None


def normalize_reward_ocr(text: str) -> str:
    """归一化奖励页已观测到的单字 OCR 误读。"""
    return (
        text.replace(" ", "")
        .replace("赠市", "赠币")
        .replace("赠巾", "赠币")
        .replace("增币", "赠币")
        .replace("赞币", "赠币")
    )


def parse_weekly_reading_row(boxes: Sequence[OcrBox]) -> WeeklyReadingRowStatus:
    """仅在「每周阅读600分钟」同行带内解析剩余分钟、领取按钮与已领状态。"""
    anchor: Optional[OcrBox] = None
    for item in boxes:
        if WEEKLY_ROW_TITLE_RE.search(normalize_reward_ocr(item[0])):
            anchor = item
            break
    if anchor is None:
        return WeeklyReadingRowStatus(found=False)

    row_y = anchor[1][1]
    row_items: list[OcrBox] = []
    for text, box in boxes:
        if not (row_y - _ROW_TOP_MARGIN <= box[1] <= row_y + _ROW_BOTTOM_MARGIN):
            continue
        norm = normalize_reward_ocr(text)
        if any(marker in norm for marker in _NEIGHBOR_ROW_MARKERS):
            continue
        row_items.append((text, box))

    claim_button: Optional[OcrBox] = None
    for text, box in row_items:
        norm = normalize_reward_ocr(text)
        if box[0] >= _BUTTON_MIN_X and WEEKLY_CLAIM_BTN_RE.fullmatch(norm):
            claim_button = (text, box)
            break

    remaining_minutes: Optional[int] = None
    for text, _box in row_items:
        match = WEEKLY_REMAINING_RE.search(normalize_reward_ocr(text))
        if match:
            remaining_minutes = math.ceil(float(match.group(1)))
            break

    joined = " ".join(normalize_reward_ocr(text) for text, _ in row_items)
    claimed = False
    if claim_button is None:
        if (
            any(normalize_reward_ocr(text) in _CLAIMED_LABELS for text, _ in row_items)
            or any(label in joined for label in ("本周已完成", "下周再来"))
            or WEEKLY_CLAIMED_AMOUNT_RE.search(joined) is not None
        ):
            claimed = True

    return WeeklyReadingRowStatus(
        found=True,
        remaining_minutes=remaining_minutes,
        claim_button=claim_button,
        claimed=claimed,
        row_y=row_y,
        row_texts=tuple(text for text, _ in row_items),
    )


def plan_weekly_reading_minutes(
    remaining_minutes: int | float,
    biz_day: date,
    *,
    max_daily_minutes: float = 75,
    daily_baseline_credit: float = 33,
    sunday_buffer: int = 3,
    explicit_cap_minutes: Optional[float] = None,
) -> int:
    """按业务日计算今日建议补读分钟数（与每日 35 分钟阅读协同凑满 600）。"""
    rem = float(remaining_minutes)
    if rem <= 0:
        return 0
    weekday = biz_day.weekday()  # 周一=0 .. 周日=6
    future_days = 6 - weekday
    slots_left = future_days + 1
    if future_days == 0:
        needed = math.ceil(rem) + int(sunday_buffer)
    else:
        net_extra = rem - future_days * float(daily_baseline_credit)
        if net_extra <= 0:
            return 0
        needed = math.ceil(net_extra / slots_left)
        if rem <= needed + 3:
            needed += 2
    cap = float(max_daily_minutes)
    if explicit_cap_minutes is not None and float(explicit_cap_minutes) > 0:
        cap = min(cap, float(explicit_cap_minutes))
    return max(1, min(needed, int(math.ceil(cap))))


def plan_weekly_burst_minutes(
    remaining_minutes: int | float,
    cal_day: date,
    *,
    today_daily_done: bool = False,
    max_session_minutes: float = 210,
    daily_baseline_credit: float = 33,
    sunday_buffer: int = 3,
) -> int:
    """按自然日（00:00 换日/换周）计算集中补读应跑分钟数（1~2 晚追完额外额度）。"""
    rem = float(remaining_minutes)
    if rem <= 0:
        return 0
    weekday = cal_day.weekday()  # 周一=0 .. 周日=6
    remaining_daily_runs = max(0, (6 - weekday) if today_daily_done else (7 - weekday))
    if remaining_daily_runs == 0:
        needed = math.ceil(rem) + int(sunday_buffer)
    else:
        net_extra = math.ceil(rem - remaining_daily_runs * float(daily_baseline_credit))
        if net_extra <= 0:
            return 0
        needed = net_extra
    return max(0, min(needed, int(math.ceil(max_session_minutes))))


def split_burst_waves(total_minutes: int, max_wave_minutes: int = 75) -> Tuple[int, ...]:
    """将集中补读总时长均匀拆分为不超过 ``max_wave_minutes`` 的多波。"""
    total = int(total_minutes)
    if total <= 0:
        return ()
    cap = max(1, int(max_wave_minutes))
    waves = math.ceil(total / cap)
    base, rem = divmod(total, waves)
    return tuple(base + (1 if i < rem else 0) for i in range(waves))


def _save_shot(client: MaaClient, path: Path) -> Optional[Path]:
    return save_screenshot_safe(client, path, tag="weekly-reading")


def _save_ocr(boxes: Sequence[OcrBox], path: Path) -> None:
    try:
        path.write_text("\n".join(text for text, _ in boxes), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[weekly-reading] WARN OCR 写入失败 {path.name}: {exc}", flush=True)


def _locate_weekly_row(
    client: MaaClient,
    screenshot_dir: Path,
    *,
    package: str = "com.qq.reader",
    max_scrolls: int = 10,
    sleep: Sleep = time.sleep,
) -> Tuple[WeeklyReadingRowStatus, Tuple[OcrBox, ...]]:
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
                "每周阅读导航遇到验证码：" + (nav.last_ocr[0] if nav.last_ocr else nav.reason)
            )
        raise RuntimeError(f"无法进入福利页：{nav.reason}（诊断={nav.evidence}）")

    last_boxes: Tuple[OcrBox, ...] = ()
    for _step in range(max_scrolls):
        boxes = checked_reward_boxes(client)
        last_boxes = boxes
        row = parse_weekly_reading_row(boxes)
        if row.found:
            if row.row_y is not None and row.row_y > 1080:
                client.swipe(360, 980, 360, 680, 400)
                sleep(1.0)
                boxes = checked_reward_boxes(client)
                last_boxes = boxes
                nudged = parse_weekly_reading_row(boxes)
                if nudged.found:
                    return nudged, boxes
            return row, boxes

        joined = " ".join(normalize_reward_ocr(t) for t, _ in boxes)
        go_top = next((b for t, b in boxes if t.strip() == "回到顶部"), None)
        if go_top is not None:
            client.click(go_top[0] + go_top[2] // 2, go_top[1] + go_top[3] // 2)
            sleep(1.2)
            continue
        if any(marker in joined for marker in _BOTTOM_MARKERS):
            client.swipe(360, 360, 360, 1080, 500)
        else:
            client.swipe(360, 1040, 360, 520, 450)
        sleep(1.0)

    return WeeklyReadingRowStatus(found=False), last_boxes


def _claim_weekly_reward(
    client: MaaClient,
    screenshot_dir: Path,
    stamp: str,
    row: WeeklyReadingRowStatus,
    boxes: Sequence[OcrBox],
    *,
    package: str = "com.qq.reader",
    sleep: Sleep = time.sleep,
) -> Tuple[bool, str, Optional[Path]]:
    assert row.claim_button is not None
    before_coins = parse_coin_total(boxes)
    _btn_text, (bx, by, bw, bh) = row.claim_button
    client.click(bx + bw // 2, by + bh // 2)
    sleep(2.0)

    after_coins = before_coins
    for attempt in range(3):
        cur_boxes = checked_reward_boxes(client)
        cur_row = parse_weekly_reading_row(cur_boxes)
        c = parse_coin_total(cur_boxes)
        if c is not None:
            after_coins = c
        grew = before_coins is not None and after_coins is not None and after_coins > before_coins
        if cur_row.claimed or grew:
            after_shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_after.png")
            detail = "页面显示已领取/下周再来" if cur_row.claimed else f"赠币 {before_coins} → {after_coins}"
            return True, f"每周600分钟奖励领取成功：{detail}", after_shot
        if attempt < 2:
            client.click_key(4)
            sleep(1.2)
            _cur, _boxes = _locate_weekly_row(
                client, screenshot_dir, package=package, sleep=sleep
            )
            if _cur.claimed:
                after_shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_after.png")
                return True, "每周600分钟奖励领取成功：刷新后确认已领取", after_shot
            c2 = parse_coin_total(_boxes)
            if before_coins is not None and c2 is not None and c2 > before_coins:
                after_shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_after.png")
                return True, f"每周600分钟奖励领取成功：赠币 {before_coins} → {c2}", after_shot

    after_shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_claim_unverified.png")
    return False, "点击每周600分钟领取按钮后未确认已领取或赠币增长", after_shot


def run_weekly_reading(
    client_factory: Callable[[], MaaClient],
    screenshot_dir: Path,
    read_runner: Callable[[int], int],
    *,
    package: str = "com.qq.reader",
    max_daily_minutes: float = 75.0,
    explicit_cap_minutes: Optional[float] = None,
    sync_retries: int = 3,
    sync_wait_seconds: float = 20.0,
    at: Optional[datetime] = None,
    sleep: Sleep = time.sleep,
    initial_client: Optional[MaaClient] = None,
) -> WeeklyReadingResult:
    """读取每周600分钟进度 → 智能补读 → 复核剩余分钟下降或领满 +100 赠币。"""
    screenshot_dir = Path(screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    biz_day = business_day(at or datetime.now(CHINA_TIMEZONE))

    client = initial_client if initial_client is not None else client_factory()
    try:
        if initial_client is None:
            client.connect()
        row, boxes = _locate_weekly_row(client, screenshot_dir, package=package, sleep=sleep)
        if not row.found:
            shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_not_found.png")
            _save_ocr(boxes, screenshot_dir / f"weekly_reading_{stamp}_not_found.txt")
            return WeeklyReadingResult(
                succeeded=False,
                status="ROW_NOT_FOUND",
                reason="福利页未找到「每周阅读600分钟」任务行",
                exit_code=2,
                before_screenshot=shot,
            )

        before_shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_before.png")
        if row.claimed:
            return WeeklyReadingResult(
                succeeded=True,
                status="ALREADY_CLAIMED",
                reason="本周600分钟阅读奖励已领取",
                weekly_claimed=True,
                before_screenshot=before_shot,
                after_screenshot=before_shot,
            )
        if row.claim_button is not None:
            ok, reason, after_shot = _claim_weekly_reward(
                client, screenshot_dir, stamp, row, boxes, package=package, sleep=sleep
            )
            return WeeklyReadingResult(
                succeeded=ok,
                status="CLAIMED" if ok else "CLAIM_UNVERIFIED",
                reason=reason,
                weekly_claimed=ok,
                exit_code=0 if ok else 2,
                before_screenshot=before_shot,
                after_screenshot=after_shot,
            )
        if row.remaining_minutes is None:
            shot = _save_shot(client, screenshot_dir / f"weekly_reading_{stamp}_unreadable.png")
            _save_ocr(boxes, screenshot_dir / f"weekly_reading_{stamp}_unreadable.txt")
            return WeeklyReadingResult(
                succeeded=False,
                status="UNREADABLE",
                reason="无法解析每周阅读600分钟剩余分钟：" + " / ".join(row.row_texts),
                exit_code=2,
                before_screenshot=shot or before_shot,
            )

        before_remaining = row.remaining_minutes
        full_planned = plan_weekly_reading_minutes(
            before_remaining,
            biz_day,
            max_daily_minutes=max_daily_minutes,
        )
        planned = plan_weekly_reading_minutes(
            before_remaining,
            biz_day,
            max_daily_minutes=max_daily_minutes,
            explicit_cap_minutes=explicit_cap_minutes,
        )
        truncated = explicit_cap_minutes is not None and planned < full_planned
        if planned <= 0:
            return WeeklyReadingResult(
                succeeded=True,
                status="PACING_COVERED",
                reason=(
                    f"本周剩余 {before_remaining} 分钟，后续常规每日阅读可覆盖，"
                    "今日无需额外补读"
                ),
                planned_minutes=0,
                before_remaining=before_remaining,
                after_remaining=before_remaining,
                before_screenshot=before_shot,
                after_screenshot=before_shot,
            )
    finally:
        client.close()

    print(
        f"[weekly-reading] 业务日={biz_day.isoformat()} 剩余={before_remaining}分钟 "
        f"计划补读={planned}分钟（完整配额={full_planned}，截断={truncated}）",
        flush=True,
    )
    read_code = int(read_runner(planned))
    if read_code != 0:
        return WeeklyReadingResult(
            succeeded=False,
            status="READ_FAILED",
            reason=f"每周补读子进程失败（exit={read_code}）",
            planned_minutes=planned,
            before_remaining=before_remaining,
            truncated_by_explicit_cap=truncated,
            exit_code=read_code,
            before_screenshot=before_shot,
        )

    verify_client = client_factory()
    try:
        verify_client.connect()
        last_after: Optional[int] = None
        last_boxes: Tuple[OcrBox, ...] = ()
        for attempt in range(max(1, int(sync_retries) + 1)):
            after_row, last_boxes = _locate_weekly_row(
                verify_client, screenshot_dir, package=package, sleep=sleep
            )
            if after_row.found:
                if after_row.claimed:
                    after_shot = _save_shot(
                        verify_client, screenshot_dir / f"weekly_reading_{stamp}_after.png"
                    )
                    return WeeklyReadingResult(
                        succeeded=True,
                        status="ALREADY_CLAIMED",
                        reason=f"补读 {planned} 分钟后确认本周600分钟奖励已领取",
                        planned_minutes=planned,
                        before_remaining=before_remaining,
                        after_remaining=0,
                        weekly_claimed=True,
                        truncated_by_explicit_cap=truncated,
                        before_screenshot=before_shot,
                        after_screenshot=after_shot,
                    )
                if after_row.claim_button is not None:
                    ok, reason, after_shot = _claim_weekly_reward(
                        verify_client, screenshot_dir, stamp, after_row, last_boxes,
                        package=package, sleep=sleep,
                    )
                    return WeeklyReadingResult(
                        succeeded=ok,
                        status="CLAIMED" if ok else "CLAIM_UNVERIFIED",
                        reason=f"补读 {planned} 分钟后{reason}",
                        planned_minutes=planned,
                        before_remaining=before_remaining,
                        after_remaining=0 if ok else after_row.remaining_minutes,
                        weekly_claimed=ok,
                        truncated_by_explicit_cap=truncated,
                        exit_code=0 if ok else 2,
                        before_screenshot=before_shot,
                        after_screenshot=after_shot,
                    )
                if after_row.remaining_minutes is not None:
                    last_after = after_row.remaining_minutes
                    if last_after < before_remaining:
                        after_shot = _save_shot(
                            verify_client, screenshot_dir / f"weekly_reading_{stamp}_after.png"
                        )
                        delta = before_remaining - last_after
                        return WeeklyReadingResult(
                            succeeded=True,
                            status="PROGRESSED",
                            reason=(
                                f"本周阅读推进已实证：{before_remaining} → {last_after} 分钟"
                                f"（减少 {delta} 分钟，计划 {planned} 分钟）"
                            ),
                            planned_minutes=planned,
                            before_remaining=before_remaining,
                            after_remaining=last_after,
                            truncated_by_explicit_cap=truncated,
                            before_screenshot=before_shot,
                            after_screenshot=after_shot,
                        )
            if attempt < int(sync_retries):
                print(
                    f"[weekly-reading] 时长尚未同步（before={before_remaining}, after={last_after}），"
                    f"等待 {sync_wait_seconds:g}s 后刷新",
                    flush=True,
                )
                sleep(float(sync_wait_seconds))
                verify_client.click_key(4)
                sleep(1.2)

        unverified_shot = _save_shot(
            verify_client, screenshot_dir / f"weekly_reading_{stamp}_unverified.png"
        )
        _save_ocr(last_boxes, screenshot_dir / f"weekly_reading_{stamp}_unverified.txt")
        return WeeklyReadingResult(
            succeeded=False,
            status="PROGRESS_UNVERIFIED",
            reason=(
                f"补读 {planned} 分钟后未确认剩余分钟下降"
                f"（before={before_remaining}, after={last_after}）"
            ),
            planned_minutes=planned,
            before_remaining=before_remaining,
            after_remaining=last_after,
            truncated_by_explicit_cap=truncated,
            exit_code=2,
            before_screenshot=before_shot,
            after_screenshot=unverified_shot,
        )
    finally:
        verify_client.close()


__all__ = [
    "WeeklyReadingResult",
    "WeeklyReadingRowStatus",
    "normalize_reward_ocr",
    "parse_weekly_reading_row",
    "plan_weekly_burst_minutes",
    "plan_weekly_reading_minutes",
    "run_weekly_reading",
    "split_burst_waves",
]
