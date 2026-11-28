"""2026-11-27：等级页 coin 行「广告推荐隐私政策未同意」= 独立失败码，不再空转。

实机背景（gui_DailyLevelAdFlow_20261127_103335，10:33:35→10:37:46，exit=2）：
点「立即领取」后 15 秒内等级页一动不动，外层连着换 12 条，全部停在同一页，最后判
LEVEL_REWARD_NOT_CONFIRMED，空转约 4 分钟。记录
configs/runtime/records/DailyLevelAdFlow_20261127_103746.json 里 coin 行下方印着
「看小视频领奖，请同意广告推荐隐私政策」——前置条件没满足时，这条广告根本不会开播。

本文件锁死四件事：
  ① 真机失败帧（tests/fixtures/level_consent_20261127.json）能认出这行提示；
     去掉该行的同一页认不出来（不误杀正常等级页）；
  ② 这行提示**不能**单独判失败：11-10 的正常帧里也有它，而那一轮广告是真播了的
     （tests/fixtures/level_20261110_log_ocr.json），所以判定必须挂在「等满 15 秒
     仍未拉起」之后；
  ③ 命中后只点过一次「立即领取」，直接判 LEVEL_CONSENT_REQUIRED，不再换下一条；
  ④ 绝不代点同意（源码里没有任何点击「同意」的入口）。
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qqreader.runner.handoff import HandoffVerdict  # noqa: E402
from qqreader.tasks import level_ad  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "level_consent_20261127.json"
NORMAL_FIXTURE = ROOT / "tests" / "fixtures" / "level_20261110_log_ocr.json"
SOURCE = (ROOT / "qqreader" / "tasks" / "level_ad.py").read_text(encoding="utf-8")


def _boxes():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [(text, tuple(box)) for text, box in data["boxes"]]


def test_real_failure_frame_shows_the_consent_notice():
    boxes = _boxes()
    assert level_ad.consent_required(boxes) is True
    assert any(text.strip() == "看小视频领奖，请同意广告推荐隐私政策" for text, _ in boxes)
    # 同一页去掉该行 → 不认（不能把这行当成「这页一律失败」）
    without = [(text, box) for text, box in boxes if "隐私政策" not in text]
    assert level_ad.consent_required(without) is False


def test_normal_level_frame_also_carries_the_line_so_it_cannot_judge_alone():
    frames = json.loads(NORMAL_FIXTURE.read_text(encoding="utf-8"))
    observations = next(iter(frames.values()))["observations"]
    level_frames = [o for o in observations if any("等级福利" in t for t in o)]
    assert level_frames, "11-10 fixture 里应有等级福利帧"
    assert all(level_ad.consent_in_text("".join(o)) for o in level_frames)
    # 那一轮广告是正常播完的（有「浏览广告N秒可获得奖励」帧）→ 单凭提示判失败会误杀
    assert any(any("浏览广告" in t for t in o) for o in observations)


def test_consent_frame_now_ends_with_a_dedicated_code_after_one_tap():
    page = _boxes()
    entry = [("等级", (100, 220, 50, 24))]
    calls = {"n": 0}

    def fake_read(*_args, **_kwargs):
        calls["n"] += 1
        return entry if calls["n"] <= 2 else page

    clock = {"t": 1000.0}

    def mono():
        clock["t"] += 1.0
        return clock["t"]

    client = Mock()
    observer = Mock()
    observer.observe.return_value = SimpleNamespace(
        ocr_texts=[text for text, _ in page],
        current_app="com.qq.reader",
    )
    failure = {}
    with patch.object(level_ad, "read_level_boxes", side_effect=fake_read), patch.object(
        level_ad, "check_handoff", return_value=SimpleNamespace(verdict=HandoffVerdict.READY)
    ), patch.object(level_ad, "blank_shop_ad_close", return_value=None), patch.object(
        level_ad.time, "sleep", lambda *a, **k: None
    ), patch.object(level_ad.time, "monotonic", mono):
        ok, _reason = level_ad.run_level_ads(
            client, observer, Mock(), Mock(), package="com.qq.reader",
            screenshot_dir=Path("."), failure=failure,
        )
    assert ok is False
    assert failure["code"] == "LEVEL_CONSENT_REQUIRED"
    assert failure["kind"] == "coin"
    # 进等级页点了「等级」一次，广告位只点过「立即领取」一次；
    # 命中前置未满足后不再换下一条、不重试（没有第 3 次点击）。
    assert [c.args for c in client.click.call_args_list] == [(125, 232), (619, 735)]


def test_consent_verdict_maps_before_the_switch_to_the_next_ad():
    i_gate = SOURCE.index('if kind == "coin" and consent_in_text(texts):')
    i_wait = SOURCE.index("if time.monotonic() - started >= 15:")
    assert i_wait < i_gate, "识别必须挂在「等满 15 秒仍未拉起」之后（提示行一直在）"
    i_fail = SOURCE.index("if reason == CONSENT_BLOCKED_REASON:")
    i_retry = SOURCE.index("本条广告失败但已回等级页, 换下一条重试")
    assert i_fail < i_retry, "命中前置未满足时不许再走「换下一条」"
    assert '"LEVEL_CONSENT_REQUIRED"' in SOURCE
    assert "LEVEL_REWARD_NOT_CONFIRMED" in SOURCE  # 其余失败码不动


def test_script_never_taps_the_consent_agreement():
    for line in SOURCE.splitlines():
        if "同意" in line:
            assert "click" not in line.lower(), "不许出现点击「同意」的代码：%s" % line
            assert ".tap(" not in line and "tap(" not in line, line


def test_consent_patch_symbols_present_in_source():
    # 回滚现已由 Git 分支与提交历史管理（不再在工作区保留 .bak 文件）。
    assert "CONSENT_NOTICE" in SOURCE
    assert "LEVEL_CONSENT_REQUIRED" in SOURCE
