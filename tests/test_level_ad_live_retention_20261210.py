"""2026-12-10：等级 points 行直播落地页「挽留弹窗」出口修复（level_ad.py watch()）。

当天实机（gui_DailyLevelAdFlow_20261210_101548.log 10:15:48→10:20:24 exit=2）points 行判
LEVEL_AD_INCOMPLETE「第三方商品/直播落地页三次出口后仍未回到等级页, 保留现场」。
失败记录 configs/runtime/records/DailyLevelAdFlow_20261210_102024.json 的 failure.ocr 是
直播落地页 + 挽留层：

    直播中 / X(38,100) / 再看24秒可得奖励 / 继续观看(305,762) / 坚持退出(313,853)
    立即领取(554,989) / 进入直播间(284,1125) / 优惠券 / 30元

根因：2026-12-04 的第三方落地页出口阶梯点页头 X 后弹出这层挽留浮层，之后每次出口都撞在
挽留层上，三次出口用完仍在原地。同批外部应用链路交接记录里已有
「TAP 坚持退出 @AD_RETENTION」，等级页链路没有复用这套处置。

夹具直接由上面那条失败记录的 ``failure.ocr`` 生成
（tests/fixtures/level_live_retention_20261210.json），不是手写坐标。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]

from qqreader.runner import handoff as handoff_module  # noqa: E402
from qqreader.tasks import level_ad as level  # noqa: E402
from qqreader.tasks.level_ad import (  # noqa: E402
    level_row,
    level_row_done,
    retention_exit_button,
    thirdparty_product_landing,
    webview_landing_close,
)

FIXTURES = Path(__file__).parent / "fixtures"

LEVEL_BOXES = [
    ("用户等级", (20, 60, 120, 30)),
    ("等级福利", (20, 150, 120, 30)),
    ("提升等级", (20, 90, 100, 30)),
    ("看小视频 +5积分", (40, 420, 320, 40)),
    ("看小视频", (520, 420, 120, 40)),
]

#: 挽留层背后的转化按钮与「继续观看」：任何情况下都不许点。
FORBIDDEN_LABELS = ("立即领取", "进入直播间", "立即购买", "单独购买", "继续观看")


def frame(name: str = "live_retention_20261210"):
    payload = json.loads(
        (FIXTURES / "level_live_retention_20261210.json").read_text(encoding="utf-8")
    )
    return [(text, tuple(box)) for text, box in payload[name]["boxes"]]


def boxes_named(boxes, labels):
    return [box for text, box in boxes if text.strip() in labels]


def without(boxes, *labels):
    """从真实帧里摘掉指定文案，用来做「不误触发」的反例。"""
    return [(text, box) for text, box in boxes if text.strip() not in labels]


# ------------------------------------------------------------- 挽留层判据本身


def test_real_frame_has_a_live_retention_exit_button() -> None:
    """12-10 真实帧：入口是页头 X，挽留层出口是「坚持退出」(313,853)。"""
    boxes = frame()
    assert retention_exit_button(boxes, live_landing=True) == (313, 853, 90, 28)
    # 旧判据（不带 live_landing）认不出这一层，这正是原来三次出口都撞墙的根因。
    assert retention_exit_button(boxes) is None


def test_live_retention_keeps_the_same_exit_label_table() -> None:
    """出口标签复用 runner.handoff.RETENTION_MARKERS（@AD_RETENTION 的同一张表）。"""
    assert "坚持退出" in handoff_module.RETENTION_MARKERS
    assert level.RETENTION_EXIT_LABELS == ("坚持退出",)
    assert all(label in handoff_module.RETENTION_MARKERS for label in level.RETENTION_EXIT_LABELS)


def test_retention_button_is_only_the_stubborn_exit() -> None:
    """命中挽留层时只返回「坚持退出」，不会返回继续观看/立即领取/进入直播间。"""
    boxes = frame()
    button = retention_exit_button(boxes, live_landing=True)
    assert button is not None
    conversion = boxes_named(boxes, {"继续观看", "立即领取", "进入直播间", "再看24秒可得奖励"})
    assert button not in conversion


def test_retention_layer_is_not_recognised_without_exit_label() -> None:
    """反例：只有「继续观看」没有「坚持退出」时不误判成挽留层。"""
    boxes = without(frame(), "坚持退出")
    assert retention_exit_button(boxes, live_landing=True) is None


def test_retention_layer_is_not_recognised_without_keep_watching_hint() -> None:
    """反例：只有「坚持退出」、没有任何挽留文案时不误判（旧体验类文案仍按旧规则）。"""
    boxes = without(frame(), "继续观看", "再看24秒可得奖励")
    assert retention_exit_button(boxes, live_landing=True) is None


def test_retention_button_never_fires_on_level_page() -> None:
    """等级页（含「立即领取」按钮）不得被当成挽留层。"""
    assert retention_exit_button(LEVEL_BOXES, live_landing=True) is None


def test_real_frame_is_still_the_20261204_product_landing() -> None:
    """同一帧仍走 2026-12-04 的第三方商品/直播落地页分支（页头 X 是出口）。"""
    boxes = frame()
    assert thirdparty_product_landing(boxes) is True
    assert webview_landing_close(boxes) == (38, 100, 38, 36)


# ------------------------------------------------------------- watch() 实跑回放


def _watch_source() -> str:
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    return source.split("def watch():", 1)[1].split("for kind in", 1)[0]


def _code_only(text: str) -> str:
    """去掉注释行，只留会执行的代码（注释里点名的按钮不算点击目标）。"""
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("#"))


def replay_watch(first_boxes, next_boxes, *, exit_works=True):
    """在隔离环境执行真实的 watch()：第一帧是落地页，出口成功后下一帧是等级页。"""
    tree = ast.parse(Path(level.__file__).read_text(encoding="utf-8"))
    watch = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "watch"
    )
    state = SimpleNamespace(now=0.0, page=0)
    taps, backs, swipes = [], [], []

    def read():
        return first_boxes if state.page == 0 else next_boxes

    def sleep(seconds, token):
        state.now += seconds

    def tap(client, box):
        taps.append((round(state.now, 2), tuple(box)))
        if exit_works:
            state.page = 1

    def swipe(*args, **kwargs):
        swipes.append(args)

    def click_key(key):
        backs.append((round(state.now, 2), key))
        if exit_works and state.page == 0:
            state.page = 1

    client = SimpleNamespace(
        swipe=swipe,
        click_key=click_key,
        start_app=lambda *args, **kwargs: None,
        screencap=lambda: None,
    )

    def observe(_arg):
        texts = [text for text, _ in read()]
        return SimpleNamespace(ocr_texts=texts, current_app=None)

    env = dict(
        vars(level),
        kind="points",
        package="com.qq.reader",
        record_dir=None,
        deadline=500,
        clock=SimpleNamespace(now=lambda: state.now, sleep=sleep),
        token=None,
        time=SimpleNamespace(monotonic=lambda: state.now),
        definition=SimpleNamespace(contract=None),
        read=read,
        _tap=tap,
        observer=SimpleNamespace(observe=observe),
        client=client,
        recognizer=Mock(),
    )
    exec(compile(ast.Module(body=[watch], type_ignores=[]), str(level.__file__), "exec"), env)
    result = env["watch"]()
    return result, taps, backs, swipes


def test_watch_exits_live_retention_with_one_stubborn_exit() -> None:
    """12-10 真实帧：观察 8 秒后只点一次「坚持退出」，随即回到等级页。"""
    boxes = frame()
    result, taps, backs, swipes = replay_watch(boxes, LEVEL_BOXES)
    assert result[0] is True, result
    assert len(taps) == 1, taps
    assert taps[0][1] == (313, 853, 90, 28), taps
    assert taps[0][0] >= level.LANDING_DWELL_SECONDS, taps  # 不是一看见就退
    assert backs == [] and swipes == []


def test_watch_never_taps_a_conversion_button_on_live_retention() -> None:
    """同一帧：点击目标与任何转化按钮/继续观看都不重合（tapped_forbidden 为空）。"""
    boxes = frame()
    result, taps, *_ = replay_watch(boxes, LEVEL_BOXES)
    assert result[0] is True, result
    forbidden = boxes_named(boxes, set(FORBIDDEN_LABELS))
    assert forbidden, "夹具里必须有转化按钮才谈得上断言"
    tapped = {box for _, box in taps}
    assert tapped & set(forbidden) == set()


def test_watch_still_uses_header_x_when_retention_absent() -> None:
    """挽留层判据没命中时不改变旧行为：仍点重新定位的页头 X。"""
    boxes = without(frame(), "坚持退出", "继续观看", "再看24秒可得奖励")
    result, taps, backs, swipes = replay_watch(boxes, LEVEL_BOXES)
    assert result[0] is True, result
    assert [box for _, box in taps] == [(38, 100, 38, 36)], taps
    assert backs == [] and swipes == []


def test_watch_fails_after_three_retention_exits() -> None:
    """出口链失败：3 次出口（含坚持退出）仍在原地 → 返回 False 给外层判 exit=2。"""
    boxes = frame()
    result, taps, backs, swipes = replay_watch(boxes, boxes, exit_works=False)
    assert result[0] is False, result
    assert "三次出口后仍未回到等级页" in result[1], result
    assert len(taps) + len(backs) == level.MAX_LANDING_EXIT_ATTEMPTS, (taps, backs)


def test_watch_retention_branch_shares_the_landing_budget() -> None:
    """挽留层出口与 2026-12-04 出口共用 MAX_LANDING_EXIT_ATTEMPTS，没有新的无上限重试。"""
    watch = _watch_source()
    assert "retention_exit_button(fresh, live_landing=True)" in watch
    branch = watch.split("product_landing_attempts += 1", 1)[1].split(
        "if product_landing_attempts <= 2:", 1
    )[0]
    assert "retention_exit_button(fresh, live_landing=True)" in branch
    assert "product_landing_attempts > MAX_LANDING_EXIT_ATTEMPTS" in watch
    assert level.MAX_LANDING_EXIT_ATTEMPTS == 3
    # 分支在识别器之前（否则仍会空转到「等级广告单条等待超时」）。
    assert watch.index("retention_exit_button(fresh, live_landing=True)") < watch.index(
        "decision = recognizer.evaluate(observation)"
    )


def test_watch_retention_branch_taps_only_the_stubborn_exit() -> None:
    """分支内只允许「坚持退出」与页头 X/返回键，绝不点转化按钮。"""
    watch = _code_only(_watch_source())
    branch = watch.split("thirdparty_product_landing(fresh", 1)[1].split(
        "decision = recognizer", 1
    )[0]
    assert "_tap(client, reloc)" in branch
    for label in FORBIDDEN_LABELS + ("立即购买", "单独购买"):
        assert label not in branch, label


# ----------------------------------------------------- 完成判据没有被放宽


def test_live_retention_frame_is_not_points_completion() -> None:
    """落地页+挽留层永远不算积分行完成。"""
    boxes = frame()
    assert level_row(boxes, "points") is None
    assert level_row_done(boxes, "points") is False


def test_points_completion_still_requires_row_done_and_records() -> None:
    """完成判据未改：仍只认 level_row_done 与 daily_components 落盘。"""
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    loop = source.split('for kind in ("coin", "points"):', 1)[1]
    assert "level_row_done(boxes, kind)" in loop
    assert "write_level_success(record_dir, kind," in loop
    assert "多次广告后仍未确认任务行完成" in loop
    assert 'return fail("LEVEL_AD_INCOMPLETE", reason, kind=kind)' in source
