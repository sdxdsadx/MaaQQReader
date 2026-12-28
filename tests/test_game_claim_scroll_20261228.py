"""2026-12-28 实机回归：DailyGameFlow 退出游戏回福利页顶部时须下滑找到「玩游戏领赠币」再领取。"""

from __future__ import annotations

from typing import Any, List, Mapping, Sequence, Tuple

from qqreader.maa.client import RecoResult
from qqreader.page.feature_keys import DEFAULT_FEATURE_KEYS
from qqreader.page.observation import PageObservation
from qqreader.page.states import Orientation, PageState, RunState
from qqreader.runtime.context import TaskContext
from qqreader.tasks import Action, feature_key
from qqreader.tasks.game import GameTaskAdapter, build_game_action_plan, build_game_contract
from tests.helpers import SimulatedDevice, make_context

Box = Tuple[int, int, int, int]
Frame = Sequence[Tuple[str, Box]]

REWARD_TOP_NO_GAME: Frame = [
    ("今日已获赠币 70", (20, 175, 220, 40)),
    ("已连续签到 127 天", (50, 340, 260, 45)),
    ("每日阅读领赠币", (40, 1180, 200, 35)),
    ("明日再来", (560, 1180, 110, 35)),
]

REWARD_MID_NO_GAME: Frame = [
    ("今日已获赠币70", (240, 50, 200, 35)),
    ("每日听书30分钟 +20赠币", (40, 620, 280, 35)),
    ("明日再来", (560, 620, 110, 35)),
]

REWARD_GAME_CLAIMABLE: Frame = [
    ("今日已获赠币70", (240, 50, 200, 35)),
    ("玩游戏领赠币 +20赠币", (40, 900, 260, 35)),
    ("立即领取", (560, 900, 110, 35)),
    ("游戏任意充值领赠币 +70赠币", (40, 1020, 300, 35)),
    ("去玩游戏", (560, 1020, 110, 35)),
]

REWARD_GAME_CLAIMED: Frame = [
    ("今日已获赠币90", (240, 50, 200, 35)),
    ("玩游戏领赠币 +20赠币", (40, 900, 260, 35)),
    ("明日再来", (560, 900, 110, 35)),
    ("游戏任意充值领赠币 +70赠币", (40, 1020, 300, 35)),
    ("去玩游戏", (560, 1020, 110, 35)),
]

REWARD_BOTTOM_NO_GAME: Frame = [
    ("今日已获赠币90", (240, 50, 200, 35)),
    ("游戏任意充值领赠币 +70赠币", (40, 820, 300, 35)),
    ("抽奖回馈礼献不停", (40, 1020, 260, 35)),
]


class FakeClient:
    def __init__(self, frames: Sequence[Frame]) -> None:
        self.frames = [list(frame) for frame in frames]
        self.index = 0
        self.clicks: List[Tuple[int, int]] = []

    def screencap(self) -> Frame:
        idx = min(self.index, len(self.frames) - 1)
        self.index += 1
        return self.frames[idx]

    def recognize(self, reco_type: str, params: Mapping[str, Any], shot: Frame) -> RecoResult:
        assert reco_type == "OCR"
        return RecoResult(
            "OCR",
            bool(shot),
            detail={"all": [{"text": t, "box": list(b), "score": 0.99} for t, b in shot]},
        )

    def click(self, x: int, y: int) -> bool:
        self.clicks.append((x, y))
        return True


def _ctx(frame: Frame) -> TaskContext:
    obs = PageObservation(
        current_app="com.qq.reader",
        orientation=Orientation.PORTRAIT,
        ocr_texts=tuple(t for t, _ in frame),
    )
    return make_context(obs, run_state=RunState.RUNNING)


def test_claim_game_row_scrolls_down_from_reward_top_and_claims_20_coins() -> None:
    """2026-12-28 实机：退出游戏回福利页顶部时，不得误判已领取，必须先下滑再点「立即领取」。"""
    device = SimulatedDevice()
    client = FakeClient(
        [REWARD_TOP_NO_GAME, REWARD_MID_NO_GAME, REWARD_GAME_CLAIMABLE, REWARD_GAME_CLAIMED]
    )
    adapter = GameTaskAdapter(
        game_duration_seconds=60.0,
        exit_action=Action.tap_point(695, 302),
        device=device,
        plan=build_game_action_plan(),
        expected_package=DEFAULT_FEATURE_KEYS.qq_reader_package,
        popup_feature=feature_key(DEFAULT_FEATURE_KEYS, DEFAULT_FEATURE_KEYS.popup_close),
        navigation_client=client,
    )
    success = build_game_contract().success_condition

    ctx = _ctx(REWARD_TOP_NO_GAME)
    ctx.update_data(game_exit_done=True, game_claim_pending=True, game_coin_baseline=70)

    # 第 1 步：顶屏看不到「玩游戏领赠币」→ 必须下滑，且 game_claim_pending 保持 True
    step1 = adapter.advance(ctx)
    assert step1.actions == ("SWIPE",)
    assert ctx.get("game_claim_pending") is True
    assert not success.evaluate(ctx).satisfied

    # 第 2 步：中屏仍未看到 → 继续下滑
    ctx.observation = _ctx(REWARD_MID_NO_GAME).observation
    step2 = adapter.advance(ctx)
    assert step2.actions == ("SWIPE",)
    assert ctx.get("game_claim_pending") is True

    # 第 3 步：滑到「玩游戏领赠币 + 立即领取」→ 点击该行按钮
    ctx.observation = _ctx(REWARD_GAME_CLAIMABLE).observation
    step3 = adapter.advance(ctx)
    assert client.clicks == [(615, 917)]
    assert ctx.get("game_claim_pending") is True
    assert step3.progress

    # 第 4 步：按钮变为「明日再来」→ 结束 pending 并满足成功条件
    ctx.observation = _ctx(REWARD_GAME_CLAIMED).observation
    step4 = adapter.advance(ctx)
    assert ctx.get("game_claim_pending") is False
    assert success.evaluate(ctx).satisfied
    assert step4.progress


def test_claim_game_row_stops_cleanly_at_reward_bottom_if_row_already_removed() -> None:
    device = SimulatedDevice()
    client = FakeClient([REWARD_TOP_NO_GAME, REWARD_BOTTOM_NO_GAME])
    adapter = GameTaskAdapter(
        game_duration_seconds=60.0,
        exit_action=Action.tap_point(695, 302),
        device=device,
        plan=build_game_action_plan(),
        expected_package=DEFAULT_FEATURE_KEYS.qq_reader_package,
        popup_feature=feature_key(DEFAULT_FEATURE_KEYS, DEFAULT_FEATURE_KEYS.popup_close),
        navigation_client=client,
    )

    ctx = _ctx(REWARD_TOP_NO_GAME)
    ctx.update_data(game_exit_done=True, game_claim_pending=True)

    step1 = adapter.advance(ctx)
    assert step1.actions == ("SWIPE",)
    assert ctx.get("game_claim_pending") is True

    ctx.observation = _ctx(REWARD_BOTTOM_NO_GAME).observation
    step2 = adapter.advance(ctx)
    assert ctx.get("game_claim_pending") is False
    assert client.clicks == []
    assert step2.progress
