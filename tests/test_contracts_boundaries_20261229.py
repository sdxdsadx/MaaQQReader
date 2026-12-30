"""L3 契约、日周边界真值表、并发令牌与配置路径不变式测试。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from qqreader.config import load_config
from qqreader.daily_plan import (
    calendar_iso_week_key,
    iso_week_key,
    reconcile_run,
)
from qqreader.workflow import DailyFlowRun, FlowRunState, FlowStepSnapshot, business_day

CST = timezone(timedelta(hours=8))


@pytest.mark.parametrize(
    "iso_ts,expected_biz,expected_biz_week,expected_cal_week",
    [
        ("2026-12-27T23:59:59+08:00", "2026-12-27", "2026-W52", "2026-W52"),
        ("2026-12-28T00:00:00+08:00", "2026-12-27", "2026-W52", "2026-W53"),
        ("2026-12-28T00:30:00+08:00", "2026-12-27", "2026-W52", "2026-W53"),
        ("2026-12-28T03:59:59+08:00", "2026-12-27", "2026-W52", "2026-W53"),
        ("2026-12-28T04:00:00+08:00", "2026-12-28", "2026-W53", "2026-W53"),
        ("2026-12-30T00:30:00+08:00", "2026-12-29", "2026-W53", "2026-W53"),
    ],
)
def test_business_day_and_dual_week_boundaries(
    iso_ts: str,
    expected_biz: str,
    expected_biz_week: str,
    expected_cal_week: str,
) -> None:
    dt = datetime.fromisoformat(iso_ts)
    assert business_day(dt).isoformat() == expected_biz
    assert iso_week_key(dt) == expected_biz_week
    assert calendar_iso_week_key(dt) == expected_cal_week


@pytest.mark.parametrize("coins,expect_override", [(149, False), (150, False), (151, True), (None, False)])
def test_reconcile_run_daily_coins_strict_threshold(
    tmp_path: Path, coins: int | None, expect_override: bool
) -> None:
    snaps = [
        FlowStepSnapshot(step_id="s1", task_key="DailyReadingFlow", display_name="阅读"),
        FlowStepSnapshot(step_id="s2", task_key="DailyLevelAdFlow", display_name="等级广告"),
    ]
    run = DailyFlowRun.start(snaps, at=datetime(2026, 12, 29, 10, 0, tzinfo=CST))
    run.complete_current(0, at=datetime(2026, 12, 29, 10, 35, tzinfo=CST))
    run.start_next(datetime(2026, 12, 29, 10, 36, tzinfo=CST))
    run.complete_current(2, at=datetime(2026, 12, 29, 10, 40, tzinfo=CST))
    assert run.state is FlowRunState.COMPLETED_WITH_ERRORS

    if coins is not None:
        ds = tmp_path / "daily_success"
        ds.mkdir()
        (ds / "DailyCoinsThreshold_20261229_104500.json").write_text(
            json.dumps(
                {
                    "task": "DailyCoinsThreshold",
                    "outcome": "SUCCESS",
                    "business_day": "2026-12-29",
                    "completed_at": "2026-12-29T10:45:00+08:00",
                    "evidence": {
                        "coins": coins,
                        "threshold": 150,
                        "screenshot": "daily_coins_pass.png",
                    },
                }
            ),
            encoding="utf-8",
        )

    reconcile_run(run, (tmp_path,))
    if expect_override:
        assert run.state is FlowRunState.SUCCEEDED
        assert run.assessment.get("accepted_by_daily_coins") is True
    else:
        assert run.state is FlowRunState.COMPLETED_WITH_ERRORS
        assert run.assessment.get("accepted_by_daily_coins") is not True


def test_run_daily_budget_atomic_concurrency(tmp_path: Path) -> None:
    import scripts.mvp_ad_flow as maf

    def claim_one(_idx: int) -> bool:
        budget = maf.RunDailyBudget(
            kind="close_ladder",
            directory=tmp_path,
            batch="20261229_dev",
            run_id="r_stress",
            run_limit=3,
            daily_limit=18,
        )
        return budget.claim()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(claim_one, range(8)))
    assert sum(results) == 3, f"Expected exactly 3 atomic wins, got {sum(results)}"


def test_config_relative_paths_resolve_against_config_parent(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "test.json"
    cfg_file.write_text(
        """{
          "version": 1,
          "machine": {
            "adb_path": "adb.exe",
            "adb_address": "127.0.0.1:16512",
            "screenshot_dir": "../runtime/screenshots",
            "log_dir": "../runtime/logs",
            "record_dir": "../runtime/records"
          }
        }""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.machine.screenshot_dir.resolve() == (tmp_path / "runtime" / "screenshots").resolve()
    assert cfg.machine.log_dir.resolve() == (tmp_path / "runtime" / "logs").resolve()
    assert cfg.machine.record_dir.resolve() == (tmp_path / "runtime" / "records").resolve()
