"""2026-11-24e：广告「素材跳过名单」与结算互斥 + strike 闸门。

实机背景（AUTO-MAS 核过的矛盾记录）：同一条创意
``328973c519d948fc`` 既写了 ``settled_at=2026-11-24 14:57:55``（r6 真结算），
又被标 ``skip=true / strikes=2``（r12 账户 11→12 明明真涨）。后果是次日只要
再出现 2 次「因关页/验证码失败造成的假 strike」，一条**会结算**的素材就会
整类跳过 → 又是 10/12、又是错误日。

本文件锁死四件事：
  ① 当天已 settled_at 的创意永不 skip、strikes 归零（含读取历史脏记录时自动收敛）；
  ② 记 strike 只能在「关页链路正常收尾 + 验证码没留 + 账户数字复核过且没涨」之后；
     死页 / 关页阶梯全失败 / 验证码没过 / 账户读不到 —— 一律不记；
  ③ settled_at 与 strikes/skip 在同一次原子写里落盘，不留半截 JSON；
  ④ 轮次中途不再落 strike（记账点在最终账户 OCR 之后）。

全程不碰设备、不跑广告、不动任何令牌。
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import mvp_ad_flow as flow  # noqa: E402

SOURCE = (ROOT / "scripts" / "mvp_ad_flow.py").read_text(encoding="utf-8")

SIG = "328973c519d948fc"
ACT = "com.qq.reader/com.qq.e.tg.ADActivity"
SAMPLE = "3:01 | < | X | 查看内容，获取奖励 | 浏览广告8秒 可获得奖励 | ◆0"


def _tmpdir():
    return tempfile.TemporaryDirectory()


def _payload(tmp):
    files = list(Path(tmp).glob("ad_creative_skip_*.json"))
    assert len(files) == 1, files
    return json.loads(files[0].read_text(encoding="utf-8"))


# --------------------------------------------------------------- ① 互斥
def test_settled_creative_is_never_skipped_even_after_failed_rounds():
    with _tmpdir() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            flow.note_creative_settled(SIG, ACT, SAMPLE)
            for _ in range(5):
                entry = flow.note_creative_strike(SIG, ACT, SAMPLE)
            assert entry["strikes"] == 0
            assert entry["skip"] is False
            assert flow.is_creative_skipped(SIG) is False
            assert _payload(tmp)["creatives"][SIG]["strikes"] == 0
            assert _payload(tmp)["creatives"][SIG]["skip"] is False


def test_contradictory_legacy_record_is_normalised_on_read():
    """照抄今天那条脏记录：settled_at 与 skip=true / strikes=2 并存。"""
    legacy = {
        "day": "20261124",
        "creatives": {
            SIG: {
                "strikes": 2, "skip": True,
                "first_seen": "2026-11-24 14:52:21",
                "activity": "com.qq.e.tg.ADActivity",
                "last_seen": "2026-11-24 15:02:16",
                "sample": SAMPLE,
                "settled_at": "2026-11-24 14:57:55",
            }
        },
    }
    with _tmpdir() as tmp:
        target = Path(tmp) / "ad_creative_skip_20261124.json"
        target.write_text(json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)), patch.object(
            flow.time, "strftime", return_value="20261124"
        ):
            assert flow.is_creative_skipped(SIG) is False       # 已结算 → 不跳过
            entry = flow.load_creative_skips()["creatives"][SIG]
            assert entry["strikes"] == 0
            assert entry["skip"] is False
            assert entry["settled_at"] == "2026-11-24 14:57:55"  # 结算时间保留
        # 只读不写：原文件没被改动
        assert json.loads(target.read_text(encoding="utf-8"))["creatives"][SIG]["skip"] is True


def test_two_clean_strikes_still_put_creative_on_the_skip_list():
    with _tmpdir() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            e1 = flow.note_creative_strike(SIG, ACT, SAMPLE, reason="chain_ok_no_growth")
            assert e1["strikes"] == 1 and e1["skip"] is False
            assert flow.is_creative_skipped(SIG) is False
            e2 = flow.note_creative_strike(SIG, ACT, SAMPLE, reason="chain_ok_no_growth")
            assert e2["strikes"] == 2 and e2["skip"] is True
            assert flow.is_creative_skipped(SIG) is True
            assert _payload(tmp)["creatives"][SIG]["last_strike_reason"] == "chain_ok_no_growth"


def test_growth_turns_a_skipped_creative_back_into_settled():
    with _tmpdir() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            flow.note_creative_strike(SIG, ACT, SAMPLE)
            flow.note_creative_strike(SIG, ACT, SAMPLE)
            assert flow.is_creative_skipped(SIG) is True
            book = flow.finalize_creative_accounting(
                SIG, act=ACT, sample=SAMPLE, gift_up=True,
                close_chain_ok=True, captcha_clear=True, account_checked=True)
            assert book["action"] == "settled"
            assert book["skip"] is False and book["strikes"] == 0
            assert flow.is_creative_skipped(SIG) is False
            entry = flow.load_creative_skips()["creatives"][SIG]
            assert entry["settled_at"] and entry["skip"] is False and entry["strikes"] == 0


# --------------------------------------------------------------- ② 闸门
def _gate(**kw):
    base = dict(settled_signal=False, gift_up=False, coin_up=False,
                close_chain_ok=True, captcha_clear=True, account_checked=True)
    base.update(kw)
    return flow.creative_strike_gate(**base)


def test_gate_allows_only_a_clean_chain_without_growth():
    assert _gate() == (True, "chain_ok_no_growth")


def test_gate_refuses_when_close_chain_failed():
    allowed, why = _gate(close_chain_ok=False)          # 阶梯三级全失败 / dead page
    assert allowed is False and why == "close_chain_not_clean"


def test_gate_refuses_when_captcha_left_unpassed():
    allowed, why = _gate(captcha_clear=False)
    assert allowed is False and why == "captcha_left_unpassed"


def test_gate_refuses_when_account_numbers_unreadable():
    allowed, why = _gate(account_checked=False)
    assert allowed is False and why == "account_not_available"


def test_gate_refuses_on_settle_signal_without_growth():
    allowed, why = _gate(settled_signal=True)
    assert allowed is False and why == "settle_signal_before_account_read"


def test_gate_refuses_when_accounts_grew():
    assert _gate(gift_up=True)[0] is False
    assert _gate(coin_up=True)[0] is False


def test_finalize_writes_nothing_when_the_chain_was_dirty():
    for kwargs, why in (
            ({"close_chain_ok": False}, "close_chain_not_clean"),
            ({"captcha_clear": False}, "captcha_left_unpassed"),
            ({"account_checked": False}, "account_not_available"),
            ({"settled_signal": True}, "settle_signal_before_account_read"),
    ):
        with _tmpdir() as tmp:
            full = dict(act=ACT, sample=SAMPLE, close_chain_ok=True,
                        captcha_clear=True, account_checked=True)
            full.update(kwargs)
            with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
                book = flow.finalize_creative_accounting(SIG, **full)
                assert book["action"] == "none", kwargs
                assert book["reason"] == why
                assert not list(Path(tmp).glob("ad_creative_skip_*.json")), kwargs


def test_finalize_records_one_strike_on_a_clean_no_growth_round():
    with _tmpdir() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            book = flow.finalize_creative_accounting(
                SIG, act=ACT, sample=SAMPLE, gift_up=False, coin_up=False,
                close_chain_ok=True, captcha_clear=True, account_checked=True)
            assert book["action"] == "strike"
            assert book["strikes"] == 1 and book["skip"] is False


def test_finalize_without_signature_touches_nothing():
    with _tmpdir() as tmp:
        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)):
            book = flow.finalize_creative_accounting(
                "", gift_up=False, close_chain_ok=True,
                captcha_clear=True, account_checked=True)
            assert book["action"] == "none"
            assert book["reason"] == "no_creative_signature"
            assert not list(Path(tmp).iterdir())


# --------------------------------------------------- ③ 一次原子写 / 不留半截
def test_settled_write_updates_everything_in_one_atomic_write():
    with _tmpdir() as tmp:
        calls = []
        real = flow.save_creative_skips

        def counting(data):
            calls.append(1)
            return real(data)

        with patch.object(flow, "CREATIVE_SKIP_DIR", Path(tmp)), \
             patch.object(flow, "save_creative_skips", counting):
            flow.note_creative_strike(SIG, ACT, SAMPLE)
            flow.note_creative_strike(SIG, ACT, SAMPLE)
            calls.clear()
            flow.finalize_creative_accounting(
                SIG, act=ACT, sample=SAMPLE, gift_up=True,
                close_chain_ok=True, captcha_clear=True, account_checked=True)
        assert len(calls) == 1                       # 结算只落一次盘
        payload = _payload(tmp)["creatives"][SIG]
        assert payload["settled_at"] and payload["strikes"] == 0 and payload["skip"] is False
        assert not list(Path(tmp).glob("*.tmp*"))     # 临时文件不残留


# --------------------------------------------------- ④ 本轮重启也算「链路不干净」
def test_restarts_during_run_counts_only_this_tag_after_the_stamp():
    lines = [
        {"at": "2026-11-24 12:26:26", "tag": "daily", "scope": "residue"},
        {"at": "2026-11-24 15:00:00", "tag": "other", "scope": "deadpage"},
        {"at": "2026-11-24 15:01:00", "tag": "daily", "scope": "deadpage", "denied": True},
        {"not json": True},
    ]
    with _tmpdir() as tmp:
        ledger = Path(tmp) / "bounded_restart_ledger.jsonl"
        ledger.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                          encoding="utf-8")
        with patch.object(flow, "RESTART_LEDGER", ledger):
            assert flow.restarts_during_run("daily", "2026-11-24 14:44:00") == 1
            assert flow.restarts_during_run("daily", "") == 2          # 两条 daily
            assert flow.restarts_during_run("nobody", "") == 0
    with patch.object(flow, "RESTART_LEDGER", Path(tempfile.gettempdir()) / "no_such_ledger.jsonl"):
        assert flow.restarts_during_run("daily", "") == 0


# --------------------------------------------------- ⑤ 记账点必须在账户 OCR 之后
def test_strike_is_not_recorded_mid_round_any_more():
    assert "note_creative_result(creative_skip_sig, False" not in SOURCE
    assert "note_creative_result(creative_skip_sig, True" not in SOURCE
    i_end = SOURCE.index("end_gift, end_coin, rows = read_counters(client)")
    i_book = SOURCE.index("creative_book = finalize_creative_accounting(")
    assert i_end < i_book, "记账必须发生在最终账户 OCR 之后"


def test_settled_at_is_written_in_exactly_one_place():
    assert SOURCE.count('entry["settled_at"] = ') == 1
    body = SOURCE.split("def note_creative_settled(", 1)[1].split("\ndef ", 1)[0]
    assert 'entry["settled_at"] = ' in body
    assert 'entry["strikes"] = 0' in body and 'entry["skip"] = False' in body


def test_skip_short_circuit_still_happens_before_the_25s_watch():
    i_skip = SOURCE.index("is_creative_skipped(creative_skip_sig)")
    i_watch = SOURCE.index("sp = watch_single_page(client, tag=args.tag)")
    assert i_skip < i_watch


def test_creative_skip_symbols_present_in_source():
    # 回滚现已由 Git 分支与提交历史管理（不再在工作区保留 .bak 文件）。
    assert "is_creative_skipped" in SOURCE
    assert "creative_signature" in SOURCE
