"""2026-11-07：等级页广告两类第三方落地页的退出判据。

当天 GameFlow 两轮 ``DailyLevelAdFlow`` 都失败，但失败现场是**两种不同的
第三方落地页**，旧判据一个都没接住：

1. run1（11:35，coin 行）停在第三方 App 内 WebView 的浏览奖励页：
   ``已浏览页面15秒，可获得奖励`` + ``点击允许打开微信`` + ``查看内容，获取奖励``，
   页头只有 ``く`` / ``X``。旧逻辑只认「您还未登录 / 请先登录」的登录落地页，
   这页一个分支都不匹配 → 状态 UNKNOWN → 原地 observe 74 次直到
   「等级广告单条等待超时」。
2. run2（13:06，points 行）停在淘宝闪购加速落地页：只有顶部合并成一条的
   ``去体验15秒可立即领奖|跳过``，没有「我要加速」「免看此广告」。
   旧 :func:`experience_exit_button` 因前置文案不齐而不认；随后盲点左上角
   (48,70) 与返回键都无效（该页无传统 X）→ 45 秒后
   ``ad_exit_unconfirmed: 关闭广告后 45 秒仍未确认返回奖励页``。

夹具是本机真实截图送 ``read()``（全屏 OCR）得到的真实框，不做任何构造。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from qqreader.tasks.level_ad import (  # noqa: E402
    experience_exit_button,
    experience_skip_button,
    is_level_page,
    level_row,
    webview_browse_landing,
    webview_landing_close,
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "level_thirdparty_landing_20261107.json")
    .read_text(encoding="utf-8")
)

Box = Tuple[int, int, int, int]


def frame(name: str) -> List[Tuple[str, Box]]:
    return [(text, tuple(box)) for text, box in FIXTURES[name]["boxes"]]


def center(box: Box) -> Tuple[int, int]:
    x, y, width, height = box
    return x + width // 2, y + height // 2


# ------------------------------------------------------- WebView 浏览奖励落地页


def test_webview_browse_landing_is_recognised() -> None:
    assert webview_browse_landing(frame("webview_browse_landing")) is True


def test_webview_landing_close_picks_header_x_not_return_arrow() -> None:
    boxes = frame("webview_browse_landing")
    close = webview_landing_close(boxes)
    assert close == (90, 53, 38, 33), close
    # 必须点在页头（y<110），且不误点顶部的返回箭头 `く`。
    cx, cy = center(close)
    assert cy < 110 and cx > center((41, 54, 29, 31))[0]


def test_webview_landing_negative_on_normal_ad_pages() -> None:
    """正常广告页与等级页都不能被判成 WebView 浏览落地页。"""
    assert webview_browse_landing(frame("taobao_flash_skip")) is False
    level_page = [("用户等级", (40, 60, 90, 30)), ("等级福利", (40, 300, 90, 30))]
    assert webview_browse_landing(level_page) is False


def test_webview_landing_falls_back_to_back_arrow() -> None:
    """只有返回箭头、没有 X 时也应给出可点的退出控件。"""
    boxes = [("く", (41, 54, 29, 31)), ("已浏览页面15秒，可获得奖励", (398, 56, 282, 26))]
    assert webview_landing_close(boxes) == (41, 54, 29, 31)


# ------------------------------------------------- 淘宝闪购「跳过」合并提示行


def test_taobao_flash_skip_targets_right_end_of_merged_label() -> None:
    boxes = frame("taobao_flash_skip")
    skip = experience_skip_button(boxes)
    assert skip is not None
    x, y, width, height = skip
    # 合并框是 (432,18,276,23)；跳过在右端两字宽 ≈46px。
    assert (x, y, width, height) == (662, 18, 46, 23), skip
    cx, cy = center(skip)
    assert 640 <= cx <= 706 and cy < 60
    # 关键：不能点到合并框中部的提示文字（那里是标题，不是跳过）。
    assert cx > 432 + 276 / 2


def test_taobao_flash_skip_absent_on_other_pages() -> None:
    assert experience_skip_button(frame("webview_browse_landing")) is None
    level_page = [("用户等级", (40, 60, 90, 30))]
    assert experience_skip_button(level_page) is None


def test_taobao_flash_skip_ignores_body_text_containing_skip_word() -> None:
    """正文中间出现「跳过」不能当成顶部跳过入口（y>=100 一律不算）。"""
    boxes = [("去体验15秒可立即领奖|跳过", (200, 640, 300, 26))]
    assert experience_skip_button(boxes) is None


def test_old_experience_exit_button_still_does_not_match_taobao_page() -> None:
    """保留旧判据行为：此页缺少「我要加速」「免看此广告」，旧函数仍返回 None。

    这条断言锁定「为什么旧代码退不出去」，防止以后把新判据合并进旧函数后
    误以为旧逻辑本来就能处理。
    """
    assert experience_exit_button(frame("taobao_flash_skip")) is None


# --------------------------------------------------------------- 不破坏原判据


def test_taobao_page_is_not_a_level_page_nor_has_task_rows() -> None:
    boxes = frame("taobao_flash_skip")
    assert is_level_page("".join(text for text, _ in boxes)) is False
    assert level_row(boxes, "coin") is None
    assert level_row(boxes, "points") is None
