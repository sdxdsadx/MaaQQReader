"""2026-11-24d：结算前置「安全验证」接住 + 求解器硬化 + 素材侧不结算跳过名单。

实机背景（实例 4）：
  * 12:24–13:24 单页浏览型素材连跑 4 次 0 收益：关页后立刻弹「安全验证／拖动下方
    滑块完成拼图」，这是结算回调的前置校验；
  * 13:24:54 用左上 `<` 关掉广告 → 13:24:55 step7 确实检测到验证码 → 13:24:56 调起
    live_captcha_auto.py 后**一直没返回**（没有 _after.png、没有一行日志）；
  * 13:31 用一次 BACK 把验证框丢掉 = 主动放弃结算。

覆盖：
  ① 求解器按配置跑（captcha.solver=slide / max_attempts），每次尝试后复核；
  ② 求解器硬截止 + taskkill /T /F 杀整棵进程树（venv python.exe 是启动器）；
  ③ step7 绝不 BACK / 不点取消；
  ④ 关页成功后 30s 窗口主动接住验证弹层并当场求解（而不是等到步骤 7）；
  ⑤ close_ad 见验证码不再 return False（原来等于丢框）；
  ⑥ 创意签名对计时/计数抖动稳定；连续 2 次无结算 → 当日跳过；
  ⑦ 跳过不吃 close_ladder / deadpage 额度；
  ⑧ 微信/抖音按钮仍绝不点；PASS 仍只认账户数字增长。
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import mvp_ad_flow as flow  # noqa: E402

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")

WELFARE = [("今日已获赠币110", (10, 100, 200, 30)),
           ("礼物（2/12）", (10, 200, 200, 30))]
# 13:24:55 那一帧的真实验证码 OCR（节选，顺序照搬）
CAPTCHA_ROWS = [
    ("礼物(2/12)", (10, 200, 200, 30)),
    ("安全验证", (200, 520, 200, 40)),
    ("拖动下方滑块完成拼图", (150, 560, 400, 40)),
    ("今日已获赠币110", (10, 100, 200, 30)),
]
SINGLE_PAGE_7S = [
    ("1:23", (600, 20, 80, 30)),
    ("<", (30, 45, 40, 30)),
    ("X", (660, 45, 40, 30)),
    ("查看内容，获取奖励", (200, 700, 320, 40)),
    ("点击允许打开微信", (200, 760, 320, 40)),
    ("浏览广告7秒可获得奖励", (150, 900, 420, 40)),
    ("◆0", (330, 1000, 60, 30)),
]
ACT_TG = "mCurrentFocus=Window{a8b3359 u0 com.qq.reader/com.qq.e.tg.ADActivity}"
ACT_STUB = "mCurrentFocus=Window{1 u0 com.qq.reader/com.byazt.dv.Stub_Standard_Portrait_Activity}"


def _seq(*rows_list):
    box = {"i": 0}

    def reader(*_a, **_k):
        i = min(box["i"], len(rows_list) - 1)
        box["i"] += 1
        return rows_list[i]
    return reader


def _clock(step=2.0):
    box = {"t": 0.0}

    def now():
        box["t"] += step
        return box["t"]

    def sleep(s):
        box["t"] += float(s)
    return now, sleep


# ------------------------------------------------------------ ① 配置驱动
def test_captcha_settings_come_from_config_file():
    solver, attempts = flow.captcha_solver_settings(str(ROOT / "configs" / "qqreader.local.json"))
    assert solver == "slide"
    assert attempts == 2          # 配置文件里就是 2 次尝试


def test_captcha_settings_default_when_config_missing():
    solver, attempts = flow.captcha_solver_settings(None)
    assert solver == "slide" and attempts >= 1


# ------------------------------------------------------------ ② 求解器硬化
class _FakeProc:
    def __init__(self, pid=4321):
        self.pid = pid
        self.stdout = iter([])
        self._rc = None

    def poll(self):
        return self._rc

    def wait(self, timeout=None):
        if self._rc is None:
            self._rc = -9
        return self._rc


def test_run_solver_once_hard_deadline_kills_whole_tree():
    now, sleep = _clock(step=100.0)
    killed = []
    with patch.object(flow.subprocess, "Popen", return_value=_FakeProc()), \
         patch.object(flow, "_kill_tree", side_effect=lambda pid: killed.append(pid)), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        rc, timed_out, _tail = flow._run_solver_once("cfg.json", 3, deadline=180.0)
    assert timed_out is True
    assert killed == [4321]        # 杀掉的是整棵进程树（taskkill /T /F）
    assert rc != 0


def test_run_captcha_solver_stops_when_captcha_gone():
    calls = []

    def fake_once(cfg, rounds, deadline):
        calls.append((rounds, deadline))
        return 0, False, ["[r1] post: CAPTCHA_ON=False → SOLVED"]

    with patch.object(flow, "captcha_solver_settings", return_value=("slide", 2)), \
         patch.object(flow, "_run_solver_once", side_effect=fake_once), \
         patch.object(flow, "ocr_rows", return_value=WELFARE), \
         patch.object(flow.time, "sleep", lambda *_a, **_k: None):
        ok, rows, tail = flow.run_captcha_solver(None, "cfg.json")
    assert ok is True and len(calls) == 1
    assert calls[0][0] == flow.CAPTCHA_SLIDE_ROUNDS
    assert any("SOLVED" in ln for ln in tail)


def test_run_captcha_solver_retries_up_to_max_attempts_and_never_fakes_success():
    calls = []

    def fake_once(cfg, rounds, deadline):
        calls.append(1)
        return 0, False, ["[r1] OCR_POST=安全验证"]      # rc=0 但复核仍在 → 不算通过

    with patch.object(flow, "captcha_solver_settings", return_value=("slide", 2)), \
         patch.object(flow, "_run_solver_once", side_effect=fake_once), \
         patch.object(flow, "ocr_rows", return_value=CAPTCHA_ROWS), \
         patch.object(flow.time, "sleep", lambda *_a, **_k: None):
        ok, _rows, _tail = flow.run_captcha_solver(None, "cfg.json")
    assert ok is False
    assert len(calls) == 2        # 按配置 2 次尝试


# ------------------------------------------------------------ ③ step7 不 BACK
def test_step7_blocks_without_pressing_back_or_cancel():
    client = Mock()
    rows_iter = iter([CAPTCHA_ROWS, CAPTCHA_ROWS])
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "_read_ocr_frame", side_effect=lambda *a, **k: next(rows_iter)), \
         patch.object(flow, "run_captcha_solver", return_value=(False, CAPTCHA_ROWS, [])):
        with pytest.raises(flow.AdCaptchaBlocked):
            flow.step7_captcha(client, "cfg.json")
    client.click_key.assert_not_called()
    client.click.assert_not_called()


def test_step7_returns_when_solver_confirms_captcha_gone():
    client = Mock()
    rows_iter = iter([CAPTCHA_ROWS, WELFARE])
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "_read_ocr_frame", side_effect=lambda *a, **k: next(rows_iter)), \
         patch.object(flow, "run_captcha_solver", return_value=(True, WELFARE, ["SOLVED"])):
        out = flow.step7_captcha(client, "cfg.json")
    assert flow.has(out, flow.WELFARE_KEYS)
    client.click_key.assert_not_called()


# ------------------------------------------------------------ ④ 关页后 30s 接住
def test_captcha_watch_window_is_thirty_seconds():
    assert flow.CAPTCHA_WATCH_SECONDS == 30.0
    assert flow.CAPTCHA_WATCH_GAP <= 2.0


def test_wait_captcha_after_close_catches_popup_and_solves():
    now, sleep = _clock(step=1.0)
    client = Mock()
    solved = []
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "ocr_rows", side_effect=_seq(WELFARE, CAPTCHA_ROWS)), \
         patch.object(flow, "step7_captcha",
                      side_effect=lambda c, cfg: (solved.append(1), WELFARE)[1]), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        seen, rows = flow.wait_captcha_after_close(client, "", "", "cfg.json", "t")
    assert seen is True and solved == [1]
    client.click_key.assert_not_called()      # 绝不 BACK


def test_wait_captcha_after_close_clean_window_exits_early_without_actions():
    now, sleep = _clock(step=3.0)
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "ocr_rows", return_value=WELFARE), \
         patch.object(flow.time, "time", now), patch.object(flow.time, "sleep", sleep):
        seen, _rows = flow.wait_captcha_after_close(client, "", "", "cfg.json", "t")
    assert seen is False
    client.click.assert_not_called()
    client.click_key.assert_not_called()


# ------------------------------------------------------------ ⑤ close_ad 不再丢框
def test_close_ad_solves_captcha_instead_of_returning_false():
    client = Mock()
    solved = []
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "ocr_rows", side_effect=_seq(CAPTCHA_ROWS, WELFARE)), \
         patch.object(flow, "step7_captcha",
                      side_effect=lambda c, cfg: (solved.append(1), WELFARE)[1]), \
         patch.object(flow, "wait_captcha_after_close", return_value=(False, WELFARE)), \
         patch.object(flow.time, "sleep", lambda *_a, **_k: None):
        ok = flow.close_ad(client, "", "", "t", rounds=4)
    assert ok is True
    assert solved == [1]


def test_close_ad_runs_captcha_watch_after_reaching_welfare():
    client = Mock()
    watched = []
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "ocr_rows", return_value=WELFARE), \
         patch.object(flow, "wait_captcha_after_close",
                      side_effect=lambda *a, **k: (watched.append(1), (False, WELFARE))[1]), \
         patch.object(flow.time, "sleep", lambda *_a, **_k: None):
        ok = flow.close_ad(client, "", "", "t", rounds=2)
    assert ok is True and watched == [1]


def test_close_ad_runs_captcha_watch_after_ladder_success():
    client = Mock()
    watched = []
    fake = flow.LadderOutcome(success=True, level="left_arrow", used=1)
    with tempfile.TemporaryDirectory() as tmp, \
         patch.object(flow, "LOG_DIR", Path(tmp)), \
         patch.object(flow, "close_ladder", return_value=fake), \
         patch.object(flow, "wait_captcha_after_close",
                      side_effect=lambda *a, **k: (watched.append(1), (False, WELFARE))[1]):
        ok = flow.close_ad(client, "", "", "t", rounds=0)
    assert ok is True and watched == [1]


# ------------------------------------------------------------ ⑥ 创意签名 / 跳过
def test_creative_signature_is_stable_across_timer_and_counter_ticks():
    ticked = [(t, b) for t, b in SINGLE_PAGE_7S]
    ticked[0] = ("1:59", (600, 20, 80, 30))                       # 时间变了
    ticked[5] = ("浏览广告1秒可获得奖励", (150, 900, 420, 40))     # 倒计时变了
    ticked[6] = ("◆3", (330, 1000, 60, 30))                       # 计数变了
    assert flow.creative_signature(SINGLE_PAGE_7S, ACT_TG) == \
        flow.creative_signature(ticked, ACT_TG)


def test_creative_signature_distinguishes_activity():
    assert flow.creative_signature(SINGLE_PAGE_7S, ACT_TG) != \
        flow.creative_signature(SINGLE_PAGE_7S, ACT_STUB)


def test_creative_signature_from_timer_only_rows_is_stable():
    a = [("浏览广告8秒 可获得奖励", (150, 900, 420, 40))]
    b = [("浏览广告2秒 可获得奖励", (150, 900, 420, 40))]
    assert flow.creative_signature(a, ACT_TG) == flow.creative_signature(b, ACT_TG)


def test_two_unsettled_rounds_put_creative_on_todays_skip_list():
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            sig = "deadbeefdeadbeef"
            assert flow.is_creative_skipped(sig) is False
            e1 = flow.note_creative_result(sig, False, ACT_TG, "查看内容，获取奖励")
            assert e1["strikes"] == 1 and e1["skip"] is False
            e2 = flow.note_creative_result(sig, False, ACT_TG, "查看内容，获取奖励")
            assert e2["strikes"] == 2 and e2["skip"] is True
            assert flow.is_creative_skipped(sig) is True
            payload = json.loads(next(Path(tmp).glob("ad_creative_skip_*.json")).read_text("utf-8"))
            assert payload["creatives"][sig]["skip"] is True
            assert payload["creatives"][sig]["strikes"] == 2


def test_settlement_resets_the_strike_counter():
    with tempfile.TemporaryDirectory() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            sig = "cafebabecafebabe"
            flow.note_creative_result(sig, False, ACT_TG)
            flow.note_creative_result(sig, True, ACT_TG)
            assert flow.is_creative_skipped(sig) is False
            entry = flow.load_creative_skips()["creatives"][sig]
            assert entry["strikes"] == 0


def test_skip_file_is_day_scoped():
    assert flow.creative_skip_file("20261124").name == "ad_creative_skip_20261124.json"
    assert flow.creative_skip_file("20261125") != flow.creative_skip_file("20261124")


def test_skip_short_circuit_is_before_the_25s_watch():
    i_skip = SOURCE.index("is_creative_skipped(creative_skip_sig)")
    i_watch = SOURCE.index("sp = watch_single_page(client, tag=args.tag)")
    assert i_skip < i_watch


# ------------------------------------------------------------ ⑦ 跳过不吃额度
def test_close_skipped_creative_spends_no_budget_tokens():
    client = Mock()
    with tempfile.TemporaryDirectory() as tmp:
        budget = flow.CloseLadderBudget(directory=tmp, batch="b1124d")
        with patch.object(flow, "LOG_DIR", Path(tmp)), \
             patch.object(flow, "ocr_rows", return_value=WELFARE), \
             patch.object(flow.time, "sleep", lambda *_a, **_k: None):
            ok = flow.close_skipped_creative(client, "", "", "t")
        assert ok is True
        assert budget.used() == 0
        names = [p.name for p in Path(tmp).iterdir()]
        assert not any(n.startswith("close_ladder_") for n in names)
        assert not any(n.startswith("bounded_restart_") for n in names)


# ------------------------------------------------------------ ⑧ 底线不变
def test_wechat_and_douyin_ctas_are_never_chosen_as_creative():
    pt, label = flow.find_creative(SINGLE_PAGE_7S)
    assert "允许打开微信" not in (label or "")
    for kw in ("允许打开微信", "打开微信", "点击允许"):
        assert kw in flow.K_NOT_BUTTON
    assert "授权并登录" in flow.K_THIRD_PARTY_LOGIN


def test_pass_still_requires_account_growth():
    assert flow.settlement_verdict(settled_text=True, watched_seconds=40.0,
                                   timing_seen=True, gift_up=False, coin_up=False) == "PARTIAL"
    assert flow.settlement_verdict(settled_text=False, watched_seconds=0.0,
                                   timing_seen=False, gift_up=False, coin_up=False) == "FAIL"
    assert flow.settlement_verdict(settled_text=True, watched_seconds=40.0,
                                   timing_seen=True, gift_up=True, coin_up=False) == "PASS"


def test_verdict_names_the_creative_side_when_skipped():
    assert "VERDICT: FAIL 素材侧不结算" in SOURCE
    assert "不是流程失败" in SOURCE
