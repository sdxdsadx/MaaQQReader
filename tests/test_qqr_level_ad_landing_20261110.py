"""2026-11-10 run 1270 / 1271：没有页头 X/返回的第三方落地页退出修复。

背景（真实日志，DailyLevelAdFlow 两轮均失败于「等级广告单条等待超时」）：

* run 1270 `runtime/logs/gui_output_124372.log`：点「我要加速」后落到**天猫商品
  落地页**。observe 只 OCR 到「天猫 / 旗舰店 / 商品名」，超时帧更完整：底部
  「打开淘宝App」+ 右上「反馈」+ 一堆商品文案；页头没有可识别的 X/返回。
* run 1271 `runtime/logs/gui_output_122044.log`：落到**淘宝 App 详情页**，
  OCR 有「应用名：淘宝」「打开淘宝」「下载淘宝」「反馈」，还有被 OCR 成 `BüY`
  的块；同样没有页头 X/返回。

根因：`generic_thirdparty_landing` 仍要求「顶栏 X/返回 + 反馈」，两页都只有
「反馈」而没有可点的页头退出，于是既不点返回也不 `start_app`，空转到 180 秒。

本文件覆盖：
  1. run 1270 天猫商品页识别为第三方落地页（不是 QQ阅读自身页）；
  2. run 1271 淘宝详情页同样识别；
  3. 浏览时间未满：只观察，不返回、不点打开/下载淘宝、不输入；
  4. 浏览时间已满：先 `click_key(4)` 最多 2 次（间隔 1.5s），仍不回来才 `start_app`；
  5. 全程不点「打开淘宝 / 下载淘宝 / 输入框 / 获取验证码 / 登录按钮」，`BüY` 也不点；
  6. 登录墙旧用例与「有页头 X」的既有通用落地页回归仍通过；
  7. 「坚持退出」挽留弹窗仍走既有 retention 分支，而不是去点打开/下载。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import List, Tuple
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]

from qqreader.tasks import level_ad as level  # noqa: E402
from qqreader.tasks.level_ad import (  # noqa: E402
    LOGIN_WALL_BROWSE_SECONDS,
    LOGIN_WALL_MARGIN_SECONDS,
    foreign_foreground_app,
    generic_thirdparty_landing,
    login_wall_exit_ready,
    retention_exit_button,
    thirdparty_exit_ready,
    thirdparty_login_wall,
    unknown_thirdparty_landing,
    webview_landing_close,
)

FIXTURES = Path(__file__).parent / "fixtures"

Box = Tuple[int, int, int, int]

#: 任何情况下都不许被点击的控件文案
FORBIDDEN_TAP_TEXTS = {
    "打开淘宝",
    "打开淘宝App",
    "下载淘宝",
    "应用名：淘宝|开发者：浙江淘宝网络有限公司",
    "+86请输入手机号",
    "获取验证码",
    "账号密码登录",
    "请重新登录",
    "请输入手机号",
    "BüY",
}


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def run_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in
            _load("level_landing_20261110_runs.json")["frames"][name]["boxes"]]


def login_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in
            _load("level_login_wall_20261110.json")["frames"][name]["boxes"]]


def landing_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in
            _load("level_thirdparty_landing_20261110.json")[name]["boxes"]]


def chain_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in
            _load("level_ad_manual_chain_20261108.json")["frames"][name]["boxes"]]


def label_box(boxes: List[Tuple[str, Box]], label: str):
    return next((box for text, box in boxes if text.strip() == label), None)


def label_boxes(boxes: List[Tuple[str, Box]], labels) -> set:
    return {box for text, box in boxes if text.strip() in labels}


# ----------------------------------------------------- 1/2. 两轮真实落地页识别


def test_run1270_tmall_landing_is_thirdparty_landing() -> None:
    """run 1270 天猫商品页：只有「反馈」+「打开淘宝App」，没有页头 X。"""
    boxes = run_frame("run1270_tmall_product_landing")
    text = "".join(t for t, _ in boxes)
    assert unknown_thirdparty_landing(boxes) is True
    # 页头 X/返回确实不可用——这是旧逻辑空转的直接原因
    assert webview_landing_close(boxes) is None
    assert generic_thirdparty_landing(boxes) is False
    # 不是 QQ阅读自身的等级/积分页，也不是登录墙
    assert level.is_level_page(text) is False
    assert thirdparty_login_wall(boxes) is False
    # 关键特征都在（反馈在右上，打开淘宝App 在底部，不在页头）
    assert label_box(boxes, "反馈") is not None
    assert label_box(boxes, "打开淘宝App") is not None
    assert "天猫" in text


def test_run1271_taobao_detail_is_thirdparty_landing() -> None:
    """run 1271 淘宝详情页：应用名：淘宝 + 打开淘宝 + 下载淘宝 + 反馈。"""
    boxes = run_frame("run1271_taobao_app_detail")
    text = "".join(t for t, _ in boxes)
    assert unknown_thirdparty_landing(boxes) is True
    assert webview_landing_close(boxes) is None
    assert generic_thirdparty_landing(boxes) is False
    assert level.is_level_page(text) is False
    assert label_box(boxes, "打开淘宝") is not None
    assert label_box(boxes, "下载淘宝") is not None
    # 被 OCR 成 BüY 的块是装饰块，不在任何可点集合里，也不是落地页判据
    assert label_box(boxes, "BüY") is not None
    assert "BüY" not in level.LANDING_OCR_MARKERS


def test_foreground_package_is_the_primary_signal() -> None:
    """前台包名优先：不是 QQ阅读就是第三方落地页，不看 OCR；探测不到才回退 OCR。"""
    assert foreign_foreground_app("com.taobao.taobao", "com.qq.reader") is True
    assert foreign_foreground_app("com.tmall.wireless", "com.qq.reader") is True
    assert foreign_foreground_app("com.qq.reader:push", "com.qq.reader") is False
    assert foreign_foreground_app("com.qq.reader", "com.qq.reader") is False
    assert foreign_foreground_app(None, "com.qq.reader") is False
    assert foreign_foreground_app("", "com.qq.reader") is False
    # 包名命中时 OCR 为空也算落地页（页面可能还没渲染出文字）
    assert unknown_thirdparty_landing([], current_app="com.taobao.taobao",
                                      package="com.qq.reader") is True
    # 包名未知且没有 OCR 证据时不猜
    assert unknown_thirdparty_landing([], current_app=None, package="com.qq.reader") is False
    # 前台仍是 QQ阅读时，OCR 回退也要有证据
    assert unknown_thirdparty_landing(run_frame("run1270_tmall_product_landing"),
                                      current_app="com.qq.reader",
                                      package="com.qq.reader") is True
    assert unknown_thirdparty_landing(chain_frame("1_level_page_dongjing_row"),
                                      current_app="com.qq.reader",
                                      package="com.qq.reader") is False


def _on_recent_page(text: str) -> bool:
    """2026-11-10 准备复测时的落地页。"""
    return "天猫" in text or "淘宝" in text


def test_ad_page_body_is_never_treated_as_landing() -> None:
    """还没跳走的广告素材页（我要加速/去浏览/跳过/上滑或点击）不算落地页。"""
    for name in ("2_jd_ad_page", "5_dialog_confirm_exit"):
        boxes = chain_frame(name)
        assert unknown_thirdparty_landing(boxes) is False, name
    # run 1270/1271 点按钮前的广告页（有「去浏览15秒」+「上滑或点击」）
    ad_text = ["广告", "天猫", "反馈", "去浏览15秒", "上滑或点击跳转到详情页或第三方应用",
               "请勿中断浏览以免任务失败", "恭喜获得限时奖励"]
    boxes = [(t, (10, 100 + 40 * i, 200, 30)) for i, t in enumerate(ad_text)]
    assert unknown_thirdparty_landing(boxes) is False


def test_level_page_with_feedback_ocr_is_not_landing() -> None:
    """等级页偶尔也带「反馈」时不能被当第三方落地页（否则误退等级页）。"""
    boxes = chain_frame("1_level_page_dongjing_row") + [("反馈", (651, 53, 49, 31))]
    assert unknown_thirdparty_landing(boxes) is False


def test_qq_reader_reward_page_is_not_a_landing() -> None:
    """QQ阅读自己的领奖页（恭喜获得 / 奖励已领取）带「反馈」也不算第三方落地页。"""
    claimed = chain_frame("4_reward_claimed_skip")
    assert label_box(claimed, "反馈") is not None
    assert unknown_thirdparty_landing(claimed) is False
    reward = [("反馈", (651, 53, 49, 31)),
              ("恭喜获得奖励", (225, 410, 267, 36)),
              ("立即领取", (280, 700, 150, 40))]
    assert unknown_thirdparty_landing(reward) is False


# ------------------------------------------------ 3/4. 退出时机与退出顺序


def _watch_function():
    tree = ast.parse(Path(level.__file__).read_text(encoding="utf-8"))
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "watch"
    )


def _replay(pages, *, apps=None, advance_on=("tap", "back", "start_app"),
            now: float = 0.0, package: str = "com.qq.reader"):
    """隔离执行 watch()：pages 为逐帧 OCR 框，``advance_on`` 指定哪些动作会翻页。

    返回 ``(watch 结果, 事件列表, client)``；事件为 ``(时刻, 动作, 参数)``，
    动作只有 ``tap`` / ``back`` / ``start_app``。
    """
    watch = _watch_function()
    apps = list(apps) if apps is not None else [None] * len(pages)
    state = SimpleNamespace(now=now, page=0)
    events: List[Tuple[float, str, object]] = []

    def index():
        return min(state.page, len(pages) - 1)

    def current():
        return pages[index()]

    def advance(action: str):
        if action in advance_on and state.page < len(pages) - 1:
            state.page += 1

    def read():
        return current()

    def sleep(seconds, token):
        state.now += seconds

    def tap(client, box):
        events.append((round(state.now, 3), "tap", tuple(box)))
        advance("tap")

    client = Mock()

    def click_key(keycode):
        events.append((round(state.now, 3), "back", keycode))
        advance("back")

    def start_app(name):
        events.append((round(state.now, 3), "start_app", name))
        advance("start_app")

    client.click_key.side_effect = click_key
    client.start_app.side_effect = start_app

    env = dict(
        vars(level),
        kind="points",
        record_dir=None,
        screenshot_dir=Path("."),
        stamp="20261110_180941",
        package=package,
        deadline=10_000.0,
        clock=SimpleNamespace(now=lambda: state.now, sleep=sleep),
        token=None,
        time=SimpleNamespace(monotonic=lambda: state.now),
        definition=SimpleNamespace(contract=None),
        read=read,
        _tap=tap,
        observer=SimpleNamespace(
            observe=lambda arg: SimpleNamespace(
                ocr_texts=[t for t, _ in current()],
                current_app=apps[index()],
            )
        ),
        client=client,
        recognizer=Mock(),
    )
    exec(compile(ast.Module(body=[watch], type_ignores=[]), str(level.__file__), "exec"), env)
    result = env["watch"]()
    return result, events, client


def _threshold() -> float:
    return LOGIN_WALL_BROWSE_SECONDS + LOGIN_WALL_MARGIN_SECONDS


def _forbidden_taps(events, *frames):
    forbidden = set()
    for frame in frames:
        forbidden |= label_boxes(frame, FORBIDDEN_TAP_TEXTS)
    return [e for e in events if e[1] == "tap" and e[2] in forbidden]


def test_watch_observes_until_browse_time_then_backs_once() -> None:
    """浏览时间未满只观察；满 15s+余量后第一次动作就是返回键，不点打开/下载。"""
    ad = chain_frame("2_jd_ad_page")
    tmall = run_frame("run1270_tmall_product_landing")
    result, events, _client = _replay([ad, tmall, chain_frame("6_level_page_points_done")])
    assert result[0] is True, result
    taps = [e for e in events if e[1] == "tap"]
    backs = [e for e in events if e[1] == "back"]
    assert [e[2] for e in taps] == [label_box(ad, "我要加速")], events
    assert len(backs) == 1 and backs[0][2] == 4, events
    assert backs[0][0] >= _threshold(), events  # 未满 19s 前一个动作都没有
    assert _forbidden_taps(events, tmall, ad) == []
    # 全程没有启动别的 App、也没有输入
    assert [e[2] for e in events if e[1] == "start_app"] == []


def test_watch_backs_twice_then_start_app_when_back_does_not_leave() -> None:
    """返回键退不出：最多 2 次、间隔 1.5s，仍不回来才 StartApp 切回 QQ阅读。"""
    ad = chain_frame("2_jd_ad_page")
    tmall = run_frame("run1270_tmall_product_landing")
    result, events, client = _replay(
        [ad, tmall, chain_frame("6_level_page_points_done")],
        advance_on=("tap", "start_app"),  # 返回键无效，只有切前台才离开
    )
    assert result[0] is True, result
    backs = [e for e in events if e[1] == "back"]
    starts = [e for e in events if e[1] == "start_app"]
    assert len(backs) == 2, events
    assert all(e[2] == 4 for e in backs)
    assert round(backs[1][0] - backs[0][0], 3) == 1.5, events
    assert len(starts) == 1, events
    assert starts[0][2] == "com.qq.reader"
    assert starts[0][0] > backs[1][0], events  # 必须两次返回之后才切前台
    assert client.start_app.called
    assert _forbidden_taps(events, tmall, ad) == []


def test_watch_gives_up_after_two_backs_and_start_app() -> None:
    """两次返回 + 一次切前台仍未离开：报失败保留现场，不点打开/下载。"""
    ad = chain_frame("2_jd_ad_page")
    tmall = run_frame("run1270_tmall_product_landing")
    result, events, _client = _replay([ad, tmall], advance_on=("tap",))
    assert result[0] is False, result
    assert "未知第三方落地页" in result[1], result
    assert [e[1] for e in events] == ["tap", "back", "back", "start_app"], events
    assert _forbidden_taps(events, tmall, ad) == []


def test_watch_uses_foreground_package_when_ocr_is_empty() -> None:
    """OCR 为空但前台是第三方 App：仍然按落地页退出（包名优先）。"""
    ad = chain_frame("2_jd_ad_page")  # tap 后翻到下一页
    level_page = chain_frame("6_level_page_points_done")
    result, events, _client = _replay(
        [ad, [], level_page],
        apps=[None, "com.taobao.taobao", "com.qq.reader"],
    )
    assert result[0] is True, result
    assert [e[1] for e in events] == ["tap", "back"], events
    assert events[-1][2] == 4


def test_watch_1271_taobao_detail_exits_by_back_only() -> None:
    """run 1271 完整回放：淘宝详情页只发返回键，BüY 块与打开/下载都不点。"""
    ad = chain_frame("2_jd_ad_page")
    detail = run_frame("run1271_taobao_app_detail")
    result, events, _client = _replay([ad, detail, chain_frame("6_level_page_points_done")])
    assert result[0] is True, result
    assert [e[1] for e in events] == ["tap", "back"], events
    assert events[-1][2] == 4 and events[-1][0] >= _threshold()
    assert _forbidden_taps(events, detail, ad) == []


# -------------------------------------------------------------- 5. 禁止点击


def test_no_tap_ever_lands_on_open_download_or_login_controls() -> None:
    """四种回放合起来：只允许 tap/back/start_app，且从不点打开/下载/登录控件。"""
    ad = chain_frame("2_jd_ad_page")
    level_page = chain_frame("6_level_page_points_done")
    tmall = run_frame("run1270_tmall_product_landing")
    detail = run_frame("run1271_taobao_app_detail")
    wall = login_frame("taobao_login_wall_run1269")
    cases = (
        ([ad, tmall, level_page], None, ("tap", "back", "start_app")),
        ([ad, detail, level_page], None, ("tap", "back", "start_app")),
        ([tmall], None, ()),
        ([ad, detail, level_page], None, ("tap", "start_app")),
        ([ad, wall, level_page], None, ("tap", "back", "start_app")),
    )
    for pages, apps, advance_on in cases:
        _result, events, client = _replay(pages, apps=apps, advance_on=advance_on)
        assert {e[1] for e in events} <= {"tap", "back", "start_app"}, events
        assert _forbidden_taps(events, *pages) == [], (pages, events)
        for method in ("input_text", "send_keys", "type_text", "set_text", "click"):
            assert not getattr(client, method).called, method


# --------------------------------------------- 6. 旧用例与既有通用落地页回归


def test_previous_landings_still_handled_by_their_own_branches() -> None:
    """登录墙旧用例、有页头 X 的通用落地页，仍走各自分支且只点页头控件。"""
    level_page = chain_frame("6_level_page_points_done")
    # 登录墙（run 1269）：只发返回键
    wall = login_frame("taobao_login_wall_run1269")
    result, events, _client = _replay([chain_frame("2_jd_ad_page"), wall, level_page])
    assert result[0] is True, result
    assert [e[1] for e in events] == ["tap", "back"], events
    # 有页头 X 的两份 11-10 落地页：仍点原来的页头 X，不发返回键
    for name, expected in (
        ("jd_sparse_white_landing", (108, 49, 45, 40)),
        ("taobao_open_download_landing", (111, 48, 41, 40)),
    ):
        frame = landing_frame(name)
        result, events, _client = _replay([frame, level_page])
        assert result[0] is True, (name, result)
        assert [e[1] for e in events] == ["tap"], (name, events)
        assert events[0][2] == expected, (name, events)
        assert label_box(frame, "打开淘宝") is None or events[0][2] != label_box(frame, "打开淘宝")


def test_retention_dialog_still_uses_existing_branch() -> None:
    """「坚持退出」挽留弹窗走既有 retention 分支，不点去领取奖励/打开下载。"""
    dialog = chain_frame("5_dialog_confirm_exit")
    retention = retention_exit_button(dialog)
    assert retention == label_box(dialog, "坚持退出")
    result, events, _client = _replay([dialog, chain_frame("6_level_page_points_done")])
    assert result[0] is True, result
    assert [e[1] for e in events] == ["tap"], events
    assert events[0][2] == retention
    assert events[0][2] != label_box(dialog, "去领取奖励")


def test_browse_time_uses_one_shared_threshold() -> None:
    """第三方落地页与登录页共用同一套 15s+余量计时，不另搞一套。"""
    assert LOGIN_WALL_BROWSE_SECONDS == 15
    assert LOGIN_WALL_MARGIN_SECONDS == 4
    for accelerate, first, now in (
        (0.0, 0.0, 18.9), (0.0, 0.0, 19.0), (5.0, 100.0, 23.9), (5.0, 100.0, 24.0),
        (None, 7.0, 25.9), (None, 7.0, 26.0),
    ):
        assert thirdparty_exit_ready(accelerate, first, now) == login_wall_exit_ready(
            accelerate, first, now), (accelerate, first, now)


def test_watch_source_exit_order_and_no_open_download() -> None:
    """源码级守卫：顺序固定为 返回键(≤2) → StartApp；分支里没有打开/下载文案。"""
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    watch = source.split("def watch():", 1)[1]
    branch = watch.split("if experience_browsed and unknown_thirdparty_landing(", 1)[1].split(
        "cancel = experience_exit_button(fresh)", 1
    )[0]
    assert "client.click_key(4)" in branch
    assert "client.start_app(package)" in branch
    assert branch.index("client.click_key(4)") < branch.index("client.start_app(package)")
    assert "landing_back_attempts < 2" in branch
    assert "thirdparty_exit_ready(experience_clicked_at" in branch
    for label in ("打开淘宝", "下载淘宝", "获取验证码", "账号密码登录", "请输入手机号"):
        assert label not in branch, label
    # 分支必须排在登录墙、跳过、既有通用落地页之后（这些页优先走自己的逻辑）
    assert watch.index("thirdparty_login_wall(fresh)") < watch.index(
        "if experience_browsed and unknown_thirdparty_landing(")
    assert watch.index("experience_skip_button(fresh)") < watch.index(
        "if experience_browsed and unknown_thirdparty_landing(")
