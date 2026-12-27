"""每日任务：阅读→听书→游戏→奖励页广告→等级页广告→外部应用。
用法: python scripts/daily_all.py [--plan-only] [--force] [--skip-ad] [--game-minutes N]
运行前按北京时间04:00业务日读取成功记录, 已完成任务跳过; 短时试跑不抵扣正式任务。
日志: runtime/logs/daily_all_YYYYMMDD.log
任务链:
  1. DailyReadingFlow  (legacy DirectReadingFlow, 挂机阅读攒时长)
  2. DailyAudiobookFlow(legacy, 听书)
  3. DailyGameFlow     (新流程, 在线挂机)
  4. DailyAdFlow       (已验证专用脚本, 12/12广告与滑块处理)
  5. DailyLevelAdFlow  (等级页赠币、积分广告)
  6. DailyExternalAppFlow (大众点评、百度地图)
任一任务失败不阻断后续；但每项启动前都先做交接检查（QQR-53，与 GUI 相同）：
现场确认在书架才启动，无法确认则跳过该项，发现验证码则停止全部后续任务。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qqreader.gui.task_catalog import default_timeout_minutes
from qqreader.runner.exit_codes import EXIT_BLOCKED_BY_CAPTCHA, describe_exit_code
from qqreader.workflow import (
    DailyFlowRecorder,
    DailyFlowRun,
    FlowRunState,
    FlowStepSnapshot,
    apply_handoff,
    handoff_report_path,
    load_handoff_report,
)

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
RUN_TASK = ROOT / "scripts" / "run_task.py"
CONFIG = ROOT / "configs" / "qqreader.local.json"
LOGDIR = ROOT / "runtime" / "logs"


def inherit_scheduler_device():
    """Use the endpoint resolved for this run, including all child tasks."""
    endpoint = os.environ.get("ANDROID_SERIAL", "").strip()
    if endpoint:
        os.environ["QQREADER_ADB_ADDRESS"] = endpoint
        print(f"[设备] 使用调度器实际连接地址 {endpoint}", flush=True)


def bind_mumu_device(machine) -> str:
    """Give every child the verified port of this exact MuMu instance."""
    if not machine.emulator_path:
        return ""
    vm_config = (Path(machine.emulator_path).parent.parent / "vms" /
                 f"MuMuPlayer-12.0-{machine.emulator_vm_index}" / "configs" / "vm_config.json")
    try:
        data = json.loads(vm_config.read_text(encoding="utf-8"))
        port = int(data["vm"]["nat"]["port_forward"]["adb"]["host_port"])
        if not 0 < port <= 65535:
            return ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    address = f"127.0.0.1:{port}"
    from qqreader.maa.adb import run_adb
    run_adb(str(machine.adb_path), "connect", address)
    boot = run_adb(str(machine.adb_path), "-s", address, "shell", "getprop", "sys.boot_completed")
    if boot is None or boot.returncode != 0 or boot.stdout.strip() != "1":
        return ""
    os.environ["QQREADER_ADB_ADDRESS"] = address
    print(f"[设备绑定] MuMu实例{machine.emulator_vm_index}实际地址={address}，传递给全部子任务", flush=True)
    return address


def _find_nearby_claim(boxes, card_markers=("每日听书", "已听")):
    """返回与目标任务卡同一行的领取按钮 OCR 框；已在奖励页也可调用。"""
    cards = [item for item in boxes if any(marker in item[0] for marker in card_markers)]
    claims = [item for item in boxes if item[0].strip() in {"领取", "立即领取"}]
    for _card_text, card_box in cards:
        nearby = [item for item in claims if abs(item[1][1] - card_box[1]) < 150]
        if nearby:
            return nearby[0]
    return None


def _audiobook_reward_done(boxes) -> bool:
    cards = [item for item in boxes if "每日听书" in item[0] or "已听" in item[0]]
    done = [
        item
        for item in boxes
        if "已领20赠币" in item[0] or item[0].strip() == "明日再来"
    ]
    return any(abs(status[1][1] - card[1][1]) < 150 for card in cards for status in done)


def _find_audiobook_float_close(boxes):
    """在书架页定位听书悬浮条的关闭按钮。

    悬浮条位于左下角，OCR 通常只识别出 ``X``/``×``；限定位置可避免误点
    奖励页邀请区域中的同名字符。
    """
    candidates = [
        item
        for item in boxes
        if item[0].strip().lower() in {"x", "×"}
        and item[1][0] < 300
        and item[1][1] > 850
    ]
    return max(candidates, key=lambda item: item[1][0], default=None)


def _find_shelf_reward_entry(boxes):
    """定位书架顶部的阅读时长/赠币奖励入口，兼容动态金额文案。"""
    candidates = [
        item
        for item in boxes
        if item[1][1] < 350
        and "赠币" in item[0]
        and ("领" in item[0] or "兑" in item[0])
    ]
    return max(candidates, key=lambda item: item[1][0], default=None)


def task_timeout_minutes(task: str, extra: list[str] | None = None) -> float:
    """按任务类型与时长参数计算合适的单任务超时（分钟），避免短任务空等 40 分钟。"""
    args = list(extra or [])
    if task == "DailyGameFlow" and "--duration-minutes" in args:
        idx = args.index("--duration-minutes")
        if idx + 1 < len(args):
            try:
                return max(8.0, float(args[idx + 1]) + 14.0)
            except ValueError:
                pass
    if task in ("DailyReadingFlow", "DailyAudiobookFlow") and "--minutes" in args:
        idx = args.index("--minutes")
        if idx + 1 < len(args):
            try:
                buffer_min = 8.0 if task == "DailyReadingFlow" else 7.0
                return max(8.0, float(args[idx + 1]) + buffer_min)
            except ValueError:
                pass
    if task == "WeeklyReadingFlow" and "--max-daily-minutes" in args:
        idx = args.index("--max-daily-minutes")
        if idx + 1 < len(args):
            try:
                return max(15.0, float(args[idx + 1]) + 15.0)
            except ValueError:
                pass
    if task == "SundayLotteryFlow":
        return default_timeout_minutes(task, default=5.0)
    return default_timeout_minutes(task, default=30.0)


def run(task: str, extra: list[str], timeout_minutes: float | None = None) -> tuple[int, float]:
    stamp = datetime.now().strftime("%Y%m%d")
    # 每任务独立日志，避免并发/缓冲交错混串
    log = LOGDIR / f"daily_all_{stamp}_{task}.log"
    effective_timeout = (
        float(timeout_minutes)
        if timeout_minutes is not None
        else task_timeout_minutes(task, extra)
    )
    cmd = [PY, str(RUN_TASK), "--config", str(CONFIG), "--task", task,
           "--timeout-minutes", f"{effective_timeout:g}"] + extra
    t0 = time.time()
    print(f"[{datetime.now():%H:%M:%S}] ▶ {task}", flush=True)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n===== {task} start {datetime.now():%H:%M:%S} =====\n")
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT)
    dt = time.time() - t0
    ok = proc.returncode == 0
    print(f"[{datetime.now():%H:%M:%S}] {'✅' if ok else '❌'} {task} "
          f"({dt:.0f}s) exit={proc.returncode}（{describe_exit_code(proc.returncode)}）",
          flush=True)
    return proc.returncode, dt


def run_handoff(next_task: str, report_path: Path) -> int:
    """QQR-53：启动 ``next_task`` 前确认现场；返回交接检查退出码。"""
    stamp = datetime.now().strftime("%Y%m%d")
    log = LOGDIR / f"daily_all_{stamp}_HandoffCheck.log"
    cmd = [PY, str(RUN_TASK), "--config", str(CONFIG), "--task", "HandoffCheck",
           "--next-task", next_task, "--handoff-report", str(report_path)]
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n===== HandoffCheck → {next_task} {datetime.now():%H:%M:%S} =====\n")
        proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT)
    print(f"[{datetime.now():%H:%M:%S}] 交接检查 → {next_task} exit={proc.returncode}"
          f"（{describe_exit_code(proc.returncode)}）", flush=True)
    return proc.returncode


def claim_audiobook_reward(config_path: str | Path = CONFIG) -> bool:
    """确认暂停听书，再由公共导航进入奖励页定向领取。"""
    from qqreader.config import load_config
    from qqreader.maa.factory import build_maa_client
    from qqreader.tasks.audiobook_reward import claim_audiobook_rewards, pause_audiobook
    from qqreader.tasks.reading_reward import checked_reward_boxes

    config = load_config(config_path)
    client = build_maa_client(config)
    try:
        client.connect()
        checked_reward_boxes(client)
        if not pause_audiobook(client, config.machine):
            return False
        return claim_audiobook_rewards(
            client, Path(config.machine.screenshot_dir), package=config.machine.package_name,
        )
    finally:
        client.close()


def _main() -> int:
    global PY
    inherit_scheduler_device()
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-reading", action="store_true")
    ap.add_argument("--skip-audiobook", action="store_true")
    ap.add_argument("--skip-game", action="store_true")
    ap.add_argument("--skip-ad", action="store_true")
    ap.add_argument("--skip-level-ad", action="store_true")
    ap.add_argument("--skip-external-app", action="store_true")
    ap.add_argument("--skip-sunday-lottery", action="store_true")
    ap.add_argument("--skip-weekly-reading", action="store_true")
    ap.add_argument("--force", action="store_true", help="忽略当日成功记录, 强制重跑所选任务")
    ap.add_argument("--plan-only", action="store_true", help="仅显示当日剩余任务, 不操作设备")
    ap.add_argument("--game-minutes", type=int, default=22,
                    help="游戏挂机时长（22 分钟含结算缓冲，服务器按 20 分钟档计）")
    args = ap.parse_args()

    plan: list[tuple[str, list[str]]] = []
    if not args.skip_reading:
        plan.append(("DailyReadingFlow", ["--minutes", "35"]))
    if not args.skip_audiobook:
        plan.append(("DailyAudiobookFlow", ["--minutes", "35"]))
    if not args.skip_game:
        plan.append(("DailyGameFlow",
                     ["--duration-minutes", str(args.game_minutes)]))
    if not args.skip_ad:
        plan.append(("DailyAdFlow", []))
    if not args.skip_level_ad:
        plan.append(("DailyLevelAdFlow", []))
    if not args.skip_external_app:
        plan.append(("DailyExternalAppFlow", []))
    if not args.skip_sunday_lottery:
        from qqreader.tasks.sunday_lottery import is_sunday_business_day

        if args.force or is_sunday_business_day():
            plan.append(("SundayLotteryFlow", ["--force"] if args.force else []))
    if not args.skip_weekly_reading:
        plan.append(("WeeklyReadingFlow", []))

    from qqreader.config import load_config
    from qqreader.daily_plan import completed_today
    config = load_config(CONFIG)
    if not args.plan_only and config.machine.emulator_path:
        if not bind_mumu_device(config.machine):
            print('[设备错误] 无法验证当前 MuMu 实例端口, 停止本轮以避免继续使用旧地址', flush=True)
            return 12
        config = load_config(CONFIG)
    # GameFlow may invoke this lightweight planner with an embedded Python.
    # Actual tasks need the configured runtime (OpenCV, tkinter, captcha tools).
    if config.machine.python_executable:
        PY = str(config.machine.python_executable)
    done = {} if args.force else completed_today((config.machine.record_dir, ROOT / "runtime" / "records"))
    for task, _extra in plan:
        if task in done:
            print(f"[动态计划] {task} 今日已完成, 跳过；证据={done[task]}", flush=True)
    plan = [(task, extra) for task, extra in plan if task not in done]
    print("[动态计划] 待运行：" + (" → ".join(task for task, _ in plan) or "无"), flush=True)
    if args.plan_only:
        return 0

    if not plan:
        print("没有需要执行的任务。")
        return 0

    snapshots = tuple(
        FlowStepSnapshot.create(
            step_id=f"{index:02d}-{task}",
            task_key=task,
            display_name=task,
            settings={
                item[2:]: extra[position + 1]
                for position, item in enumerate(extra)
                if item.startswith("--") and position + 1 < len(extra)
            },
        )
        for index, (task, extra) in enumerate(plan, start=1)
    )
    flow = DailyFlowRun.start(snapshots, config_path=str(CONFIG.resolve()))
    record_dir = ROOT / "runtime" / "records"
    recorder = DailyFlowRecorder(record_dir)
    record_path = recorder.save(flow)
    print(
        f"[流水线] run={flow.run_id} 业务日={flow.business_day} "
        f"记录={record_path}",
        flush=True,
    )

    results: list[tuple[str, int, float]] = []
    try:
        for index, (task, extra) in enumerate(plan):
            if index > 0:
                time.sleep(5)  # 当前任务完整结束后才进入下一项
                report_path = handoff_report_path(record_dir, flow)
                handoff_code = run_handoff(task, report_path)
                started = apply_handoff(flow, handoff_code, load_handoff_report(report_path))
                recorder.save(flow)
                if started is None:
                    if flow.state is FlowRunState.BLOCKED_BY_CAPTCHA:
                        print("[流水线] 交接检查发现验证码，后续任务全部停止，等待人工。", flush=True)
                        break
                    print(f"[流水线] 跳过 {task}：现场无法确认", flush=True)
                    continue
            code, dt = run(task, extra)
            results.append((task, code, dt))
            flow.complete_current(code)
            recorder.save(flow)
            if flow.state is FlowRunState.BLOCKED_BY_CAPTCHA:
                print(f"[流水线] {task} 被验证码阻塞，后续任务全部停止，等待人工。", flush=True)
                break
    except KeyboardInterrupt:
        if flow.state is FlowRunState.RUNNING:
            flow.stop_by_user(reason="命令行用户中断流水线")
            recorder.save(flow)
        print("\n[流水线] 已停止；当前任务取消，后续任务跳过。", flush=True)
        return 130

    from qqreader.daily_plan import reconcile_run
    reconcile_run(flow, (config.machine.record_dir, ROOT / "runtime" / "records"))
    recorder.save(flow)
    for warning in flow.assessment.get("warnings", []):
        print(f"[warning] {warning}", flush=True)
    print("\n===== 汇总 =====")
    duration_by_task = {task: dt for task, _code, dt in results}
    for step in flow.steps:
        duration = duration_by_task.get(step.snapshot.task_key, 0.0)
        print(f"{step.state.value:<10} {step.snapshot.task_key} ({duration:.0f}s)")
    print(f"流水线状态：{flow.state.value}")
    print(f"流水线记录：{record_path}")
    if flow.state is FlowRunState.BLOCKED_BY_CAPTCHA:
        return EXIT_BLOCKED_BY_CAPTCHA
    return 0 if flow.state is FlowRunState.SUCCEEDED else 1


def main() -> int:
    # Read-only planning must never shut down a device.
    if "--plan-only" in sys.argv[1:] or "--help" in sys.argv[1:] or "-h" in sys.argv[1:]:
        return _main()
    from qqreader.config import load_config
    from qqreader.emulator_cleanup import shutdown_emulator
    machine = load_config(CONFIG).machine
    code: int | None = None
    try:
        code = _main()
        return code
    finally:
        if code == EXIT_BLOCKED_BY_CAPTCHA:
            print("[验证码] 保留模拟器与验证码现场，需人工处理；不执行退出清理。", flush=True)
        else:
            shutdown_emulator(machine)


if __name__ == "__main__":
    raise SystemExit(main())
