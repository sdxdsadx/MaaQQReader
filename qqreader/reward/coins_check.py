"""终局「今日已获赠币」实机确认。

每日串行流程结束时，若存在未完成子项（例如广告停在 11/12），在关停模拟器前
回到 QQ 阅读福利页读取顶部「今日已获赠币」数值并落盘截图证据：
严格高于阈值（默认 150，即 coins > 150）才判定为达标；验证码、无法读取、
或数值 ≤ 阈值均不放行，防止假绿。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from ..maa.client import Box, MaaClient, Screenshot
from .nav import (
    DEFAULT_NAV_DIAG_DIR,
    _CAPTCHA_MARKERS,
    _contains_any,
    _joined,
    goto_reward_page_result,
)

OcrBox = Tuple[str, Box]
Sleep = Callable[[float], None]

DAILY_COINS_SUCCESS_THRESHOLD = 150

_INLINE_COIN_RE = re.compile(r"今日已获赠币\s*(\d{1,6})")
_ADJACENT_INT_RE = re.compile(r"^\s*(\d{1,6})\s*[?？]?\s*$")


class DailyCoinsVerdict(str, Enum):
    PASSED = "PASSED"
    BELOW_THRESHOLD = "BELOW_THRESHOLD"
    CAPTCHA = "CAPTCHA"
    UNREADABLE = "UNREADABLE"


@dataclass(frozen=True)
class DailyCoinsResult:
    verdict: DailyCoinsVerdict
    coins: Optional[int]
    threshold: int
    reason: str
    evidence: Optional[Path] = None
    last_ocr: Tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return (
            self.verdict is DailyCoinsVerdict.PASSED
            and self.coins is not None
            and self.coins > self.threshold
        )


def parse_today_coins(boxes: Sequence[OcrBox]) -> Optional[int]:
    """从福利页 OCR 框提取「今日已获赠币」整数值。

    兼容两种常见 OCR 切分：
    1. 同框输出，如 ``"今日已获赠币 174"`` / ``"今日已获赠币174"``；
    2. 分框输出，左侧 ``"今日已获赠币"`` 与右侧同行大号数字 ``"174"``。
    """
    for text, _ in boxes:
        match = _INLINE_COIN_RE.search(text)
        if match:
            return int(match.group(1))

    label_boxes = [box for text, box in boxes if "今日已获赠币" in text]
    if not label_boxes:
        return None

    for lx, ly, lw, lh in label_boxes:
        label_cy = ly + lh / 2.0
        label_right = lx + lw
        candidates: list[tuple[float, int]] = []
        for text, (bx, by, bw, bh) in boxes:
            m = _ADJACENT_INT_RE.match(text)
            if not m:
                continue
            if by >= 450:
                continue
            box_cy = by + bh / 2.0
            if abs(box_cy - label_cy) > 45:
                continue
            dx = bx - label_right
            if dx < -20 or dx > 260:
                continue
            candidates.append((abs(dx), int(m.group(1))))
        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]
    return None


def _ocr_with_shot(client: MaaClient) -> Tuple[Screenshot, Tuple[OcrBox, ...]]:
    shot = client.screencap()
    result = client.recognize("OCR", {}, shot)
    return shot, tuple((text, box) for text, box in result.text_boxes())


def _save_evidence(
    shot: Optional[Screenshot],
    evidence_dir: Optional[Path],
    tag: str,
) -> Optional[Path]:
    if shot is None or evidence_dir is None:
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return shot.save(Path(evidence_dir) / f"daily_coins_{stamp}_{tag}.png")


def _nav_diag_dir(evidence_dir: Optional[Path]) -> Path:
    """导航诊断目录：与 daily_coins 证据目录并列，不写进仓库默认位置。"""
    if evidence_dir is None:
        return DEFAULT_NAV_DIAG_DIR
    return Path(evidence_dir).parent / "nav_diag"


def _save_ocr_text(
    boxes: Sequence[OcrBox], evidence_dir: Optional[Path], tag: str
) -> Optional[Path]:
    """把一帧 OCR 全文落到证据目录；写不进去只告警。"""
    if evidence_dir is None:
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = Path(evidence_dir) / f"daily_coins_{stamp}_{tag}.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(chr(10).join(text for text, _ in boxes), encoding="utf-8")
        return path
    except Exception as exc:  # noqa: BLE001 - 证据失败不改变判定
        print(f"[coins] WARN OCR 文本写入失败 {path.name}: {exc}", flush=True)
        return None


def check_daily_coins(
    client: MaaClient,
    *,
    package: str = "com.qq.reader",
    threshold: int = DAILY_COINS_SUCCESS_THRESHOLD,
    evidence_dir: Optional[Path] = None,
    max_nav_steps: int = 12,
    max_scroll_top: int = 3,
    sleep: Sleep = time.sleep,
) -> DailyCoinsResult:
    """导航到福利页顶部，实机读取「今日已获赠币」并按 ``coins > threshold`` 判定。"""
    shot, boxes = _ocr_with_shot(client)
    if _contains_any(_joined(boxes), _CAPTCHA_MARKERS):
        evidence = _save_evidence(shot, evidence_dir, "CAPTCHA")
        return DailyCoinsResult(
            verdict=DailyCoinsVerdict.CAPTCHA,
            coins=None,
            threshold=threshold,
            reason="终局赠币校验遇到验证码，停止操作",
            evidence=evidence,
            last_ocr=tuple(t for t, _ in boxes),
        )

    nav_dir = _nav_diag_dir(evidence_dir)
    nav = goto_reward_page_result(
        client, max_steps=min(6, max_nav_steps), sleep=sleep, diag_dir=nav_dir
    )
    if not nav.ok and not nav.blocked_by_captcha:
        shot, boxes = _ocr_with_shot(client)
        if _contains_any(_joined(boxes), _CAPTCHA_MARKERS):
            evidence = _save_evidence(shot, evidence_dir, "CAPTCHA")
            return DailyCoinsResult(
                verdict=DailyCoinsVerdict.CAPTCHA,
                coins=None,
                threshold=threshold,
                reason="终局赠币校验遇到验证码，停止操作",
                evidence=evidence,
                last_ocr=tuple(t for t, _ in boxes),
            )
        # 广告死页收尾可能执行过 am force-stop，拉起一次 QQ 阅读后再回福利页。
        try:
            client.stop_app(package)
        except Exception:  # noqa: BLE001
            pass
        sleep(1.0)
        client.start_app(package)
        sleep(4.0)
        nav = goto_reward_page_result(
            client, max_steps=max_nav_steps, sleep=sleep, diag_dir=nav_dir
        )

    if not nav.ok and not nav.blocked_by_captcha:
        # 2026-12-11：判 UNREADABLE 前再导航一次。当天 09:55 同一页能读到
        # 「今日已获赠币134」，10:26 却直接 UNREADABLE——单帧 / 慢页面会把
        # 福利页当成「进不去」，先重试再下结论。
        nav = goto_reward_page_result(
            client, max_steps=max_nav_steps, sleep=sleep, diag_dir=nav_dir
        )

    if nav.blocked_by_captcha:
        shot, boxes = _ocr_with_shot(client)
        evidence = _save_evidence(shot, evidence_dir, "CAPTCHA")
        _save_ocr_text(boxes, evidence_dir, "CAPTCHA")
        return DailyCoinsResult(
            verdict=DailyCoinsVerdict.CAPTCHA,
            coins=None,
            threshold=threshold,
            reason=f"终局赠币校验遇到验证码，停止操作；导航诊断={nav.evidence}",
            evidence=evidence,
            last_ocr=tuple(t for t, _ in boxes),
        )

    if not nav.ok:
        shot, boxes = _ocr_with_shot(client)
        verdict = (
            DailyCoinsVerdict.CAPTCHA
            if _contains_any(_joined(boxes), _CAPTCHA_MARKERS)
            else DailyCoinsVerdict.UNREADABLE
        )
        reason = (
            "终局赠币校验遇到验证码，停止操作"
            if verdict is DailyCoinsVerdict.CAPTCHA
            else "未能进入福利页读取今日已获赠币"
        )
        reason += f"；导航原因={nav.outcome.value}:{nav.reason}；导航诊断={nav.evidence}"
        evidence = _save_evidence(shot, evidence_dir, verdict.value)
        _save_ocr_text(boxes, evidence_dir, verdict.value)
        return DailyCoinsResult(
            verdict=verdict,
            coins=None,
            threshold=threshold,
            reason=reason,
            evidence=evidence,
            last_ocr=tuple(t for t, _ in boxes),
        )

    shot, boxes = _ocr_with_shot(client)
    coins = parse_today_coins(boxes)
    for _ in range(max_scroll_top):
        if _contains_any(_joined(boxes), _CAPTCHA_MARKERS):
            evidence = _save_evidence(shot, evidence_dir, "CAPTCHA")
            return DailyCoinsResult(
                verdict=DailyCoinsVerdict.CAPTCHA,
                coins=None,
                threshold=threshold,
                reason="福利页出现验证码，停止操作",
                evidence=evidence,
                last_ocr=tuple(t for t, _ in boxes),
            )
        if coins is not None:
            break
        client.swipe(360, 420, 360, 1080, 400)
        sleep(1.2)
        shot, boxes = _ocr_with_shot(client)
        coins = parse_today_coins(boxes)

    if _contains_any(_joined(boxes), _CAPTCHA_MARKERS):
        evidence = _save_evidence(shot, evidence_dir, "CAPTCHA")
        return DailyCoinsResult(
            verdict=DailyCoinsVerdict.CAPTCHA,
            coins=None,
            threshold=threshold,
            reason="福利页出现验证码，停止操作",
            evidence=evidence,
            last_ocr=tuple(t for t, _ in boxes),
        )

    if coins is None:
        evidence = _save_evidence(shot, evidence_dir, "UNREADABLE")
        _save_ocr_text(boxes, evidence_dir, "UNREADABLE")
        return DailyCoinsResult(
            verdict=DailyCoinsVerdict.UNREADABLE,
            coins=None,
            threshold=threshold,
            reason="已在福利页但未识别到今日已获赠币数值",
            evidence=evidence,
            last_ocr=tuple(t for t, _ in boxes),
        )

    if coins > threshold:
        evidence = _save_evidence(shot, evidence_dir, f"PASS_{coins}")
        return DailyCoinsResult(
            verdict=DailyCoinsVerdict.PASSED,
            coins=coins,
            threshold=threshold,
            reason=f"今日已获赠币 {coins} > {threshold}，满足成功标准",
            evidence=evidence,
            last_ocr=tuple(t for t, _ in boxes),
        )

    evidence = _save_evidence(shot, evidence_dir, f"LOW_{coins}")
    return DailyCoinsResult(
        verdict=DailyCoinsVerdict.BELOW_THRESHOLD,
        coins=coins,
        threshold=threshold,
        reason=f"今日已获赠币 {coins} <= {threshold}，未达成功标准",
        evidence=evidence,
        last_ocr=tuple(t for t, _ in boxes),
    )
