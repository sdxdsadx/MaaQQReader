"""2026-11-10 run 1269：等级页 points 广告被拉起第三方淘宝登录页后的退出修复。

背景（真实日志 ``runtime/logs/gui_output_122128.log``，DailyLevelAdFlow）：

    1. coin 今日已有成功凭据 → 跳过；
    2. points「看小视频 +5积分」→ 广告页识别 15 秒浏览 → 点「我要加速」；
    3. observe 3 起立刻变成淘宝登录页，此后 observe 3..51 文本完全一致：
       ``+86请输入手机号`` / ``获取验证码`` / ``账号密码登录`` / ``请重新登录``；
    4. 「我要加速」之后日志里再没有任何点击 X、返回、click_key(4)、
       webview_landing_close 或「坚持退出」，run 在登录页被取消，
       「看小视频 +5积分」没完成。

根因：``generic_thirdparty_landing`` 要求「顶栏 X/< + 反馈」，而登录页两者都没有；
``jd_accel_webview`` 要「特价…价格」+反馈，``webview_browse_landing`` 要微信/浏览奖励
文案，三个判据全不命中 → UNKNOWN 空转。

本文件覆盖：
  1. 登录页 OCR 被识别为落地页（含截断/换行变体），且不把词条当按钮；
  2. 浏览时间未满（< 15s + 余量）不点击、不输入、不退出；
  3. 浏览时间已满后只通过返回键或页头 X 退出，绝不点「获取验证码」/输入框/登录按钮；
  4. StartApp（等价 am start）切回 QQ阅读的分支被调用，且仍不碰登录控件；
  5. 既有通用落地页（京东稀疏白页、淘宝「打开/下载」页）回归不变。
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
    LOGIN_WALL_MARKERS,
    generic_thirdparty_landing,
    login_wall_exit_ready,
    thirdparty_login_wall,
    webview_landing_close,
)

FIXTURES = Path(__file__).parent / "fixtures"

Box = Tuple[int, int, int, int]

LOGIN_CONTROLS = {
    "+86请输入手机号",
    "请输入手机号",
    "获取验证码",
    "账号密码登录",
    "请重新登录",
}

# 不许被点击的文案（登录页上唯一的可交互控件都在这里）
FORBIDDEN_TAP_TEXTS = LOGIN_CONTROLS | {"获取验证", "账号密码登", "请重新登"}


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def login_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in _load("level_login_wall_20261110.json")["frames"][name]["boxes"]]


def landing_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in
            _load("level_thirdparty_landing_20261110.json")[name]["boxes"]]


def chain_frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in
            _load("level_ad_manual_chain_20261108.json")["frames"][name]["boxes"]]


def level_page_frame() -> List[Tuple[str, Box]]:
    return chain_frame("6_level_page_points_done")


def label_box(boxes: List[Tuple[str, Box]], label: str) -> Box:
    return next((box for text, box in boxes if text.strip() == label), None)


# ------------------------------------------------------- 1. 登录页识别为落地页


def test_run1269_ocr_is_recognised_as_login_wall() -> None:
    """run 1269 逐字 OCR 必须被识别为第三方登录页，并当作落地页。"""
    boxes = login_frame("taobao_login_wall_run1269")
    text = "".join(text for text, _ in boxes)
    assert thirdparty_login_wall(boxes) is True
    # 四个词条都在这一帧里（输入框那行 OCR 带 +86 前缀）
    for marker in LOGIN_WALL_MARKERS:
        assert marker in text, marker
    assert "+86请输入手机号" in text
    # 同时必须被通用落地页判据接受（旧实现要「反馈」+顶栏 X，这里都没有）
    assert generic_thirdparty_landing(boxes) is True


def test_run1269_frame_has_no_header_close_and_no_feedback() -> None:
    """记录旧判据为什么空转：这一页没有「反馈」，也没有可点的 X/<。"""
    boxes = login_frame("taobao_login_wall_run1269")
    assert not any("反馈" in text for text, _ in boxes)
    assert webview_landing_close(boxes) is None  # 只能靠返回键退出
    assert not any("特价" in text and "价格" in text for text, _ in boxes)
    assert not any("已浏览页面" in text or "点击允许打开微信" in text for text, _ in boxes)


def test_login_wall_tolerates_truncated_and_split_ocr() -> None:
    """OCR 截断尾字或把一行拆成两框时仍须识别（允许部分截断/换行）。"""
    boxes = login_frame("login_wall_truncated_and_split")
    assert thirdparty_login_wall(boxes) is True
    assert generic_thirdparty_landing(boxes) is True
    # 单条词条拆成两个框：拼接后仍命中
    split = [("+86请输入", (92, 300, 160, 34)), ("手机号", (252, 300, 140, 34))]
    assert thirdparty_login_wall(split) is True
    # 只有状态栏和广告素材文本时不命中
    assert thirdparty_login_wall([("5:23", (7, 6, 48, 26)), ("太好逛了吧！", (452, 430, 210, 34))]) is False


def test_login_wall_is_boolean_not_a_click_target() -> None:
    """识别函数只给布尔结论，永远不会返回可点击坐标（不把词条当按钮）。"""
    for name in ("taobao_login_wall_run1269", "taobao_login_wall_header_close"):
        assert thirdparty_login_wall(login_frame(name)) is True
    assert isinstance(thirdparty_login_wall(login_frame("taobao_login_wall_run1269")), bool)


def test_login_wall_never_claims_level_page_relogin_toast() -> None:
    """负例：QQ阅读等级页自身出现「请重新登录」不能当第三方登录页。"""
    boxes = login_frame("level_page_relogin_toast")
    assert thirdparty_login_wall(boxes) is False
    assert generic_thirdparty_landing(boxes) is False


def test_login_wall_excludes_ad_page_body() -> None:
    """负例：带「我要加速」的广告页本体仍是广告页，不能被当落地页提前退出。"""
    boxes = chain_frame("2_jd_ad_page")
    assert thirdparty_login_wall(boxes) is False
    assert generic_thirdparty_landing(boxes) is False


# ------------------------------------------------- 2/3. 退出时机与退出方式


def test_browse_threshold_is_15s_plus_margin() -> None:
    """门槛 = 15s 浏览 + 数秒余量；未满不退出。"""
    assert LOGIN_WALL_BROWSE_SECONDS == 15
    assert LOGIN_WALL_MARGIN_SECONDS >= 2
    threshold = LOGIN_WALL_BROWSE_SECONDS + LOGIN_WALL_MARGIN_SECONDS
    assert login_wall_exit_ready(0.0, 0.0, threshold - 0.1) is False
    assert login_wall_exit_ready(0.0, 0.0, threshold) is True
    # 有「我要加速」时间戳时以它为基准（登录页迟到也不缩短总时长）
    assert login_wall_exit_ready(0.0, 100.0, 15.0) is False
    assert login_wall_exit_ready(0.0, 100.0, threshold) is True
    # 没有加速记录（复跑直接停在登录页）时从第一次看见登录页开始计时
    assert login_wall_exit_ready(None, 50.0, 50.0 + threshold - 0.1) is False
    assert login_wall_exit_ready(None, 50.0, 50.0 + threshold) is True


def _watch_function():
    tree = ast.parse(Path(level.__file__).read_text(encoding="utf-8"))
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "watch"
    )


def _replay(pages, *, now: float = 0.0, package: str = "com.qq.reader"):
    """在隔离环境执行 watch()：pages 是逐帧 OCR 框，退出动作成功后翻页。

    返回 ``(watch 结果, 事件列表)``；事件形如 ``(时刻, 动作, 参数)``，
    动作只有 ``tap`` / ``back`` / ``start_app`` 三种。
    """
    watch = _watch_function()
    state = SimpleNamespace(now=now, page=0)
    events: List[Tuple[float, str, object]] = []

    def current():
        return pages[min(state.page, len(pages) - 1)]

    def advance():
        if state.page < len(pages) - 1:
            state.page += 1

    def read():
        return current()

    def sleep(seconds, token):
        state.now += seconds

    def tap(client, box):
        events.append((round(state.now, 3), "tap", tuple(box)))
        advance()

    client = Mock()

    def click_key(keycode):
        events.append((round(state.now, 3), "back", keycode))
        advance()

    def start_app(name):
        events.append((round(state.now, 3), "start_app", name))
        advance()

    client.click_key.side_effect = click_key
    client.start_app.side_effect = start_app

    env = dict(
        vars(level),
        kind="points",
        record_dir=None,
        screenshot_dir=Path("."),
        stamp="20261110_172239",
        package=package,
        deadline=10_000.0,
        clock=SimpleNamespace(now=lambda: state.now, sleep=sleep),
        token=None,
        time=SimpleNamespace(monotonic=lambda: state.now),
        definition=SimpleNamespace(contract=None),
        read=read,
        _tap=tap,
        observer=SimpleNamespace(
            observe=lambda arg: SimpleNamespace(ocr_texts=[t for t, _ in current()])
        ),
        client=client,
        recognizer=Mock(),
    )
    exec(compile(ast.Module(body=[watch], type_ignores=[]), str(level.__file__), "exec"), env)
    result = env["watch"]()
    return result, events, client


def _forbidden_events(events, *frames):
    """抓出任何落在登录控件（输入框/获取验证码/账号密码登录/登录按钮）上的点击。"""
    forbidden = set()
    for frame in frames:
        for text, box in frame:
            if text.strip() in FORBIDDEN_TAP_TEXTS:
                forbidden.add(box)
    return [event for event in events if event[1] == "tap" and event[2] in forbidden]


def test_watch_waits_before_leaving_login_wall() -> None:
    """登录页先出现：满 15s+余量前不点击、不输入、不退出。"""
    boxes = login_frame("taobao_login_wall_run1269")
    result, events, _client = _replay([boxes, level_page_frame()])
    threshold = LOGIN_WALL_BROWSE_SECONDS + LOGIN_WALL_MARGIN_SECONDS
    assert result[0] is True, result
    assert events, "退出登录页必须留下一个动作，不能空转到超时"
    assert events[0][0] >= threshold, events  # 未满时只观察
    assert [e[1] for e in events] == ["back"], events
    assert events[0][2] == 4
    assert _forbidden_events(events, boxes) == []


def test_watch_after_accelerate_waits_full_browse_time_then_goes_back() -> None:
    """run 1269 完整回放：「我要加速」→ 登录页 → 满 15s+余量后只发返回键。"""
    ad_page = chain_frame("2_jd_ad_page")
    wall = login_frame("taobao_login_wall_run1269")
    result, events, _client = _replay([ad_page, wall, level_page_frame()])
    threshold = LOGIN_WALL_BROWSE_SECONDS + LOGIN_WALL_MARGIN_SECONDS
    assert result[0] is True, result
    taps = [e for e in events if e[1] == "tap"]
    backs = [e for e in events if e[1] == "back"]
    # 只点了广告页的「我要加速」
    assert [e[2] for e in taps] == [label_box(ad_page, "我要加速")], events
    # 退出登录页只用了返回键，且从「我要加速」起算已满 15s+余量
    assert len(backs) == 1 and backs[0][2] == 4, events
    assert backs[0][0] >= threshold, events
    assert _forbidden_events(events, ad_page, wall) == []


def test_watch_clicks_header_x_when_login_page_has_one() -> None:
    """登录页若带页头 X，就点 X（仍在顶栏 y<110），绝不点正文控件。"""
    wall = login_frame("taobao_login_wall_header_close")
    result, events, _client = _replay([wall, level_page_frame()])
    assert result[0] is True, result
    assert events and events[0][1] == "tap", events
    box = events[0][2]
    assert box == (107, 49, 46, 40), events  # 有 X 时优先点 X，而不是左侧返回箭头
    assert box != label_box(wall, "<")
    assert box[1] < 110
    for label in ("+86请输入手机号", "获取验证码", "账号密码登录"):
        assert box != label_box(wall, label), label
    assert _forbidden_events(events, wall) == []


def test_watch_falls_back_to_start_app_when_back_does_not_leave() -> None:
    """返回键退不出时用 StartApp（等价 am start）切回 QQ阅读，仍不碰登录控件。"""
    wall = login_frame("taobao_login_wall_run1269")
    result, events, client = _replay([wall], package="com.qq.reader")
    assert result[0] is False, result
    assert "未输入任何登录信息" in result[1], result
    backs = [e for e in events if e[1] == "back"]
    starts = [e for e in events if e[1] == "start_app"]
    assert backs and all(e[2] == 4 for e in backs), events
    assert starts, events
    assert [e[2] for e in starts] == ["com.qq.reader"] * len(starts)
    assert client.start_app.called
    assert len(starts) == 2  # 返回两次仍在登录页才切前台，之后仍失败才放弃
    assert _forbidden_events(events, wall) == []


def test_watch_never_types_or_taps_login_controls_in_any_path() -> None:
    """所有分支合起来也不出现任何输入动作：只允许 tap/back/start_app。"""
    for pages in (
        [login_frame("taobao_login_wall_run1269"), level_page_frame()],
        [login_frame("taobao_login_wall_header_close"), level_page_frame()],
        [login_frame("taobao_login_wall_run1269")],
        [chain_frame("2_jd_ad_page"), login_frame("taobao_login_wall_run1269"), level_page_frame()],
    ):
        _result, events, client = _replay(pages)
        assert {e[1] for e in events} <= {"tap", "back", "start_app"}, events
        # 没有任何「输入文本」的动作被调用
        for method in ("input_text", "send_keys", "type_text", "set_text"):
            assert not getattr(client, method).called, method
        assert _forbidden_events(events, *pages) == []


# ------------------------------------------- 4. watch() 接线（源码级顺序守卫）


def _watch_source() -> str:
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    return source.split("def watch():", 1)[1].split("for kind in", 1)[0]


def test_watch_wires_login_wall_branch_before_generic_landing() -> None:
    watch = _watch_source()
    assert "thirdparty_login_wall(fresh)" in watch
    assert watch.index("thirdparty_login_wall(fresh)") < watch.index(
        "jd_accel_webview(fresh) or generic_thirdparty_landing(fresh)"
    )
    # 必须先看够浏览时间才允许退出
    assert "login_wall_exit_ready(" in watch
    branch = watch.split("if thirdparty_login_wall(fresh):", 1)[1].split(
        "if jd_accel_webview", 1
    )[0]
    assert branch.index("login_wall_exit_ready(") < branch.index("client.click_key(4)")
    assert "client.start_app(package)" in branch
    assert "webview_landing_close(fresh)" in branch
    # 登录页词条绝不出现在任何点击坐标构造里
    for label in ("获取验证码", "账号密码登录", "请输入手机号"):
        assert label not in branch, label


# ------------------------------------------- 5. 既有通用落地页回归


def test_existing_generic_landings_still_recognised() -> None:
    """京东稀疏白页、淘宝「打开/下载」页仍按原判据命中，关闭坐标不变。"""
    jd = landing_frame("jd_sparse_white_landing")
    taobao = landing_frame("taobao_open_download_landing")
    assert generic_thirdparty_landing(jd) is True
    assert generic_thirdparty_landing(taobao) is True
    assert webview_landing_close(jd) == (108, 49, 45, 40)
    assert webview_landing_close(taobao) == (111, 48, 41, 40)
    assert thirdparty_login_wall(jd) is False
    assert thirdparty_login_wall(taobao) is False


def test_existing_generic_landing_still_requires_feedback_and_header() -> None:
    """通用落地页骨架判据没有被登录页分支放宽。"""
    jd = landing_frame("jd_sparse_white_landing")
    no_feedback = [(t, b) for t, b in jd if t.strip() != "反馈"]
    no_close = [(t, b) for t, b in jd if t.strip() not in {"X", "×", "<", "く"}]
    assert generic_thirdparty_landing(no_feedback) is False
    assert generic_thirdparty_landing(no_close) is False
    # 挽留弹窗（有「去浏览」）仍不归落地页分支管
    assert generic_thirdparty_landing(chain_frame("5_dialog_confirm_exit")) is False


def test_existing_generic_landing_watch_replay_unchanged() -> None:
    """两份 11-10 落地页的 watch() 回放仍然点页头 X 退出（回归）。"""
    for name, expected in (
        ("jd_sparse_white_landing", (108, 49, 45, 40)),
        ("taobao_open_download_landing", (111, 48, 41, 40)),
    ):
        result, events, _client = _replay([landing_frame(name), level_page_frame()])
        assert result[0] is True, (name, result)
        assert events and events[0][1] == "tap", (name, events)
        assert events[0][2] == expected, (name, events)
