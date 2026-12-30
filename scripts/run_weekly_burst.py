"""凌晨集中补读每周 600 分钟额外阅读额度（1~2 晚清完，避免白天日常超时）。

设计约束：
- 与 QQ 阅读服务端 00:00 换日/换周一致，采用自然日计算剩余日常 35m 次数与 ISO 周键。
- 避开 AUTO-MAS 日常窗口（04:45~13:00）以及运行中的 MuMu 0~3 游戏实例（忽略 5 号 AstrBot）。
- 每波（默认 <=75 分钟）阅读完成后均重新进福利页复核 `after_remaining < before_remaining`，拒绝假绿。
- 遇滑块验证码立即返回 EXIT_BLOCKED_BY_CAPTCHA 并保留模拟器现场，不执行关机清理。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from datetime import datetime, time as dt_time
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence, Tuple

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
FALLBACK_RECORD_DIR = ROOT / "runtime" / "records"
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qqreader.config import load_config
from qqreader.daily_plan import (
    calendar_iso_week_key,
    completed_today,
    weekly_burst_covered,
    weekly_completed,
    write_success,
    write_weekly_burst_covered,
    write_weekly_success,
)
from qqreader.emulator_cleanup import shutdown_emulator
from qqreader.maa.adb import ensure_maa_ready
from qqreader.maa.factory import build_maa_client
from qqreader.runner.exit_codes import EXIT_BLOCKED_BY_CAPTCHA, EXIT_SUCCESS
from qqreader.tasks.reading_reward import RewardCaptchaBlocked
from qqreader.tasks.weekly_reading import (
    _claim_weekly_reward,
    _locate_weekly_row,
    _save_shot,
    plan_weekly_burst_minutes,
    split_burst_waves,
)
from qqreader.workflow import CHINA_TIMEZONE

DEFAULT_CONFIG = ROOT / "configs" / "qqreader.local.json"
GAME_VM_INDICES = frozenset(("0", "1", "2", "3"))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_OVERNIGHT_BUFFER_MINUTES = 20
_MIN_SESSION_MINUTES = 15
_MIN_WAVE_BUDGET = 10
_MIN_REMAINING_BEFORE_HARD_STOP = 25


def _default_log(msg: str, log_path: Optional[Path] = None) -> None:
    stamp = datetime.now(CHINA_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line, flush=True)
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def parse_hard_stop(text: str) -> Tuple[int, int]:
    """解析 HH:MM 格式的凌晨硬停止时刻。"""
    parts = text.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"无效的 --hard-stop 格式（需 HH:MM）：{text!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"无效的 --hard-stop 时间范围：{text!r}")
    return hour, minute


def _to_china_dt(now: Optional[datetime]) -> datetime:
    cur = now or datetime.now(CHINA_TIMEZONE)
    if cur.tzinfo is None:
        return cur.replace(tzinfo=CHINA_TIMEZONE)
    return cur.astimezone(CHINA_TIMEZONE)


def other_mumu_games_running(
    emulator_path: str | Path,
    self_vm_index: int = 4,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> List[str]:
    """检查 MuMu 游戏实例 0~3 是否正在运行（忽略本实例与 5 号 AstrBot）。"""
    exe = Path(emulator_path)
    if not str(emulator_path) or not exe.exists():
        return []
    try:
        proc = runner(
            [str(exe), "info", "-v", "all"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=NO_WINDOW,
            check=False,
        )
        data = json.loads(proc.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if not isinstance(data, dict):
        return []
    running: List[str] = []
    self_idx = str(self_vm_index)
    for key, info in data.items():
        if not isinstance(info, dict):
            continue
        idx = str(info.get("index", key))
        if idx == self_idx or idx not in GAME_VM_INDICES:
            continue
        if info.get("is_process_started") is True:
            running.append(str(info.get("name") or f"VM#{idx}"))
    return running


def compute_session_cap(
    now: datetime,
    max_session_minutes: float,
    hard_stop_hm: Tuple[int, int] = (5, 25),
    *,
    force: bool = False,
) -> Tuple[int, str]:
    """返回本次集中补读可用分钟上限与窗口说明。"""
    cur = _to_china_dt(now)
    t = cur.time()
    max_cap = max(0, int(max_session_minutes))
    if not force and dt_time(4, 45) <= t < dt_time(13, 0):
        return 0, "处于 AUTO-MAS 日常窗口(04:45~13:00)，跳过以免冲突"
    stop_time = dt_time(hard_stop_hm[0], hard_stop_hm[1])
    if dt_time(0, 0) <= t < stop_time:
        stop_dt = cur.replace(
            hour=hard_stop_hm[0], minute=hard_stop_hm[1], second=0, microsecond=0
        )
        left = int((stop_dt - cur).total_seconds() // 60) - _OVERNIGHT_BUFFER_MINUTES
        return min(max_cap, max(0, left)), "凌晨窗口"
    return max_cap, "非凌晨手动窗口"


def remaining_overnight_minutes(
    now: datetime,
    hard_stop_hm: Tuple[int, int] = (5, 25),
) -> Optional[int]:
    """仅在 00:00~hard_stop 凌晨窗口内返回距离硬停的剩余分钟。"""
    cur = _to_china_dt(now)
    stop_time = dt_time(hard_stop_hm[0], hard_stop_hm[1])
    if dt_time(0, 0) <= cur.time() < stop_time:
        stop_dt = cur.replace(
            hour=hard_stop_hm[0], minute=hard_stop_hm[1], second=0, microsecond=0
        )
        return max(0, int((stop_dt - cur).total_seconds() // 60))
    return None


def launch_mumu_instance(config: Any, log: Callable[[str], None]) -> None:
    """启动配置的 MuMu 实例并等待 ADB + MAA 截图就绪（复用非阻塞启动，防管道继承挂死）。"""
    from qqreader.maa.emulator import KIND_MUMU, Installation, launch_instance

    manager = Path(config.machine.emulator_path)
    idx = int(config.machine.emulator_vm_index)
    log(f"[burst] 启动 MuMu 实例 {idx}")
    install = Installation(
        kind=KIND_MUMU,
        root=manager.parent,
        adb_path=Path(config.machine.adb_path) if getattr(config.machine, "adb_path", "") else None,
        manager_path=manager,
    )
    if not launch_instance(install, idx):
        raise RuntimeError(f"MuMu 实例 {idx} 启动命令返回失败（kind={install.kind}, manager={manager}）")
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        ready, detail = ensure_maa_ready(
            config.machine.adb_path,
            config.machine.adb_address,
            package_name=config.machine.package_name,
            timeout=20.0,
        )
        log(f"[burst] ready={ready} detail={detail}")
        if ready:
            return
        time.sleep(3)
    raise RuntimeError(f"MuMu 实例 {idx} 在 90s 内未就绪")


def _default_reading_runner(config_path: str, minutes: int, book: str) -> int:
    from run_task import _run_reading_task

    return _run_reading_task(
        config_path,
        float(minutes),
        book,
        timeout_seconds=(minutes + 15.0) * 60.0,
    )


def run_burst_session(
    config: Any,
    config_path: str | Path,
    *,
    max_session_minutes: float = 210.0,
    wave_minutes: int = 75,
    hard_stop_hm: Tuple[int, int] = (5, 25),
    book: str = "宇智波",
    dry_run: bool = False,
    force: bool = False,
    sync_retries: int = 3,
    sync_wait_seconds: float = 20.0,
    now_fn: Callable[[], datetime] = lambda: datetime.now(CHINA_TIMEZONE),
    sleep: Callable[[float], None] = time.sleep,
    log: Optional[Callable[[str], None]] = None,
    game_checker: Callable[[str | Path, int], List[str]] = other_mumu_games_running,
    launcher: Callable[[Any, Callable[[str], None]], None] = launch_mumu_instance,
    client_factory: Optional[Callable[[], Any]] = None,
    read_runner: Optional[Callable[[int], int]] = None,
    shutdown_fn: Optional[Callable[[Any, Callable[[str], None]], bool]] = None,
) -> int:
    """执行一轮凌晨集中补读会话，返回进程退出码。"""
    now = _to_china_dt(now_fn())
    log_path = ROOT / "runtime" / "logs" / f"weekly_burst_{now.strftime('%Y%m%d')}.log"
    write_log = log or (lambda m: _default_log(m, log_path))

    record_dir = Path(config.machine.record_dir)
    record_dirs = (record_dir, FALLBACK_RECORD_DIR)
    screenshot_dir = Path(config.machine.screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    package = config.machine.package_name

    # 自然日锚点设在当日 06:00，确保 business_day(cal_anchor) == now.date()
    cal_anchor = datetime(now.year, now.month, now.day, 6, 0, tzinfo=CHINA_TIMEZONE)
    week_key = calendar_iso_week_key(now)
    today_daily_done = "DailyReadingFlow" in completed_today(record_dirs, at=cal_anchor)
    wk_claimed = weekly_completed(record_dirs, "WeeklyReadingFlow", at=cal_anchor)
    covered_path = weekly_burst_covered(record_dirs, at=now)
    session_cap, window_label = compute_session_cap(
        now, max_session_minutes, hard_stop_hm, force=force
    )

    if wk_claimed is not None:
        write_log(f"[burst] SKIPPED 本周 600 分钟已领奖：{wk_claimed}")
        return EXIT_SUCCESS
    if not force and covered_path is not None:
        write_log(f"[burst] SKIPPED 本周额外阅读额度已覆盖（{week_key}）：{covered_path}")
        return EXIT_SUCCESS

    running_games: List[str] = []
    if not dry_run:
        if session_cap < _MIN_SESSION_MINUTES:
            write_log(f"[burst] SKIPPED {window_label}（可用预算={session_cap}m）")
            return EXIT_SUCCESS
        running_games = game_checker(
            config.machine.emulator_path, int(config.machine.emulator_vm_index)
        )
        if running_games:
            write_log(f"[burst] SKIPPED 检测到游戏模拟器正在运行：{running_games}")
            return EXIT_SUCCESS
    else:
        running_games = game_checker(
            config.machine.emulator_path, int(config.machine.emulator_vm_index)
        )
        summary = {
            "dry_run": True,
            "now": now.isoformat(timespec="seconds"),
            "calendar_iso_week": week_key,
            "today_daily_done": today_daily_done,
            "weekly_claimed_path": wk_claimed,
            "weekly_burst_covered_path": covered_path,
            "window": window_label,
            "session_cap_minutes": session_cap,
            "wave_minutes": int(wave_minutes),
            "hard_stop": f"{hard_stop_hm[0]:02d}:{hard_stop_hm[1]:02d}",
            "running_game_vms": running_games,
            "force": force,
        }
        write_log("[burst] DRY_RUN " + json.dumps(summary, ensure_ascii=False))
        return EXIT_SUCCESS

    make_client = client_factory or (lambda: build_maa_client(config))
    run_read = read_runner or (lambda m: _default_reading_runner(str(config_path), m, book))
    do_shutdown = shutdown_fn or shutdown_emulator

    stamp = now.strftime("%Y%m%d_%H%M%S")
    captcha_hit = False
    emulator_launched = False
    active_client: Any = None
    budget_left = int(session_cap)
    total_dropped = 0
    total_planned = 0
    last_after: Optional[int] = None
    last_shot: Optional[Path] = None
    wave_idx = 0

    try:
        launcher(config, write_log)
        emulator_launched = True
        write_log(
            f"[burst] 开始集中补读：week={week_key} window={window_label} "
            f"cap={budget_left}m wave={wave_minutes}m daily_done={today_daily_done}"
        )
        while budget_left >= _MIN_WAVE_BUDGET:
            cur_now = _to_china_dt(now_fn())
            overnight_left = remaining_overnight_minutes(cur_now, hard_stop_hm)
            if overnight_left is not None and overnight_left < _MIN_REMAINING_BEFORE_HARD_STOP:
                write_log(
                    f"[burst] 临近硬停 {hard_stop_hm[0]:02d}:{hard_stop_hm[1]:02d}"
                    f"（剩 {overnight_left}m），提前收尾"
                )
                break

            wave_idx += 1
            active_client = make_client()
            active_client.connect()
            row, boxes = _locate_weekly_row(
                active_client, screenshot_dir, package=package, sleep=sleep
            )
            if not row.found:
                shot = _save_shot(
                    active_client, screenshot_dir / f"weekly_burst_{stamp}_w{wave_idx}_not_found.png"
                )
                write_log(f"[burst] FAILED 第 {wave_idx} 波未找到每周阅读600分钟行（shot={shot}）")
                return 2

            before_shot = _save_shot(
                active_client, screenshot_dir / f"weekly_burst_{stamp}_w{wave_idx}_before.png"
            )
            last_shot = before_shot or last_shot

            if row.claimed:
                ev = {
                    "verified": True,
                    "status": "ALREADY_CLAIMED",
                    "weekly_claimed": True,
                    "screenshot": str(before_shot or ""),
                }
                write_weekly_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                write_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                write_log("[burst] SUCCESS 本周 600 分钟已领奖")
                return EXIT_SUCCESS

            if row.claim_button is not None:
                ok, reason, after_shot = _claim_weekly_reward(
                    active_client, screenshot_dir, f"burst_{stamp}_w{wave_idx}",
                    row, boxes, package=package, sleep=sleep,
                )
                write_log(f"[burst] 领奖结果 ok={ok} reason={reason}")
                if ok:
                    ev = {
                        "verified": True,
                        "status": "CLAIMED",
                        "weekly_claimed": True,
                        "screenshot": str(after_shot or before_shot or ""),
                    }
                    write_weekly_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                    write_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                    return EXIT_SUCCESS
                return 2

            if row.remaining_minutes is None:
                write_log(f"[burst] FAILED 无法解析剩余分钟：{row.row_texts}")
                return 2

            before_remaining = row.remaining_minutes
            today_daily_done = "DailyReadingFlow" in completed_today(record_dirs, at=cal_anchor)
            needed = plan_weekly_burst_minutes(
                before_remaining,
                now.date(),
                today_daily_done=today_daily_done,
                max_session_minutes=budget_left,
            )
            if needed <= 0:
                write_log(
                    f"[burst] PACING_COVERED 当前剩 {before_remaining}m，剩余每日 35m 已可覆盖"
                )
                if now.date().weekday() < 6 and before_shot is not None:
                    ev = {
                        "verified": True,
                        "status": "PACING_COVERED",
                        "before_remaining": before_remaining,
                        "after_remaining": before_remaining,
                        "total_dropped": total_dropped,
                        "screenshot": str(before_shot),
                    }
                    write_weekly_burst_covered(record_dir, ev, at=now)
                    write_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                return EXIT_SUCCESS

            max_wave = int(wave_minutes)
            if overnight_left is not None:
                # 留 20m 给本波结束后的复核与关机
                max_wave = min(max_wave, max(_MIN_WAVE_BUDGET, overnight_left - _OVERNIGHT_BUFFER_MINUTES))
            wave_min = split_burst_waves(needed, max_wave_minutes=max_wave)[0]
            if overnight_left is not None and wave_min > max_wave:
                wave_min = max_wave

            write_log(
                f"[burst] 第 {wave_idx} 波开始：before={before_remaining}m "
                f"needed={needed}m wave={wave_min}m budget_left={budget_left}m"
            )
            active_client.close()
            active_client = None

            rc = run_read(wave_min)
            if rc in (EXIT_BLOCKED_BY_CAPTCHA, 23):
                raise RewardCaptchaBlocked(f"第 {wave_idx} 波自动阅读遇到验证码（rc={rc}）")
            if rc != 0:
                write_log(f"[burst] FAILED 第 {wave_idx} 波阅读子进程退出 rc={rc}")
                return rc or 2

            # 重新连接 MAA 客户端做进度同步复核
            active_client = make_client()
            active_client.connect()
            verified = False
            wave_after: Optional[int] = None
            wave_after_shot: Optional[Path] = None
            for attempt in range(int(sync_retries) + 1):
                cur_row, cur_boxes = _locate_weekly_row(
                    active_client, screenshot_dir, package=package, sleep=sleep
                )
                if cur_row.found and cur_row.claimed:
                    wave_after = 0
                    wave_after_shot = _save_shot(
                        active_client, screenshot_dir / f"weekly_burst_{stamp}_w{wave_idx}_after.png"
                    )
                    ev = {
                        "verified": True,
                        "status": "CLAIMED",
                        "weekly_claimed": True,
                        "screenshot": str(wave_after_shot or ""),
                    }
                    write_weekly_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                    write_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                    write_log(f"[burst] SUCCESS 第 {wave_idx} 波后已领奖")
                    return EXIT_SUCCESS
                if cur_row.found and cur_row.claim_button is not None:
                    ok, reason, after_shot = _claim_weekly_reward(
                        active_client, screenshot_dir, f"burst_{stamp}_w{wave_idx}",
                        cur_row, cur_boxes, package=package, sleep=sleep,
                    )
                    write_log(f"[burst] 第 {wave_idx} 波后达标领奖 ok={ok} reason={reason}")
                    if ok:
                        ev = {
                            "verified": True,
                            "status": "CLAIMED",
                            "weekly_claimed": True,
                            "screenshot": str(after_shot or ""),
                        }
                        write_weekly_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                        write_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
                        return EXIT_SUCCESS
                    return 2
                if cur_row.found and cur_row.remaining_minutes is not None:
                    wave_after = cur_row.remaining_minutes
                    if wave_after < before_remaining:
                        wave_after_shot = _save_shot(
                            active_client,
                            screenshot_dir / f"weekly_burst_{stamp}_w{wave_idx}_after.png",
                        )
                        verified = True
                        break
                if attempt < int(sync_retries):
                    write_log(
                        f"[burst] 第 {wave_idx} 波进度未同步（before={before_remaining}, "
                        f"after={wave_after}），等待 {sync_wait_seconds:g}s 刷新"
                    )
                    sleep(float(sync_wait_seconds))
                    active_client.click_key(4)
                    sleep(1.2)

            if not verified or wave_after is None:
                unv_shot = _save_shot(
                    active_client,
                    screenshot_dir / f"weekly_burst_{stamp}_w{wave_idx}_unverified.png",
                )
                write_log(
                    f"[burst] PROGRESS_UNVERIFIED 第 {wave_idx} 波补读 {wave_min}m 后未确认下降"
                    f"（before={before_remaining}, after={wave_after}, shot={unv_shot}）"
                )
                return 2

            dropped = before_remaining - wave_after
            total_dropped += dropped
            total_planned += wave_min
            budget_left -= wave_min
            last_after = wave_after
            last_shot = wave_after_shot or last_shot
            write_log(
                f"[burst] 第 {wave_idx} 波已实证：{before_remaining} → {wave_after}m"
                f"（减少 {dropped}m，累计 {total_dropped}m，剩余预算 {budget_left}m）"
            )
            active_client.close()
            active_client = None

            left_needed = plan_weekly_burst_minutes(
                wave_after,
                now.date(),
                today_daily_done=today_daily_done,
                max_session_minutes=max_session_minutes,
            )
            if left_needed <= 0:
                write_log(
                    f"[burst] COVERED 本周额外阅读额度已全部覆盖（剩 {wave_after}m 交给每日 35m 收口）"
                )
                if now.date().weekday() < 6 and last_shot is not None:
                    ev = {
                        "verified": True,
                        "status": "BURST_COVERED",
                        "planned_minutes": total_planned,
                        "after_remaining": wave_after,
                        "total_dropped": total_dropped,
                        "screenshot": str(last_shot),
                    }
                    write_weekly_burst_covered(record_dir, ev, at=now)
                break

        write_log(
            f"[burst] 会话完成：累计推进 {total_dropped}m，最后剩余 {last_after}m"
        )
        return EXIT_SUCCESS
    except RewardCaptchaBlocked as exc:
        captcha_hit = True
        write_log(f"[burst] BLOCKED_BY_CAPTCHA {exc}（保留模拟器现场，不关机）")
        return 23
    except Exception as exc:  # noqa: BLE001
        tb = traceback.format_exc()
        write_log(f"[burst] FAILED 未捕获异常: {type(exc).__name__}: {exc}")
        write_log(f"[burst] TRACEBACK\n{tb.rstrip()}")
        return 3
    finally:
        if active_client is not None:
            try:
                active_client.close()
            except Exception as exc:  # noqa: BLE001
                write_log(f"[burst] WARN client.close 失败: {exc}")
        if total_dropped > 0 and not captcha_hit and now.date().weekday() < 6 and last_shot is not None:
            ev = {
                "verified": True,
                "status": "BURST_PROGRESSED",
                "planned_minutes": total_planned,
                "after_remaining": last_after,
                "total_dropped": total_dropped,
                "screenshot": str(last_shot),
            }
            write_success(record_dir, "WeeklyReadingFlow", ev, at=cal_anchor)
            write_log(
                f"[burst] 已写入当日去重凭据（锚点 {cal_anchor.isoformat()}），白天 06:00 AUTO-MAS 将跳过补读"
            )
        if emulator_launched and not captcha_hit:
            ok = do_shutdown(config.machine, write_log)
            write_log(f"[burst] shutdown_ok={ok}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="凌晨集中补读每周 600 分钟额外阅读额度")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--max-session-minutes", type=float, default=210.0)
    parser.add_argument("--wave-minutes", type=int, default=75)
    parser.add_argument("--hard-stop", default="05:25")
    parser.add_argument("--book", default="宇智波")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    hard_stop_hm = parse_hard_stop(args.hard_stop)
    config = load_config(args.config)
    return run_burst_session(
        config,
        args.config,
        max_session_minutes=args.max_session_minutes,
        wave_minutes=args.wave_minutes,
        hard_stop_hm=hard_stop_hm,
        book=args.book,
        dry_run=args.dry_run,
        force=args.force,
    )


if __name__ == "__main__":
    raise SystemExit(main())
