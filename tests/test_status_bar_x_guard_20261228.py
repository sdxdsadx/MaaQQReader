"""2026-12-28 实机回归：排除 Android 状态栏 (y<=35) 图标误识为 X/返回箭头。"""

from __future__ import annotations

from typing import Any, List, Mapping, Sequence, Tuple

from qqreader.maa.client import RecoResult
from qqreader.reward.nav import NavOutcome, back_to_reward, goto_reward_page_result
from qqreader.tasks.level_ad import webview_landing_close

Box = Tuple[int, int, int, int]
Frame = Sequence[Tuple[str, Box]]


class FakeShot:
    def __init__(self, boxes: Frame) -> None:
        self.boxes = list(boxes)

    def save(self, path: Any) -> Any:
        return path


class FakeClient:
    def __init__(self, frames: Sequence[Frame]) -> None:
        self.frames = [list(frame) for frame in frames]
        self.index = 0
        self.clicks: List[Tuple[int, int]] = []
        self.swipes: List[Tuple[int, int, int, int, int]] = []
        self.keys: List[int] = []

    def screencap(self) -> FakeShot:
        idx = min(self.index, len(self.frames) - 1)
        self.index += 1
        return FakeShot(self.frames[idx])

    def recognize(
        self, reco_type: str, params: Mapping[str, Any], screenshot: FakeShot
    ) -> RecoResult:
        assert reco_type == "OCR"
        return RecoResult(
            "OCR",
            bool(screenshot.boxes),
            detail={
                "all": [
                    {"text": text, "box": list(box), "score": 0.99}
                    for text, box in screenshot.boxes
                ]
            },
        )

    def click(self, x: int, y: int) -> bool:
        self.clicks.append((x, y))
        return True

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> bool:
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        return True

    def click_key(self, keycode: int) -> bool:
        self.keys.append(keycode)
        return True


def test_goto_reward_page_ignores_status_bar_x_and_clicks_shelf_entry() -> None:
    """2026-12-28 13:53 实机 nav_20261228_135321：状态栏 X (55,6,28,22) 不得拦截书架领币入口。"""
    shelf_with_statusbar_x: Frame = [
        ("1:52", (9, 5, 54, 24)),
        ("X", (55, 6, 28, 22)),
        ("书架", (33, 45, 70, 35)),
        ("36分钟", (60, 130, 120, 40)),
        ("签到领赠币>", (520, 180, 160, 38)),
    ]
    reward_frame: Frame = [("今日已获赠币 164", (43, 174, 220, 30))]
    client = FakeClient([shelf_with_statusbar_x, reward_frame])

    result = goto_reward_page_result(client, settle_seconds=0, diag_dir=None)

    assert result.outcome is NavOutcome.OK
    assert client.clicks == [(600, 199)]


def test_back_to_reward_ignores_status_bar_x_and_falls_back_to_back_key() -> None:
    client = FakeClient(
        [
            [("1:52", (9, 5, 54, 24)), ("X", (55, 6, 28, 22)), ("广告详情", (200, 300, 160, 40))],
            [("今日已获赠币 164", (43, 174, 220, 30))],
        ]
    )

    assert back_to_reward(client, settle_seconds=0) is True
    assert client.clicks == []
    assert client.keys == [4]


def test_webview_landing_close_ignores_status_bar_icons_but_keeps_header_close() -> None:
    """2026-12-28 15:59 实机 DailyLevelAdFlow_20261228_155914：排除状态栏 y<=35 的 X/返回。"""
    carrier_frame: Frame = [
        ("3:59", (6, 2, 84, 27)),
        ("X", (90, 6, 30, 20)),
        ("<", (40, 8, 20, 20)),
        ("限老用户，手慢无！", (263, 53, 180, 27)),
        ("反馈", (651, 52, 49, 33)),
        ("第1步：输入手机号", (195, 884, 199, 40)),
    ]
    assert webview_landing_close(carrier_frame) is None

    valid_header: Frame = [
        ("3:59", (6, 2, 84, 27)),
        ("X", (90, 6, 30, 20)),
        ("X", (113, 50, 37, 36)),
        ("反馈", (651, 52, 49, 33)),
    ]
    assert webview_landing_close(valid_header) == (113, 50, 37, 36)


def test_mvp_ad_flow_find_back_button_ignores_status_bar_glyphs() -> None:
    """scripts/mvp_ad_flow.py 的 find_back_button 同样必须排除 y<=35 状态栏图标。"""
    import scripts.mvp_ad_flow as flow

    rows = [
        ("3:59", (6, 2, 84, 27)),
        ("<", (40, 8, 20, 20)),
        ("く", (88, 6, 24, 20)),
        ("く", (36, 48, 30, 40)),
    ]
    assert flow.find_back_button(rows) == ((51, 68), "く")

    only_statusbar = [
        ("3:59", (6, 2, 84, 27)),
        ("<", (40, 8, 20, 20)),
    ]
    assert flow.find_back_button(only_statusbar) == (flow.LEFT_BACK, "fallback")
