"""2026-11-10：等级 points「看小视频 +5 积分」第三方落地页通用退出修复。

当天 GameFlow 两轮 points 都失败，但失败现场是**两种不同平台**的第三方落地页：
1. run 1258（京东）：顶栏 `X` + `反馈` + 标题「上次看到没买到，这次真」，正文近乎全白；
2. run 1259（淘宝）：顶栏 `X` + `反馈`，正文是大按钮「打开淘宝」「下载淘宝」。

旧判据 :func:`jd_accel_webview` 只认「特价…价格」，:func:`webview_browse_landing`
只认微信/浏览奖励文案，两页一个都不命中 → UNKNOWN 原地空转到 180 秒超时。

夹具来自两轮失败截图 `level_20261110_141359_points_failed.png` /
`level_20261110_141904_points_failed.png` 在运行日志「未完成页面」行的真实 read() OCR。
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
    generic_thirdparty_landing,
    jd_accel_webview,
    level_row,
    level_row_done,
    webview_landing_close,
)

FIXTURES = Path(__file__).parent / "fixtures"

Box = Tuple[int, int, int, int]


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def frame(name: str) -> List[Tuple[str, Box]]:
    return [(t, tuple(b)) for t, b in _load("level_thirdparty_landing_20261110.json")[name]["boxes"]]


def chain_frame(name: str) -> List[Tuple[str, Box]]:
    chains = _load("level_ad_manual_chain_20261108.json")["frames"]
    return [(t, tuple(b)) for t, b in chains[name]["boxes"]]


def label_box(boxes: List[Tuple[str, Box]], label: str) -> Box:
    return next((box for text, box in boxes if text.strip() == label), None)


def center(box: Box) -> Tuple[int, int]:
    x, y, w, h = box
    return x + w // 2, y + h // 2


# ---------------------------------------------------------------- 通用识别


def test_generic_recognises_jd_sparse_white_page() -> None:
    """run 1258 京东稀疏白页：只有顶栏 X/反馈 + 标题，正文无 OCR。"""
    boxes = frame("jd_sparse_white_landing")
    assert generic_thirdparty_landing(boxes) is True
    # 旧判据确实认不出这一页（这是空转到超时的根因）
    labels = [t for t, _ in boxes]
    assert not any("特价" in t and "价格" in t for t in labels)


def test_generic_recognises_taobao_open_download_page() -> None:
    """run 1259 淘宝页：顶栏 X/反馈 + 正文「打开淘宝」「下载淘宝」。"""
    boxes = frame("taobao_open_download_landing")
    assert generic_thirdparty_landing(boxes) is True


def test_generic_does_not_write_platform_name() -> None:
    """不写死京东/淘宝文案：删除平台字样后判据仍然成立。"""
    jd = frame("jd_sparse_white_landing")
    assert generic_thirdparty_landing(jd) is True
    taobao = frame("taobao_open_download_landing")
    # 淘宝页去掉「淘宝」二字（打开/下载引导仍在）仍应命中
    taobao_generic = [(t.replace("淘宝", "某宝"), b) for t, b in taobao]
    assert generic_thirdparty_landing(taobao_generic) is True


def test_generic_ignores_ad_page_and_retention_dialog() -> None:
    """正在播放的广告页和挽留弹窗不能被误判为落地页提前退出。"""
    # 广告页本体有「我要加速/去浏览」
    assert generic_thirdparty_landing(chain_frame("2_jd_ad_page")) is False
    # 挽留弹窗有「去浏览」，不能在这里抢退出（挽留弹窗由 retention_exit_button 优先处理）
    assert generic_thirdparty_landing(chain_frame("5_dialog_confirm_exit")) is False


def test_generic_overlaps_1108_jd_accel_webview_without_changing_exit() -> None:
    """11-08 京东体验页同样满足「X/<+反馈+正文无 OCR」骨架，通用判据也认它；
    但主判据 jd_accel_webview 仍优先命中，两者退出动作完全一致（只点页头 X）。"""
    boxes = chain_frame("3_jd_accel_webview")
    assert jd_accel_webview(boxes) is True  # 主判据仍接管
    assert generic_thirdparty_landing(boxes) is True  # 通用判据作为兜底也认，无害
    assert webview_landing_close(boxes) == (107, 49, 46, 40)


def test_generic_requires_feedback_and_header_close() -> None:
    """缺「反馈」或顶栏无 X/< 时不能命中（防止误点其它页面）。"""
    jd = frame("jd_sparse_white_landing")
    no_feedback = [(t, b) for t, b in jd if t.strip() != "反馈"]
    assert generic_thirdparty_landing(no_feedback) is False
    no_close = [(t, b) for t, b in jd if t.strip() not in {"X", "×", "<", "く"}]
    assert generic_thirdparty_landing(no_close) is False


# ------------------------------------------------------------ 只点顶栏 X/返回


def test_close_picks_header_x_on_jd_page() -> None:
    close = webview_landing_close(frame("jd_sparse_white_landing"))
    assert close == (108, 49, 45, 40), close
    cx, cy = center(close)
    assert cy < 110  # 必须点在页头


def test_close_picks_header_x_not_open_or_download_buttons() -> None:
    boxes = frame("taobao_open_download_landing")
    close = webview_landing_close(boxes)
    open_box = label_box(boxes, "打开淘宝")
    download_box = label_box(boxes, "下载淘宝")
    assert open_box is not None and download_box is not None
    assert close == (111, 48, 41, 40), close
    # 关闭控件在顶栏，打开/下载按钮在正文；绝不点打开/下载
    assert close[1] < 110
    assert open_box[1] >= 120 and download_box[1] >= 120
    assert close != open_box and close != download_box
    # webview_landing_close 只认 X/×/✕/╳（y<110）或 </く 返回键，天然不会返回打开/下载按钮
    assert close not in (open_box, download_box)


# ------------------------------------------------ watch() 会退出而不是空转到超时


def _watch_source() -> str:
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    return source.split("def watch():", 1)[1].split("for kind in", 1)[0]


def test_watch_wires_generic_into_jd_accel_branch_before_skip() -> None:
    watch = _watch_source()
    # 通用落地页与京东体验页共用同一退出分支，且排在「跳过」之前
    assert "jd_accel_webview(fresh) or generic_thirdparty_landing(fresh)" in watch
    assert watch.index("generic_thirdparty_landing(fresh)") < watch.index(
        "experience_skip_button(fresh)"
    )


def test_watch_generic_branch_only_clicks_header_close_then_back() -> None:
    """落地页退出只点页头 X/返回（webview_landing_close），退不出才发一次返回键。"""
    watch = _watch_source()
    branch = watch.split(
        "if jd_accel_webview(fresh) or generic_thirdparty_landing(fresh):", 1
    )[1].split("continue", 1)[0]
    assert "webview_landing_close(fresh)" in branch
    assert "client.click_key(4)" in branch


def _replay_watch(first_boxes):
    """按 test_daily_20261110.LevelAdReplayTests 的方式在隔离环境执行 watch()。

    第一帧是失败落地页；点 X 后进入等级页，watch() 应返回成功而非空转到 180 秒超时。
    """
    tree = ast.parse(Path(level.__file__).read_text(encoding="utf-8"))
    watch = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "watch")
    state = SimpleNamespace(now=0.0, page=0)
    events = []
    next_boxes = [("等级福利", (20, 150, 100, 30)), ("提升等级", (20, 90, 100, 30))]

    def read():
        return first_boxes if state.page == 0 else next_boxes

    def sleep(seconds, token):
        state.now += seconds

    def tap(client, box):
        events.append((state.now, box))
        state.page = 1

    env = dict(vars(level), kind="points", record_dir=None, deadline=500,
               clock=SimpleNamespace(now=lambda: state.now, sleep=sleep), token=None,
               time=SimpleNamespace(monotonic=lambda: state.now),
               definition=SimpleNamespace(contract=None), read=read, _tap=tap,
               observer=SimpleNamespace(observe=lambda arg: SimpleNamespace(ocr_texts=[t for t, _ in read()])),
               client=Mock(), recognizer=Mock())
    exec(compile(ast.Module(body=[watch], type_ignores=[]), str(level.__file__), "exec"), env)
    return env["watch"](), events


def test_watch_exits_jd_sparse_white_page_by_clicking_header_x() -> None:
    """run 1258 京东稀疏白页：watch() 点页头 X 退出并回到等级页，而不是空转到超时。"""
    boxes = frame("jd_sparse_white_landing")
    result, events = _replay_watch(boxes)
    assert result[0] is True, result  # 成功返回等级页，而非「等级广告单条等待超时」
    assert events and tuple(events[0][1]) == (108, 49, 45, 40), events


def test_watch_exits_taobao_page_by_clicking_header_x_not_open_download() -> None:
    """run 1259 淘宝页：watch() 点页头 X（不是「打开淘宝/下载淘宝」）退出。"""
    boxes = frame("taobao_open_download_landing")
    result, events = _replay_watch(boxes)
    assert result[0] is True, result
    assert events, "watch() 应点 X 退出，而不是原地空转"
    clicked = tuple(events[0][1])
    assert clicked == (111, 48, 41, 40), events
    open_box = label_box(boxes, "打开淘宝")
    download_box = label_box(boxes, "下载淘宝")
    assert clicked != open_box and clicked != download_box
    assert clicked[1] < 110  # 只点顶栏，不点正文按钮


# ------------------------------------------------- points 未完成仍判失败


def test_landing_pages_do_not_count_as_points_done() -> None:
    """落地页不是等级页，也不是 points 完成标记：不能把退出落地页当领奖成功。"""
    for name in ("jd_sparse_white_landing", "taobao_open_download_landing"):
        boxes = frame(name)
        assert level_row(boxes, "points") is None, name
        assert level_row_done(boxes, "points") is False, name


def test_points_still_require_level_row_done_marker() -> None:
    """points 成功仍必须走 level_row_done（今日已完成/已领取/今日已达上限），未完成判失败。"""
    source = (ROOT / "qqreader/tasks/level_ad.py").read_text(encoding="utf-8")
    # 积分循环里仍以 level_row_done 作为完成门槛，且未完成仍返回失败
    loop = source.split('for kind in ("coin", "points"):', 1)[1]
    assert "level_row_done(boxes, kind)" in loop
    assert "多次广告后仍未确认任务行完成" in loop
