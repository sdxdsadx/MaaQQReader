"""Plan only unfinished daily tasks from verified, same-business-day records."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from .workflow import CHINA_TIMEZONE, business_day

DAILY_TASKS = (
    "DailyReadingFlow", "DailyAudiobookFlow", "DailyGameFlow",
    "DailyAdFlow", "DailyLevelAdFlow", "DailyExternalAppFlow",
)
# docs/tasks.md marks only external-app work optional. Level coin AND points
# remain required; a coin receipt alone cannot complete DailyLevelAdFlow.
OPTIONAL_TASKS = {"DailyExternalAppFlow"}
MINUTES_REQUIRED = {
    "DailyReadingFlow": 30, "DailyAudiobookFlow": 30, "DailyGameFlow": 20,
}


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
    today = business_day(at or datetime.now(CHINA_TIMEZONE)).isoformat()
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
                if key in MINUTES_REQUIRED and not manual and not verified_reading_receipt(data):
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
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"level_{kind}_{now.strftime('%Y%m%d_%H%M%S_%f')}.json"
    payload = {"kind": kind, "outcome": "SUCCESS", "evidence": evidence,
               "business_day": business_day(now).isoformat()}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    done = level_completed_today(record_dir, at=now)
    if set(done) == {"coin", "points"}:
        write_success(record_dir, "DailyLevelAdFlow", done, at=now)
    return path


def reconcile_run(run, record_dirs):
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
    run.assessment = {"evidence": done, "missing": sorted(set(missing)), "warnings": warnings}
    run.state = FlowRunState.COMPLETED_WITH_ERRORS if missing else FlowRunState.SUCCEEDED


def write_success(record_dir, task, evidence, *, at=None):
    if task not in DAILY_TASKS or not evidence:
        raise ValueError("A known task and completion evidence are required")
    now = at or datetime.now(CHINA_TIMEZONE)
    path = Path(record_dir) / "daily_success" / f"{task}_{now.strftime('%Y%m%d_%H%M%S_%f')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"record_version": 1, "task": task, "outcome": "SUCCESS",
               "business_day": business_day(now).isoformat(),
               "completed_at": now.isoformat(), "evidence": evidence}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return path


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
