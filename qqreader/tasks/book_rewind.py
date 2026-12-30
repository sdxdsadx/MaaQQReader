"""已读完整本书目回跳开头（Path A：书架长按 → 查看详情 → 目录 → 第1章）。

纯 OCR 判定与安全不变量与 ADB/MAA I/O 解耦：本模块不依赖 Pillow 或任何设备通道，
仅复用 :data:`qqreader.maa.client.Box` 与 :data:`qqreader.page.captcha_markers.CAPTCHA_MARKERS`。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional, Sequence, Tuple

from qqreader.maa.client import Box
from qqreader.page.captcha_markers import CAPTCHA_MARKERS

OcrBox = Tuple[str, Box]


class RewindStatus(str, Enum):
    REWINDED = "rewinded"
    FALLBACK_REVERSE = "fallback_reverse"
    CAPTCHA_BLOCKED = "captcha_blocked"


@dataclass(frozen=True)
class RewindResult:
    status: RewindStatus
    reason: str
    chapter_label: str = ""
    steps_taken: Tuple[str, ...] = ()


LONG_PRESS_FORBIDDEN_LABELS: Tuple[str, ...] = (
    "删除",
    "移出",
    "清空",
    "购买",
    "订阅",
    "充值",
    "登录",
    "分享",
    "邀请",
    "置顶",
    "分组至",
)
DETAIL_ENTRY_LABELS: Tuple[str, ...] = ("查看详情", "书籍详情", "作品详情")
DETAIL_PAGE_MARKERS: Tuple[str, ...] = (
    "目录",
    "简介",
    "完结",
    "连载",
    "免费阅读",
    "加书架",
    "在书架",
    "台在书架",
)
CATALOG_ENTRY_LABELS: Tuple[str, ...] = ("目录", "查看目录")
FIRST_CHAPTER_RE = re.compile(r"^第\s*[1一]\s*章")
FALLBACK_START_RE = re.compile(r"^(?:序章|楔子|引子|扉页)")
CATALOG_COUNT_RE = re.compile(r"(?:完结|连载)?共\s*\d+\s*章")

_EDIT_MODE_PEER_MARKERS: Tuple[str, ...] = ("相似书", "分组至", "置顶")
_WS_RE = re.compile(r"\s+")


def _compact(text: str) -> str:
    return _WS_RE.sub("", text)


def _has_forbidden(compact_text: str) -> bool:
    return any(bad in compact_text for bad in LONG_PRESS_FORBIDDEN_LABELS)


def _find_captcha_marker(boxes: Sequence[OcrBox]) -> Optional[str]:
    for text, _ in boxes:
        for marker in CAPTCHA_MARKERS:
            if marker in text:
                return marker
    return None


def long_press_point_for_book(book_box: Box) -> Tuple[int, int]:
    """根据书架书名框估算长按落点（三列宫格上移到封面中部，宽行直接点框中心）。"""
    x, y, w, h = book_box
    if w <= 220:
        return (x + w // 2, max(160, y - 130))
    return (x + w // 2, y + h // 2)


def is_shelf_edit_mode(boxes: Sequence[OcrBox]) -> bool:
    """判断当前是否已进入书架长按编辑态。"""
    has_select_all = False
    has_detail = False
    has_peer = False
    for text, box in boxes:
        y = box[1]
        compact = _compact(text)
        if y < 120 and "全选" in compact:
            has_select_all = True
        if y > 1050:
            if "查看详情" in compact:
                has_detail = True
            if any(marker in compact for marker in _EDIT_MODE_PEER_MARKERS):
                has_peer = True
    return has_select_all or (has_detail and has_peer)


def find_detail_button(boxes: Sequence[OcrBox]) -> Optional[OcrBox]:
    """仅在书架编辑态下查找左下安全区（y > 1050 且 x < 240）的「查看详情」按钮。"""
    if not is_shelf_edit_mode(boxes):
        return None
    for text, box in boxes:
        x, y, _w, _h = box
        if not (y > 1050 and x < 240):
            continue
        compact = _compact(text)
        if _has_forbidden(compact):
            continue
        if any(label in compact for label in DETAIL_ENTRY_LABELS):
            return (text, box)
    return None


def is_expected_book_detail(
    boxes: Sequence[OcrBox], allowed_keywords: Sequence[str]
) -> bool:
    """确认书籍详情页属于白名单书目且具备详情页特征文案。"""
    joined = "".join(_compact(text) for text, _ in boxes)
    keywords = [_compact(kw) for kw in allowed_keywords if _compact(kw)]
    if not keywords or not any(kw in joined for kw in keywords):
        return False
    return any(marker in joined for marker in DETAIL_PAGE_MARKERS)


def find_catalog_button(boxes: Sequence[OcrBox]) -> Optional[OcrBox]:
    """在详情页中部（200 <= y <= 1150）查找目录入口，优先精确「目录/查看目录」。"""
    exact: Optional[OcrBox] = None
    arrow_label: Optional[OcrBox] = None
    count_match: Optional[OcrBox] = None
    for text, box in boxes:
        y = box[1]
        if not (200 <= y <= 1150):
            continue
        compact = _compact(text)
        if not compact or _has_forbidden(compact):
            continue
        if compact in CATALOG_ENTRY_LABELS:
            if exact is None:
                exact = (text, box)
        elif compact.rstrip(">›〉》") in CATALOG_ENTRY_LABELS:
            if arrow_label is None:
                arrow_label = (text, box)
        elif CATALOG_COUNT_RE.search(compact):
            if count_match is None:
                count_match = (text, box)
    return exact or arrow_label or count_match


def find_ascending_toggle(boxes: Sequence[OcrBox]) -> Optional[OcrBox]:
    """检测目录页右上角排序按钮：显示「倒序」说明已是正序，显示「正序」则返回该按钮。"""
    asc_candidate: Optional[OcrBox] = None
    for text, box in boxes:
        x, y, _w, _h = box
        if not (x >= 450 and 35 < y <= 130):
            continue
        compact = _compact(text)
        if "倒序" in compact:
            return None
        if "正序" in compact and asc_candidate is None:
            asc_candidate = (text, box)
    return asc_candidate


def find_first_chapter(boxes: Sequence[OcrBox]) -> Optional[OcrBox]:
    """在目录列表区（110 <= y <= 1180）优先定位第1章，其次序章/楔子/引子/扉页。"""
    first_matches: list[OcrBox] = []
    fallback_matches: list[OcrBox] = []
    for text, box in boxes:
        y = box[1]
        if not (110 <= y <= 1180):
            continue
        compact = _compact(text)
        if _has_forbidden(compact) or "下载" in compact:
            continue
        if FIRST_CHAPTER_RE.search(compact):
            first_matches.append((text, box))
        elif FALLBACK_START_RE.search(compact):
            fallback_matches.append((text, box))
    if first_matches:
        return min(first_matches, key=lambda item: item[1][1])
    if fallback_matches:
        return min(fallback_matches, key=lambda item: item[1][1])
    return None


def rewind_finished_book_to_start(
    book_box: Box,
    allowed_keywords: Sequence[str],
    *,
    ocr_boxes: Callable[[], Sequence[OcrBox]],
    long_press: Callable[[int, int, int], None],
    tap_box: Callable[[Box], None],
    press_back: Callable[[], None],
    wait_reader_page: Callable[[float], bool],
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> RewindResult:
    """将书架上已读完整本的白名单书目回跳到第一章并进入正文页。

    任意一帧 OCR 检出验证码时立即返回 ``CAPTCHA_BLOCKED`` 且不调用 ``press_back``。
    其余非验证码阻断统一返回 ``FALLBACK_REVERSE``，由上层回退到向后回翻。
    """
    steps: list[str] = []

    def _captcha_result(boxes: Sequence[OcrBox], stage: str) -> Optional[RewindResult]:
        marker = _find_captcha_marker(boxes)
        if marker is None:
            return None
        return RewindResult(
            status=RewindStatus.CAPTCHA_BLOCKED,
            reason=f"{stage}检测到验证码（{marker}），停止回跳并等待人工处理",
            steps_taken=tuple(steps),
        )

    lp_x, lp_y = long_press_point_for_book(book_box)
    log(f"已读完整本回跳：长按书目 ({lp_x},{lp_y}) 1200ms")
    long_press(lp_x, lp_y, 1200)
    steps.append(f"long_press({lp_x},{lp_y})")
    sleep(1.5)

    edit_boxes = ocr_boxes()
    blocked = _captcha_result(edit_boxes, "书架编辑态")
    if blocked is not None:
        return blocked

    detail_btn = find_detail_button(edit_boxes)
    if detail_btn is None:
        if is_shelf_edit_mode(edit_boxes):
            press_back()
            steps.append("press_back(exit_edit_mode)")
        return RewindResult(
            status=RewindStatus.FALLBACK_REVERSE,
            reason="书架编辑态未找到左下安全的「查看详情」按钮",
            steps_taken=tuple(steps),
        )

    log(f"已读完整本回跳：点击「{detail_btn[0]}」box={detail_btn[1]}")
    tap_box(detail_btn[1])
    steps.append(f"tap({detail_btn[0]})")
    sleep(2.0)

    detail_boxes = ocr_boxes()
    blocked = _captcha_result(detail_boxes, "书籍详情页")
    if blocked is not None:
        return blocked

    if not is_expected_book_detail(detail_boxes, allowed_keywords):
        press_back()
        steps.append("press_back(unexpected_detail)")
        return RewindResult(
            status=RewindStatus.FALLBACK_REVERSE,
            reason="书籍详情页未匹配目标白名单书目",
            steps_taken=tuple(steps),
        )

    catalog_btn = find_catalog_button(detail_boxes)
    if catalog_btn is None:
        press_back()
        steps.append("press_back(no_catalog)")
        return RewindResult(
            status=RewindStatus.FALLBACK_REVERSE,
            reason="书籍详情页未找到「目录」入口",
            steps_taken=tuple(steps),
        )

    log(f"已读完整本回跳：点击目录入口「{catalog_btn[0]}」box={catalog_btn[1]}")
    tap_box(catalog_btn[1])
    steps.append(f"tap({catalog_btn[0]})")
    sleep(2.0)

    catalog_boxes = ocr_boxes()
    blocked = _captcha_result(catalog_boxes, "目录页")
    if blocked is not None:
        return blocked

    toggle = find_ascending_toggle(catalog_boxes)
    if toggle is not None:
        log(f"已读完整本回跳：目录为倒序，点击「{toggle[0]}」切换正序")
        tap_box(toggle[1])
        steps.append(f"tap({toggle[0]})")
        sleep(1.2)
        catalog_boxes = ocr_boxes()
        blocked = _captcha_result(catalog_boxes, "目录切换正序后")
        if blocked is not None:
            return blocked

    chapter = find_first_chapter(catalog_boxes)
    if chapter is None:
        press_back()
        press_back()
        steps.append("press_back(unwind_catalog_detail)")
        return RewindResult(
            status=RewindStatus.FALLBACK_REVERSE,
            reason="目录页未找到第1章或开篇章节入口",
            steps_taken=tuple(steps),
        )

    log(f"已读完整本回跳：点击首章「{chapter[0]}」box={chapter[1]}")
    tap_box(chapter[1])
    steps.append(f"tap({chapter[0]})")
    if wait_reader_page(10.0):
        return RewindResult(
            status=RewindStatus.REWINDED,
            reason=f"已回跳至 {chapter[0]}",
            chapter_label=chapter[0],
            steps_taken=tuple(steps),
        )
    return RewindResult(
        status=RewindStatus.FALLBACK_REVERSE,
        reason=f"点击 {chapter[0]} 后未进入正文页",
        chapter_label=chapter[0],
        steps_taken=tuple(steps),
    )


__all__ = [
    "CATALOG_COUNT_RE",
    "CATALOG_ENTRY_LABELS",
    "DETAIL_ENTRY_LABELS",
    "DETAIL_PAGE_MARKERS",
    "FALLBACK_START_RE",
    "FIRST_CHAPTER_RE",
    "LONG_PRESS_FORBIDDEN_LABELS",
    "OcrBox",
    "RewindResult",
    "RewindStatus",
    "find_ascending_toggle",
    "find_catalog_button",
    "find_detail_button",
    "find_first_chapter",
    "is_expected_book_detail",
    "is_shelf_edit_mode",
    "long_press_point_for_book",
    "rewind_finished_book_to_start",
]
