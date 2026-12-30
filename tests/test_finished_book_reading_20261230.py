"""Regression tests for finished-book ('已读完整本') shelf detection and backward swipe.

Real runtime evidence (2026-12-30):
- After 《宇智波：从扉间人柱力开始》 reached '已读完整本' on 2026-12-29 11:20,
  all 16 reading segments in weekly_burst_20261230.log (swiping forward at the end
  of the book) credited exactly 3 minutes per segment (48m credited / 210m planned).
- Live 5-minute probe on 2026-12-30 15:21-15:26 with backward swipe
  (360, 350 -> 360, 1050, 500ms) on the same finished book credited 5/5 minutes
  (183 -> 178 remaining).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import auto_read_30min as arm  # noqa: E402

# Real 3-column shelf OCR subset captured from MuMu 4 at 2026-12-30 15:21.
REAL_GRID_SHELF_20261230 = [
    ("书架", (27, 45, 104, 44)),
    ("本周阅读", (56, 181, 84, 24)),
    ("我的笔记", (29, 533, 95, 29)),
    ("1个笔记", (27, 564, 77, 28)),
    ("宇智波", (336, 396, 62, 24)),
    ("宇智波：从扉间人", (259, 534, 184, 28)),
    ("柱力开始", (258, 569, 95, 28)),
    ("已读完整本", (259, 600, 99, 24)),
    ("全职法师", (518, 473, 153, 41)),
    ("全职法师", (488, 533, 95, 29)),
    ("937章/3385章", (487, 566, 125, 23)),
    ("下班，然后变成魔", (30, 933, 184, 28)),
    ("443章/453章", (29, 1001, 116, 23)),
    ("从魔法少女开始独", (259, 934, 184, 27)),
    ("1章/449章", (258, 1001, 95, 24)),
    ("是，伟大魔女2077", (488, 934, 192, 28)),
    ("1章/953章", (488, 966, 93, 23)),
]

# List layout with '已读完整本' on the second book only.
LIST_SHELF = [
    ("书架", (27, 45, 105, 43)),
    ("全职法师", (135, 444, 109, 33)),
    ("宇智波：从扉间人柱力开始", (138, 590, 310, 27)),
    ("已读完整本", (136, 630, 104, 23)),
    ("下班，然后变成魔法少女", (141, 732, 282, 28)),
    ("443章/453章", (141, 770, 110, 23)),
]


def test_finished_badge_matches_same_column_only() -> None:
    uchiha_title = (259, 534, 184, 28)
    quanzhi_title = (488, 533, 95, 29)
    notes_title = (29, 533, 95, 29)
    witch_title = (488, 934, 192, 28)

    assert arm.is_book_finished_on_shelf(REAL_GRID_SHELF_20261230, uchiha_title) is True
    assert arm.is_book_finished_on_shelf(REAL_GRID_SHELF_20261230, quanzhi_title) is False
    assert arm.is_book_finished_on_shelf(REAL_GRID_SHELF_20261230, notes_title) is False
    assert arm.is_book_finished_on_shelf(REAL_GRID_SHELF_20261230, witch_title) is False


def test_finished_badge_handles_list_layout_without_bleeding_upward() -> None:
    assert arm.is_book_finished_on_shelf(LIST_SHELF, (138, 590, 310, 27)) is True
    assert arm.is_book_finished_on_shelf(LIST_SHELF, (135, 444, 109, 33)) is False
    assert arm.is_book_finished_on_shelf(LIST_SHELF, (141, 732, 282, 28)) is False


def test_multi_keyword_skips_finished_book_and_picks_unread(monkeypatch) -> None:
    monkeypatch.setattr(arm, "_allowed_keywords", ("宇智波", "是，伟大魔女2077"))
    box, why, finished = arm.locate_allowed_book_entry(REAL_GRID_SHELF_20261230)
    assert box == (488, 934, 192, 28)
    assert "是，伟大魔女2077" in why
    assert finished is False

    ui_box, ui_why = arm.locate_allowed_book_ui(REAL_GRID_SHELF_20261230)
    assert ui_box == (488, 934, 192, 28)
    assert "是，伟大魔女2077" in ui_why


def test_single_keyword_finished_book_keeps_whitelist_and_marks_finished(monkeypatch) -> None:
    monkeypatch.setattr(arm, "_allowed_keywords", ("宇智波",))
    # Even if cover text appears before the title line, prefer the title box with a shelf badge.
    reordered = [("宇智波", (336, 396, 62, 24))] + [
        item for item in REAL_GRID_SHELF_20261230 if item[0] != "宇智波"
    ]
    box, why, finished = arm.locate_allowed_book_entry(reordered)
    assert box == (259, 534, 184, 28)
    assert "宇智波：从扉间人" in why
    assert finished is True

    ui_box, _ = arm.locate_allowed_book_ui(reordered)
    assert ui_box == (259, 534, 184, 28)


def test_non_whitelisted_book_is_still_rejected(monkeypatch) -> None:
    monkeypatch.setattr(arm, "_allowed_keywords", ("斗破苍穹",))
    box, why, finished = arm.locate_allowed_book_entry(REAL_GRID_SHELF_20261230)
    assert box is None
    assert finished is False
    assert "斗破苍穹" in why


def test_dwell_swipes_backward_for_finished_book(monkeypatch) -> None:
    swipes = []
    logs = []
    monkeypatch.setattr(arm, "reader_is_foreground", lambda: True)
    monkeypatch.setattr(arm, "swipe", lambda x1, y1, x2, y2, ms: swipes.append((x1, y1, x2, y2, ms)))
    monkeypatch.setattr(arm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(arm, "log", lambda msg: logs.append(msg))

    arm.dwell(1, 1, 1, autoread=False, reverse_swipe=True)

    assert swipes == [(360, 350, 360, 1050, 500)] * 3
    assert any("回翻" in line for line in logs)


def test_dwell_keeps_forward_swipe_for_unread_book(monkeypatch) -> None:
    swipes = []
    monkeypatch.setattr(arm, "reader_is_foreground", lambda: True)
    monkeypatch.setattr(arm, "swipe", lambda x1, y1, x2, y2, ms: swipes.append((x1, y1, x2, y2, ms)))
    monkeypatch.setattr(arm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(arm, "log", lambda _msg: None)

    arm.dwell(1, 1, 1, autoread=False, reverse_swipe=False)

    assert swipes == [(360, 1050, 360, 350, 500)] * 3


def test_click_target_book_returns_finished_flag(monkeypatch) -> None:
    taps = []
    long_presses = []
    monkeypatch.setattr(arm, "_allowed_keywords", ("宇智波",))
    monkeypatch.setattr(arm, "dismiss_blocking_dialogs", lambda: 0)
    monkeypatch.setattr(arm, "ocr_boxes", lambda: REAL_GRID_SHELF_20261230)
    monkeypatch.setattr(arm, "long_press", lambda x, y, ms=1200: long_presses.append((x, y, ms)))
    monkeypatch.setattr(arm, "return_to_shelf", lambda: None)
    monkeypatch.setattr(arm, "tap_box", lambda box: taps.append(box))
    monkeypatch.setattr(arm, "wait_reader_page", lambda _t=8.0: True)
    monkeypatch.setattr(arm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(arm, "log", lambda _msg: None)

    finished = arm.click_target_book()

    assert finished is True
    assert long_presses == [(351, 404, 1200)]
    assert taps == [(259, 534, 184, 28)]


def test_click_target_book_raises_when_missing(monkeypatch) -> None:
    monkeypatch.setattr(arm, "_allowed_keywords", ("斗破苍穹",))
    monkeypatch.setattr(arm, "dismiss_blocking_dialogs", lambda: 0)
    monkeypatch.setattr(arm, "ocr_boxes", lambda: REAL_GRID_SHELF_20261230)
    monkeypatch.setattr(arm, "return_to_shelf", lambda: None)
    monkeypatch.setattr(arm, "log", lambda _msg: None)

    with pytest.raises(arm.BookNotAllowed):
        arm.click_target_book(max_attempts=1)
