"""2026-12-22：每周阅读 600 分钟 + 周日固定轮盘抽奖（签满7天×2 + 听书满5天×1）回归测试。"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_task  # noqa: E402
from qqreader.daily_plan import (  # noqa: E402
    DAILY_TASKS,
    completed_today,
    iso_week_key,
    weekly_completed,
    write_success,
    write_weekly_success,
)
from qqreader.gui.app import QQReaderGui  # noqa: E402
from qqreader.gui.commands import build_run_task_command  # noqa: E402
from qqreader.gui.task_catalog import DEFAULT_TASK_CATALOG, apply_daily_preset, default_settings  # noqa: E402
from qqreader.maa.client import RecoResult, Screenshot  # noqa: E402
from qqreader.tasks.reading_reward import RewardCaptchaBlocked  # noqa: E402
from qqreader.tasks.sunday_lottery import (  # noqa: E402
    is_sunday_business_day,
    parse_audiobook_5d_row,
    parse_checkin_7d_row,
    run_sunday_lottery,
)
from qqreader.tasks.weekly_reading import (  # noqa: E402
    parse_weekly_reading_row,
    plan_weekly_reading_minutes,
    run_weekly_reading,
)
from qqreader.workflow import CHINA_TIMEZONE  # noqa: E402

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

# 2026-12-22 12:36 MuMu 实机福利页周阅读行 OCR 框（逐字照抄 probe_weekly_row.json）
REAL_WEEKLY_ROW_FRAME = (
    ("今日已获赠币174", (255, 54, 209, 28)),
    ("每日阅读领赠币", (34, 650, 159, 27)),
    ("今日已领40赠币", (35, 686, 138, 23)),
    ("10分钟", (176, 845, 56, 24)),
    ("已领取", (180, 874, 52, 24)),
    ("30分钟", (485, 845, 57, 24)),
    ("已领取", (488, 874, 54, 24)),
    ("每周阅读600分钟+100赠币", (43, 957, 264, 23)),
    ("再读527分钟即可获得", (43, 989, 187, 23)),
    ("去阅读", (583, 969, 68, 29)),
    ("每日听书30分钟+20赠币", (42, 1085, 247, 27)),
    ("已领20赠币", (42, 1118, 100, 24)),
    ("立即抽奖", (592, 1108, 69, 24)),
    ("每周5天听书30分钟+1次抽奖机会", (43, 1197, 330, 23)),
    ("再听3天可抽奖", (42, 1229, 128, 23)),
    ("查看奖品", (575, 1212, 82, 24)),
)

# 2026-12-22 12:36 MuMu 实机底部「抽奖回馈礼献不停」OCR 框（逐字照抄 probe_bottom_0.json）
REAL_LOTTERY_BOTTOM_TUE = (
    ("今日已获赠币174", (256, 54, 208, 28)),
    ("抽奖回馈礼献不停", (38, 334, 229, 28)),
    ("100%中奖", (37, 369, 87, 24)),
    ("本周签满7天，抽奖机会+2", (55, 768, 266, 22)),
    ("再签5天", (54, 800, 73, 22)),
    ("抽奖", (578, 776, 53, 33)),
    ("本月签满10天，抽奖机会+1", (56, 870, 274, 23)),
    ("已获得抽奖机会+1", (56, 902, 153, 19)),
    ("已抽奖", (575, 882, 61, 26)),
    ("每周5天听书30分钟，抽奖机会+1", (54, 969, 335, 27)),
    ("再听3天", (54, 1002, 73, 23)),
    ("今日已听", (566, 985, 79, 24)),
    ("连续签到180天，抽奖机会+2", (54, 1070, 294, 27)),
    ("再签59天", (54, 1104, 83, 22)),
    ("抽奖", (583, 1084, 44, 26)),
    ("回到顶部", (312, 1228, 94, 28)),
)

# 周日达标态（基于 2026-12-20 实机截图 DailyGameFlow_20261220_100814 + 底卡结构）
SUNDAY_LOTTERY_READY = (
    ("今日已获赠币90", (256, 54, 208, 28)),
    ("抽奖回馈礼献不停", (38, 334, 229, 28)),
    ("本周签满7天，抽奖机会+2", (55, 768, 266, 22)),
    ("已获得抽奖机会+2今日23:59清零", (54, 800, 280, 22)),
    ("抽奖(0/2)", (556, 776, 100, 33)),
    ("本月签满10天，抽奖机会+1", (56, 870, 274, 23)),
    ("已获得抽奖机会+1", (56, 902, 153, 19)),
    ("已抽奖", (575, 882, 61, 26)),
    ("每周5天听书30分钟，抽奖机会+1", (54, 969, 335, 27)),
    ("已听6天", (54, 1002, 73, 23)),
    ("抽奖", (578, 985, 53, 26)),
    ("连续签到180天，抽奖机会+2", (54, 1070, 294, 27)),
    ("再签59天", (54, 1104, 83, 22)),
    ("抽奖", (583, 1084, 44, 26)),
)


class _ScriptedClient:
    def __init__(self, frames, *, on_click=None):
        self.frames = list(frames)
        self.idx = 0
        self.clicks = []
        self.swipes = []
        self.keys = []
        self.connected = 0
        self.closed = 0
        self._on_click = on_click

    def connect(self):
        self.connected += 1

    def close(self):
        self.closed += 1

    def screencap(self):
        return Screenshot(data=PNG_BYTES, width=720, height=1280)

    def recognize(self, reco_type, _params, _shot):
        frame = self.frames[min(self.idx, len(self.frames) - 1)]
        if self.idx < len(self.frames) - 1:
            self.idx += 1
        return RecoResult(
            reco_type=reco_type,
            hit=bool(frame),
            detail={"all": [{"text": text, "box": list(box)} for text, box in frame]},
        )

    def click(self, x, y):
        self.clicks.append((x, y))
        if self._on_click is not None:
            self._on_click(x, y)
        return True

    def swipe(self, *args):
        self.swipes.append(args)
        return True

    def click_key(self, key):
        self.keys.append(key)
        return True

    def start_app(self, pkg):
        self.started = getattr(self, "started", [])
        self.started.append(pkg)
        return True


def _frame_with_remaining(minutes: int):
    return tuple(
        (f"再读{minutes}分钟即可获得" if "再读" in t else t, b)
        for t, b in REAL_WEEKLY_ROW_FRAME
    )


def _frame_weekly_claimable():
    out = []
    for t, b in REAL_WEEKLY_ROW_FRAME:
        if "再读527分钟" in t:
            out.append(("本周已达600分钟", b))
        elif t == "去阅读":
            out.append(("立即领取", b))
        else:
            out.append((t, b))
    return tuple(out)


def _frame_weekly_claimed(coins: int = 274):
    out = []
    for t, b in REAL_WEEKLY_ROW_FRAME:
        if "今日已获赠币" in t:
            out.append((f"今日已获赠币{coins}", b))
        elif "再读527分钟" in t:
            out.append(("已领100赠币", b))
        elif t == "去阅读":
            out.append(("下周再来", b))
        else:
            out.append((t, b))
    return tuple(out)


def _sunday_after_audio_frame():
    out = []
    for t, b in SUNDAY_LOTTERY_READY:
        if t == "已听6天":
            out.append(("已抽奖，获得20赠币", b))
        elif t == "抽奖" and b[1] == 985:
            out.append(("下周再来", b))
        else:
            out.append((t, b))
    return tuple(out)


def _sunday_checkin_1_of_2():
    return tuple(
        ("抽奖(1/2)" if t == "抽奖(0/2)" else t, b)
        for t, b in _sunday_after_audio_frame()
    )


def _sunday_all_done():
    return tuple(
        ("已抽奖" if t == "抽奖(1/2)" else t, b)
        for t, b in _sunday_checkin_1_of_2()
    )


# ------------------------------------------------------------------ 周阅读解析与配额


def test_parse_weekly_reading_row_real_ocr_and_states() -> None:
    st = parse_weekly_reading_row(REAL_WEEKLY_ROW_FRAME)
    assert st.found is True
    assert st.remaining_minutes == 527
    assert st.claim_button is None
    assert st.claimed is False

    claimable = parse_weekly_reading_row(_frame_weekly_claimable())
    assert claimable.claim_button is not None
    assert claimable.claim_button[0] == "立即领取"
    assert claimable.claimed is False

    done = parse_weekly_reading_row(_frame_weekly_claimed())
    assert done.claimed is True
    assert done.claim_button is None

    # 上方每日阅读「已领取」和下方听书「已领20赠币」不能污染周阅读行
    assert parse_weekly_reading_row(
        (("每日阅读领赠币", (34, 650, 159, 27)), ("已领取", (488, 874, 54, 24)))
    ).found is False


def test_plan_weekly_reading_minutes_across_week() -> None:
    # 周一剩余 564：future=6, slots=7 -> (564 - 198)/7 = 52.3 -> 53
    assert plan_weekly_reading_minutes(564, date(2026, 12, 21)) == 53
    # 周二剩余 527（实机 12-22）：future=5, slots=6 -> (527 - 165)/6 = 60.3 -> 61
    assert plan_weekly_reading_minutes(527, date(2026, 12, 22)) == 61
    # 后续常规阅读已可覆盖：返回 0
    assert plan_weekly_reading_minutes(100, date(2026, 12, 22)) == 0
    # 周日：剩余 + 3 分钟缓冲，上限 75
    assert plan_weekly_reading_minutes(40, date(2026, 12, 27)) == 43
    assert plan_weekly_reading_minutes(344, date(2026, 12, 27)) == 75
    # 已达标 0
    assert plan_weekly_reading_minutes(0, date(2026, 12, 27)) == 0
    # 显式短时覆盖（试跑 --minutes 3）
    assert plan_weekly_reading_minutes(527, date(2026, 12, 22), explicit_cap_minutes=3) == 3
    # 接近冲线时加 2 分钟缓冲（daily_baseline_credit=0 时周六剩 2 分钟 -> needed=1, 2<=4 -> 3）
    assert plan_weekly_reading_minutes(2, date(2026, 12, 26), daily_baseline_credit=0) == 3
    # 周六剩 62 分钟：future=1, slots=2 -> (62 - 33)/2 = 14.5 -> 15
    assert plan_weekly_reading_minutes(62, date(2026, 12, 26)) == 15


def test_run_weekly_reading_progress_verified_and_anti_false_green(tmp_path: Path) -> None:
    tuesday = datetime(2026, 12, 22, 13, 0, tzinfo=CHINA_TIMEZONE)
    clients = [
        _ScriptedClient([REAL_WEEKLY_ROW_FRAME]),
        _ScriptedClient([_frame_with_remaining(524)]),
    ]
    it = iter(clients)
    read_calls = []

    res = run_weekly_reading(
        lambda: next(it),
        tmp_path,
        lambda m: read_calls.append(m) or 0,
        explicit_cap_minutes=3,
        at=tuesday,
        sleep=lambda _: None,
    )
    assert res.succeeded is True
    assert res.status == "PROGRESSED"
    assert res.before_remaining == 527
    assert res.after_remaining == 524
    assert res.truncated_by_explicit_cap is True
    assert read_calls == [3]
    assert clients[0].closed == 1 and clients[1].closed == 1

    # 反假绿：读完刷新 3 次仍停在 527 分钟必须判失败
    clients_stuck = [
        _ScriptedClient([REAL_WEEKLY_ROW_FRAME]),
        _ScriptedClient([REAL_WEEKLY_ROW_FRAME] * 8),
    ]
    it2 = iter(clients_stuck)
    stuck = run_weekly_reading(
        lambda: next(it2),
        tmp_path,
        lambda _m: 0,
        explicit_cap_minutes=3,
        sync_retries=2,
        sync_wait_seconds=0,
        at=tuesday,
        sleep=lambda _: None,
    )
    assert stuck.succeeded is False
    assert stuck.status == "PROGRESS_UNVERIFIED"


def test_run_weekly_reading_claims_100_coins_and_propagates_captcha(tmp_path: Path) -> None:
    sunday = datetime(2026, 12, 27, 9, 0, tzinfo=CHINA_TIMEZONE)
    clients = [
        _ScriptedClient([_frame_with_remaining(10)]),
        # frame 0: goto_reward_page_result; frame 1: _locate_weekly_row;
        # frame 2: _claim_weekly_reward after click
        _ScriptedClient([
            _frame_weekly_claimable(),
            _frame_weekly_claimable(),
            _frame_weekly_claimed(274),
        ]),
    ]
    it = iter(clients)
    res = run_weekly_reading(
        lambda: next(it),
        tmp_path,
        lambda _m: 0,
        at=sunday,
        sleep=lambda _: None,
    )
    assert res.succeeded is True
    assert res.status == "CLAIMED"
    assert res.weekly_claimed is True

    # 验证码立即抛出 RewardCaptchaBlocked，不点击不返回
    cap_client = _ScriptedClient([[("安全验证", (200, 300, 120, 40)), ("拖动下方滑块", (200, 500, 160, 40))]])
    with pytest.raises(RewardCaptchaBlocked):
        run_weekly_reading(lambda: cap_client, tmp_path, lambda _m: 0, at=sunday, sleep=lambda _: None)
    assert cap_client.clicks == []
    assert cap_client.keys == []


# ------------------------------------------------------------------ 周日抽奖解析与执行


def test_sunday_business_day_boundary_0400() -> None:
    # 北京时间 04:00 切换业务日
    assert is_sunday_business_day(datetime(2026, 12, 20, 3, 59, tzinfo=CHINA_TIMEZONE)) is False
    assert is_sunday_business_day(datetime(2026, 12, 20, 4, 0, tzinfo=CHINA_TIMEZONE)) is True
    assert is_sunday_business_day(datetime(2026, 12, 21, 3, 59, tzinfo=CHINA_TIMEZONE)) is True
    assert is_sunday_business_day(datetime(2026, 12, 21, 4, 0, tzinfo=CHINA_TIMEZONE)) is False


def test_lottery_row_parsers_real_tuesday_and_sunday() -> None:
    c_tue = parse_checkin_7d_row(REAL_LOTTERY_BOTTOM_TUE)
    a_tue = parse_audiobook_5d_row(REAL_LOTTERY_BOTTOM_TUE)
    assert c_tue.state == "NOT_ELIGIBLE"
    assert a_tue.state == "NOT_ELIGIBLE"  # 「今日已听」+「再听3天」

    c_sun = parse_checkin_7d_row(SUNDAY_LOTTERY_READY)
    a_sun = parse_audiobook_5d_row(SUNDAY_LOTTERY_READY)
    assert c_sun.state == "READY" and c_sun.remaining_spins == 2
    assert a_sun.state == "READY" and a_sun.remaining_spins == 1

    # 绝不能串入「本月签满10天」（y=870）
    assert c_sun.row_y == 768
    assert a_sun.row_y == 969


def test_run_sunday_lottery_spins_whitelist_only_and_never_touches_month10(tmp_path: Path) -> None:
    sunday = datetime(2026, 12, 27, 10, 0, tzinfo=CHINA_TIMEZONE)
    prize_popup = (("恭喜获得", (260, 420, 180, 40)), ("20赠币", (290, 500, 120, 30)), ("开心收下", (280, 740, 160, 40)))
    frames = [
        # navigate_to_lottery_card: goto_reward_page_result + checked_reward_boxes
        SUNDAY_LOTTERY_READY,
        SUNDAY_LOTTERY_READY,
        # audiobook_5d: initial read -> before spin -> poll sees prize -> after
        SUNDAY_LOTTERY_READY,
        SUNDAY_LOTTERY_READY,
        prize_popup,
        _sunday_after_audio_frame(),
        _sunday_after_audio_frame(),
        # checkin_7d: initial read -> spin 1 before -> poll sees 1/2 -> after 1/2
        _sunday_after_audio_frame(),
        _sunday_after_audio_frame(),
        _sunday_checkin_1_of_2(),
        _sunday_checkin_1_of_2(),
        # checkin_7d: spin 2 before -> poll sees prize -> after all done
        _sunday_checkin_1_of_2(),
        prize_popup,
        _sunday_all_done(),
        _sunday_all_done(),
    ]
    client = _ScriptedClient(frames)
    res = run_sunday_lottery(
        client, tmp_path, at=sunday, spin_wait_seconds=3.0, poll_interval=1.0, sleep=lambda _: None
    )
    assert res.succeeded is True
    assert res.all_complete is True
    by_key = {item.key: item for item in res.items}
    assert by_key["audiobook_5d"].status == "SPUN" and by_key["audiobook_5d"].spins_done == 1
    assert by_key["checkin_7d"].status == "SPUN" and by_key["checkin_7d"].spins_done == 2
    # 严禁点到本月签满10天(y=870..910)或连续签到180天(y=1070..1120)
    for _x, y in client.clicks:
        assert not (860 <= y <= 920), f"误点本月签满10天行 y={y}"
        assert not (1060 <= y <= 1130), f"误点连续签到180天行 y={y}"


def test_run_sunday_lottery_non_sunday_skip_force_and_anti_false_green(tmp_path: Path) -> None:
    tuesday = datetime(2026, 12, 22, 13, 0, tzinfo=CHINA_TIMEZONE)
    idle = _ScriptedClient([])
    skipped = run_sunday_lottery(idle, tmp_path, at=tuesday, sleep=lambda _: None)
    assert skipped.succeeded is True and skipped.all_complete is False and skipped.items == ()
    assert idle.connected == 0

    forced = _ScriptedClient([REAL_LOTTERY_BOTTOM_TUE])
    res_tue = run_sunday_lottery(forced, tmp_path, force_any_day=True, at=tuesday, sleep=lambda _: None)
    assert res_tue.succeeded is True and res_tue.all_complete is False
    assert all(item.status == "NOT_ELIGIBLE" for item in res_tue.items)
    assert forced.clicks == []

    # 反假绿：点击后既无中奖弹窗也无次数变化必须判 FAILED
    sunday = datetime(2026, 12, 27, 10, 0, tzinfo=CHINA_TIMEZONE)
    stuck = _ScriptedClient([SUNDAY_LOTTERY_READY] * 20)
    res_stuck = run_sunday_lottery(
        stuck, tmp_path, at=sunday, spin_wait_seconds=2.0, poll_interval=1.0, sleep=lambda _: None
    )
    assert res_stuck.succeeded is False and res_stuck.all_complete is False


# ------------------------------------------------------------------ 凭据 / 命令 / GUI 门禁


def test_weekly_receipts_and_cli_flags(tmp_path: Path) -> None:
    assert "SundayLotteryFlow" in DAILY_TASKS
    assert "WeeklyReadingFlow" in DAILY_TASKS
    sun = datetime(2026, 12, 27, 10, 0, tzinfo=CHINA_TIMEZONE)
    next_mon = datetime(2026, 12, 28, 8, 0, tzinfo=CHINA_TIMEZONE)
    assert iso_week_key(sun) == "2026-W52"
    assert iso_week_key(next_mon) == "2026-W53"

    write_weekly_success(tmp_path, "SundayLotteryFlow", {"screenshot": "a.png"}, at=sun)
    assert weekly_completed([tmp_path], "SundayLotteryFlow", at=sun) is not None
    assert weekly_completed([tmp_path], "SundayLotteryFlow", at=next_mon) is None

    # 短时试跑未标记 verified=True 的凭据不抑制正式执行
    write_success(tmp_path, "WeeklyReadingFlow", {"verified": False, "screenshot": "a.png"}, at=sun)
    assert "WeeklyReadingFlow" not in completed_today([tmp_path], at=sun)

    cmd = build_run_task_command(
        "python.exe",
        ROOT,
        tmp_path / "cfg.json",
        "WeeklyReadingFlow",
        settings={"max_daily_minutes": 60, "book_title": "宇智波"},
    )
    assert "--max-daily-minutes" in cmd and "60" in cmd
    cmd_sun = build_run_task_command(
        "python.exe",
        ROOT,
        tmp_path / "cfg.json",
        "SundayLotteryFlow",
        settings={"force_any_day": True},
    )
    assert "--force" in cmd_sun


def test_gui_skips_sunday_lottery_on_weekday_without_error(tmp_path: Path) -> None:
    gui = object.__new__(QQReaderGui)
    gui._prepare_serial = lambda: True
    gui._settings = default_settings()
    for s in gui._settings.values():
        s.enabled = False
    gui._settings["SundayLotteryFlow"].enabled = True
    gui._settings["SundayLotteryFlow"].values["force_any_day"] = False
    gui._catalog = DEFAULT_TASK_CATALOG
    gui._ordered_catalog = DEFAULT_TASK_CATALOG
    gui._config = SimpleNamespace(machine=SimpleNamespace(record_dir=tmp_path))
    gui.repo_root = tmp_path
    gui._cleanup_daily_emulator = Mock(return_value=True)
    gui._start_serial_plan = Mock()
    gui._log = Mock()
    gui._set_status = Mock()

    with patch("qqreader.tasks.sunday_lottery.is_sunday_business_day", return_value=False):
        gui._run_serial()

    gui._start_serial_plan.assert_not_called()
    assert gui._automation_exit_code == 0


def test_run_task_short_weekly_trial_does_not_write_daily_receipt(monkeypatch, tmp_path: Path) -> None:
    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path / "records",
            screenshot_dir=tmp_path / "shots",
            package_name="com.qq.reader",
        ),
        tasks={},
    )
    monkeypatch.setattr(run_task, "build_maa_client", lambda _c: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(run_task, "run_device_preflight", lambda *_a, **_k: (True, "ok"))
    from argparse import Namespace

    fake_res = SimpleNamespace(
        succeeded=True,
        status="PROGRESSED",
        reason="ok",
        planned_minutes=3,
        before_remaining=527,
        after_remaining=524,
        weekly_claimed=False,
        truncated_by_explicit_cap=True,
        exit_code=0,
        before_screenshot=tmp_path / "b.png",
        after_screenshot=tmp_path / "a.png",
    )
    with patch("qqreader.tasks.weekly_reading.run_weekly_reading", return_value=fake_res):
        code = run_task._main(
            Namespace(
                task="WeeklyReadingFlow",
                config="cfg.json",
                timeout_minutes=20.0,
                minutes=3.0,
                duration_minutes=None,
                max_daily_minutes=75.0,
                force=False,
                book_title="",
                cover_image="",
                no_first_book_fallback=False,
            ),
            object(),
            cfg,
        )
    assert code == 0
    assert not (tmp_path / "records" / "daily_success").exists()


def test_cold_desktop_triggers_start_app_before_retry_in_both_tasks(tmp_path: Path) -> None:
    launcher = (("QQ阅读", (520, 420, 90, 30)), ("游戏中心", (220, 420, 90, 30)))
    # 6 unknown frames -> start_app("com.qq.reader") -> reward frame
    tue = datetime(2026, 12, 22, 13, 0, tzinfo=CHINA_TIMEZONE)
    lot_client = _ScriptedClient([launcher] * 6 + [REAL_LOTTERY_BOTTOM_TUE])
    res_lot = run_sunday_lottery(
        lot_client, tmp_path, package="com.qq.reader", force_any_day=True, at=tue, sleep=lambda _: None
    )
    assert res_lot.succeeded is True
    assert lot_client.started == ["com.qq.reader"]

    wk_client = _ScriptedClient([launcher] * 6 + [REAL_WEEKLY_ROW_FRAME])
    res_wk = run_weekly_reading(
        lambda: wk_client,
        tmp_path,
        lambda _m: 0,
        package="com.qq.reader",
        explicit_cap_minutes=3,
        sync_retries=0,
        at=tue,
        sleep=lambda _: None,
    )
    # 读后校验也复用同一 wk_client（已在福利页）；关键是冷启动触发了 start_app 且找到了周阅读行
    assert wk_client.started == ["com.qq.reader"]
    assert res_wk.before_remaining == 527


def test_sunday_navigation_keeps_scrolling_when_only_checkin_7d_visible(tmp_path: Path) -> None:
    reward_header = (
        ("今日已获赠币90", (256, 54, 208, 28)),
        ("每日阅读领赠币", (34, 650, 159, 27)),
    )
    partial_bottom = (
        ("抽奖回馈礼献不停", (40, 960, 240, 36)),
        ("本周签满7天，抽奖机会+2", (110, 1100, 320, 30)),
        ("已获得抽奖机会+2 今日23:59清零", (110, 1134, 340, 26)),
        ("抽奖(0/2)", (530, 1110, 130, 36)),
    )
    prize_popup = (
        ("恭喜获得", (260, 420, 180, 40)),
        ("20赠币", (290, 500, 120, 30)),
        ("开心收下", (280, 740, 160, 40)),
    )
    frames = [
        # goto_reward_page_result
        reward_header,
        # _navigate_to_lottery_card: first check only sees checkin_7d without audiobook_5d or 回到顶部 -> must swipe
        partial_bottom,
        # after swipe: both rows visible
        SUNDAY_LOTTERY_READY,
        # audiobook_5d: initial read -> before spin -> poll sees prize -> after
        SUNDAY_LOTTERY_READY,
        SUNDAY_LOTTERY_READY,
        prize_popup,
        _sunday_after_audio_frame(),
        _sunday_after_audio_frame(),
        # checkin_7d: initial read -> spin 1 before -> poll sees 1/2 -> after 1/2
        _sunday_after_audio_frame(),
        _sunday_after_audio_frame(),
        _sunday_checkin_1_of_2(),
        _sunday_checkin_1_of_2(),
        # checkin_7d: spin 2 before -> poll sees prize -> after all done
        _sunday_checkin_1_of_2(),
        prize_popup,
        _sunday_all_done(),
        _sunday_all_done(),
    ]
    client = _ScriptedClient(frames)
    sunday = datetime(2026, 12, 27, 10, 0, tzinfo=CHINA_TIMEZONE)
    res = run_sunday_lottery(
        client, tmp_path, at=sunday, spin_wait_seconds=3.0, poll_interval=1.0, sleep=lambda _: None
    )
    assert res.succeeded is True
    assert res.all_complete is True
    assert len(client.swipes) >= 1
    by_key = {item.key: item for item in res.items}
    assert by_key["audiobook_5d"].status == "SPUN" and by_key["audiobook_5d"].spins_done == 1
    assert by_key["checkin_7d"].status == "SPUN" and by_key["checkin_7d"].spins_done == 2


def test_extract_row_items_never_leaks_adjacent_forbidden_row_button() -> None:
    tight_boxes = (
        ("本周签满7天，抽奖机会+2", (110, 768, 320, 28)),
        ("再签2天", (110, 800, 100, 24)),
        # 本月签满10天紧贴下方 70px，按钮 y=848 落在旧硬编码 768+95=863 范围内
        ("本月签满10天，抽奖机会+1", (110, 838, 320, 28)),
        ("抽奖(0/1)", (530, 848, 130, 34)),
    )
    status = parse_checkin_7d_row(tight_boxes)
    assert status.found is True
    assert status.state == "NOT_ELIGIBLE"
    assert status.button is None


def test_daily_coins_threshold_does_not_waive_weekly_tasks_in_reconcile(tmp_path: Path) -> None:
    from qqreader.daily_plan import reconcile_run
    from qqreader.workflow import DailyFlowRun, FlowRunState, FlowStepSnapshot

    now = datetime(2026, 12, 22, 16, 0, tzinfo=CHINA_TIMEZONE)
    snap_ok = FlowStepSnapshot(
        step_id="01-DailyReadingFlow-1",
        task_key="DailyReadingFlow",
        display_name="每日阅读",
        repeat_index=1,
        repeat_total=1,
        settings=(("minutes", 35.0),),
    )
    snap_wk = FlowStepSnapshot(
        step_id="02-WeeklyReadingFlow-1",
        task_key="WeeklyReadingFlow",
        display_name="每周阅读",
        repeat_index=1,
        repeat_total=1,
        settings=(("max_daily_minutes", 75.0),),
    )
    run = DailyFlowRun.start([snap_ok, snap_wk], config_path="test.json", at=now)
    run.complete_current(0, at=now)
    run.start_next(now)
    run.complete_current(1, reason="未推进周阅读", at=now)
    run.state = FlowRunState.COMPLETED_WITH_ERRORS

    reconcile_run(
        run,
        [tmp_path],
        coins_report={
            "verdict": "PASSED",
            "coins": 174,
            "threshold": 150,
            "passed": True,
            "evidence": str(tmp_path / "coins.png"),
            "reason": "今日已获赠币 174 > 150",
        },
    )
    assert run.state is FlowRunState.COMPLETED_WITH_ERRORS
    assert run.assessment.get("accepted_by_daily_coins") is False
    assert "WeeklyReadingFlow" in run.assessment.get("missing", [])
    assert any("不可由日常赠币豁免" in w for w in run.assessment.get("warnings", []))


def test_gui_coins_receipt_skips_daily_but_keeps_uncompleted_weekly_reading(tmp_path: Path) -> None:
    from qqreader.daily_plan import write_daily_coins_receipt

    tuesday = datetime(2026, 12, 22, 16, 0, tzinfo=CHINA_TIMEZONE)
    write_daily_coins_receipt(tmp_path, 174, evidence="coins.png", at=tuesday)
    gui = object.__new__(QQReaderGui)
    gui._prepare_serial = lambda: True
    gui._settings = default_settings()
    apply_daily_preset(gui._settings, formal=True)
    gui._catalog = DEFAULT_TASK_CATALOG
    gui._ordered_catalog = DEFAULT_TASK_CATALOG
    gui._config = SimpleNamespace(machine=SimpleNamespace(record_dir=tmp_path))
    gui.repo_root = tmp_path
    gui._cleanup_daily_emulator = Mock(return_value=True)
    gui._start_serial_plan = Mock()
    gui._log = Mock()
    gui._set_status = Mock()

    with (
        patch("qqreader.daily_plan.business_day", return_value=tuesday.date()),
        patch("qqreader.tasks.sunday_lottery.is_sunday_business_day", return_value=False),
    ):
        gui._run_serial()

    gui._start_serial_plan.assert_called_once()
    assert [plan.spec.key for plan in gui._serial_plan] == ["WeeklyReadingFlow"]


# ------------------------------------------------------------------ 凌晨集中补读（1~2 晚追完）


def test_plan_weekly_burst_minutes_and_waves() -> None:
    from qqreader.tasks.weekly_reading import plan_weekly_burst_minutes, split_burst_waves

    # 周三 00:30（今日日常未跑）：剩 5 次日常(5*33=165)，524-165=359 -> 上限 210
    assert plan_weekly_burst_minutes(524, date(2026, 12, 23), today_daily_done=False) == 210
    assert split_burst_waves(210, 75) == (70, 70, 70)

    # 周四 00:30（今日日常未跑）：剩 4 次日常(4*33=132)，279-132=147 -> (74, 73)
    assert plan_weekly_burst_minutes(279, date(2026, 12, 24), today_daily_done=False) == 147
    assert split_burst_waves(147, 75) == (74, 73)

    # 若今日日常已跑，少扣一次 33m
    assert plan_weekly_burst_minutes(279, date(2026, 12, 24), today_daily_done=True) == 180

    # 剩余日常已可覆盖 -> 0
    assert plan_weekly_burst_minutes(100, date(2026, 12, 24), today_daily_done=False) == 0
    assert split_burst_waves(0, 75) == ()
    assert split_burst_waves(60, 75) == (60,)

    # 周日且日常已完成 -> 剩余 + 3m 缓冲
    assert plan_weekly_burst_minutes(20, date(2026, 12, 27), today_daily_done=True) == 23


def test_calendar_iso_week_key_monday_0030_and_burst_covered_receipt(tmp_path: Path) -> None:
    from qqreader.daily_plan import (
        calendar_iso_week_key,
        weekly_burst_covered,
        write_weekly_burst_covered,
    )

    # 周一 00:30：04:00 业务日仍属上一周，但 QQ 阅读自然周已进入 W53
    mon_0030 = datetime(2026, 12, 28, 0, 30, tzinfo=CHINA_TIMEZONE)
    sun_2330 = datetime(2026, 12, 27, 23, 30, tzinfo=CHINA_TIMEZONE)
    assert iso_week_key(mon_0030) == "2026-W52"
    assert calendar_iso_week_key(mon_0030) == "2026-W53"
    assert calendar_iso_week_key(sun_2330) == "2026-W52"

    # 必须有 verified=True 且带截图证据
    with pytest.raises(ValueError):
        write_weekly_burst_covered(tmp_path, {"verified": False, "screenshot": "a.png"}, at=mon_0030)
    with pytest.raises(ValueError):
        write_weekly_burst_covered(tmp_path, {"verified": True, "screenshot": ""}, at=mon_0030)

    write_weekly_burst_covered(
        tmp_path, {"verified": True, "screenshot": "shot.png", "after_remaining": 130}, at=mon_0030
    )
    assert weekly_burst_covered([tmp_path], at=mon_0030) is not None
    # 周二同自然周可读到；不会误污染上一周 W52 或 WeeklyReadingFlow 周领奖凭据
    tue_0030 = datetime(2026, 12, 29, 0, 30, tzinfo=CHINA_TIMEZONE)
    assert weekly_burst_covered([tmp_path], at=tue_0030) is not None
    assert weekly_burst_covered([tmp_path], at=sun_2330) is None
    assert weekly_completed([tmp_path], "WeeklyReadingFlow", at=mon_0030) is None


def test_burst_runner_two_waves_writes_covered_and_daytime_dedup_receipt(tmp_path: Path) -> None:
    import run_weekly_burst
    from qqreader.daily_plan import weekly_burst_covered

    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path / "records",
            screenshot_dir=tmp_path / "shots",
            package_name="com.qq.reader",
            emulator_path=str(tmp_path / "MuMuManager.exe"),
            emulator_vm_index=4,
        )
    )
    thu_0030 = datetime(2026, 12, 24, 0, 30, tzinfo=CHINA_TIMEZONE)
    # 周四剩 279m -> extra=147m -> 两波 (74, 73)：279 -> 205 -> 132（覆盖完 4*33=132）
    clients = [
        _ScriptedClient([_frame_with_remaining(279)]),
        _ScriptedClient([_frame_with_remaining(205)]),
        _ScriptedClient([_frame_with_remaining(205)]),
        _ScriptedClient([_frame_with_remaining(132)]),
    ]
    it = iter(clients)
    read_calls = []
    shutdowns = []

    rc = run_weekly_burst.run_burst_session(
        cfg,
        tmp_path / "cfg.json",
        max_session_minutes=210,
        wave_minutes=75,
        now_fn=lambda: thu_0030,
        sleep=lambda _: None,
        log=lambda _m: None,
        game_checker=lambda *_a: [],
        launcher=lambda *_a: None,
        client_factory=lambda: next(it),
        read_runner=lambda m: read_calls.append(m) or 0,
        shutdown_fn=lambda *_a: shutdowns.append(True) or True,
    )
    assert rc == 0
    assert read_calls == [74, 73]
    assert shutdowns == [True]
    assert weekly_burst_covered([tmp_path / "records"], at=thu_0030) is not None
    # 当日 06:00 锚点已写入 WeeklyReadingFlow 去重凭据，白天 06:00 AUTO-MAS 跳过补读
    thu_0600 = datetime(2026, 12, 24, 6, 0, tzinfo=CHINA_TIMEZONE)
    assert "WeeklyReadingFlow" in completed_today([tmp_path / "records"], at=thu_0600)


def test_burst_runner_stops_on_unverified_progress_anti_false_green(tmp_path: Path) -> None:
    import run_weekly_burst
    from qqreader.daily_plan import weekly_burst_covered

    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path / "records",
            screenshot_dir=tmp_path / "shots",
            package_name="com.qq.reader",
            emulator_path=str(tmp_path / "MuMuManager.exe"),
            emulator_vm_index=4,
        )
    )
    thu_0030 = datetime(2026, 12, 24, 0, 30, tzinfo=CHINA_TIMEZONE)
    clients = [
        _ScriptedClient([_frame_with_remaining(279)]),
        _ScriptedClient([_frame_with_remaining(279)] * 8),
    ]
    it = iter(clients)
    shutdowns = []
    rc = run_weekly_burst.run_burst_session(
        cfg,
        tmp_path / "cfg.json",
        sync_retries=1,
        sync_wait_seconds=0,
        now_fn=lambda: thu_0030,
        sleep=lambda _: None,
        log=lambda _m: None,
        game_checker=lambda *_a: [],
        launcher=lambda *_a: None,
        client_factory=lambda: next(it),
        read_runner=lambda _m: 0,
        shutdown_fn=lambda *_a: shutdowns.append(True) or True,
    )
    assert rc == 2
    assert shutdowns == [True]
    assert weekly_burst_covered([tmp_path / "records"], at=thu_0030) is None


def test_burst_runner_preserves_emulator_on_captcha(tmp_path: Path) -> None:
    import run_weekly_burst

    cfg = SimpleNamespace(
        machine=SimpleNamespace(
            record_dir=tmp_path / "records",
            screenshot_dir=tmp_path / "shots",
            package_name="com.qq.reader",
            emulator_path=str(tmp_path / "MuMuManager.exe"),
            emulator_vm_index=4,
        )
    )
    wed_0030 = datetime(2026, 12, 23, 0, 30, tzinfo=CHINA_TIMEZONE)
    cap_client = _ScriptedClient([[("安全验证", (200, 300, 120, 40)), ("拖动下方滑块", (200, 500, 160, 40))]])
    shutdowns = []
    rc = run_weekly_burst.run_burst_session(
        cfg,
        tmp_path / "cfg.json",
        now_fn=lambda: wed_0030,
        sleep=lambda _: None,
        log=lambda _m: None,
        game_checker=lambda *_a: [],
        launcher=lambda *_a: None,
        client_factory=lambda: cap_client,
        read_runner=lambda _m: 0,
        shutdown_fn=lambda *_a: shutdowns.append(True) or True,
    )
    assert rc == 23
    assert shutdowns == []
    assert cap_client.clicks == []
