"""Unit tests for finished-book rewind-to-start (Path A: shelf long-press -> detail -> catalog -> Ch 1).

All OCR frames below are inlined verbatim from real MuMu 4 captures taken on 2026-12-30.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import auto_read_30min as arm  # noqa: E402
from qqreader.tasks.book_rewind import (  # noqa: E402
    RewindStatus,
    find_ascending_toggle,
    find_catalog_button,
    find_detail_button,
    find_first_chapter,
    is_expected_book_detail,
    is_shelf_edit_mode,
    long_press_point_for_book,
    rewind_finished_book_to_start,
)

# Real OCR boxes captured from MuMu 4 (720x1280) on 2026-12-30.
PROTO_A0_SHELF = [
    ("と", (0, 130, 35, 46)),
    ("3:59", (7, 5, 48, 24)),
    ("书架", (27, 45, 104, 44)),
    ("1个笔记", (27, 564, 77, 28)),
    ("法少女", (27, 965, 74, 33)),
    ("我的笔记", (29, 533, 95, 29)),
    ("443章/453章", (29, 1001, 116, 23)),
    ("下班，然后变成魔", (30, 933, 184, 28)),
    ("ALICE", (38, 833, 180, 43)),
    ("我的智商逐年递", (50, 1094, 140, 23)),
    ("432", (54, 129, 87, 44)),
    ("下班然后变成魔法少女", (54, 873, 157, 19)),
    ("本周阅读", (56, 181, 84, 24)),
    ("书架", (70, 1250, 38, 26)),
    ("起点中文网", (78, 662, 133, 19)),
    ("弧盐", (95, 904, 51, 18)),
    ("分钟", (124, 140, 56, 30)),
    ("书封上新", (153, 262, 74, 28)),
    ("书城", (250, 1249, 38, 27)),
    ("断万古", (256, 966, 76, 34)),
    ("柱力开始", (258, 569, 95, 28)),
    ("371章/372章", (258, 601, 116, 23)),
    ("1章/449章", (258, 1001, 95, 23)),
    ("宇智波：从扉间人", (259, 534, 184, 28)),
    ("从魔法少女开始独", (259, 934, 184, 27)),
    ("起点起点读书", (266, 896, 79, 24)),
    ("扉间开始", (275, 452, 180, 57)),
    ("起点读书", (277, 265, 64, 15)),
    ("腊肉豆角煲仔饭", (293, 498, 76, 19)),
    ("从监禁", (305, 414, 117, 44)),
    ("宇智波", (336, 396, 63, 24)),
    ("独断万古", (386, 662, 45, 155)),
    ("发现", (431, 1252, 36, 21)),
    ("937章/3385章", (487, 566, 125, 23)),
    ("全职法师", (488, 533, 95, 29)),
    ("是，伟大魔女2077", (488, 934, 192, 28)),
    ("1章/953章", (488, 966, 93, 23)),
    ("文", (493, 278, 19, 18)),
    ("起点染书", (495, 1064, 39, 14)),
    ("创世中艾", (510, 264, 68, 26)),
    ("赠", (513, 178, 27, 23)),
    ("全法师", (520, 473, 151, 41)),
    ("是，伟大魔女", (521, 832, 168, 36)),
    ("Q", (526, 52, 47, 32)),
    ("OUANZHIFASHI", (536, 510, 105, 14)),
    ("已读10分钟", (537, 137, 103, 24)),
    ("领20赠币>", (540, 176, 125, 32)),
    ("超点起点读书", (551, 906, 75, 19)),
    ("作者：宇宙鸽", (557, 889, 65, 21)),
    ("D", (586, 54, 37, 28)),
    ("2077", (602, 861, 80, 28)),
    ("我的", (610, 1250, 38, 26)),
    ("1 +", (635, 2, 45, 26)),
    ("更新", (640, 664, 45, 26)),
]

PROTO_A1_LONGPRESS = [
    ("3:59", (7, 4, 48, 25)),
    ("全选", (19, 48, 63, 36)),
    ("法少女", (27, 817, 76, 33)),
    ("我的笔记", (29, 385, 95, 28)),
    ("1个笔记", (29, 416, 75, 28)),
    ("443章/453章", (29, 852, 116, 22)),
    ("下班，然后变成魔", (30, 784, 184, 28)),
    ("ALICE", (39, 685, 179, 41)),
    ("我的智商逐年递", (50, 944, 141, 22)),
    ("下班然后变成魔法小", (52, 724, 142, 21)),
    ("查看详情", (76, 1136, 85, 28)),
    ("起点中文网", (78, 514, 133, 18)),
    ("弧盐著", (95, 754, 67, 19)),
    ("置顶", (96, 1228, 46, 26)),
    ("回", (99, 1094, 41, 43)),
    ("不", (99, 1184, 39, 46)),
    ("书封上新", (153, 114, 73, 24)),
    ("普", (193, 950, 12, 15)),
    ("断万古", (256, 817, 76, 33)),
    ("柱力开始", (258, 420, 95, 29)),
    ("371章/372章", (258, 452, 116, 22)),
    ("1章/449章", (258, 852, 95, 22)),
    ("宇智波：从扉间人", (259, 385, 183, 28)),
    ("从魔法少女开始独", (259, 785, 184, 28)),
    ("起点起点读", (266, 748, 70, 22)),
    ("点起点读书", (268, 116, 70, 14)),
    ("扉间开始", (273, 301, 182, 61)),
    ("腊肉豆角煲仔饭", (295, 352, 70, 14)),
    ("从监禁", (305, 266, 113, 43)),
    ("书架", (325, 48, 69, 41)),
    ("相似书", (326, 1137, 65, 25)),
    ("分组至", (326, 1228, 64, 25)),
    ("宇智波", (338, 246, 60, 24)),
    ("日", (341, 1098, 37, 36)),
    ("日", (342, 1192, 35, 30)),
    ("独断万古", (386, 513, 45, 153)),
    ("4", (428, 522, 19, 20)),
    ("小", (434, 584, 13, 14)),
    ("937章/3385章", (487, 416, 125, 22)),
    ("全职法师", (488, 384, 95, 29)),
    ("是，伟大魔女2077", (488, 785, 192, 28)),
    ("1章/953章", (488, 817, 93, 23)),
    ("起点染书", (496, 916, 38, 13)),
    ("创世中艾岗", (510, 117, 68, 24)),
    ("全的法了", (518, 324, 137, 41)),
    ("是，伟大魔女", (521, 684, 168, 36)),
    ("COUANZHIFASHI", (536, 361, 112, 13)),
    ("超点起点读书", (551, 757, 75, 19)),
    ("作者：宇宙鸽", (558, 744, 64, 14)),
    ("删除(1)", (563, 1225, 72, 32)),
    ("分享", (575, 1134, 48, 31)),
    ("C", (579, 1098, 40, 38)),
    ("亩", (581, 1188, 35, 40)),
    ("2077", (602, 712, 78, 28)),
    ("0", (608, 1, 74, 29)),
    ("完成", (636, 48, 62, 37)),
    ("更新", (640, 514, 45, 27)),
]

PROTO_A2_DETAIL = [
    ("3:59", (6, 4, 49, 26)),
    ("<", (30, 60, 22, 33)),
    ("9.1★★會★食", (30, 373, 150, 48)),
    ("目录", (34, 829, 61, 35)),
    ("精彩书评", (34, 929, 111, 33)),
    ("541人评分", (35, 416, 81, 24)),
    ("简介：木叶历44年。", (37, 552, 194, 26)),
    ("始，一步步征服忍界！", (37, 664, 217, 26)),
    ("火影，是我从小坚持过来的温暖", (37, 1062, 362, 30)),
    ("我看过很多本火影的小说，但是大多数都是一些滥竽充数，偶尔", (38, 1112, 635, 26)),
    ("几本文笔好的，会让我这个坚持心里想法的遇到和作者不和的想", (38, 1148, 634, 22)),
    ("法瞬问不想看了", (38, 1181, 157, 19)),
    ("宇智波一族出现了一个对线之王。", (39, 593, 324, 23)),
    ("青水从对线体内的千手扉间，以宇智波之身成为扉间人柱力开", (39, 629, 609, 23)),
    ("扉间开始", (43, 281, 144, 43)),
    ("【我们上，扉喇嘛！】", (48, 696, 207, 30)),
    ("轻小说", (51, 476, 69, 29)),
    ("腊肉豆角煲仔饭", (55, 317, 60, 15)),
    ("√", (58, 1202, 46, 50)),
    ("下载", (58, 1240, 50, 34)),
    ("从监禁", (67, 249, 94, 35)),
    ("宇智波", (91, 233, 54, 20)),
    ("末弃。会员", (95, 994, 135, 28)),
    ("★⭐⭐⭐⭐阅读5小时32分钟点评", (100, 1025, 257, 19)),
    ("同人衍生", (164, 476, 84, 29)),
    ("听书", (187, 1242, 51, 31)),
    ("Ω", (189, 1208, 47, 40)),
    ("腊肉豆角煲仔饭", (209, 214, 162, 28)),
    ("完结·150万字", (209, 249, 139, 28)),
    ("会员本书免费读", (209, 289, 161, 27)),
    ("宇智波：从扉间人柱力开始", (213, 157, 386, 32)),
    ("支持", (230, 998, 41, 22)),
    ("6.9万", (235, 373, 82, 49)),
    ("加书架", (236, 414, 61, 30)),
    ("天才流", (293, 476, 68, 29)),
    ("0.8万", (374, 372, 86, 52)),
    ("书友", (379, 416, 44, 29)),
    ("无敌流", (402, 476, 69, 29)),
    ("台在书架", (435, 54, 124, 43)),
    ("免费阅读", (443, 1222, 111, 34)),
    ("杀伐果断", (513, 476, 86, 28)),
    ("完结共372章>", (549, 832, 128, 24)),
    ("C", (579, 58, 60, 38)),
    ("√ à", (611, 1, 71, 29)),
    ("思路清", (641, 476, 61, 29)),
]

PROTO_A3_CATALOG = [
    ("3:59", (6, 4, 49, 26)),
    ("く", (18, 56, 23, 30)),
    ("扉页", (18, 130, 52, 31)),
    ("第13章烂泥般的带土", (22, 1148, 195, 22)),
    ("第1章作为宇智波，可是体内有个千手扉间", (23, 212, 395, 22)),
    ("第3章想要战胜哥哥的止水！", (23, 368, 257, 22)),
    ("第4章对宇智波的杀招永远是温柔", (23, 446, 311, 23)),
    ("第5章和千手扉间打一个赌，关于火之意志", (23, 524, 395, 22)),
    ("第7章猿飞日斩在忍校的人气，让扉间很是安心", (23, 680, 437, 22)),
    ("第9章野原琳：不准你说他，带土！", (23, 836, 321, 22)),
    ("第11章青水：扉间，你是在担心我吗?", (23, 992, 355, 22)),
    ("第12章这是我很喜欢的一招水遁", (23, 1070, 302, 23)),
    ("第2章小小的肩膀，却想扛起村子和家族", (25, 292, 370, 18)),
    ("第6章迈特凯：要加油毕业啊，青水君！", (25, 604, 360, 18)),
    ("第8章培养心爱的非菜，从青水对战野原琳开始", (25, 758, 432, 19)),
    ("第10章狂笑带十，难道他真的是个天才？", (25, 916, 373, 18)),
    ("本书有章节插图，去看看", (231, 1138, 254, 27)),
    ("凸下载", (320, 1216, 85, 40)),
    ("目录", (328, 52, 63, 36)),
    ("0", (608, 1, 76, 28)),
    ("倒序1", (614, 56, 87, 29)),
]

UCHIHA_GRID_BOX = (259, 534, 184, 28)
UCHIHA_FINISHED_GRID_SHELF = [
    item
    for item in PROTO_A0_SHELF
    if item[0] != "371章/372章"
] + [("已读完整本", (258, 601, 100, 24))]

PROTO_A3_DESCENDING = [
    ("目录", (328, 52, 63, 36)),
    ("正序", (614, 56, 87, 29)),
    ("第372章大结局", (23, 212, 220, 22)),
    ("第371章尾声", (23, 292, 200, 22)),
]

FORBIDDEN_BOXES = {
    (563, 1225, 72, 32),  # 删除(1)
    (575, 1134, 48, 31),  # 分享
    (96, 1228, 46, 26),   # 置顶
    (326, 1228, 64, 25),  # 分组至
}


def test_long_press_point_for_book_grid_vs_list() -> None:
    assert long_press_point_for_book((259, 534, 184, 28)) == (351, 404)
    assert long_press_point_for_book((20, 200, 180, 28)) == (110, 160)
    assert long_press_point_for_book((138, 590, 310, 27)) == (293, 603)


def test_happy_path_real_fixtures_rewinds_to_chapter_1() -> None:
    frames = iter([PROTO_A1_LONGPRESS, PROTO_A2_DETAIL, PROTO_A3_CATALOG])
    long_presses = []
    taps = []
    backs = []

    res = rewind_finished_book_to_start(
        UCHIHA_GRID_BOX,
        ("宇智波",),
        ocr_boxes=lambda: next(frames),
        long_press=lambda x, y, ms: long_presses.append((x, y, ms)),
        tap_box=lambda box: taps.append(box),
        press_back=lambda: backs.append(True),
        wait_reader_page=lambda _t: True,
        sleep=lambda _s: None,
        log=lambda _m: None,
    )

    assert res.status is RewindStatus.REWINDED
    assert res.chapter_label == "第1章作为宇智波，可是体内有个千手扉间"
    assert long_presses == [(351, 404, 1200)]
    assert taps == [
        (76, 1136, 85, 28),   # 查看详情
        (34, 829, 61, 35),    # 目录
        (23, 212, 395, 22),   # 第1章
    ]
    assert not (set(taps) & FORBIDDEN_BOXES)
    assert backs == []


def test_descending_catalog_toggles_ascending_then_selects_chapter_1() -> None:
    frames = iter([PROTO_A1_LONGPRESS, PROTO_A2_DETAIL, PROTO_A3_DESCENDING, PROTO_A3_CATALOG])
    taps = []

    assert find_ascending_toggle(PROTO_A3_CATALOG) is None
    assert find_ascending_toggle(PROTO_A3_DESCENDING) == ("正序", (614, 56, 87, 29))

    res = rewind_finished_book_to_start(
        UCHIHA_GRID_BOX,
        ("宇智波",),
        ocr_boxes=lambda: next(frames),
        long_press=lambda _x, _y, _ms: None,
        tap_box=lambda box: taps.append(box),
        press_back=lambda: pytest.fail("unexpected press_back"),
        wait_reader_page=lambda _t: True,
        sleep=lambda _s: None,
        log=lambda _m: None,
    )

    assert res.status is RewindStatus.REWINDED
    assert res.chapter_label == "第1章作为宇智波，可是体内有个千手扉间"
    assert taps == [
        (76, 1136, 85, 28),
        (34, 829, 61, 35),
        (614, 56, 87, 29),   # 正序
        (23, 212, 395, 22),
    ]


def test_find_first_chapter_falls_back_to_title_page_and_skips_download() -> None:
    no_ch1 = [
        ("目录", (328, 52, 63, 36)),
        ("扉页下载", (18, 120, 90, 30)),
        ("扉页", (18, 160, 52, 31)),
        ("第10章不是第一章", (23, 240, 220, 22)),
        ("第11章不是第1章", (23, 310, 220, 22)),
        ("凸下载", (320, 1216, 85, 40)),
    ]
    assert find_first_chapter(no_ch1) == ("扉页", (18, 160, 52, 31))
    assert find_first_chapter(PROTO_A3_CATALOG) == ("第1章作为宇智波，可是体内有个千手扉间", (23, 212, 395, 22))


def test_find_detail_and_catalog_safety_guards() -> None:
    # Reject 查看详情 when not in edit mode
    not_edit = [("查看详情", (76, 1136, 85, 28)), ("书架", (27, 45, 104, 44))]
    assert is_shelf_edit_mode(PROTO_A0_SHELF) is False
    assert is_shelf_edit_mode(PROTO_A1_LONGPRESS) is True
    assert is_shelf_edit_mode(not_edit) is False
    assert find_detail_button(not_edit) is None

    # Reject 查看详情 when x >= 240 (outside bottom-left safe zone)
    right_side = [("全选", (19, 48, 63, 36)), ("查看详情", (240, 1136, 85, 28))]
    assert find_detail_button(right_side) is None

    # Reject forbidden labels even inside safe coordinates
    forbidden = [("全选", (19, 48, 63, 36)), ("删除(1)", (76, 1136, 85, 28)), ("查看详情删除", (76, 1160, 85, 28))]
    assert find_detail_button(forbidden) is None

    # Catalog fallback to chapter count and ignoring header/footer
    count_only = [
        ("目录", (328, 52, 63, 36)),
        ("完结共372章>", (549, 832, 128, 24)),
        ("目录", (34, 1210, 61, 35)),
    ]
    assert find_catalog_button(PROTO_A2_DETAIL) == ("目录", (34, 829, 61, 35))
    assert find_catalog_button(count_only) == ("完结共372章>", (549, 832, 128, 24))


def test_wrong_book_detail_backs_out_once_and_falls_back() -> None:
    wrong_detail = [
        ("全职法师", (213, 157, 200, 32)),
        ("简介：一觉醒来世界大变。", (37, 552, 240, 26)),
        ("目录", (34, 829, 61, 35)),
    ]
    assert is_expected_book_detail(PROTO_A2_DETAIL, ("宇智波",)) is True
    assert is_expected_book_detail(wrong_detail, ("宇智波",)) is False

    frames = iter([PROTO_A1_LONGPRESS, wrong_detail])
    backs = []
    taps = []

    res = rewind_finished_book_to_start(
        UCHIHA_GRID_BOX,
        ("宇智波",),
        ocr_boxes=lambda: next(frames),
        long_press=lambda _x, _y, _ms: None,
        tap_box=lambda box: taps.append(box),
        press_back=lambda: backs.append(True),
        wait_reader_page=lambda _t: True,
        sleep=lambda _s: None,
        log=lambda _m: None,
    )

    assert res.status is RewindStatus.FALLBACK_REVERSE
    assert len(backs) == 1
    assert taps == [(76, 1136, 85, 28)]


def test_missing_chapter_unwinds_catalog_and_detail() -> None:
    empty_catalog = [("目录", (328, 52, 63, 36)), ("倒序", (614, 56, 87, 29))]
    frames = iter([PROTO_A1_LONGPRESS, PROTO_A2_DETAIL, empty_catalog])
    backs = []

    res = rewind_finished_book_to_start(
        UCHIHA_GRID_BOX,
        ("宇智波",),
        ocr_boxes=lambda: next(frames),
        long_press=lambda _x, _y, _ms: None,
        tap_box=lambda _box: None,
        press_back=lambda: backs.append(True),
        wait_reader_page=lambda _t: True,
        sleep=lambda _s: None,
        log=lambda _m: None,
    )

    assert res.status is RewindStatus.FALLBACK_REVERSE
    assert len(backs) == 2


@pytest.mark.parametrize(
    "frame_sequence",
    [
        [[("安全验证", (100, 300, 200, 40))]],
        [PROTO_A1_LONGPRESS, [("拖动下方滑块", (100, 300, 200, 40))]],
        [PROTO_A1_LONGPRESS, PROTO_A2_DETAIL, [("滑动验证", (100, 300, 200, 40))]],
        [PROTO_A1_LONGPRESS, PROTO_A2_DETAIL, PROTO_A3_DESCENDING, [("完成拼图", (100, 300, 200, 40))]],
    ],
)
def test_captcha_at_any_stage_stops_without_press_back(frame_sequence) -> None:
    frames = iter(frame_sequence)
    backs = []

    res = rewind_finished_book_to_start(
        UCHIHA_GRID_BOX,
        ("宇智波",),
        ocr_boxes=lambda: next(frames),
        long_press=lambda _x, _y, _ms: None,
        tap_box=lambda _box: None,
        press_back=lambda: backs.append(True),
        wait_reader_page=lambda _t: True,
        sleep=lambda _s: None,
        log=lambda _m: None,
    )

    assert res.status is RewindStatus.CAPTCHA_BLOCKED
    assert backs == []


def test_click_target_book_returns_false_when_rewinded(monkeypatch) -> None:
    frames = iter([UCHIHA_FINISHED_GRID_SHELF, PROTO_A1_LONGPRESS, PROTO_A2_DETAIL, PROTO_A3_CATALOG])
    taps = []
    long_presses = []
    monkeypatch.setattr(arm, "_allowed_keywords", ("宇智波",))
    monkeypatch.setattr(arm, "dismiss_blocking_dialogs", lambda: 0)
    monkeypatch.setattr(arm, "ocr_boxes", lambda: next(frames))
    monkeypatch.setattr(arm, "long_press", lambda x, y, ms=1200: long_presses.append((x, y, ms)))
    monkeypatch.setattr(arm, "tap_box", lambda box: taps.append(box))
    monkeypatch.setattr(arm, "wait_reader_page", lambda _t=8.0: True)
    monkeypatch.setattr(arm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(arm, "log", lambda _m: None)

    reverse_swipe = arm.click_target_book()

    assert reverse_swipe is False
    assert long_presses == [(351, 404, 1200)]
    assert taps == [
        (76, 1136, 85, 28),
        (34, 829, 61, 35),
        (23, 212, 395, 22),
    ]


def test_click_target_book_falls_back_to_reverse_swipe(monkeypatch) -> None:
    frames = iter([UCHIHA_FINISHED_GRID_SHELF, PROTO_A0_SHELF, UCHIHA_FINISHED_GRID_SHELF])
    taps = []
    monkeypatch.setattr(arm, "_allowed_keywords", ("宇智波",))
    monkeypatch.setattr(arm, "dismiss_blocking_dialogs", lambda: 0)
    monkeypatch.setattr(arm, "ocr_boxes", lambda: next(frames))
    monkeypatch.setattr(arm, "long_press", lambda _x, _y, _ms=1200: None)
    monkeypatch.setattr(arm, "return_to_shelf", lambda: None)
    monkeypatch.setattr(arm, "tap_box", lambda box: taps.append(box))
    monkeypatch.setattr(arm, "wait_reader_page", lambda _t=8.0: True)
    monkeypatch.setattr(arm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(arm, "log", lambda _m: None)

    reverse_swipe = arm.click_target_book()

    assert reverse_swipe is True
    assert taps == [UCHIHA_GRID_BOX]


def test_click_target_book_raises_on_captcha_during_rewind(monkeypatch) -> None:
    frames = iter([UCHIHA_FINISHED_GRID_SHELF, [("安全验证", (100, 300, 200, 40))]])
    backs = []
    monkeypatch.setattr(arm, "_allowed_keywords", ("宇智波",))
    monkeypatch.setattr(arm, "dismiss_blocking_dialogs", lambda: 0)
    monkeypatch.setattr(arm, "ocr_boxes", lambda: next(frames))
    monkeypatch.setattr(arm, "long_press", lambda _x, _y, _ms=1200: None)
    monkeypatch.setattr(arm, "press_back", lambda: backs.append(True))
    monkeypatch.setattr(arm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(arm, "log", lambda _m: None)

    with pytest.raises(arm.ReadingBlockedByCaptcha):
        arm.click_target_book()

    assert backs == []
