"""Regression tests for 2026-12-26 V9.0.0 update dialog, promo poster, and install permission page."""

from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

from qqreader.page.blocking_popup import (
    EXPLICIT_POPUP_MARKERS,
    find_blocking_popup,
    may_have_blocking_popup,
)
from qqreader.page.feature_keys import DEFAULT_FEATURE_KEYS
from qqreader.page.observation import PageObservation
from qqreader.page.states import Orientation, RunState
from qqreader.reward.nav import _classify_page, goto_reward_page_result
from qqreader.tasks import Action, GameTaskAdapter, feature_key
from qqreader.tasks.game import build_game_action_plan
from tests.helpers import QQ, SimulatedDevice, make_context
from tests.test_daily_popups import FakeClient

Box = Tuple[int, int, int, int]
Frame = List[Tuple[str, Box]]

NAV_DIAG_DIR = (
    Path(__file__).resolve().parents[1]
    / "configs"
    / "runtime"
    / "screenshots"
    / "nav_diag"
    / "nav_20261226_003147_346760_unknown_page"
)

STEP_05_PROMO: Frame = [
    ("12:31", (10, 4, 60, 24)),
    ("恭喜获得专属福利", (190, 310, 340, 44)),
    ("全年仅此一次已有100000人选择", (180, 680, 360, 28)),
    ("年卡198元", (215, 620, 120, 30)),
    ("145", (350, 595, 110, 65)),
    ("元", (470, 625, 36, 30)),
    ("立即抢购", (280, 790, 160, 48)),
    ("X", (342, 950, 36, 36)),
    ("X", (662, 1050, 22, 22)),
    ("新年福利", (575, 1125, 95, 24)),
]

STEP_06_UPDATE: Frame = [
    ("12:31", (10, 4, 60, 24)),
    ("同人 女生 出版 会员 16周年", (28, 60, 520, 34)),
    ("听书免费", (485, 60, 140, 34)),
    ("恭喜获得专属福利", (190, 310, 340, 44)),
    ("立即抢购", (280, 790, 160, 48)),
    ("X", (342, 950, 36, 36)),
    ("安装新版本", (24, 1012, 140, 36)),
    ("已下载新版本，是否安装？", (200, 1102, 320, 32)),
    ("V9.0.0", (318, 1152, 84, 28)),
    ("安装", (145, 1226, 70, 36)),
    ("取消", (505, 1226, 70, 36)),
]

STEP_07_INSTALL_PERM: Frame = [
    ("12:31", (10, 4, 60, 24)),
    ("安装未知应用", (40, 125, 320, 56)),
    ("允许来自此来源的应用", (40, 460, 300, 36)),
    ("QQ阅读", (310, 340, 100, 36)),
    ("8.5.6.888", (310, 386, 100, 28)),
    ("担责任。", (40, 670, 120, 28)),
]

REWARD_OK: Frame = [
    ("今日已获赠币 120", (40, 120, 220, 32)),
    ("看小视频领好礼", (40, 420, 220, 32)),
]


def _read_diag_lines(name: str) -> List[str]:
    p = NAV_DIAG_DIR / name
    if not p.is_file():
        return []
    return [line.strip() for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_step_05_promo_popup_returns_centered_x() -> None:
    lines = _read_diag_lines("step_05.txt")
    if lines:
        assert any("恭喜获得专属福利" in line for line in lines)
        assert any("立即抢购" in line for line in lines)
        assert may_have_blocking_popup(lines)
    assert find_blocking_popup(STEP_05_PROMO) == ("X", (360, 968))


def test_step_06_update_dialog_returns_cancel_never_install() -> None:
    lines = _read_diag_lines("step_06.txt")
    if lines:
        assert any("安装新版本" in line for line in lines)
        assert any("已下载新版本" in line for line in lines)
        assert any(line == "取消" for line in lines)
        assert may_have_blocking_popup(lines)
    target = find_blocking_popup(STEP_06_UPDATE)
    assert target == ("取消", (540, 1244))
    assert target[0] not in ("安装", "立即抢购")
    assert _classify_page(" ".join(t for t, _ in STEP_06_UPDATE), STEP_06_UPDATE) == "弹窗遮罩"


def test_step_07_system_install_page_triggers_back_key() -> None:
    lines = _read_diag_lines("step_07.txt")
    if lines:
        assert any("安装未知应用" in line for line in lines)
        assert any("允许来自此来源的应用" in line for line in lines)
    assert (
        _classify_page(" ".join(t for t, _ in STEP_07_INSTALL_PERM), STEP_07_INSTALL_PERM)
        == "系统安装权限页"
    )
    client = FakeClient([STEP_07_INSTALL_PERM, REWARD_OK])
    res = goto_reward_page_result(client, settle_seconds=0, diag_dir=None)
    assert res.ok
    assert client.keys == [4]
    assert client.clicks == []


def test_nav_handles_step_06_then_step_05_then_reward() -> None:
    client = FakeClient([STEP_06_UPDATE, STEP_05_PROMO, REWARD_OK])
    res = goto_reward_page_result(client, settle_seconds=0, diag_dir=None)
    assert res.ok
    assert client.clicks == [(540, 1244), (360, 968)]
    assert client.keys == []


def test_may_have_blocking_popup_recognizes_explicit_markers() -> None:
    for marker in EXPLICIT_POPUP_MARKERS:
        assert may_have_blocking_popup([marker]) is True
    assert may_have_blocking_popup(["普通书架正文"]) is False


def test_step_06_still_yields_to_captcha_guard() -> None:
    with_captcha = STEP_06_UPDATE + [("拖动下方滑块", (200, 600, 260, 40))]
    assert find_blocking_popup(with_captcha) is None


def test_game_open_row_clicks_claim_when_already_claimable() -> None:
    keys = DEFAULT_FEATURE_KEYS
    claimable_frame: Frame = [
        ("今日已获赠币70", (250, 80, 220, 36)),
        ("玩游戏领赠币 +20赠币", (40, 620, 320, 34)),
        ("立即领取", (550, 620, 110, 42)),
        ("游戏任意充值领赠币 +70赠币", (40, 740, 360, 34)),
        ("去玩游戏", (550, 740, 110, 42)),
    ]
    client = FakeClient([claimable_frame])
    adapter = GameTaskAdapter(
        game_duration_seconds=60.0,
        exit_action=Action.tap_point(695, 302),
        device=SimulatedDevice(),
        plan=build_game_action_plan(keys),
        expected_package=keys.qq_reader_package,
        popup_feature=feature_key(keys, keys.popup_close),
        navigation_client=client,
    )
    obs = PageObservation(
        current_app=QQ,
        orientation=Orientation.PORTRAIT,
        ocr_texts=tuple(t for t, _ in claimable_frame),
    )
    ctx = make_context(obs, run_state=RunState.RUNNING)
    step = adapter._open_game_row(ctx)
    assert step.progress is True
    assert client.clicks == [(605, 641)]
    assert ctx.get("game_exit_done") is True
    assert ctx.get("game_claim_pending") is True
