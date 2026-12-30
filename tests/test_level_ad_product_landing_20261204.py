"""2026-12-04：等级 points 行「第三方商品/直播落地页」出口修复（level_ad.py watch()）。

当天实机（DailyLevelAdFlow）points 行 09:31:49 exit=2 LEVEL_AD_INCOMPLETE，reason
「等级广告单条等待超时」。失败记录 DailyLevelAdFlow_20261204_093149.json 的实机 OCR 是
拼多多秒杀落地页：拼多多|应用版本 / 恭喜获得|元秒杀资格 / 确认奖品信息 /
iPhone 17 Pro Max / ¥1395 / 立即购买 / 仅剩00:08:21.6 / 左上 X(113,50) / 反馈(651,52)。
2026-12-02 的黄天鹅直播页（DailyLevelAdFlow_20261202_094143.json：「需要下滑浏览更多
才能领取奖励哦」+ 左上 X(37,98)）是同根因的另一种页型。

夹具直接由上面两条失败记录的 ``failure.ocr`` 生成
（tests/fixtures/level_product_landing_20261204.json），不是手写坐标。

覆盖三种页型 + 出口失败语义：
  1. 第三方商品页，页头有 X                  → 点一次 X 回等级页；
  2. 要求「下滑浏览更多」的直播页            → 先补下滑，再不成就返回键；
  3. 无任何可识别出口的页面                  → 保持旧语义（不点不返回，等到超时）。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]

from qqreader.tasks import level_ad as level  # noqa: E402
from qqreader.tasks.level_ad import (  # noqa: E402
    browse_more_hint,
    level_row,
    level_row_done,
    live_ad_countdown,
    thirdparty_product_landing,
    webview_landing_close,
)

FIXTURES = Path(__file__).parent / "fixtures"

LEVEL_BOXES = [
    ("用户等级", (20, 60, 120, 30)),
    ("等级福利", (20, 150, 120, 30)),
    ("提升等级", (20, 90, 100, 30)),
]

# 既不在第三方、也没有商品页特征的普通页：应当保持「只观察」的旧行为。
NO_EXIT_BOXES = [
    ("商品详情", (20, 300, 200, 40)),
    ("立即购买", (20, 1240, 200, 40)),
]


def frame(name: str):
    payload = json.loads((FIXTURES / "level_product_landing_20261204.json").read_text(encoding="utf-8"))
    return [(text, tuple(box)) for text, box in payload[name]["boxes"]]


def label_box(boxes, label):
    return next((box for text, box in boxes if text.strip() == label), None)


# --------------------------------------------------------------- 三种页型识别


def test_pdd_product_landing_recognised_on_real_ocr() -> None:
    """2026-12-04 拼多多秒杀落地页：新判据认出它，旧判据一个都不认。"""
    boxes = frame("pdd_product_landing_20261204")
    assert thirdparty_product_landing(boxes) is True
    # 页头 X 就是实机 OCR 的 (113,50,37,36)，且不在正文。
    assert webview_landing_close(boxes) == (113, 50, 37, 36)
    # 同一天失败记录里「恭喜获得|元秒杀资格」是广告方冒充的领奖文案，
    # 不能因此把这一页当成 QQ阅读领奖页。
    assert any("恭喜获得" in text for text, _ in boxes)


def test_pdd_landing_is_not_recognised_by_old_generic_judges() -> None:
    """回归说明：只靠旧判据这页仍然漏网（这正是空转到超时的根因）。"""
    boxes = frame("pdd_product_landing_20261204")
    assert level.generic_thirdparty_landing(boxes) is False
    assert level.unknown_thirdparty_landing(boxes) is False
    assert level.jd_accel_webview(boxes) is False


def test_live_browse_hint_page_recognised() -> None:
    """2026-12-02 黄天鹅直播页：认「下滑浏览更多」提示。"""
    boxes = frame("tiane_live_landing_20261202")
    assert browse_more_hint(boxes) is True
    assert thirdparty_product_landing(boxes) is True


def test_no_exit_page_is_not_a_landing_page() -> None:
    """无商品特征、无 X、无浏览提示的页面不得被新判据接管。"""
    assert thirdparty_product_landing(NO_EXIT_BOXES) is False
    assert browse_more_hint(NO_EXIT_BOXES) is False


def test_level_page_is_never_a_landing_page() -> None:
    """等级页自身（含「立即领取」按钮）不能被判成落地页而提前退。"""
    assert thirdparty_product_landing(LEVEL_BOXES) is False
    assert browse_more_hint(LEVEL_BOXES) is False


def test_ad_body_with_own_countdown_is_never_a_landing_page() -> None:
    """正在播、带自己计时的广告：不许当死页面提前退。"""
    boxes = [
        ("广告", (20, 60, 60, 30)),
        ("浏览15秒可获得奖励", (20, 90, 420, 40)),
        ("拼多多", (20, 140, 120, 40)),
        ("¥1399", (200, 900, 100, 40)),
        ("立即购买", (500, 1200, 160, 40)),
        ("X", (113, 50, 37, 36)),
    ]
    assert live_ad_countdown("".join(t for t, _ in boxes)) is True
    assert thirdparty_product_landing(boxes) is False


def test_ad_body_with_skip_is_never_a_landing_page() -> None:
    """带「我要加速/跳过」的广告页本体仍由既有分支处理。"""
    boxes = [
        ("跳过", (700, 50, 60, 30)),
        ("我要加速", (520, 1200, 160, 40)),
        ("拼多多", (20, 140, 120, 40)),
        ("¥1399", (200, 900, 100, 40)),
        ("立即购买", (500, 1200, 160, 40)),
    ]
    assert thirdparty_product_landing(boxes) is False


def test_foreign_foreground_app_is_a_landing_page() -> None:
    """包名判据优先：前台不是 QQ阅读就直接按落地页处理。"""
    assert thirdparty_product_landing(
        [("随便什么", (10, 200, 100, 40))],
        current_app="com.xunmeng.pinduoduo",
        package="com.qq.reader",
    ) is True
    assert thirdparty_product_landing(
        [("随便什么", (10, 200, 100, 40))],
        current_app="com.qq.reader:push",
        package="com.qq.reader",
    ) is False


# ------------------------------------------------------------- watch() 实跑回放


def _watch_source() -> str:
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    return source.split("def watch():", 1)[1].split("for kind in", 1)[0]


def replay_watch(first_boxes, next_boxes, *, exit_works=True):
    """在隔离环境执行 watch()：第一帧是落地页，退出成功后下一帧是等级页。"""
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


def test_watch_exits_pdd_landing_with_one_header_x() -> None:
    """页型 1：实机拼多多页 → 观察 8 秒后只点一次页头 X 就回等级页。"""
    boxes = frame("pdd_product_landing_20261204")
    result, taps, backs, swipes = replay_watch(boxes, LEVEL_BOXES)
    assert result[0] is True, result
    assert len(taps) == 1, taps
    assert taps[0][1] == (113, 50, 37, 36), taps
    assert taps[0][0] >= level.LANDING_DWELL_SECONDS, taps  # 不是一看见就退
    assert backs == [] and swipes == []


def test_watch_swipes_live_hint_page_then_uses_back() -> None:
    """页型 2：黄天鹅直播页 → 两次出口各补 3 次下滑，第三次才发返回键。"""
    boxes = frame("tiane_live_landing_20261202")
    result, taps, backs, swipes = replay_watch(boxes, LEVEL_BOXES)
    assert result[0] is True, result
    assert len(swipes) == 6, swipes            # 2 次出口 × 3 次下滑
    assert [key for _, key in backs] == [4], backs
    assert taps == []                          # 有浏览提示时不点 X，先补下滑


def test_watch_keeps_observe_only_on_unrecognised_page() -> None:
    """页型 3：无出口页面 → 仍然不点、不返回，直到单条等待超时。"""
    result, taps, backs, swipes = replay_watch(NO_EXIT_BOXES, NO_EXIT_BOXES, exit_works=False)
    assert result == (False, "等级广告单条等待超时"), result
    assert taps == [] and backs == [] and swipes == []


def test_watch_fails_after_three_landing_exits() -> None:
    """出口链失败：3 次出口仍在落地页 → 返回 False 给外层判 exit=2。"""
    boxes = frame("pdd_product_landing_20261204")
    result, taps, backs, swipes = replay_watch(boxes, boxes, exit_works=False)
    assert result[0] is False, result
    assert "三次出口后仍未回到等级页" in result[1], result
    assert len(taps) + len(backs) == level.MAX_LANDING_EXIT_ATTEMPTS, (taps, backs)


def test_watch_landing_branch_is_bounded_and_before_recogniser() -> None:
    """分支必须排在识别器之前（否则仍会空转），并且有次数上限。"""
    watch = _watch_source()
    assert "thirdparty_product_landing(fresh" in watch
    assert watch.index("thirdparty_product_landing(fresh") < watch.index(
        "decision = recognizer.evaluate(observation)"
    )
    assert level.MAX_LANDING_EXIT_ATTEMPTS == 3
    assert "product_landing_attempts += 1" in watch
    assert "product_landing_attempts > MAX_LANDING_EXIT_ATTEMPTS" in watch


def test_landing_branch_only_taps_header_close_or_back() -> None:
    """分支内只允许页头 X（重新定位）与返回键，绝不点购买类按钮。"""
    watch = _watch_source()
    branch = watch.split("if (thirdparty_product_landing(fresh", 1)[1].split(
        "decision = recognizer", 1
    )[0]
    assert "webview_landing_close(read())" in branch
    assert "_tap(client, reloc)" in branch
    assert "client.click_key(4)" in branch
    assert "立即购买" not in branch
    assert "加入购物车" not in branch


# ----------------------------------------------------- 完成判据没有被放宽


def test_landing_pages_are_not_points_completion() -> None:
    """落地页（含退出动作）永远不算积分行完成。"""
    for name in ("pdd_product_landing_20261204", "tiane_live_landing_20261202"):
        boxes = frame(name)
        assert level_row(boxes, "points") is None, name
        assert level_row_done(boxes, "points") is False, name


def test_points_completion_still_requires_row_done_and_records() -> None:
    """完成判据未改：仍只认 level_row_done 与 daily_components 落盘。"""
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    loop = source.split('for kind in ("coin", "points"):', 1)[1]
    assert "level_row_done(boxes, kind)" in loop
    assert "write_level_success(record_dir, kind," in loop
    assert "多次广告后仍未确认任务行完成" in loop
    # 出口链失败仍走 exit=2 + LEVEL_AD_INCOMPLETE，不改成「视为完成」。
    assert 'return fail("LEVEL_AD_INCOMPLETE", reason, kind=kind)' in source
