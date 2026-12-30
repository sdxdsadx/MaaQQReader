"""Plan only unfinished daily tasks from verified, same-business-day records."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .workflow import CHINA_TIMEZONE, business_day

_FILENAME_DATE_RE = re.compile(r"(?:^|_)(20\d{6})(?:_|\.)")


def _atomic_write_json(path: Path, payload: dict, *, indent: int | None = 2) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=indent), encoding="utf-8")
    temporary.replace(path)
    return path

DAILY_TASKS = (
    "DailyReadingFlow", "DailyAudiobookFlow", "DailyGameFlow",
    "DailyAdFlow", "DailyLevelAdFlow", "DailyExternalAppFlow",
    "SundayLotteryFlow", "WeeklyReadingFlow",
)
# docs/tasks.md marks only external-app work optional. Level coin AND points
# remain required; a coin receipt alone cannot complete DailyLevelAdFlow.
OPTIONAL_TASKS = {"DailyExternalAppFlow"}
WEEKLY_TASKS = frozenset(("SundayLotteryFlow", "WeeklyReadingFlow"))
MINUTES_REQUIRED = {
    "DailyReadingFlow": 30, "DailyAudiobookFlow": 30, "DailyGameFlow": 20,
}
DAILY_COINS_SUCCESS_THRESHOLD = 150
DAILY_COINS_RECEIPT_TASK = "DailyCoinsThreshold"


def verified_reading_receipt(data):
    """35分钟正文阅读完成且阅读奖励已确认，才允许免跑同日重复项。"""
    evidence = data.get("evidence") or {}
    try:
        return (data.get("task") == "DailyReadingFlow"
                and evidence.get("reward_completed") is True
                and 35 <= float(evidence.get("minutes", 0)) < float("inf")
                and bool(evidence.get("screenshot")))
    except (TypeError, ValueError, AttributeError):
        return False


def verified_audiobook_receipt(data):
    """30分钟及以上听书完成且听书奖励已确认，才允许免跑同日重复项。"""
    evidence = data.get("evidence") or {}
    try:
        return (data.get("task") == "DailyAudiobookFlow"
                and evidence.get("reward_completed") is True
                and MINUTES_REQUIRED["DailyAudiobookFlow"] <= float(evidence.get("minutes", 0)) < float("inf")
                and bool(evidence.get("screenshot")))
    except (TypeError, ValueError, AttributeError):
        return False


def iso_week_key(at=None) -> str:
    """按北京时间 04:00 业务日返回 ISO 周键（例如 2026-W52）。"""
    day = business_day(at or datetime.now(CHINA_TIMEZONE))
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def calendar_iso_week_key(at=None) -> str:
    """按北京时间自然日（00:00 换周，与 QQ 阅读服务端一致）返回 ISO 周键。"""
    now = at or datetime.now(CHINA_TIMEZONE)
    if now.tzinfo is not None:
        now = now.astimezone(CHINA_TIMEZONE)
    iso = now.date().isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def weekly_burst_covered(record_dirs, *, at=None):
    """返回本周凌晨集中补读覆盖凭据路径（仅免除 Mon–Sat 夜间/白天补读，不抑制周日领奖）。"""
    week = calendar_iso_week_key(at)
    seen = set()
    for directory in record_dirs:
        path = Path(directory) / "weekly_success" / f"WeeklyReadingBurstCovered_{week}.json"
        if not path.is_file():
            continue
        identity = path.resolve()
        if identity in seen:
            continue
        seen.add(identity)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            evidence = data.get("evidence") or {}
            if (isinstance(data, dict)
                    and data.get("task") == "WeeklyReadingBurstCovered"
                    and data.get("outcome") == "SUCCESS"
                    and data.get("iso_week") == week
                    and evidence.get("verified") is True
                    and bool(evidence.get("screenshot"))):
                return str(path)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return None


def write_weekly_burst_covered(record_dir, evidence, *, at=None):
    """原子落盘按自然周去重的「本周额外阅读额度已覆盖」凭据。"""
    if not isinstance(evidence, dict) or evidence.get("verified") is not True or not evidence.get("screenshot"):
        raise ValueError("Verified screenshot evidence is required for weekly burst covered receipt")
    now = at or datetime.now(CHINA_TIMEZONE)
    if now.tzinfo is not None:
        now = now.astimezone(CHINA_TIMEZONE)
    week = calendar_iso_week_key(now)
    path = Path(record_dir) / "weekly_success" / f"WeeklyReadingBurstCovered_{week}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "record_version": 1,
        "task": "WeeklyReadingBurstCovered",
        "outcome": "SUCCESS",
        "iso_week": week,
        "calendar_day": now.date().isoformat(),
        "completed_at": now.isoformat(),
        "evidence": evidence,
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return path


def verified_weekly_reading_receipt(data):
    """每周阅读补读推进或领满经实机复核且留存截图，才允许免跑同日重复项。"""
    evidence = data.get("evidence") or {}
    try:
        return (data.get("task") == "WeeklyReadingFlow"
                and evidence.get("verified") is True
                and bool(evidence.get("screenshot")))
    except (TypeError, ValueError, AttributeError):
        return False


def verified_sunday_lottery_receipt(data):
    """周日固定抽奖完成确认证据。"""
    evidence = data.get("evidence") or {}
    try:
        return (data.get("task") == "SundayLotteryFlow"
                and bool(evidence.get("screenshot") or evidence.get("items")))
    except (TypeError, ValueError, AttributeError):
        return False


def weekly_completed(record_dirs, task, *, at=None):
    """返回本周 ``weekly_success/{task}_{iso_week}_*.json`` 的有效凭据路径。"""
    week = iso_week_key(at)
    seen = set()
    for directory in record_dirs:
        root = Path(directory) / "weekly_success"
        if not root.is_dir():
            continue
        for path in (*root.glob(f"{task}_{week}_*.json"), *root.glob(f"{task}_{week}.json")):
            identity = path.resolve()
            if identity in seen:
                continue
            seen.add(identity)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if (isinstance(data, dict)
                        and data.get("task") == task
                        and data.get("outcome") == "SUCCESS"
                        and data.get("iso_week") == week
                        and bool(data.get("evidence"))):
                    return str(path)
            except (OSError, ValueError, TypeError, AttributeError):
                continue
    return None


def write_weekly_success(record_dir, task, evidence, *, at=None):
    """原子落盘按 ISO 周去重的成功凭据。"""
    if task not in DAILY_TASKS or not evidence:
        raise ValueError("A known task and weekly completion evidence are required")
    now = at or datetime.now(CHINA_TIMEZONE)
    week = iso_week_key(now)
    path = Path(record_dir) / "weekly_success" / f"{task}_{week}_{now.strftime('%Y%m%d_%H%M%S_%f')}.json"
    payload = {
        "record_version": 1,
        "task": task,
        "outcome": "SUCCESS",
        "iso_week": week,
        "business_day": business_day(now).isoformat(),
        "completed_at": now.isoformat(),
        "evidence": evidence,
    }
    return _atomic_write_json(path, payload, indent=2)


def _long_enough(step):
    key = step.get("task_key")
    required = MINUTES_REQUIRED.get(key)
    if required is None:
        return True
    settings = step.get("settings") or {}
    minutes = settings.get("duration_minutes" if key == "DailyGameFlow" else "minutes")
    if minutes is not None:
        try:
            return float(minutes) >= required
        except (ValueError, TypeError):
            return False
    try:
        elapsed = (datetime.fromisoformat(step["ended_at"])
                   - datetime.fromisoformat(step["started_at"])).total_seconds()
        return elapsed >= required * 60
    except (KeyError, ValueError, TypeError):
        return False


def completed_today(record_dirs, *, at=None):
    """Return task -> evidence path; failed batches retain successful steps.

    A short smoke run, running record, corrupt JSON, or previous day's success
    cannot suppress a real daily task. Explicit receipts use the same 04:00
    Beijing business-day boundary as the existing workflow recorder.
    """
    biz_date = business_day(at or datetime.now(CHINA_TIMEZONE))
    today = biz_date.isoformat()
    relevant_dates = {
        (biz_date + timedelta(days=delta)).strftime("%Y%m%d")
        for delta in (-1, 0, 1)
    }
    relevant_dates.add(datetime.now(CHINA_TIMEZONE).strftime("%Y%m%d"))
    completed = {}
    seen = set()
    for directory in record_dirs:
        root = Path(directory)
        for path in (*root.glob("*.json"), *root.glob("daily_flows/*.json"),
                     *root.glob("daily_success/*.json")):
            identity = path.resolve()
            if identity in seen:
                continue
            seen.add(identity)
            stamp_match = _FILENAME_DATE_RE.search(path.name)
            if stamp_match is not None and stamp_match.group(1) not in relevant_dates:
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                if "steps" in data:
                    if data.get("business_day") != today:
                        continue
                    candidates = {}
                    for step in data["steps"]:
                        key = step.get("task_key")
                        if (key in DAILY_TASKS and step.get("state") == "SUCCEEDED"
                                and step.get("exit_code") == 0 and _long_enough(step)):
                            candidates.setdefault(key, []).append(step)
                    for key, steps in candidates.items():
                        total = max(int(s.get("repeat_total", 1)) for s in steps)
                        if set(range(1, total + 1)).issubset(
                                {int(s.get("repeat_index", 1)) for s in steps}):
                            completed[key] = str(path)
                    continue
                key = data.get("task")
                if key not in DAILY_TASKS or data.get("outcome") != "SUCCESS":
                    continue
                manual = (data.get("acceptance_source") == "user_confirmation"
                          and bool(data.get("evidence")))
                # Timed tasks require measured evidence unless explicitly accepted by the user.
                if (key in MINUTES_REQUIRED and not manual
                        and not verified_reading_receipt(data)
                        and not verified_audiobook_receipt(data)):
                    continue
                if key == "WeeklyReadingFlow" and not manual and not verified_weekly_reading_receipt(data):
                    continue
                if key == "SundayLotteryFlow" and not manual and not verified_sunday_lottery_receipt(data):
                    continue
                day = data.get("business_day")
                if day is None:
                    stamp = re.search(r"_(\d{8}_\d{6})(?:_|\.)", path.name)
                    if stamp is None:
                        continue
                    moment = datetime.strptime(stamp[1], "%Y%m%d_%H%M%S").replace(tzinfo=CHINA_TIMEZONE)
                    day = business_day(moment).isoformat()
                if day == today:
                    completed[key] = str(path)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
    for wk_task in ("WeeklyReadingFlow", "SundayLotteryFlow"):
        if wk_task not in completed:
            wk_path = weekly_completed(record_dirs, wk_task, at=at)
            if wk_path is not None:
                completed[wk_task] = wk_path
    return completed


def level_completed_today(record_dir, *, at=None):
    today = business_day(at or datetime.now(CHINA_TIMEZONE)).isoformat()
    done = {}
    for path in Path(record_dir).glob("daily_components/level_*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data.get("business_day") == today and data.get("outcome") == "SUCCESS"
                    and data.get("kind") in {"coin", "points"} and data.get("evidence")):
                done[data["kind"]] = str(path)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return done


def write_level_success(record_dir, kind, evidence, *, at=None):
    if kind not in {"coin", "points"} or not evidence:
        raise ValueError("Verified level component evidence required")
    now = at or datetime.now(CHINA_TIMEZONE)
    root = Path(record_dir) / "daily_components"
    path = root / f"level_{kind}_{now.strftime('%Y%m%d_%H%M%S_%f')}.json"
    payload = {"kind": kind, "outcome": "SUCCESS", "evidence": evidence,
               "business_day": business_day(now).isoformat()}
    _atomic_write_json(path, payload, indent=None)
    done = level_completed_today(record_dir, at=now)
    if set(done) == {"coin", "points"}:
        write_success(record_dir, "DailyLevelAdFlow", done, at=now)
    return path


def daily_coins_verified_today(record_dirs, *, threshold: int = DAILY_COINS_SUCCESS_THRESHOLD, at=None):
    """Return same-business-day verified >threshold gifted coins receipt, if any."""
    today = business_day(at or datetime.now(CHINA_TIMEZONE)).isoformat()
    seen = set()
    best = None
    for directory in record_dirs:
        root = Path(directory)
        for path in root.glob("daily_success/DailyCoinsThreshold_*.json"):
            identity = path.resolve()
            if identity in seen:
                continue
            seen.add(identity)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                if data.get("task") != DAILY_COINS_RECEIPT_TASK or data.get("outcome") != "SUCCESS":
                    continue
                if data.get("business_day") != today:
                    continue
                evidence = data.get("evidence") or {}
                coins = int(evidence.get("coins"))
                req = int(evidence.get("threshold", threshold))
                if coins <= max(threshold, req):
                    continue
                if not evidence.get("screenshot"):
                    continue
                info = {
                    "coins": coins,
                    "threshold": max(threshold, req),
                    "screenshot": evidence.get("screenshot"),
                    "path": str(path),
                    "verified_at": data.get("completed_at"),
                }
                if best is None or info["coins"] > best["coins"]:
                    best = info
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
    return best


def write_daily_coins_receipt(
    record_dir,
    coins: int,
    *,
    threshold: int = DAILY_COINS_SUCCESS_THRESHOLD,
    evidence=None,
    at=None,
):
    """Persist same-business-day >threshold gifted coins receipt (requires screenshot evidence)."""
    if not isinstance(coins, int) or isinstance(coins, bool) or coins <= threshold:
        raise ValueError(f"Verified coins > {threshold} required, got {coins!r}")
    if not evidence:
        raise ValueError("Verified screenshot evidence is required for daily coins receipt")
    now = at or datetime.now(CHINA_TIMEZONE)
    path = Path(record_dir) / "daily_success" / f"{DAILY_COINS_RECEIPT_TASK}_{now.strftime('%Y%m%d_%H%M%S_%f')}.json"
    payload = {
        "record_version": 1,
        "task": DAILY_COINS_RECEIPT_TASK,
        "outcome": "SUCCESS",
        "business_day": business_day(now).isoformat(),
        "completed_at": now.isoformat(),
        "evidence": {
            "coins": coins,
            "threshold": threshold,
            "screenshot": str(evidence),
        },
    }
    return _atomic_write_json(path, payload, indent=2)


def _extract_verified_coins_report(coins_report, *, threshold: int = DAILY_COINS_SUCCESS_THRESHOLD):
    if not isinstance(coins_report, dict):
        return None
    if coins_report.get("verdict") != "PASSED":
        return None
    try:
        coins = int(coins_report["coins"])
        req = int(coins_report.get("threshold", threshold))
    except (KeyError, TypeError, ValueError):
        return None
    if coins <= max(threshold, req):
        return None
    if not coins_report.get("evidence"):
        return None
    return {
        "coins": coins,
        "threshold": max(threshold, req),
        "screenshot": str(coins_report["evidence"]),
        "reason": str(coins_report.get("reason") or ""),
    }


def reconcile_run(run, record_dirs, *, coins_report=None, coins_threshold: int = DAILY_COINS_SUCCESS_THRESHOLD):
    """Preserve raw step failures, attach the same-day evidence verdict."""
    from .workflow import FlowRunState, FlowStepState
    if run is None or run.state in {FlowRunState.RUNNING, FlowRunState.CANCELLED,
                                   FlowRunState.BLOCKED_BY_CAPTCHA}:
        return
    done = completed_today(record_dirs, at=run.captured_at)
    missing, warnings = [], []
    for step in run.steps:
        key = step.snapshot.task_key
        if step.state is FlowStepState.SUCCEEDED or key in done:
            continue
        if key in OPTIONAL_TASKS:
            warnings.append(f"{key}: {step.reason}")
        else:
            missing.append(key)
    assessment = {"evidence": done, "missing": sorted(set(missing)), "warnings": warnings}
    verified_coins = (
        _extract_verified_coins_report(coins_report, threshold=coins_threshold)
        or daily_coins_verified_today(record_dirs, threshold=coins_threshold, at=run.captured_at)
    )
    if verified_coins is not None:
        assessment["daily_coins"] = verified_coins
    elif isinstance(coins_report, dict):
        assessment["daily_coins"] = {
            "verdict": coins_report.get("verdict"),
            "coins": coins_report.get("coins"),
            "threshold": coins_report.get("threshold", coins_threshold),
            "reason": coins_report.get("reason"),
            "screenshot": coins_report.get("evidence"),
        }
    weekly_missing = [k for k in assessment["missing"] if k in WEEKLY_TASKS]
    if missing and verified_coins is not None and not weekly_missing:
        assessment["accepted_by_daily_coins"] = True
        warnings.append(
            f"子项未全绿({','.join(assessment['missing'])})，但终局确认今日已获赠币 "
            f"{verified_coins['coins']} > {verified_coins['threshold']}，按规则判定成功"
        )
        run.assessment = assessment
        run.state = FlowRunState.SUCCEEDED
        return
    if missing and verified_coins is not None and weekly_missing:
        assessment["accepted_by_daily_coins"] = False
        warnings.append(
            f"每周任务({','.join(weekly_missing)})不可由日常赠币豁免，仍判未完成"
        )
    run.assessment = assessment
    run.state = FlowRunState.COMPLETED_WITH_ERRORS if missing else FlowRunState.SUCCEEDED


def write_success(record_dir, task, evidence, *, at=None):
    if task not in DAILY_TASKS or not evidence:
        raise ValueError("A known task and completion evidence are required")
    now = at or datetime.now(CHINA_TIMEZONE)
    path = Path(record_dir) / "daily_success" / f"{task}_{now.strftime('%Y%m%d_%H%M%S_%f')}.json"
    payload = {"record_version": 1, "task": task, "outcome": "SUCCESS",
               "business_day": business_day(now).isoformat(),
               "completed_at": now.isoformat(), "evidence": evidence}
    return _atomic_write_json(path, payload, indent=2)


def filter_completed_plans(plans, completed):
    """Filter normal daily work; explicitly selected short smoke runs still run."""
    remaining, skipped = [], []
    for plan in plans:
        key = plan.spec.key
        setting = plan.settings.values
        field = "duration_minutes" if key == "DailyGameFlow" else "minutes"
        short_trial = (key in MINUTES_REQUIRED
                       and float(setting.get(field, MINUTES_REQUIRED[key])) < MINUTES_REQUIRED[key])
        if key in completed and not short_trial:
            skipped.append(key)
        else:
            remaining.append(plan)
    return remaining, list(dict.fromkeys(skipped))
