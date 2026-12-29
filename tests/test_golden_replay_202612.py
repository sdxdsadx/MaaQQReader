"""L4 2026 年 12 月真实事故语料离线回放测试（脱敏合成帧，无账号信息）。"""

from __future__ import annotations

from pathlib import Path

from qqreader.reward import nav
from qqreader.reward.coins_check import parse_today_coins
from qqreader.tasks import level_ad
import scripts.auto_read_30min as arm
import scripts.mvp_ad_flow as maf


class _SeqClient:
    def __init__(self, frames):
        self._frames = list(frames)
        self._idx = 0
        self.clicks = []
        self.keys = []
        self.swipes = []

    def screencap(self):
        boxes = self._frames[min(self._idx, len(self._frames) - 1)]
        self._idx += 1

        class _Shot:
            width = 720
            height = 1280
            data = b"\x89PNG\r\n\x1a\n"

            def save(self, path):
                Path(path).write_bytes(self.data)

        class _Res:
            def text_boxes(self):
                return boxes

        self._last = _Res()
        return _Shot()

    def recognize(self, kind, params, shot):
        return self._last

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def click_key(self, code):
        self.keys.append(code)
        return True

    def swipe(self, *args):
        self.swipes.append(args)
        return True


def test_replay_20261228_status_bar_x_never_tapped_in_nav(tmp_path: Path) -> None:
    """回放 12-28 书架顶部状态栏通知图标被误识为 X (55,6,28,22) 的事故帧。"""
    frame = [
        ("X", (55, 6, 28, 22)),
        ("书架", (35, 50, 70, 34)),
        ("签到领赠币>", (500, 155, 160, 42)),
    ]
    reward = [("今日已获赠币164", (200, 120, 220, 40)), ("每日阅读领赠币", (60, 320, 220, 36))]
    client = _SeqClient([frame, reward])
    res = nav.goto_reward_page_result(client, max_steps=3, sleep=lambda _: None, diag_dir=tmp_path)
    assert res.ok is True
    assert client.clicks == [(580, 176)]
    assert all(y > 35 for _, y in client.clicks)


def test_replay_20261228_carrier_landing_ignores_status_bar_x() -> None:
    """回放 12-28 中国移动-欣网落地页状态栏红底 X (90,6,30,20)。"""
    boxes = [
        ("X", (90, 6, 30, 20)),
        ("中国移动-欣网", (220, 180, 280, 40)),
        ("+86请输入手机号", (120, 420, 360, 48)),
    ]
    assert level_ad.webview_landing_close(boxes) is None


def test_replay_20261223_16th_anniversary_bookstore_routes_to_shelf(tmp_path: Path) -> None:
    """回放 12-23 书城 16 周年子页（同人/出版/听书/免费），确认导航与 auto_read 均识别为书城。"""
    boxes = [
        ("同人", (40, 110, 60, 30)),
        ("出版", (140, 110, 60, 30)),
        ("听书", (240, 110, 60, 30)),
        ("免费", (340, 110, 60, 30)),
        ("书架", (50, 1235, 60, 28)),
        ("书城", (220, 1235, 60, 28)),
    ]
    assert arm.classify_page(boxes) == "书城"
    client = _SeqClient([boxes, [("今日已获赠币184", (200, 120, 220, 40))]])
    res = nav.goto_reward_page_result(client, max_steps=3, sleep=lambda _: None, diag_dir=tmp_path)
    assert res.ok is True
    assert client.clicks[0][1] > 1150


def test_replay_20261223_welfare_watch_row_anchor() -> None:
    """回放 12-23 改版文案「完成小视频任务领好礼 / 去完成」，忽略顶部无关「去完成」。"""
    rows = [
        ("限时新人任务", (60, 210, 200, 32)),
        ("去完成", (540, 210, 100, 36)),
        ("完成小视频任务领好礼", (60, 620, 280, 36)),
        ("去完成", (540, 622, 100, 36)),
    ]
    pt, _label = maf.find_watch_button(rows)
    assert pt == (590, 640)


def test_replay_20261210_coins_check_inline_and_popup_unreadable() -> None:
    """回放 12-10 赠币解析：正常读取 164/184 与弹窗遮挡不可读。"""
    assert parse_today_coins([("今日已获赠币184", (120, 150, 260, 40))]) == 184
    assert parse_today_coins([("今日已获赠币", (120, 150, 180, 40)), ("164", (320, 152, 60, 36))]) == 164
    assert parse_today_coins([("签到成功", (260, 500, 180, 44)), ("我知道了", (280, 740, 160, 48))]) is None


def test_replay_20261229_level_subpage_exits_via_back_in_nav(tmp_path: Path) -> None:
    """回放 12-29 实机抓到的缺陷：停在「用户等级 / 等级福利 / 提升等级」时 nav.py 应按 BACK 退回。"""
    level_frame = [
        ("用户等级", (280, 55, 160, 40)),
        ("等级福利", (40, 130, 120, 36)),
        ("提升等级", (40, 720, 120, 36)),
    ]
    reward_frame = [("今日已获赠币174", (120, 150, 260, 40))]
    client = _SeqClient([level_frame, reward_frame])
    res = nav.goto_reward_page_result(client, max_steps=3, sleep=lambda _: None, diag_dir=tmp_path)
    assert res.ok is True
    assert client.keys == [4]
