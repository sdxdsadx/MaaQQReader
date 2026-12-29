"""2026-12-11 修复：福利页导航假阴性（nav_diag 留证 / 奖励页可见即成功 / 原因可区分）。

背景：12-10 与 12-11 连续两天听书领奖都停在「无法确认奖励页入口」，且 12-11
当天没有任何 audiobook_reward_* 截图；10:26 的赠币检查同样 UNREADABLE，而
09:55 同一页能读到「今日已获赠币134」。根因是 goto_reward_page 只返回裸 False，
失败时没有现场，上层只能猜。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Mapping, Sequence, Tuple

import pytest

from qqreader.maa.client import MaaClientError, RecoResult
from qqreader.reward.coins_check import DailyCoinsVerdict, check_daily_coins
from qqreader.reward.nav import (
    NavOutcome,
    goto_reward_page,
    goto_reward_page_result,
)
from qqreader.tasks import audiobook_reward as ab
from qqreader.tasks.audiobook_reward import claim_audiobook_rewards
from qqreader.tasks.reading_reward import RewardCaptchaBlocked

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
Box = Tuple[int, int, int, int]
Frame = Sequence[Tuple[str, Box]]

SHELF = [
    ("书架", (30, 45, 90, 40)),
    ("时长兑赠币", (60, 197, 250, 30)),
]
LOADER = [("奖励页面加载中", (100, 350, 240, 40))]
CAPTCHA = [("安全验证", (80, 350, 120, 40)), ("拖动滑块", (80, 430, 160, 40))]
REWARD_WITH_PAGE_CLOSE = [
    ("今日已获赠币 134", (43, 174, 220, 30)),
    ("每日阅读领赠币", (60, 960, 200, 30)),
    ("X", (660, 90, 30, 30)),
]


class FakeShot:
    def __init__(self, boxes: Frame) -> None:
        self.boxes = list(boxes)
        self.saved: List[Path] = []

    def save(self, path: Any) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(PNG)
        self.saved.append(target)
        return target


class FakeClient:
    """按帧序列回放 OCR；帧用完后停在最后一帧（与实机「页面不变」等价）。"""

    def __init__(self, frames: Sequence[Frame], *, capture_error: str | None = None) -> None:
        self.frames = [list(frame) for frame in frames]
        self.index = 0
        self.capture_error = capture_error
        self.clicks: List[Tuple[int, int]] = []
        self.swipes: List[Tuple[int, int, int, int, int]] = []
        self.keys: List[int] = []
        self.started: List[str] = []
        self.stopped: List[str] = []

    def connect(self) -> None:
        return None

    def close(self) -> None:
        return None

    def screencap(self) -> FakeShot:
        if self.capture_error is not None:
            raise MaaClientError(self.capture_error)
        index = min(self.index, len(self.frames) - 1)
        self.index += 1
        return FakeShot(self.frames[index])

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

    def start_app(self, package: str) -> bool:
        self.started.append(package)
        return True

    def stop_app(self, package: str) -> bool:
        self.stopped.append(package)
        return True


# ---------------------------------------------------------------- 导航结果


def test_reward_page_visible_is_success_even_with_page_own_close(tmp_path: Path) -> None:
    """a) 奖励页标记可见时必须成功：页面自带右上角 X 不能被先点掉。"""
    client = FakeClient([REWARD_WITH_PAGE_CLOSE])
    assert goto_reward_page(client, settle_seconds=0, diag_dir=tmp_path) is True
    assert client.clicks == []
    result = goto_reward_page_result(client, settle_seconds=0, diag_dir=tmp_path)
    assert result.outcome is NavOutcome.OK and result.ok is True


def test_unknown_page_failure_saves_step_screenshots_and_ocr(tmp_path: Path) -> None:
    client = FakeClient([LOADER])
    result = goto_reward_page_result(
        client, max_steps=3, settle_seconds=0, diag_dir=tmp_path / "nav_diag"
    )
    assert result.outcome is NavOutcome.UNKNOWN
    assert result.ok is False
    assert result.evidence is not None and result.evidence.is_dir()
    summary = (result.evidence / "summary.txt").read_text(encoding="utf-8")
    assert summary.count("[step ") == 3
    assert "unknown_page" in summary
    assert (result.evidence / "step_01.txt").read_text(encoding="utf-8") == "奖励页面加载中"
    assert (result.evidence / "step_01.png").is_file()
    assert (result.evidence / "step_03.png").is_file()


def test_captcha_outcome_is_distinguishable_from_unknown_page(tmp_path: Path) -> None:
    """c) 验证码必须是可区分的原因，并把验证码帧留成证据。"""
    client = FakeClient([CAPTCHA])
    result = goto_reward_page_result(
        client, max_steps=3, settle_seconds=0, diag_dir=tmp_path
    )
    assert result.outcome is NavOutcome.CAPTCHA
    assert result.blocked_by_captcha is True
    assert result.outcome is not NavOutcome.UNKNOWN
    assert client.clicks == []
    assert result.evidence is not None and result.evidence.is_dir()
    assert "captcha" in result.evidence.name
    assert "安全验证" in (result.evidence / "step_01.txt").read_text(encoding="utf-8")


def test_device_capture_failure_is_not_reported_as_missing_page(tmp_path: Path) -> None:
    """12-11 09:56 adb 截屏 status=4000：设备故障不能记成「页面不存在」。"""
    client = FakeClient([LOADER], capture_error="截图失败，Maa 状态码 4000（已重试 3 次）")
    result = goto_reward_page_result(
        client, max_steps=3, settle_seconds=0, diag_dir=tmp_path
    )
    assert result.outcome is NavOutcome.DEVICE
    assert result.outcome is not NavOutcome.UNKNOWN
    assert "4000" in result.reason


def test_profile_page_clicks_shelf_tab_and_reaches_reward(tmp_path: Path) -> None:
    """首帧落在「我的账户」页时，应点击底部「书架」tab 进入书架并到达奖励页。"""
    profile = [
        ("我的账户", (40, 380, 140, 36)),
        ("147", (40, 440, 60, 36)),
        ("阅币", (40, 490, 50, 28)),
        ("书架", (60, 1230, 50, 30)),
    ]
    client = FakeClient([profile, SHELF, REWARD_WITH_PAGE_CLOSE])
    result = goto_reward_page_result(
        client, max_steps=6, settle_seconds=0, diag_dir=tmp_path
    )
    assert result.outcome is NavOutcome.OK
    assert result.steps[0].page == "我的页"
    assert client.clicks[0] == (85, 1202)


# ---------------------------------------------------------------- 听书领奖入口


@pytest.fixture()
def fast_nav(monkeypatch: pytest.MonkeyPatch) -> None:
    """保留真实导航逻辑，只把每步等待压到 0，测试不必跑 12×1.5s。"""

    def _fast(client: Any, **kwargs: Any):
        kwargs.setdefault("settle_seconds", 0)
        return goto_reward_page_result(client, **kwargs)

    monkeypatch.setattr(ab, "goto_reward_page_result", _fast)


def test_audiobook_entry_failure_saves_entry_failed_screenshot_and_ocr(
    tmp_path: Path, fast_nav: None
) -> None:
    """b) 入口失败必须落 _entry_failed 截图 + OCR 文本，并打印页面首行。"""
    client = FakeClient([SHELF])
    ok = claim_audiobook_rewards(client, tmp_path, package="com.qq.reader")
    assert ok is False
    pngs = list(tmp_path.glob("*_entry_failed.png"))
    txts = list(tmp_path.glob("*_entry_failed.txt"))
    assert len(pngs) == 1 and pngs[0].is_file()
    assert len(txts) == 1 and txts[0].is_file()
    ocr = txts[0].read_text(encoding="utf-8")
    assert "书架" in ocr and "时长兑赠币" in ocr
    nav_diag = tmp_path / "nav_diag"
    assert nav_diag.is_dir()
    assert any(item.name.startswith("nav_") for item in nav_diag.iterdir())


def test_audiobook_entry_captcha_raises_blocked_and_keeps_evidence(
    tmp_path: Path, fast_nav: None
) -> None:
    """c) 验证码走 CaptchaGuard 分支，不能和「未知页耗尽」一样只返回 False。"""
    client = FakeClient([SHELF, CAPTCHA])
    with pytest.raises(RewardCaptchaBlocked) as excinfo:
        claim_audiobook_rewards(client, tmp_path, package="com.qq.reader")
    assert "验证码" in str(excinfo.value)
    txts = list(tmp_path.glob("*_entry_failed.txt"))
    assert txts and "安全验证" in txts[0].read_text(encoding="utf-8")
    assert (tmp_path / "nav_diag").is_dir()


# ---------------------------------------------------------------- 赠币检查


def test_check_daily_coins_unreadable_keeps_nav_diag(tmp_path: Path) -> None:
    """赠币检查判 UNREADABLE 前会多导航一次，并把 nav_diag 与 OCR 文本留下。"""
    client = FakeClient([[("微信", (100, 300, 60, 30))]])
    result = check_daily_coins(
        client, evidence_dir=tmp_path / "ev", max_nav_steps=2, sleep=lambda _: None
    )
    assert result.verdict is DailyCoinsVerdict.UNREADABLE
    assert "导航原因" in result.reason
    assert (tmp_path / "nav_diag").is_dir()
    assert list((tmp_path / "ev").glob("*_UNREADABLE.txt"))
