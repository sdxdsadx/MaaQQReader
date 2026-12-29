"""统一的只读验证码关键词定义（供导航、领奖、交接与弹窗识别共用）。

本模块仅存放识别文案常量与纯文本判断辅助，不涉及任何滑块求解器或守卫启动逻辑。
"""

from __future__ import annotations

from typing import Any, Sequence, Tuple

CAPTCHA_MARKERS: Tuple[str, ...] = (
    "安全验证",
    "请在下图依次点击",
    "拖动下方滑块",
    "拖动滑块",
    "滑动验证",
    "完成拼图",
)


def has_captcha_text(text: str) -> bool:
    """判断归一化或拼接后的 OCR 文本是否命中验证码关键词。"""
    return any(marker in text for marker in CAPTCHA_MARKERS)


def has_captcha_boxes(boxes: Sequence[Tuple[str, Any]]) -> bool:
    """判断 OCR 框序列中是否包含验证码关键词。"""
    return any(marker in text for text, _ in boxes for marker in CAPTCHA_MARKERS)


__all__ = [
    "CAPTCHA_MARKERS",
    "has_captcha_boxes",
    "has_captcha_text",
]
