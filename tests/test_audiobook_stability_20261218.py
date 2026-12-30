"""2026-12-18 每日听书稳定性、ADB 端口统一、保活看门狗、领奖回滚与凭据回归测试。"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_maa_ad  # noqa: E402
import run_task  # noqa: E402
from qqreader.daily_plan import (  # noqa: E402
    completed_today,
    verified_audiobook_receipt,
    write_success,
)
from qqreader.maa.client import RecoResult  # noqa: E402
from qqreader.runner.exit_codes import EXIT_SUCCESS, EXIT_TIMEOUT  # noqa: E402
from qqreader.tasks import audiobook_reward as ab  # noqa: E402


NOW = datetime.fromisoformat("2026-12-18T15:30:00+08:00")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _make_runner(tmp_path: Path) -> run_maa_ad.MaaTaskRunner:
    runner = object.__new__(run_maa_ad.MaaTaskRunner)
    runner.runtime = tmp_path / "runtime"
    runner.resource_path = tmp_path / "resource"
    runner.adb = Path("adb.exe")
    runner.device = "127.0.0.1:16512"
    runner.log_dir = tmp_path / "logs"
    runner.resource = ctypes.c_void_p()
    runner.controller = ctypes.c_void_p()
    runner.tasker = ctypes.c_void_p()
    return runner


# ------------------------------------------------------------------ run_maa_ad


def test_ensure_adb_online_does_not_mutate_port_5038_and_waits_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = _make_runner(tmp_path)
    monkeypatch.delenv("ANDROID_ADB_SERVER_PORT", raising=False)
    calls: list[list[str]] = []
    states = iter(["", "device"])
    boots = iter(["0", "1"])

    def fake_run(cmd, **_kwargs):
        args = [str(c) for c in cmd[1:]]
        calls.append(args)
        if args[-1] == "get-state":
            val = next(states)
            return SimpleNamespace(returncode=0 if val else 1, stdout=val, stderr="")
        if args[-2:] == ["getprop", "sys.boot_completed"]:
            val = next(boots)
            return SimpleNamespace(returncode=0, stdout=val, stderr="")
        return SimpleNamespace(returncode=0, stdout="connected", stderr="")

    monkeypatch.setattr(run_maa_ad.subprocess, "run", fake_run)
    monkeypatch.setattr(run_maa_ad.time, "sleep", lambda _s: None)

    assert runner._ensure_adb_online(boot_timeout=5.0, boot_poll_interval=0.0) is True
    assert "ANDROID_ADB_SERVER_PORT" not in os.environ
    assert ["disconnect", "127.0.0.1:16512"] in calls
    assert ["connect", "127.0.0.1:16512"] in calls
    assert ["-s", "127.0.0.1:16512", "shell", "getprop", "sys.boot_completed"] in calls


def test_connect_controller_with_retry_recovers_and_raises_after_three_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = _make_runner(tmp_path)
    monkeypatch.setattr(runner, "_ensure_adb_online", lambda **_k: True)
    monkeypatch.setattr(run_maa_ad.time, "sleep", lambda _s: None)

    class FakeLib:
        def __init__(self, statuses: list[int]) -> None:
            self.statuses = list(statuses)
            self.created = 0
            self.destroyed = 0

        def MaaAdbControllerCreate(self, *_args) -> int:
            self.created += 1
            return 100 + self.created

        def MaaControllerSetOption(self, *_args) -> int:
            return 1

        def MaaControllerPostConnection(self, *_args) -> int:
            return 1

        def MaaControllerWait(self, *_args) -> int:
            return self.statuses.pop(0)

        def MaaControllerDestroy(self, *_args) -> None:
            self.destroyed += 1

    # 前两次 4000，第 3 次 3000 恢复
    runner.lib = FakeLib([4000, 4000, 3000])
    runner._connect_controller_with_retry(retries=3, retry_delay=0.0)
    assert runner.lib.created == 3
    assert runner.lib.destroyed == 2
    assert runner.controller.value == 103

    # 3 次全败才抛 RuntimeError
    runner.controller = ctypes.c_void_p()
    runner.lib = FakeLib([4000, 4000, 4000])
    with pytest.raises(RuntimeError, match="4000"):
        runner._connect_controller_with_retry(retries=3, retry_delay=0.0)
    assert runner.lib.destroyed == 3


def test_audiobook_watchdog_resumes_only_when_qq_reader_playing_page_is_paused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = _make_runner(tmp_path)
    monkeypatch.setattr(runner, "_ensure_adb_online", lambda **_k: True)

    sent_keys: list[list[str]] = []
    window_out = "mCurrentFocus=Window{abc u0 com.qq.reader/com.qq.reader.activity.ReaderPageActivity}"
    media_out = (
        "package=com.other.player\nstate=PlaybackState {state=2, position=10}\n"
        "package=com.qq.reader\nmetadata: size=1\nstate=PlaybackState {state=2, position=99}\n"
    )

    def fake_adb_run(*args, **_kwargs):
        cmd = list(args)
        if cmd[-2:] == ["dumpsys", "window"]:
            return SimpleNamespace(returncode=0, stdout=window_out)
        if cmd[-2:] == ["dumpsys", "media_session"]:
            return SimpleNamespace(returncode=0, stdout=media_out)
        if "keyevent" in cmd:
            sent_keys.append(cmd)
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(runner, "_adb_run", fake_adb_run)

    # 在播放页且 QQ 阅读 state=2 → 补发 KEYCODE_MEDIA_PLAY(126)
    runner._watchdog_step(elapsed=60.0, wait_seconds=1800.0)
    assert len(sent_keys) == 1
    assert sent_keys[0][-2:] == ["keyevent", "126"]

    # 正在播放 state=3 → 不误发
    sent_keys.clear()
    media_out = "package=com.qq.reader\nstate=PlaybackState {state=3, position=120}\n"
    runner._watchdog_step(elapsed=60.0, wait_seconds=1800.0)
    assert sent_keys == []

    # 在书架 MainFlutterActivity（非播放页）→ 不误发
    media_out = "package=com.qq.reader\nstate=PlaybackState {state=2, position=120}\n"
    window_out = "mCurrentFocus=Window{abc u0 com.qq.reader/com.qq.reader.activity.MainFlutterActivity}"
    runner._watchdog_step(elapsed=60.0, wait_seconds=1800.0)
    assert sent_keys == []

    # 其他应用暂停、QQ 阅读正在播放 → 不跨包误判
    window_out = "mCurrentFocus=Window{abc u0 com.qq.reader/.audio.player.QRAudioFlutterActivity}"
    media_out = (
        "package=com.qq.reader\nstate=PlaybackState {state=3, position=120}\n"
        "package=com.other.player\nstate=PlaybackState {state=2, position=10}\n"
    )
    runner._watchdog_step(elapsed=60.0, wait_seconds=1800.0)
    assert sent_keys == []

    # 临近结束 tail_margin (elapsed >= wait - 15) → 不与结尾暂停竞争
    media_out = "package=com.qq.reader\nstate=PlaybackState {state=2, position=120}\n"
    runner._watchdog_step(elapsed=1790.0, wait_seconds=1800.0)
    assert sent_keys == []


# ------------------------------------------------------------------ daily_plan


def test_verified_audiobook_receipt_and_completed_today(tmp_path: Path) -> None:
    shot = tmp_path / "audiobook_reward_after.png"
    shot.write_bytes(PNG)

    valid = {
        "task": "DailyAudiobookFlow",
        "outcome": "SUCCESS",
        "evidence": {"minutes": 35.0, "reward_completed": True, "screenshot": str(shot)},
    }
    assert verified_audiobook_receipt(valid) is True

    short_trial = {
        "task": "DailyAudiobookFlow",
        "outcome": "SUCCESS",
        "evidence": {"minutes": 1.0, "reward_completed": True, "screenshot": str(shot)},
    }
    assert verified_audiobook_receipt(short_trial) is False

    no_shot = {
        "task": "DailyAudiobookFlow",
        "outcome": "SUCCESS",
        "evidence": {"minutes": 35.0, "reward_completed": True, "screenshot": ""},
    }
    assert verified_audiobook_receipt(no_shot) is False

    write_success(tmp_path, "DailyAudiobookFlow", valid["evidence"], at=NOW)
    assert "DailyAudiobookFlow" in completed_today([tmp_path], at=NOW)


# ------------------------------------------------------------------ run_task


def test_audiobook_runtime_override_replaces_tap_with_idempotent_pause_key() -> None:
    data = {
        "AudiobookPauseAfterTrial": {
            "action": "Click",
            "target": [360, 1080],
            "post_delay": 800,
            "next": ["AudiobookExitReaderPage"],
        }
    }
    run_task._apply_audiobook_runtime_overrides(data)
    node = data["AudiobookPauseAfterTrial"]
    assert node["action"] == "ClickKey"
    assert node["key"] == 127
    assert node["next"] == ["AudiobookExitReaderPage"]


def test_patch_legacy_pipeline_adds_shelf_scroll_and_fixes_first_book_target(tmp_path: Path) -> None:
    raw_pipeline = {
        "DailyAudiobookFlow": {
            "action": "StartApp",
            "package": "com.qq.reader",
            "next": [
                "EnsureShelfOrGotoAudio",
                "AudiobookPlaying",
                "AudiobookFindBook",
                "AudiobookOpenFirstShelfBook",
                "AudiobookBackUntilShelf",
            ],
        },
        "EnsureShelfTapShelfTabAudio": {
            "action": "Click",
            "target": [70, 1250],
            "next": [
                "AudiobookPlaying",
                "AudiobookFindBook",
                "AudiobookOpenFirstShelfBook",
                "AudiobookBackUntilShelf",
            ],
        },
        "AudiobookBackUntilShelf": {
            "action": "ClickKey",
            "key": 4,
            "next": ["AudiobookFindBook", "AudiobookOpenFirstShelfBook", "AudiobookBackUntilShelf"],
        },
        "AudiobookOpenFirstShelfBook": {
            "recognition": "OCR",
            "expected": "^书架.*$",
            "roi": [0, 0, 180, 120],
            "action": "Click",
            "target": [290, 180],
            "post_delay": 2500,
            "next": ["AudiobookPlaying", "AudiobookDismissProgressSync", "AudiobookOpenMenu"],
        },
        "AudiobookFindBook": {
            "recognition": "OCR",
            "expected": "全职法师",
            "action": "Click",
            "post_delay": 2500,
            "next": ["AudiobookPlaying", "AudiobookDismissProgressSync", "AudiobookOpenMenu"],
        },
        "AudiobookWaitOneMinute": {"post_delay": 1920000, "next": ["AudiobookPauseAfterTrial"]},
        "AudiobookPauseAfterTrial": {
            "action": "Click",
            "target": [360, 1080],
            "next": ["AudiobookExitReaderPage"],
        },
    }

    # 1) 默认开启 first_book_fallback + with_cover=True：插入 AudiobookScrollShelf 且修复第一本书坐标
    res_dir_1 = tmp_path / "res1"
    (res_dir_1 / "pipeline").mkdir(parents=True)
    pipeline_1 = res_dir_1 / "pipeline" / "qq_reader_trial.json"
    pipeline_1.write_text(json.dumps(raw_pipeline, ensure_ascii=False), encoding="utf-8")

    run_task._patch_legacy_pipeline(
        res_dir_1,
        "AudiobookWaitOneMinute",
        35.0,
        "DailyAudiobookFlow",
        selection=run_task.BookSelection(title="全职法师", first_book_fallback=True),
        with_cover=True,
    )
    patched_1 = json.loads(pipeline_1.read_text(encoding="utf-8"))
    assert patched_1["AudiobookFindBook"]["roi"] == [0, 120, 720, 1070]
    scroll = patched_1["AudiobookScrollShelf"]
    assert scroll["action"] == "Swipe"
    assert scroll["max_hit"] == 3
    assert scroll["next"] == [
        "AudiobookFindBook",
        run_task.AUDIOBOOK_COVER_NODE,
        "AudiobookScrollShelf",
        "AudiobookOpenFirstShelfBook",
        "AudiobookBackUntilShelf",
    ]
    for entry in ("DailyAudiobookFlow", "EnsureShelfTapShelfTabAudio", "AudiobookBackUntilShelf"):
        nexts = patched_1[entry]["next"]
        idx_find = nexts.index("AudiobookFindBook")
        assert nexts[idx_find + 1] == run_task.AUDIOBOOK_COVER_NODE
        assert nexts[idx_find + 2] == "AudiobookScrollShelf"
        assert nexts[idx_find + 3] == "AudiobookOpenFirstShelfBook"

    first_book = patched_1["AudiobookOpenFirstShelfBook"]
    assert "target" not in first_book
    assert first_book["expected"] == r"\d+章/\d+章|未读"
    assert first_book["roi"] == [0, 420, 720, 770]
    assert first_book["target_offset"] == [0, -150, 0, 0]

    # 2) 关闭 first_book_fallback：AudiobookScrollShelf 及所有入口节点均不得保留 AudiobookOpenFirstShelfBook
    res_dir_2 = tmp_path / "res2"
    (res_dir_2 / "pipeline").mkdir(parents=True)
    pipeline_2 = res_dir_2 / "pipeline" / "qq_reader_trial.json"
    pipeline_2.write_text(json.dumps(raw_pipeline, ensure_ascii=False), encoding="utf-8")

    run_task._patch_legacy_pipeline(
        res_dir_2,
        "AudiobookWaitOneMinute",
        35.0,
        "DailyAudiobookFlow",
        selection=run_task.BookSelection(title="全职法师", first_book_fallback=False),
        with_cover=False,
    )
    patched_2 = json.loads(pipeline_2.read_text(encoding="utf-8"))
    for node in patched_2.values():
        assert "AudiobookOpenFirstShelfBook" not in node.get("next", [])
    assert patched_2["AudiobookScrollShelf"]["next"] == [
        "AudiobookFindBook",
        "AudiobookScrollShelf",
        "AudiobookBackUntilShelf",
    ]


def test_run_task_audiobook_idempotent_skip_and_tail_fallback_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    shot_dir = tmp_path / "shots"
    shot_dir.mkdir()
    after_shot = shot_dir / "audiobook_reward_20261218_120000_after.png"
    after_shot.write_bytes(PNG)
    rec_dir = tmp_path / "records"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text("{}", encoding="utf-8")
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=rec_dir,
            screenshot_dir=shot_dir,
            maa_runtime_dir=None,
        )
    )
    args = Namespace(
        task="DailyAudiobookFlow",
        config=str(cfg_path),
        minutes=35.0,
        duration_minutes=None,
        timeout_minutes=42.0,
        book_title="全职法师",
        cover_image="",
        no_first_book_fallback=False,
    )

    # 1) 跑满 >= 25 分钟后尾步返 2 → 走停播补领，成功后写 daily_success 凭据并返 0
    ticks = iter([1000.0, 1000.0 + 26 * 60.0])
    monkeypatch.setattr(run_task.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(run_task, "_run_legacy_task", lambda *_a: 2)
    monkeypatch.setattr("scripts.daily_all.claim_audiobook_reward", lambda _p: True)

    with patch("qqreader.daily_plan.business_day", return_value=NOW.date()):
        code = run_task._main(args, object(), cfg)
    assert code == 0
    receipts = list((rec_dir / "daily_success").glob("DailyAudiobookFlow_*.json"))
    assert len(receipts) == 1
    assert "DailyAudiobookFlow" in completed_today([rec_dir], at=NOW)

    # 2) 同日再跑 35 分钟 → 幂等跳过，不拉起 _run_legacy_task
    monkeypatch.setattr(
        run_task,
        "_run_legacy_task",
        lambda *_a: (_ for _ in ()).throw(AssertionError("不应重跑已完成听书")),
    )
    with patch("qqreader.daily_plan.business_day", return_value=NOW.date()):
        code_again = run_task._main(args, object(), cfg)
    assert code_again == EXIT_SUCCESS
    assert "今日听书已有完整成功证据" in capsys.readouterr().out


def test_run_task_audiobook_early_failure_does_not_claim_reward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec_dir = tmp_path / "records"
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=rec_dir,
            screenshot_dir=tmp_path / "shots",
            maa_runtime_dir=None,
        )
    )
    args = Namespace(
        task="DailyAudiobookFlow",
        config=str(tmp_path / "cfg.json"),
        minutes=35.0,
        duration_minutes=None,
        timeout_minutes=42.0,
        book_title="全职法师",
        cover_image="",
        no_first_book_fallback=False,
    )
    # 开播 2 秒即失败（如设备 4000）→ 不得触发后置补领
    ticks = iter([100.0, 102.0])
    monkeypatch.setattr(run_task.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(run_task, "_run_legacy_task", lambda *_a: 2)
    monkeypatch.setattr(
        "scripts.daily_all.claim_audiobook_reward",
        lambda _p: (_ for _ in ()).throw(AssertionError("早期失败不应触发领奖")),
    )

    assert run_task._main(args, object(), cfg) == 2

    # 超时（EXIT_TIMEOUT）即使 elapsed >= 25 分钟也不走补领
    ticks_to = iter([100.0, 100.0 + 30 * 60.0])
    monkeypatch.setattr(run_task.time, "monotonic", lambda: next(ticks_to))
    monkeypatch.setattr(run_task, "_run_legacy_task", lambda *_a: EXIT_TIMEOUT)
    assert run_task._main(args, object(), cfg) == EXIT_TIMEOUT


# ------------------------------------------------------------------ audiobook_reward


def test_pause_audiobook_ignores_other_package_and_retries_until_paused() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.keys: list[int] = []

        def click_key(self, code: int) -> bool:
            self.keys.append(code)
            return True

    client = FakeClient()
    machine = SimpleNamespace(adb_path="adb.exe", adb_address="127.0.0.1:16512")

    # 1) 其它 app state=3 但 com.qq.reader state=2 → 首轮即确认已暂停
    other_playing = (
        "package=com.music.app\nstate=PlaybackState {state=3}\n"
        "package=com.qq.reader\nstate=PlaybackState {state=2}\n"
    )
    with patch("qqreader.tasks.audiobook_reward.time.sleep"), patch(
        "qqreader.tasks.audiobook_reward.run_adb",
        return_value=SimpleNamespace(returncode=0, stdout=other_playing),
    ):
        assert ab.pause_audiobook(client, machine) is True
    assert client.keys == [127]

    # 2) 首轮仍在播 state=3，第 2 轮暂停成功 → 重试补发 127 并返回 True
    client2 = FakeClient()
    replies = iter([
        SimpleNamespace(returncode=0, stdout="package=com.qq.reader\nstate=PlaybackState {state=3}"),
        SimpleNamespace(returncode=0, stdout=""),  # 第2轮 shell input keyevent 127
        SimpleNamespace(returncode=0, stdout="package=com.qq.reader\nstate=PlaybackState {state=2}"),
    ])
    with patch("qqreader.tasks.audiobook_reward.time.sleep"), patch(
        "qqreader.tasks.audiobook_reward.run_adb",
        side_effect=lambda *_a, **_k: next(replies),
    ):
        assert ab.pause_audiobook(client2, machine) is True
    assert client2.keys == [127, 127]


def test_claim_audiobook_rewards_scrolls_up_from_bottom_and_claims(tmp_path: Path) -> None:
    class FakeShot:
        def save(self, path: Path) -> None:
            Path(path).write_bytes(PNG)

    bottom_frame = [
        ("抽奖回馈礼献不停", (60, 400, 260, 40)),
        ("本周签满7天", (60, 900, 200, 30)),
    ]
    clipped_row_frame = [
        ("今日已获赠币 164", (43, 174, 220, 30)),
        ("每日听书30分钟 +20赠币", (60, 1120, 300, 36)),
    ]
    ready_frame = [
        ("今日已获赠币 164", (43, 174, 220, 30)),
        ("每日听书30分钟 +20赠币", (60, 720, 300, 36)),
        ("立即领取", (540, 724, 100, 40)),
    ]
    done_frame = [
        ("今日已获赠币 184", (43, 174, 220, 30)),
        ("每日听书30分钟 +20赠币", (60, 720, 300, 36)),
        ("已领20赠币", (60, 760, 150, 30)),
    ]

    class FakeClient:
        def __init__(self) -> None:
            # 1: checked_reward_boxes pre-nav -> bottom_frame
            # 2: goto_reward_page_result -> bottom_frame (at bottom, wait? bottom_frame has no _REWARD_MARKERS!)
            self.frames = [
                bottom_frame,  # checked_reward_boxes pre-nav
                ready_frame,   # goto_reward_page_result sees 奖励页
                bottom_frame,  # scroll 0 checked_reward_boxes (at bottom -> swipe up!)
                clipped_row_frame,  # scroll 1 clipped at y=1120 -> gentle scroll!
                ready_frame,   # scroll 2 sees 立即领取 -> click!
                done_frame,    # scroll 3 sees 已领20赠币 -> True!
            ]
            self.idx = 0
            self.clicks: list[tuple[int, int]] = []
            self.swipes: list[tuple[int, int, int, int, int]] = []

        def screencap(self) -> FakeShot:
            return FakeShot()

        def recognize(self, _reco_type, _params, _shot) -> RecoResult:
            frame = self.frames[min(self.idx, len(self.frames) - 1)]
            if self.idx < len(self.frames) - 1:
                self.idx += 1
            return RecoResult(
                "OCR",
                True,
                detail={"all": [{"text": t, "box": list(b)} for t, b in frame]},
            )

        def click(self, x: int, y: int) -> bool:
            self.clicks.append((x, y))
            return True

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> bool:
            self.swipes.append((x1, y1, x2, y2, duration_ms))
            return True

        def click_key(self, _code: int) -> bool:
            return True

    client = FakeClient()
    with patch("qqreader.tasks.audiobook_reward.time.sleep"), patch(
        "qqreader.tasks.reading_reward.time.sleep"
    ):
        ok = ab.claim_audiobook_rewards(client, tmp_path, package="com.qq.reader")

    assert ok is True
    # 第 1 次滑动从底部向上回滚 (360, 380 -> 360, 1080)
    assert client.swipes[0][:4] == (360, 380, 360, 1080)
    # 第 2 次滑动把贴底裁切的听书行往上带 (360, 980 -> 360, 680)
    assert client.swipes[1][:4] == (360, 980, 360, 680)
    assert client.clicks == [(590, 744)]
    assert list(tmp_path.glob("audiobook_reward_*_before.png"))
    assert list(tmp_path.glob("audiobook_reward_*_after.png"))


def test_claim_audiobook_rewards_scrolls_down_past_top_weekly_signin_card(
    tmp_path: Path,
) -> None:
    """实机福利页顶部含「本周签满5天+优惠券x2」，不得误判为底部并向上空滑 12 次。"""

    class FakeShot:
        def save(self, path: Path) -> None:
            Path(path).write_bytes(PNG)

    top_with_weekly_card = [
        ("今日已获赠币 164", (13, 160, 249, 45)),
        ("本周签满5天+优惠券x2", (40, 460, 260, 32)),
        ("每日阅读领赠币", (40, 940, 200, 32)),
    ]
    ready_frame = [
        ("每日听书30分钟 +20赠币", (60, 720, 300, 36)),
        ("立即领取", (540, 724, 100, 40)),
    ]
    done_frame = [
        ("今日已获赠币 184", (13, 160, 249, 45)),
        ("每日听书30分钟 +20赠币", (60, 720, 300, 36)),
        ("已领20赠币", (60, 760, 150, 30)),
    ]

    class FakeClient:
        def __init__(self) -> None:
            self.frames = [
                top_with_weekly_card,  # pre-nav check
                top_with_weekly_card,  # goto_reward_page_result sees 今日已获赠币
                top_with_weekly_card,  # scroll 0 at top -> must swipe DOWN!
                ready_frame,           # scroll 1 finds 每日听书30分钟 + 立即领取
                done_frame,            # scroll 2 sees 已领20赠币
            ]
            self.idx = 0
            self.clicks: list[tuple[int, int]] = []
            self.swipes: list[tuple[int, int, int, int, int]] = []

        def screencap(self) -> FakeShot:
            return FakeShot()

        def recognize(self, _reco_type, _params, _shot) -> RecoResult:
            frame = self.frames[min(self.idx, len(self.frames) - 1)]
            if self.idx < len(self.frames) - 1:
                self.idx += 1
            return RecoResult(
                "OCR",
                True,
                detail={"all": [{"text": t, "box": list(b)} for t, b in frame]},
            )

        def click(self, x: int, y: int) -> bool:
            self.clicks.append((x, y))
            return True

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> bool:
            self.swipes.append((x1, y1, x2, y2, duration_ms))
            return True

        def click_key(self, _code: int) -> bool:
            return True

    client = FakeClient()
    with patch("qqreader.tasks.audiobook_reward.time.sleep"), patch(
        "qqreader.tasks.reading_reward.time.sleep"
    ):
        ok = ab.claim_audiobook_rewards(client, tmp_path, package="com.qq.reader")

    assert ok is True
    assert client.swipes == [(360, 1050, 360, 500, 500)]
    assert client.clicks == [(590, 744)]


def test_goto_reward_page_result_scrolls_up_on_scrolled_bookshelf(tmp_path: Path) -> None:
    """书架下滑找书后回到书架时，顶部领币卡滚出视野，应先上滑露出再点「领390赠币>」。"""
    from qqreader.reward.nav import NavOutcome, goto_reward_page_result

    class FakeShot:
        def save(self, path: Path) -> None:
            Path(path).write_bytes(PNG)

    scrolled_shelf = [
        ("书架", (27, 45, 104, 44)),
        ("全民魔女1994", (29, 410, 147, 27)),
        ("5章/1722章", (29, 442, 104, 23)),
        ("全职法师", (29, 809, 96, 32)),
        ("890章/3385章", (29, 845, 118, 23)),
    ]
    top_shelf = [
        ("书架", (27, 45, 104, 44)),
        ("本周阅读", (56, 181, 84, 24)),
        ("领390赠币>", (505, 177, 164, 28)),
    ]
    reward_page = [
        ("今日已获赠币 164", (13, 160, 249, 45)),
    ]

    class FakeClient:
        def __init__(self) -> None:
            self.frames = [scrolled_shelf, top_shelf, reward_page]
            self.idx = 0
            self.clicks: list[tuple[int, int]] = []
            self.swipes: list[tuple[int, int, int, int, int]] = []

        def screencap(self) -> FakeShot:
            return FakeShot()

        def recognize(self, _reco_type, _params, _shot) -> RecoResult:
            frame = self.frames[min(self.idx, len(self.frames) - 1)]
            if self.idx < len(self.frames) - 1:
                self.idx += 1
            return RecoResult(
                "OCR",
                True,
                detail={"all": [{"text": t, "box": list(b)} for t, b in frame]},
            )

        def click(self, x: int, y: int) -> bool:
            self.clicks.append((x, y))
            return True

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> bool:
            self.swipes.append((x1, y1, x2, y2, duration_ms))
            return True

        def click_key(self, _code: int) -> bool:
            return True

    client = FakeClient()
    res = goto_reward_page_result(client, settle_seconds=0, diag_dir=tmp_path)
    assert res.outcome is NavOutcome.OK
    assert client.swipes == [(360, 380, 360, 1080, 500)]
    assert client.clicks == [(587, 191)]


def test_audiobook_watchdog_handles_mumu_lawnchair_overlay_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MuMu 12 的 lawnchair AddItemActivity 浮层占住 mCurrentFocus 时，仍能透过 Window 列表识别播放页。"""
    runner = _make_runner(tmp_path)
    monkeypatch.setattr(runner, "_ensure_adb_online", lambda **_k: True)
    sent_keys: list[list[str]] = []
    media_out = "package=com.qq.reader\nstate=PlaybackState {state=2, position=99}\n"

    overlay_with_player = (
        "  Window #4 Window{2e0802a u0 ShellDropTarget}:\n"
        "  Window #6 Window{eda92c1 u0 app.lawnchair/com.android.launcher3.dragndrop.AddItemActivity}:\n"
        "  Window #7 Window{adc8d53 u0 com.qq.reader/com.qq.reader.audio.player.QRAudioFlutterActivity}:\n"
        "  Window #8 Window{4d32e53 u0 com.qq.reader/com.qq.reader.activity.MainFlutterActivity}:\n"
        "  mCurrentFocus=Window{eda92c1 u0 app.lawnchair/com.android.launcher3.dragndrop.AddItemActivity}\n"
        "  mFocusedApp=ActivityRecord{1e07ed5 u0 app.lawnchair/com.android.launcher3.dragndrop.AddItemActivity t303}\n"
    )
    overlay_with_shelf = (
        "  Window #6 Window{eda92c1 u0 app.lawnchair/com.android.launcher3.dragndrop.AddItemActivity}:\n"
        "  Window #7 Window{4d32e53 u0 com.qq.reader/com.qq.reader.activity.MainFlutterActivity}:\n"
        "  mCurrentFocus=Window{eda92c1 u0 app.lawnchair/com.android.launcher3.dragndrop.AddItemActivity}\n"
    )

    current_win = {"out": overlay_with_player}

    def fake_adb_run(*args, **_kwargs):
        cmd = list(args)
        if cmd[-2:] == ["dumpsys", "window"]:
            return SimpleNamespace(returncode=0, stdout=current_win["out"])
        if cmd[-2:] == ["dumpsys", "media_session"]:
            return SimpleNamespace(returncode=0, stdout=media_out)
        if "keyevent" in cmd:
            sent_keys.append(cmd)
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(runner, "_adb_run", fake_adb_run)

    runner._watchdog_step(elapsed=60.0, wait_seconds=1800.0)
    assert len(sent_keys) == 1
    assert sent_keys[0][-2:] == ["keyevent", "126"]

    sent_keys.clear()
    current_win["out"] = overlay_with_shelf
    runner._watchdog_step(elapsed=60.0, wait_seconds=1800.0)
    assert sent_keys == []


def test_claim_audiobook_reward_task_writes_daily_success_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shot_dir = tmp_path / "shots"
    shot_dir.mkdir()
    after_shot = shot_dir / "audiobook_reward_20261218_222500_after.png"
    after_shot.write_bytes(PNG)
    rec_dir = tmp_path / "records"
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text("{}", encoding="utf-8")
    cfg = SimpleNamespace(
        machine=SimpleNamespace(record_dir=rec_dir, screenshot_dir=shot_dir)
    )
    args = Namespace(
        task="ClaimAudiobookReward",
        config=str(cfg_path),
        minutes=None,
        duration_minutes=None,
        timeout_minutes=10.0,
        quiet=True,
    )
    with patch("scripts.daily_all.claim_audiobook_reward", return_value=True):
        code = run_task._main(args, object(), cfg)
    assert code == EXIT_SUCCESS
    receipts = list((rec_dir / "daily_success").glob("DailyAudiobookFlow_*.json"))
    assert len(receipts) == 1
    payload = json.loads(receipts[0].read_text(encoding="utf-8"))
    assert verified_audiobook_receipt(payload) is True
    assert "DailyAudiobookFlow" in completed_today([rec_dir])
