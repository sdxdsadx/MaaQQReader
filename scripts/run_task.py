"""通用单任务运行器：支持新流程任务与旧 GUI 迁移任务。

GUI 串行执行每个任务时调用本脚本；也可以单独命令行使用。
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

_ROOT = Path(__file__).resolve().parents[1]
_FALLBACK_RECORD_DIR: Optional[Path] = None


def _fallback_record_dir() -> Path:
    return _FALLBACK_RECORD_DIR if _FALLBACK_RECORD_DIR is not None else (_ROOT / "runtime" / "records")
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

for _stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(_stream, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")

from qqreader.config import load_config
from qqreader.captcha.guard import ManualCaptchaGuard
from qqreader.errors import ContractViolation
from qqreader.maa.catalog import FeatureCatalog
from qqreader.maa.device import MaaDeviceController
from qqreader.maa.factory import build_maa_client
from qqreader.maa.locator import MaaFeatureLocator
from qqreader.maa.observer import MaaPageObserver
from qqreader.maa.probes import DeviceProbe, SubprocessShellRunner
from qqreader.page.feature_keys import DEFAULT_FEATURE_KEYS
from qqreader.page.profiles import build_default_state_definitions
from qqreader.page.recognizer import PageStateRecognizer
from qqreader.recovery.policy import EscalationPolicy
from qqreader.runner.recording import FileRunRecorder, RecordingConfig
from qqreader.gui.task_catalog import default_timeout_minutes
from qqreader.runner.exit_codes import (
    EXIT_BLOCKED_BY_CAPTCHA,
    EXIT_DEVICE_ERROR,
    EXIT_HANDOFF_UNSAFE,
    EXIT_SUCCESS,
    EXIT_TIMEOUT,
    exit_code_for_outcome,
)
from qqreader.runner.handoff import HandoffVerdict, check_handoff
from qqreader.reward.coins_check import (
    DAILY_COINS_SUCCESS_THRESHOLD,
    DailyCoinsVerdict,
    check_daily_coins,
)
from qqreader.runner.retry import BackoffPolicy, RetryExhaustedError, run_with_retry
from qqreader.runner.runner import RunnerConfig, TaskRunner
from qqreader.runtime.clock import RealClock
from qqreader.tasks.ad import AD_TASK_NAME, build_ad_definition
from qqreader.tasks.game import GAME_TASK_NAME, build_game_definition
from qqreader.tasks.reading_reward import RewardCaptchaBlocked, claim_reading_rewards

import logging

from qqreader.contract.outcome import TaskOutcome
from qqreader.maa.adb import run_adb
from qqreader.maa.client import MaaClientError
from qqreader.runner.gui_observability import (
    DeviceScreencapGuard,
    setup_task_file_logging,
    write_failure_record,
)

_LOG = logging.getLogger("qqreader.task")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

SYSTEM_TASKS = ("LaunchQQReader", "SmokeTest")
#: QQR-53：串行调度在两项任务之间调用，确认现场可交接后才启动下一项。
HANDOFF_TASK = "HandoffCheck"
#: 每日终局「今日已获赠币 > 150」实机确认任务。
DAILY_COINS_CHECK_TASK = "DailyCoinsCheck"
NEW_FLOW_TASKS = (GAME_TASK_NAME, AD_TASK_NAME)
LEGACY_NOT_IMPLEMENTED = (
    "DailyReadingFlow",
    "DailyAudiobookFlow",
    "DailyExternalAppFlow",
    "DailyLevelAdFlow",
)
TASK_NAMES = (
    NEW_FLOW_TASKS
    + SYSTEM_TASKS
    + LEGACY_NOT_IMPLEMENTED
    + (
        "ClaimOneReward",
        "ClaimAudiobookReward",
        "SundayLotteryFlow",
        "WeeklyReadingFlow",
        HANDOFF_TASK,
        DAILY_COINS_CHECK_TASK,
    )
)

LEGACY_ENTRY = {
    "DailyReadingFlow": "DirectReadingFlow",
    "DailyAudiobookFlow": "DailyAudiobookFlow",
    "DailyExternalAppFlow": "DailyExternalAppFlow",
    "DailyLevelAdFlow": "DailyLevelAdFlow",
    "ClaimOneReward": "ClaimOneReward",
}
LEGACY_TIMING_NODE = {
    "DailyReadingFlow": "ReadingWaitOneMinute",
    "DailyAudiobookFlow": "AudiobookWaitOneMinute",
}

# issue #13：旧 run_maa_ad.py 打出最终结果 JSON 行后可能因 MAA 静态库
# 析构挂死而不退出（实测 4000 后挂 25 分钟）。检测到最终 JSON 后最多再
# 给这个宽限期，超时按 JSON 结果返回。
LEGACY_FINAL_EXIT_GRACE_SECONDS = 30.0
#: 当前任务独立超时（秒），由 ``_main`` 通过上下文传递，不改变旧 helper 位置参数签名。
_ACTIVE_TIMEOUT_SECONDS: Optional[float] = None


@contextmanager
def _task_timeout_scope(timeout_seconds: Optional[float]):
    global _ACTIVE_TIMEOUT_SECONDS
    previous = _ACTIVE_TIMEOUT_SECONDS
    _ACTIVE_TIMEOUT_SECONDS = timeout_seconds
    try:
        yield
    finally:
        _ACTIVE_TIMEOUT_SECONDS = previous


def _kill_process_tree(process: subprocess.Popen) -> None:
    """只终止指定子进程及其派生进程树，禁止按映像名通杀。"""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=15,
                creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"[timeout] taskkill 终止进程树失败: {exc}", flush=True)
    else:
        try:
            process.terminate()
            process.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
            except OSError:
                pass
    try:
        process.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def _resolve_timeout_minutes(args: argparse.Namespace, config: Any) -> float:
    """解析生效超时（分钟）：命令行显式参数 > 配置文件 tasks.<task> > 任务目录默认值。"""
    explicit = getattr(args, "timeout_minutes", None)
    if explicit is not None:
        return float(explicit)
    tasks = getattr(config, "tasks", None)
    if isinstance(tasks, dict):
        task_cfg = tasks.get(args.task)
        seconds = getattr(task_cfg, "timeout_seconds", None)
        if seconds is not None and float(seconds) > 0:
            return float(seconds) / 60.0
    return default_timeout_minutes(args.task, default=30.0)

#: 听书：GUI 选的封面在运行期间复制到 ``<resource>/image/`` 下这个文件名；
#: Maa 的 TemplateMatch 模板路径相对 image 目录，运行结束后删除。
AUDIOBOOK_COVER_TEMPLATE = "gui_audiobook_cover.png"
AUDIOBOOK_COVER_NODE = "AudiobookFindCover"
AUDIOBOOK_COVER_THRESHOLD = 0.8
AUDIOBOOK_FIRST_BOOK_NODE = "AudiobookOpenFirstShelfBook"
AUDIOBOOK_SCROLL_SHELF_NODE = "AudiobookScrollShelf"


@dataclass(frozen=True)
class BookSelection:
    """GUI 选择的书目：书名关键词、封面模板，以及找不到时是否打开书架第一本。"""

    title: str = ""
    cover_image: str = ""
    first_book_fallback: bool = True

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> "BookSelection":
        return cls(
            title=(getattr(args, "book_title", "") or "").strip(),
            cover_image=(getattr(args, "cover_image", "") or "").strip(),
            first_book_fallback=not getattr(args, "no_first_book_fallback", False),
        )


def _parse_final_result_line(line: str) -> Optional[Dict[str, Any]]:
    """解析 run_maa_ad 的最终结果 JSON 行（形如 {"success": ..., "status": ...}）。"""
    stripped = line.strip()
    if not stripped.startswith("{") or not stripped.endswith("}"):
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(data, dict) or "success" not in data:
        return None
    return data


def _find_legacy_runner(repo_root: Path) -> Optional[Path]:
    portable = repo_root / "scripts" / "run_maa_ad.py"
    if portable.is_file():
        return portable
    for candidate in sorted(repo_root.glob("_backup_old_project_*/tools/run_maa_ad.py")):
        if candidate.is_file():
            return candidate
    return None


def _insert_before(items: list[str], value: str, before: str) -> None:
    if value in items:
        return
    try:
        index = items.index(before)
    except ValueError:
        items.append(value)
    else:
        items.insert(index, value)


def _apply_level_ad_runtime_overrides(data: Dict[str, Any]) -> None:
    """注入等级页广告的实机恢复规则。

    ``dev/resource`` 是本机生成目录，不能作为修复来源提交。因此在每次旧流程
    启动前临时覆盖，任务结束后仍由 ``_run_legacy_task`` 恢复原文件。
    """
    # 10-28 真机：OCR 底部「我的」框 y=1255，随机中心 y=1271 落到
    # Android 导航边缘，点击返回 true 但仍在书架。点同一 tab 的图标区域，
    # 并在页面未变化时重新识别后重试。
    my_tab = data.get("LevelClickMyTab")
    if isinstance(my_tab, dict):
        my_tab.update({
            "target": [630, 1218],
            "next": ["LevelPageReady", "LevelMyPageReady", "LevelClickMyTabAgain"],
        })
        data["LevelClickMyTabAgain"] = {
            **my_tab, "max_hit": 3,
            "focus": "点击我的后仍未进入个人页，重新定位并重试",
        }
    for name in ("LevelClickCoinAd", "LevelClickPointsAd"):
        node = data.get(name)
        if isinstance(node, dict) and isinstance(node.get("next"), list):
            _insert_before(node["next"], "AdStaticDownloadPage", "AdScrollDownRepeat")

    reward_issued = data.get("AdRewardIssued")
    if isinstance(reward_issued, dict) and isinstance(reward_issued.get("next"), list):
        if "AdReturnedAfterClose" not in reward_issued["next"]:
            reward_issued["next"].insert(0, "AdReturnedAfterClose")

    level_ready = data.get("LevelPageReady")
    if isinstance(level_ready, dict):
        level_ready["next"] = ["LevelTopReady", "LevelScrollToTop"]

    # 两类广告的落地页包含相同等级文案，不能靠 OCR 候选顺序猜来源。
    # 入口已有 LevelAfterAd 动态锚点；恢复引用该锚点，不硬编码赠币分支。
    coin_return = data.get("LevelAfterCoinAd")
    if isinstance(coin_return, dict):
        coin_return["expected"] = "看小视频.*积分|^当前等级$|^等级福利$"
        if isinstance(coin_return.get("next"), list):
            coin_return["next"] = [*LEVEL_CAPTCHA_NODES,
                                   *(n for n in coin_return["next"] if n not in LEVEL_CAPTCHA_NODES)]
    stable = data.get("AdReturnStable")
    # 新版等级页返回顶部仅显示「当前等级 / 等级福利」，没有旧标题。
    # 返回确认与任务完成分开：这些标记只恢复原广告来源的后续核对。
    for name in ("AdReturnedAfterClose", "AdReturnStable"):
        returned = data.get(name)
        if isinstance(returned, dict) and isinstance(returned.get("expected"), str):
            for marker in ("^当前等级$", "^等级福利$"):
                if marker not in returned["expected"].split("|"):
                    returned["expected"] += "|" + marker
    if isinstance(stable, dict) and isinstance(stable.get("next"), list):
        stable["next"] = [*LEVEL_CAPTCHA_NODES,
                          {"name": "LevelAfterAd", "anchor": True}]
    points_return = data.get("LevelAfterPointsAd")
    if isinstance(points_return, dict):
        # 返回等级页仅证明广告关闭，仍须看见积分任务行的“今日已完成”。
        # 2026-09-24 实测：积分广告可能是需跳第三方的浏览型广告，流程会
        # 「跳过」放弃奖励后返回，积分行仍是「看小视频」。此时换一条广告
        # 重试（LevelClickPointsAdAgain 最多 2 次），而不是直接判失败。
        points_return["next"] = [
            *LEVEL_CAPTCHA_NODES,
            "LevelPointsSectionFound", "LevelClickPointsAdAgain", "LevelVerifyPointsScroll",
        ]
    data["LevelVerifyPointsScroll"] = {
        "action": "Swipe",
        "begin": [360, 1080],
        "end": [360, 400],
        "duration": 500,
        "post_delay": 700,
        "max_hit": 5,
        "next": [
            *LEVEL_CAPTCHA_NODES,
            "LevelPointsSectionFound", "LevelClickPointsAdAgain", "LevelVerifyPointsScroll",
        ],
    }

    points_done = data.get("LevelPointsSectionFound")
    if isinstance(points_done, dict):
        # 不能只凭左侧“看小视频，+5积分”标题判完成：未执行时该标题
        # 同样存在。等级页回到固定区域后，只接受该任务行右侧的
        # “今日已完成”作为业务证据。
        points_done.update({
            "recognition": "OCR",
            "expected": "^今日已完成$",
            "roi": [520, 500, 180, 300],
            "focus": "等级页积分广告已显示今日完成，流程结束",
        })

    _apply_level_entry_popup_overrides(data)
    _apply_level_ad_launch_retry_overrides(data)

    data["LevelTopReady"] = {
        "recognition": "OCR",
        "expected": "听书券|卡牌券|主页背景",
        "focus": "等级页已回到顶部，从固定起点查找赠币和积分广告",
        "next": [
            "LevelClickCoinAd",
            "LevelCoinSectionFound",
            "LevelClickPointsAd",
            "LevelPointsSectionFound",
            "LevelScrollToCoinAd",
        ],
    }
    data["LevelScrollToTop"] = {
        "action": "Swipe",
        "begin": [360, 420],
        "end": [360, 1120],
        "duration": 500,
        "post_delay": 700,
        "max_hit": 8,
        "next": ["LevelTopReady", "LevelScrollToTop"],
    }
    data["AdStaticDownloadPage"] = {
        "recognition": "OCR",
        "expected": "^下载$",
        "focus": "识别到无倒计时文案的下载型广告，完整等待35秒后关闭",
        "next": ["AdStaticDownloadWait"],
    }
    data["AdStaticDownloadWait"] = {
        "action": "DoNothing",
        "post_delay": 35000,
        "next": ["AdStaticDownloadClose"],
    }
    data["AdStaticDownloadClose"] = {
        "recognition": "OCR",
        "expected": "^(X|x|×|✕|✖|关闭|退出)$",
        "roi": [0, 0, 180, 180],
        "action": "Click",
        "post_delay": 1800,
        "focus": "下载型广告已观看35秒并关闭",
        "next": [
            "AdCouponPopup",
            "AdClickIKnow",
            "AdCaptchaDetected",
            "AdReturnedAfterClose",
            "AdCloseByBackKey",
        ],
    }
    # 必须最后执行：上面会整体重建 AdStaticDownloadClose 等节点。
    _apply_level_ad_retention_overrides(data)
    _apply_level_ad_page_recovery_overrides(data)
    _apply_level_home_recovery_overrides(data)
    _apply_level_promo_recovery_overrides(data)
    # 浏览加速等待必须排在上面所有 next 重写之后，否则会被覆盖掉。
    _apply_level_accelerate_wait_overrides(data)
    _apply_level_browse_accelerate_overrides(data)
    # 最后执行：弹窗节点要插到上面生成的全部广告 next 列表里。
    _apply_level_no_video_overrides(data)


def _apply_level_promo_recovery_overrides(data: Dict[str, Any]) -> None:
    """只关闭已确认的月票活动遮罩，不把基因图标的 X 当关闭按钮。"""
    if not isinstance(data.get("LevelMyPageReady"), dict):
        return
    data["LevelPromoVisible"] = {
        "recognition": "OCR", "expected": "^(双倍月票开启|秋日豪礼开抢)$",
        "action": "DoNothing", "max_hit": 3,
        "focus": "确认月票活动遮罩后再找关闭按钮",
        "next": [*LEVEL_CAPTCHA_NODES, "LevelPromoClose"],
    }
    data["LevelPromoClose"] = {
        "recognition": "OCR", "expected": "^[Xx×]$",
        "roi": [300, 870, 120, 170], "action": "Click",
        "post_delay": 1200, "max_hit": 3,
        "focus": "关闭已确认的月票活动遮罩底部 X",
        "next": [*LEVEL_CAPTCHA_NODES, "LevelPageReady", "LevelMyPageReady"],
    }
    for name in ("DailyLevelAdFlow", "LevelMyPageReady", "LevelClickLevelIcon",
                 "LevelClickLevelIconAgain", "LevelAdMyPageReturn", "LevelAdReenterFromMy"):
        node = data.get(name)
        if isinstance(node, dict) and isinstance(node.get("next"), list):
            node["next"] = [*LEVEL_CAPTCHA_NODES, "LevelPromoVisible",
                            *(n for n in node["next"] if n not in
                              (*LEVEL_CAPTCHA_NODES, "LevelPromoVisible"))]


def _apply_level_home_recovery_overrides(data: Dict[str, Any]) -> None:
    """升级提示遮挡我的入口时先取消；点击未转场只做有界重试。"""
    tab = data.get("LevelClickMyTab")
    if not isinstance(tab, dict):
        return
    retry_next = [*LEVEL_CAPTCHA_NODES, "LevelUpgradeVisible", "LevelPageReady", "LevelMyPageReady",
                  "LevelClickMyTabAgain"]
    data["LevelUpgradeVisible"] = {
        "recognition": "OCR", "expected": "安装新版本|已下载新版本|是否安装",
        "action": "DoNothing", "max_hit": 2,
        "focus": "先确认升级弹窗，不点背景我的入口",
        "next": [*LEVEL_CAPTCHA_NODES, "LevelUpgradeCancel"],
    }
    data["LevelUpgradeCancel"] = {
        "recognition": "OCR", "expected": "^取消$",
        "roi": [360, 1200, 360, 80], "action": "Click",
        "post_delay": 1200, "max_hit": 2,
        "focus": "取消已确认的升级弹窗",
        "next": [*LEVEL_CAPTCHA_NODES, "LevelMyPageReady", "LevelClickMyTab"],
    }
    again = {k: v for k, v in tab.items() if k != "next"}
    again.update({"max_hit": 3, "next": list(retry_next),
                  "focus": "我的入口未转场，重拍后重新点击"})
    data["LevelClickMyTabAgain"] = again
    tab["next"] = list(retry_next)
    for name in ("DailyLevelAdFlow", "LevelBackUntilHome"):
        node = data.get(name)
        if isinstance(node, dict) and isinstance(node.get("next"), list):
            node["next"] = [*LEVEL_CAPTCHA_NODES, "LevelUpgradeVisible",
                            *(n for n in node["next"] if n not in
                              (*LEVEL_CAPTCHA_NODES, "LevelUpgradeVisible"))]


def _apply_level_ad_page_recovery_overrides(data: Dict[str, Any]) -> None:
    """广告加载未知时等待；落回“我的”页时重进等级，不再空滑 240 次。"""
    scroll = data.get("AdScrollDownRepeat")
    if not isinstance(scroll, dict) or not isinstance(scroll.get("next"), list):
        return
    # 原节点为 DirectHit，连只有状态栏的加载帧和“我的”页也会执行滑动。
    scroll.update({
        "recognition": "OCR",
        "expected": "广告|直播中|进入直播间|上滑浏览|上滑或点击|跳转.*(?:详情页|第三方)|观看\\d+秒",
    })
    data["LevelAdMyPageReturn"] = {
        "recognition": "OCR",
        "expected": "^(阅读故事|浏览历史|帮助与反馈)$",
        "action": "DoNothing",
        "max_hit": 3,
        "focus": "确认广告已落回我的页，重新进入等级页",
        "next": [*LEVEL_CAPTCHA_NODES, "LevelAdReenterFromMy"],
    }
    data["LevelAdReenterFromMy"] = {
        "recognition": "OCR",
        "expected": "^等级$",
        "action": "Click",
        "post_delay": 2500,
        "max_hit": 3,
        "focus": "点击当前截图中的等级入口并重新确认等级页",
        "next": [*LEVEL_CAPTCHA_NODES, "LevelPageReady", "LevelAdMyPageReturn"],
    }
    data["LevelAdUnknownWait"] = {
        "action": "DoNothing",
        "post_delay": 1000,
        "max_hit": 20,
        "focus": "未确认广告或落地页，等待重拍，不点击不滑动",
        "next": list(scroll["next"]),
    }
    # 仅补在原来无条件滑动的分支处，恢复前优先检查已有验证码节点。
    for node in data.values():
        if not isinstance(node, dict) or not isinstance(node.get("next"), list):
            continue
        nexts = node["next"]
        if "AdScrollDownRepeat" in nexts:
            nexts[:] = [*LEVEL_CAPTCHA_NODES,
                        *(name for name in nexts if name not in LEVEL_CAPTCHA_NODES)]
            _insert_before(nexts, "LevelAdMyPageReturn", "AdScrollDownRepeat")
            # 已返回的已知页面必须先于 DirectHit 等待；否则后面的返回
            # 候选永久无法判断，等待预算耗尽才暴露原本已成功的转场。
            if "AdReturnedAfterClose" in nexts:
                nexts.remove("AdReturnedAfterClose")
            nexts.insert(nexts.index("AdScrollDownRepeat"), "AdReturnedAfterClose")
            if "LevelAdUnknownWait" not in nexts:
                nexts.insert(nexts.index("AdScrollDownRepeat") + 1, "LevelAdUnknownWait")


LEVEL_POPUP_CLOSE_NODES = ("LevelTeenModeDismiss",)


def _apply_level_entry_popup_overrides(data: Dict[str, Any]) -> None:
    """点击「等级」后没进入等级页时，关掉青少年模式提示并重新点击。

    2026-09-23 20:30 实测：点「等级」时青少年模式提示正在弹出/收起，点击被
    吞掉，页面停在「我的」；原 LevelClickLevelIcon 的 next 只有
    LevelPageReady，20 秒后整条等级广告流程超时失败。
    注意：「我的」页「基因」图标会被 OCR 成孤立的 “X”，因此绝不能按
    OCR “X” 去点关闭（2026-09-24 验证时误入「我的阅读基因」页）。
    """
    retry_next = ["LevelPageReady", *LEVEL_POPUP_CLOSE_NODES, "LevelClickLevelIconAgain"]
    data.pop("LevelMyPopupClose", None)
    data["LevelTeenModeDismiss"] = {
        "recognition": "OCR",
        "expected": "^(我知道了|知道了)$",
        "action": "Click",
        "post_delay": 1200,
        "max_hit": 3,
        "focus": "关闭青少年模式提示",
        "next": list(retry_next),
    }
    data["LevelClickLevelIconAgain"] = {
        "recognition": "OCR",
        "expected": "^等级$",
        "roi": [0, 560, 720, 240],
        "action": "Click",
        "post_delay": 3000,
        "max_hit": 3,
        "focus": "上次点击「等级」未进入等级页，重新点击",
        "next": list(retry_next),
    }
    icon = data.get("LevelClickLevelIcon")
    if isinstance(icon, dict):
        icon["next"] = list(retry_next)
    my_ready = data.get("LevelMyPageReady")
    if isinstance(my_ready, dict) and isinstance(my_ready.get("next"), list):
        my_ready["next"] = [n for n in my_ready["next"] if n != "LevelMyPopupClose"]
        for name in reversed(LEVEL_POPUP_CLOSE_NODES):
            if name not in my_ready["next"]:
                my_ready["next"].insert(0, name)


def _apply_level_ad_launch_retry_overrides(data: Dict[str, Any]) -> None:
    """点击等级页广告入口后广告没拉起来时，等待并重试，而不是去滑等级页。

    2026-09-23 18:16 实测：点「看小视频」3.5 秒后仍停在等级页，链路落到
    AdScrollDownRepeat 把等级页本身下滑，再被 AdReturnedAfterClose 当成
    “广告已关闭”，最终积分行没有“今日已完成”而失败。
    """
    for click_name, wait_name, again_name in (
        ("LevelClickPointsAd", "LevelPointsAdNotStarted", "LevelClickPointsAdAgain"),
        ("LevelClickCoinAd", "LevelCoinAdNotStarted", "LevelClickCoinAdAgain"),
    ):
        click = data.get(click_name)
        if not isinstance(click, dict) or not isinstance(click.get("next"), list):
            continue
        base_next = [n for n in click["next"] if n not in (
            wait_name, again_name, "LevelAdMyPageReturn", "LevelAdUnknownWait",
        )]
        _insert_before(base_next, wait_name, "AdScrollDownRepeat")
        click["next"] = base_next
        wait_next = [n for n in base_next if n != wait_name]
        _insert_before(wait_next, again_name, "AdScrollDownRepeat")
        _insert_before(wait_next, wait_name, "AdScrollDownRepeat")
        data[wait_name] = {
            "recognition": "OCR",
            "expected": "完成任务积分自动下发|用户等级|提升等级",
            "action": "DoNothing",
            "post_delay": 3000,
            "max_hit": 4,
            "focus": "广告入口已点击但仍停在等级页，等待广告拉起",
            "next": wait_next,
        }
        again = {k: v for k, v in click.items() if k != "next"}
        again.update({
            "max_hit": 2,
            "focus": "广告未拉起，重新点击等级页广告入口",
            "next": list(base_next),
        })
        data[again_name] = again


#: 挽留弹窗要先于倒计时处理：弹窗背后的倒计时文字（「首观看16秒」）仍可见。
LEVEL_RETENTION_NODES = ("LevelAdRetentionContinue", "LevelAdRetentionGiveUp")
#: 关闭 / 返回后可能落到挽留弹窗的节点；原 next 没有弹窗分支，只会连按返回。
LEVEL_RETENTION_ENTRY_NODES = (
    "AdBrowseOfferModal",
    "AdCloseByBackKey",
    "AdBackUntilRewardOrShelf",
    "AdStaticDownloadClose",
    "AdCloseAfterNormalCountdown",
    "AdCountdown",
    "AdScrollDownRepeat",
    "AdSkipBrowseOffer",
)
LEVEL_CAPTCHA_NODES = ("AdSlideCaptchaDetected", "AdCaptchaDetected")


def _apply_level_ad_retention_overrides(data: Dict[str, Any]) -> None:
    """QQR-54：等级页广告的倒计时识别与「继续观看 / 放弃奖励」挽留弹窗。

    2026-09-27 ``daily_20260927_114947_a58b6564`` 实测：赠币广告左上角倒计时 OCR
    只有「观看20秒」「前观看17秒」（截断，没有「可获得奖励」），``AdCountdown``
    识别不到，链路落到 ``AdBrowseOfferModal`` 在倒计时中点左上角 × 提前关闭，
    触发挽留弹窗「观看视频30秒，才能获得奖励 / 继续观看 / 放弃奖励」；之后
    ``AdCloseByBackKey`` / ``AdBackUntilRewardOrShelf`` 没有弹窗分支，返回键对
    弹窗无效，8 次后任务失败并把弹窗留给下一项。
    """
    countdown = data.get("AdCountdown")
    if isinstance(countdown, dict):
        # 短倒计时：数字紧跟「观看」，不会误中弹窗正文「观看视频30秒」。
        countdown["expected"] = "观看.*秒.*可获得奖励|观看\\s*\\d+\\s*秒"

    data["LevelAdRetentionContinue"] = {
        "recognition": "OCR",
        "expected": "^继续观看$",
        "action": "Click",
        "post_delay": 1500,
        "max_hit": 3,
        "focus": "广告挽留弹窗：奖励需要看满，点「继续观看」回到广告",
        "next": [
            *LEVEL_CAPTCHA_NODES,
            "AdCompleted",
            "AdRewardIssued",
            "AdCountdown",
            "AdCloseAfterNormalCountdown",
            "AdScrollDownRepeat",
        ],
    }
    data["LevelAdRetentionGiveUp"] = {
        "recognition": "OCR",
        "expected": "^(放弃奖励|坚持退出)$",
        "action": "Click",
        "post_delay": 1800,
        "max_hit": 2,
        "focus": "继续观看 3 次后仍回到挽留弹窗：放弃本条广告，回等级页由换广告重试和“今日已完成”核对决定结果",
        "next": [*LEVEL_CAPTCHA_NODES, "AdReturnedAfterClose", "AdCloseByBackKey"],
    }
    for name in LEVEL_RETENTION_ENTRY_NODES:
        node = data.get(name)
        if not isinstance(node, dict) or not isinstance(node.get("next"), list):
            continue
        rest = [n for n in node["next"] if n not in LEVEL_RETENTION_NODES]
        captcha = [n for n in rest if n in LEVEL_CAPTCHA_NODES]
        others = [n for n in rest if n not in LEVEL_CAPTCHA_NODES]
        # 验证码仍然最先判断；挽留弹窗紧随其后，先于倒计时和返回键。
        node["next"] = [*captcha, *LEVEL_RETENTION_NODES, *others]
    # 倒计时仍在走时不能去点左上角 ×：所有 next 里 AdCountdown 先于 AdBrowseOfferModal。
    for node in data.values():
        if not isinstance(node, dict) or not isinstance(node.get("next"), list):
            continue
        nexts = node["next"]
        if "AdCountdown" in nexts and "AdBrowseOfferModal" in nexts:
            if nexts.index("AdCountdown") > nexts.index("AdBrowseOfferModal"):
                nexts.remove("AdCountdown")
                nexts.insert(nexts.index("AdBrowseOfferModal"), "AdCountdown")


#: 等级页积分广告的浏览加速 / 倒计时状态（2026-10-10 17:24 实机失败现场）：
#: 「去体验9秒可立即领奖｜跳过」「去浏览15秒」「9s后自动放弃继续播放视频内」「27s｜跳过」。
#: 点顶部「跳过」会弹出「确定要退出吗？」，挽留弹窗连续 3 次「继续观看」仍回到弹窗，
#: 最终「坚持退出」放弃奖励。加速会在约 9–15 秒后自动放弃并在视频内继续播放，倒计时走完即发奖，
#: 所以这些状态只等待，不点顶部「跳过」。
LEVEL_ACCELERATE_WAIT_NODE = "LevelAdAccelerateWait"
LEVEL_ACCELERATE_WAIT_EXPECTED = (
    "去体验\\d+秒|去浏览\\d+秒|\\d+s后自动放弃|可提前\\d+秒领奖|\\d+s\\s*\\|?\\s*跳过"
    "|还需观看\\d+秒领奖"
)
#: 2026-10-12「获得加速机会」弹窗（「我要加速领奖」/「继续播放视频内容」，顶部
#: 「还需观看27秒领奖｜跳过」）：弹窗挂着时倒计时不走。点底部小字留在视频里，
#: 再等 30 秒把剩余的看完；不点「我要加速领奖」（跳第三方应用），也不点顶部「跳过」。
LEVEL_ACCELERATE_DECLINE_NODE = "LevelAdAccelerateDecline"
LEVEL_ACCELERATE_DECLINE_EXPECTED = "继续播放视频内容"
LEVEL_ACCELERATE_DECLINE_WAIT_MS = 30000
LEVEL_REWARD_GRANTED_SKIP_NODE = "LevelAdRewardGrantedSkip"


def _apply_level_accelerate_wait_overrides(data: Dict[str, Any]) -> None:
    """等级页广告：浏览加速 / 倒计时状态只等待，不点顶部「跳过」。

    只改写含 ``AdSkipBrowseOffer`` 的 next 列表：在它之前插入等待节点，并把验证码与
    挽留弹窗提到最前（弹窗背景上仍可能残留「28s｜跳过」）。只在 ``DailyLevelAdFlow``
    的临时 pipeline 中生效（由 ``_patch_legacy_pipeline`` 调用），不改 ``dev/resource``
    源文件，也不影响每日广告 ``DailyAdFlow``。
    """
    data[LEVEL_ACCELERATE_WAIT_NODE] = {
        "recognition": "OCR",
        "expected": LEVEL_ACCELERATE_WAIT_EXPECTED,
        "action": "DoNothing",
        "post_delay": 1500,
        "max_hit": 120,
        "focus": "等级页广告为浏览加速或倒计时：不点顶部跳过，等待自动放弃加速并看满奖励",
        "next": [
            *LEVEL_CAPTCHA_NODES,
            *LEVEL_RETENTION_NODES,
            "AdThirdPartyLoginPage",
            "AdRewardIssued",
            "AdCompleted",
            "AdCountdown",
            LEVEL_ACCELERATE_WAIT_NODE,
            "AdContinueWatching",
            "AdBrowseOfferModal",
            "AdReturnedAfterClose",
            "AdScrollDownRepeat",
        ],
    }
    data[LEVEL_ACCELERATE_DECLINE_NODE] = {
        "recognition": "OCR",
        "expected": LEVEL_ACCELERATE_DECLINE_EXPECTED,
        "roi": [100, 600, 520, 500],
        "action": "Click",
        "post_delay": LEVEL_ACCELERATE_DECLINE_WAIT_MS,
        "max_hit": 3,
        "focus": "加速机会弹窗：点「继续播放视频内容」留在视频里，多等 30 秒看满奖励",
        "next": list(data[LEVEL_ACCELERATE_WAIT_NODE]["next"]),
    }
    # 10-04「恭喜提前获得奖励」弹窗也有「继续播放视频内容」，但奖励已到手：仍按原来的
    # 做法点顶部「奖励已领取｜跳过」退出（与 AdSkipBrowseOffer 同一位置、同一 next）。
    skip = data.get("AdSkipBrowseOffer")
    if isinstance(skip, dict):
        data[LEVEL_REWARD_GRANTED_SKIP_NODE] = {
            **skip,
            "expected": "奖励已(?:领取|发放).*跳过",
            "focus": "奖励已领取：点顶部跳过退出广告",
            "next": list(skip.get("next") or []),
        }
    guards = [*LEVEL_CAPTCHA_NODES, *LEVEL_RETENTION_NODES]
    for node in data.values():
        if not isinstance(node, dict) or not isinstance(node.get("next"), list):
            continue
        nexts = node["next"]
        if "AdSkipBrowseOffer" in nexts and LEVEL_ACCELERATE_WAIT_NODE not in nexts:
            rest = [name for name in nexts if name not in guards]
            nexts[:] = [*guards, *rest]
            nexts.insert(nexts.index("AdSkipBrowseOffer"), LEVEL_ACCELERATE_WAIT_NODE)
        # 弹窗上同时有「还需观看N秒领奖」，点击必须排在等待之前。
        if LEVEL_ACCELERATE_WAIT_NODE in nexts and LEVEL_ACCELERATE_DECLINE_NODE not in nexts:
            at = nexts.index(LEVEL_ACCELERATE_WAIT_NODE)
            added = [LEVEL_ACCELERATE_DECLINE_NODE]
            if LEVEL_REWARD_GRANTED_SKIP_NODE in data:
                added.insert(0, LEVEL_REWARD_GRANTED_SKIP_NODE)
            nexts[at:at] = added


#: 「去浏览15秒 / 我要加速 / 免看此广告」浏览弹层（10-08、10-13、10-16 实机）：没有
#: 「Ns后自动放弃」，弹层期间视频暂停，``LevelAdAccelerateWait`` 原地等 120 次画面不变。
#: 10-08 实机验证并经用户同意：点「我要加速」进 App 内落地页停 20 秒，只按返回，
#: 顶部变「奖励已领取｜跳过」后由 ``LevelAdRewardGrantedSkip`` 点跳过。落地页内不点任何内容。
#: 只认整框「我要加速」：10-12 弹窗的「我要加速领奖」会跳第三方应用；「去体验N秒 …
#: Ns后自动放弃」版式会自己回到视频，仍由等待节点处理。
LEVEL_BROWSE_ACCELERATE_NODE = "LevelBrowseAccelerate"
LEVEL_BROWSE_LANDING_BACK_NODE = "LevelBrowseLandingBack"


def _apply_level_browse_accelerate_overrides(data: Dict[str, Any]) -> None:
    """等级页浏览弹层：点「我要加速」进落地页停留，返回后从「奖励已领取」退出。

    插在每个含 ``LevelAdAccelerateWait`` 的 next 中它的前面（包括等待节点自己的
    next，否则一旦进入等待循环就再也轮不到加速）。加速、返回都有次数上限，用完回到
    原来的顶部「跳过」/ 放弃 + 换广告路径。
    """
    if LEVEL_ACCELERATE_WAIT_NODE not in data:
        return
    guards = [*LEVEL_CAPTCHA_NODES, *(n for n in LEVEL_RETENTION_NODES if n in data)]
    granted = [LEVEL_REWARD_GRANTED_SKIP_NODE] if LEVEL_REWARD_GRANTED_SKIP_NODE in data else []
    data[LEVEL_BROWSE_ACCELERATE_NODE] = {
        "recognition": "OCR",
        "expected": "^我要加速$",
        "roi": [150, 650, 420, 160],
        "action": "Click",
        "post_delay": 20000,
        "max_hit": 3,
        "focus": "浏览弹层：点「我要加速」进入落地页，停留 20 秒，不点落地页内容",
        "next": [*LEVEL_CAPTCHA_NODES, *granted, LEVEL_BROWSE_LANDING_BACK_NODE],
    }
    data[LEVEL_BROWSE_LANDING_BACK_NODE] = {
        "action": "ClickKey",
        "key": 4,
        "post_delay": 2000,
        "max_hit": 4,
        "focus": "落地页已停留：按返回回到广告，确认奖励是否已领取",
        "next": [
            *guards,
            *granted,
            LEVEL_ACCELERATE_DECLINE_NODE,
            LEVEL_BROWSE_ACCELERATE_NODE,
            "AdRewardIssued",
            "AdCompleted",
            "AdCountdown",
            "LevelAdMyPageReturn",
            "AdReturnedAfterClose",
            # 加速次数用完仍在弹层：回到原来的放弃 + 换广告路径，不再原地干等。
            "AdSkipBrowseOffer",
            LEVEL_ACCELERATE_WAIT_NODE,
            LEVEL_BROWSE_LANDING_BACK_NODE,
            "LevelAdUnknownWait",
        ],
    }
    for name, node in data.items():
        if name == LEVEL_BROWSE_LANDING_BACK_NODE or not isinstance(node, dict):
            continue
        nexts = node.get("next")
        if not isinstance(nexts, list) or LEVEL_ACCELERATE_WAIT_NODE not in nexts:
            continue
        if LEVEL_BROWSE_ACCELERATE_NODE in nexts:
            nexts.remove(LEVEL_BROWSE_ACCELERATE_NODE)
        nexts.insert(nexts.index(LEVEL_ACCELERATE_WAIT_NODE), LEVEL_BROWSE_ACCELERATE_NODE)


#: 「暂无可播视频，点击下方广告领取本次激励奖励」弹窗（10-14、10-19 赠币广告）：
#: 背后仍有「用户等级」，被 ``LevelCoinAdNotStarted`` 当成广告没拉起；弹窗里淘宝广告卡的
#: 「立即领取」又被 ``LevelClickCoinAdAgain`` 点中，跳到「正在跳转 / 下载淘宝」页。
#: 计划外弹窗优先找关闭按钮：点弹窗底部 X，不点广告卡；关闭后按 ``LevelAfterAd`` 锚点
#: 回到原广告的后续核对（赠币 → 继续积分广告；积分 → 核对今日已完成 / 换广告重试）。
LEVEL_NO_VIDEO_DIALOG_NODE = "LevelAdNoVideoDialog"
LEVEL_NO_VIDEO_CLOSE_NODE = "LevelAdNoVideoClose"
#: 等级页赠币 / 积分入口按钮所在的右侧按钮列（实机 x≈577）；弹窗广告卡按钮在 x≈292。
LEVEL_ENTRY_BUTTON_ROI = [460, 120, 260, 1100]
#: 点击广告入口之后、广告页面上的这些节点所在的 next 列表都可能遇到这个弹窗。
LEVEL_NO_VIDEO_HOST_MARKERS = (
    "LevelCoinAdNotStarted",
    "LevelPointsAdNotStarted",
    "AdScrollDownRepeat",
    "LevelAdUnknownWait",
    LEVEL_ACCELERATE_WAIT_NODE,
)


def _apply_level_no_video_overrides(data: Dict[str, Any]) -> None:
    """等级页广告「暂无可播视频」弹窗：点底部 X 关闭，不点弹窗里的广告卡。"""
    after_ad = {"name": "LevelAfterAd", "anchor": True}
    data[LEVEL_NO_VIDEO_DIALOG_NODE] = {
        "recognition": "OCR",
        "expected": "暂无可播视频",
        "action": "DoNothing",
        "post_delay": 800,
        "max_hit": 6,
        "focus": "广告暂无可播视频弹窗：找底部关闭 X，不点弹窗里的广告",
        "next": [*LEVEL_CAPTCHA_NODES, LEVEL_NO_VIDEO_CLOSE_NODE,
                 LEVEL_NO_VIDEO_DIALOG_NODE, after_ad],
    }
    data[LEVEL_NO_VIDEO_CLOSE_NODE] = {
        "recognition": "OCR",
        "expected": "^[Xx×✕]$",
        "roi": [260, 940, 200, 140],
        "action": "Click",
        "post_delay": 1500,
        "max_hit": 4,
        "focus": "关闭暂无可播视频弹窗，回到等级页按原广告来源继续",
        "next": [*LEVEL_CAPTCHA_NODES, LEVEL_NO_VIDEO_DIALOG_NODE, after_ad],
    }
    for name in ("LevelClickCoinAd", "LevelClickCoinAdAgain",
                 "LevelClickPointsAd", "LevelClickPointsAdAgain"):
        node = data.get(name)
        if isinstance(node, dict) and node.get("recognition") == "OCR":
            node["roi"] = list(LEVEL_ENTRY_BUTTON_ROI)
    for name, node in data.items():
        if name in (LEVEL_NO_VIDEO_DIALOG_NODE, LEVEL_NO_VIDEO_CLOSE_NODE):
            continue
        nexts = node.get("next") if isinstance(node, dict) else None
        if not isinstance(nexts, list):
            continue
        if not any(marker in nexts for marker in LEVEL_NO_VIDEO_HOST_MARKERS):
            continue
        if LEVEL_NO_VIDEO_DIALOG_NODE in nexts:
            nexts.remove(LEVEL_NO_VIDEO_DIALOG_NODE)
        # 验证码、挽留弹窗仍最先判断；本弹窗紧随其后，先于“仍在等级页”的等待和重新点击。
        guards = (*LEVEL_CAPTCHA_NODES, *LEVEL_RETENTION_NODES)
        at = max((nexts.index(n) + 1 for n in guards if n in nexts), default=0)
        nexts.insert(at, LEVEL_NO_VIDEO_DIALOG_NODE)


EXTERNAL_POPUP_DISMISS_NODE = "ExternalPopupDismiss"
#: 进入奖励页后、开始找「去点评」时的节点；每日签到弹窗在当天第一次进奖励页时出现。
EXTERNAL_POPUP_HOSTS = (
    "ExternalOpenRewardFromShelf",
    "ExternalRewardPageReady",
    "ExternalScrollToDianping",
    "ExternalBackUntilRewardOrShelf",
)


def _external_popup_expected() -> str:
    from qqreader.page.blocking_popup import DISMISS_LABELS

    # 「取消」「不了」在奖励页任务行里可能是正常文字的一部分，这里只用整框
    # 精确匹配的纯关闭类按钮；X 图形由下一项任务前的交接检查处理（pipeline
    # 节点无法排除奖励页「邀请好友」头像被 OCR 成的 X）。
    labels = [label for label in DISMISS_LABELS if label not in ("取消", "不了")]
    return "^(" + "|".join(labels) + ")$"


def _apply_external_popup_overrides(data: Dict[str, Any]) -> None:
    """奖励页上的计划外弹窗先点关闭类按钮，再找「去点评」。

    2026-09-28 run ``daily_20260928_233026_1486afea``：当天第一次进奖励页弹出
    「签到成功，获得10赠币 / 我知道了」。``ExternalRewardPageReady`` 只认
    「今日已获赠币」，弹窗下照样命中，随后 ``ExternalScrollToDianping`` 在弹窗上
    空滑 14 次失败。节点只点「我知道了 / 关闭 / 以后再说 …」这类按钮，不点
    「看视频额外领」（会打开广告）；ROI 避开状态栏和底部导航。
    """
    data[EXTERNAL_POPUP_DISMISS_NODE] = {
        "recognition": "OCR",
        "expected": _external_popup_expected(),
        "roi": [0, 120, 720, 1030],
        "action": "Click",
        "post_delay": 1500,
        "max_hit": 3,
        "focus": "关闭奖励页计划外弹窗",
        "next": ["ExternalBothComplete", "ExternalRewardPageReady", "ExternalScrollToDianping"],
    }
    for name in EXTERNAL_POPUP_HOSTS:
        node = data.get(name)
        if isinstance(node, dict) and isinstance(node.get("next"), list):
            if EXTERNAL_POPUP_DISMISS_NODE not in node["next"]:
                node["next"].insert(0, EXTERNAL_POPUP_DISMISS_NODE)


def _apply_audiobook_runtime_overrides(data: Dict[str, Any]) -> None:
    """注入听书运行时修复：幂等媒体暂停、书架跨屏滚动找书、安全兜底选书。"""
    pause = data.get("AudiobookPauseAfterTrial")
    if isinstance(pause, dict):
        nexts = list(pause.get("next") or ["AudiobookExitReaderPage"])
        data["AudiobookPauseAfterTrial"] = {
            "action": "ClickKey",
            "key": 127,
            "post_delay": 800,
            "focus": "听书已暂停",
            "next": nexts,
        }

    find = data.get("AudiobookFindBook")
    if isinstance(find, dict):
        # 避开底部导航栏遮挡半个封面区 (y >= 1190)，防止误点被裁切的行首书名/底部 tab
        find.setdefault("roi", [0, 120, 720, 1070])
        scroll_next: list[str] = ["AudiobookFindBook", AUDIOBOOK_SCROLL_SHELF_NODE]
        if AUDIOBOOK_FIRST_BOOK_NODE in data:
            scroll_next.append(AUDIOBOOK_FIRST_BOOK_NODE)
        if "AudiobookBackUntilShelf" in data:
            scroll_next.append("AudiobookBackUntilShelf")
        data[AUDIOBOOK_SCROLL_SHELF_NODE] = {
            "recognition": "OCR",
            "expected": r"^书架.*$|\d+章/\d+章|未读",
            "roi": [0, 0, 720, 1190],
            "action": "Swipe",
            "begin": [360, 960],
            "end": [360, 420],
            "duration": 500,
            "post_delay": 1500,
            "max_hit": 3,
            "focus": "当前屏未找到目标听书书名，下滑书架继续查找",
            "next": scroll_next,
        }
        for name in (
            "DailyAudiobookFlow",
            "EnsureShelfTapShelfTabAudio",
            "AudiobookBackUntilShelf",
            "AudiobookLeaveRewardPage",
        ):
            entry_node = data.get(name)
            if not isinstance(entry_node, dict) or not isinstance(entry_node.get("next"), list):
                continue
            nexts = entry_node["next"]
            if "AudiobookFindBook" not in nexts:
                continue
            if AUDIOBOOK_FIRST_BOOK_NODE in nexts:
                _insert_before(nexts, AUDIOBOOK_SCROLL_SHELF_NODE, AUDIOBOOK_FIRST_BOOK_NODE)
            elif AUDIOBOOK_SCROLL_SHELF_NODE not in nexts:
                nexts.insert(nexts.index("AudiobookFindBook") + 1, AUDIOBOOK_SCROLL_SHELF_NODE)

    first_book = data.get(AUDIOBOOK_FIRST_BOOK_NODE)
    if isinstance(first_book, dict):
        # 替换过时固定坐标 [290, 180]（当前 UI 会误点顶部本周阅读领390赠币横幅进入福利页），
        # 改为在书籍主区域内匹配真实书籍章节进度并在封面中心上方 150px 点击。
        first_book.pop("target", None)
        first_book.update({
            "recognition": "OCR",
            "expected": r"\d+章/\d+章|未读",
            "roi": [0, 420, 720, 770],
            "order_by": "Vertical",
            "index": 0,
            "action": "Click",
            "target_offset": [0, -150, 0, 0],
            "post_delay": 2500,
        })


def _apply_audiobook_book_overrides(
    data: Dict[str, Any], selection: BookSelection, *, with_cover: bool
) -> None:
    """听书选书：书名替换 ``AudiobookFindBook``，封面插入 TemplateMatch 节点。

    封面节点排在书名节点之后：书名 OCR 更可靠，封面用于书名被截断、
    OCR 读不全的情况。关闭“找不到时打开第一本”后，书架上找不到指定书
    就不会听错书，而是由 ``AudiobookBackUntilShelf`` 返回重试直到失败。
    """
    find = data.get("AudiobookFindBook")
    if not isinstance(find, dict):
        return
    if selection.title:
        find["expected"] = re.escape(selection.title)
    if with_cover:
        data[AUDIOBOOK_COVER_NODE] = {
            "recognition": "TemplateMatch",
            "template": AUDIOBOOK_COVER_TEMPLATE,
            "threshold": AUDIOBOOK_COVER_THRESHOLD,
            "action": "Click",
            "post_delay": find.get("post_delay", 2500),
            "focus": "GUI 选择的听书封面",
            "next": list(find.get("next", [])),
        }
    for node in data.values():
        if not isinstance(node, dict) or not isinstance(node.get("next"), list):
            continue
        nexts = node["next"]
        if with_cover and "AudiobookFindBook" in nexts and AUDIOBOOK_COVER_NODE not in nexts:
            nexts.insert(nexts.index("AudiobookFindBook") + 1, AUDIOBOOK_COVER_NODE)
        if not selection.first_book_fallback and AUDIOBOOK_FIRST_BOOK_NODE in nexts:
            nexts.remove(AUDIOBOOK_FIRST_BOOK_NODE)


def _install_audiobook_cover(resource_dir: Path, cover_image: str) -> Optional[Path]:
    """把封面复制成 Maa 模板；源文件不存在时返回 None。"""
    source = Path(cover_image)
    if not source.is_file():
        return None
    target = resource_dir / "image" / AUDIOBOOK_COVER_TEMPLATE
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return target


def _patch_legacy_pipeline(
    resource_dir: Path, node: Optional[str], minutes: Optional[float],
    task: Optional[str] = None,
    selection: Optional[BookSelection] = None,
    with_cover: bool = False,
):
    pipeline_path = resource_dir / "pipeline" / "qq_reader_trial.json"
    if not pipeline_path.is_file():
        return None
    original = pipeline_path.read_bytes()
    try:
        data = json.loads(original.decode("utf-8"))
        if task == "DailyLevelAdFlow":
            _apply_level_ad_runtime_overrides(data)
        if task == "DailyAudiobookFlow":
            _apply_audiobook_runtime_overrides(data)
            if selection is not None:
                _apply_audiobook_book_overrides(data, selection, with_cover=with_cover)
        if task == "DailyExternalAppFlow":
            _apply_external_popup_overrides(data)
        if node and minutes and node in data:
            data[node]["post_delay"] = int(float(minutes) * 60000)
        pipeline_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
        return original
    except (OSError, ValueError) as exc:
        print(f"[legacy] 修改旧 pipeline 失败: {exc}", flush=True)
        return None


def _run_legacy_task(
    task: str,
    config: Any,
    minutes: Optional[float],
    selection: Optional[BookSelection] = None,
    *,
    timeout_seconds: Optional[float] = None,
) -> int:
    # GUI 用 taskkill 整树强停，Python finally 不会执行。覆盖只写本次私有
    # bundle，源 pipeline、OCR 模型和听书封面无需依赖退出清理来恢复。
    work_root = Path(config.machine.log_dir).resolve().parent / "legacy_resources"
    try:
        work_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="legacy-", dir=work_root) as run_dir:
            run_path = Path(run_dir).resolve()
            if not run_path.is_relative_to(work_root):
                raise OSError("临时资源目录不在本次运行目录内")
            resource_dir = run_path / "resource"
            shutil.copytree(Path(config.machine.maa_resource_dir), resource_dir)
            return _run_legacy_task_in_resource(
                task,
                config,
                minutes,
                selection,
                resource_dir,
                timeout_seconds=timeout_seconds,
            )
    except OSError as exc:
        print(f"[legacy] 准备或清理本次运行资源失败: {exc}", flush=True)
        return 3


def _run_legacy_task_in_resource(
    task: str,
    config: Any,
    minutes: Optional[float],
    selection: Optional[BookSelection],
    resource_dir: Path,
    *,
    timeout_seconds: Optional[float] = None,
) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    runner = _find_legacy_runner(repo_root)
    if runner is None:
        print(
            "[legacy] 找不到旧 run_maa_ad.py（应在 _backup_old_project_*/tools/）",
            flush=True,
        )
        return 3
    entry = LEGACY_ENTRY.get(task, task)
    node = LEGACY_TIMING_NODE.get(task)
    original = None
    from qqreader.maa.adb import ensure_maa_ready

    ready, detail = ensure_maa_ready(
        config.machine.adb_path,
        config.machine.adb_address,
        package_name=config.machine.package_name,
        timeout=45.0,
    )
    print(f"[legacy] ADB 预检: {detail}", flush=True)
    if not ready:
        print("[legacy] 设备不可截图，旧流程可能仍会失败。", flush=True)
    patched_minutes = float(minutes) if minutes and float(minutes) > 0 else None
    cover_path: Optional[Path] = None
    if task == "DailyAudiobookFlow" and selection is not None:
        if selection.cover_image:
            cover_path = _install_audiobook_cover(resource_dir, selection.cover_image)
            if cover_path is None:
                print(f"[配置错误] 听书封面文件不存在: {selection.cover_image}", flush=True)
                return 2
        print(
            "[legacy] 听书书目：书名="
            + (selection.title or "（pipeline 默认）")
            + "，封面=" + (selection.cover_image or "未设置")
            + "，找不到时换第一本=" + ("是" if selection.first_book_fallback else "否"),
            flush=True,
        )
    original = _patch_legacy_pipeline(
        resource_dir, node, patched_minutes, task,
        selection=selection, with_cover=cover_path is not None,
    )
    command = [
        sys.executable,
        str(runner),
        entry,
        "--runtime",
        str(config.machine.maa_runtime_dir),
        "--resource",
        str(resource_dir),
        "--adb",
        str(config.machine.adb_path),
        "--device",
        str(config.machine.adb_address),
        "--log-dir",
        str(config.machine.log_dir),
    ]
    print("[legacy] 调用旧 QQ 阅读流程: " + " ".join(command), flush=True)
    effective_timeout = (
        timeout_seconds if timeout_seconds is not None else _ACTIVE_TIMEOUT_SECONDS
    )
    final_result: Optional[Dict[str, Any]] = None
    timed_out = threading.Event()
    watchdog: Optional[threading.Timer] = None
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        if effective_timeout is not None and effective_timeout > 0:
            def _on_legacy_timeout() -> None:
                timed_out.set()
                print(
                    f"[legacy] 旧流程达到独立超时（{effective_timeout / 60.0:g} 分钟），主动终止进程树",
                    flush=True,
                )
                _kill_process_tree(process)

            watchdog = threading.Timer(effective_timeout, _on_legacy_timeout)
            watchdog.daemon = True
            watchdog.start()
        if process.stdout is not None:
            for line in process.stdout:
                print(line.rstrip(), flush=True)
                # issue #13：stdout 已给出最终结果 JSON 即认为任务已结束；
                # 子进程可能因 MAA 析构挂死不退出，宽限期内仍不退就主动
                # terminate，按 JSON 结果返回，绝不再无限死等 wait()。
                parsed = _parse_final_result_line(line)
                if parsed is not None:
                    final_result = parsed
                    break
        if timed_out.is_set() and final_result is None:
            print(
                f"[outcome] TIMEOUT\n[reason] {task} 达到独立超时（{effective_timeout / 60.0:g} 分钟），已终止旧流程子进程",
                flush=True,
            )
            return EXIT_TIMEOUT
        if final_result is None:
            return process.wait()
        try:
            return process.wait(timeout=LEGACY_FINAL_EXIT_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            print(
                "[legacy] 最终结果已返回但旧流程 "
                f"{LEGACY_FINAL_EXIT_GRACE_SECONDS:g}s 内未退出，主动终止",
                flush=True,
            )
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # Windows 上 terminate() 可能只杀父进程：MAA 子线程挂死时
                # 需要按 issue #13 人工恢复的方式整树强杀。
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        capture_output=True,
                        timeout=15,
                        creationflags=_NO_WINDOW,
                    )
                except (OSError, subprocess.SubprocessError) as kill_exc:
                    print(f"[legacy] taskkill 兜底失败: {kill_exc}", flush=True)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    print(
                        "[legacy] 警告：旧流程进程可能仍残留，请手动 taskkill /T /F",
                        flush=True,
                    )
            return 0 if final_result.get("success") else 2
    except OSError as exc:
        print(f"[legacy] 启动旧流程失败: {exc}", flush=True)
        return 3
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if original is not None:
            pipeline_path = resource_dir / "pipeline" / "qq_reader_trial.json"
            try:
                pipeline_path.write_bytes(original)
            except OSError:
                pass
        if cover_path is not None:
            try:
                cover_path.unlink()
            except OSError:
                pass


class LoggingObserver:
    def __init__(self, inner: Any, *, verbose: bool = True) -> None:
        self._inner = inner
        self._verbose = verbose
        self.count = 0

    def observe(self, context: Any, *, deep: bool = False) -> Any:
        observation = self._inner.observe(context, deep=deep)
        self.count += 1
        if self._verbose:
            print(
                f"[observe {self.count}] app={observation.current_app} "
                f"orientation={observation.orientation.value} "
                f"ocr={list(observation.ocr_texts[:12])}",
                flush=True,
            )
        return observation

    def save_last_screenshot(self, path: Path) -> Optional[Path]:
        return self._inner.save_last_screenshot(path)

    @property
    def last_screenshot(self) -> Any:
        return getattr(self._inner, "last_screenshot", None)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/run_task.py",
        description="运行单个 QQReader 任务（供 GUI 串行执行）",
    )
    parser.add_argument("--config", required=True)
    parser.add_argument("--task", required=True, choices=TASK_NAMES)
    parser.add_argument("--duration-minutes", type=float, default=None)
    parser.add_argument("--minutes", type=float, default=None)
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=None,
        help="任务独立超时（分钟）；省略时优先取配置 tasks.<task>.timeout_seconds 或任务目录默认值",
    )
    parser.add_argument("--max-steps", type=int, default=2000)
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="可重试瞬断错误的最大重试次数",
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--next-task", default="", help="HandoffCheck：下一项任务名，仅用于记录")
    parser.add_argument("--handoff-report", default="", help="HandoffCheck：结果 JSON 输出路径")
    parser.add_argument("--coins-report", default="", help="DailyCoinsCheck：结果 JSON 输出路径")
    parser.add_argument(
        "--coins-threshold",
        type=int,
        default=DAILY_COINS_SUCCESS_THRESHOLD,
        help="DailyCoinsCheck：今日已获赠币严格高于该值即判成功（默认 150）",
    )
    parser.add_argument(
        "--book-title", default="",
        help="阅读/听书：书架上的书名关键词（阅读可用 / 分隔多个）",
    )
    parser.add_argument("--cover-image", default="", help="听书：书架封面截图（PNG），用于模板匹配")
    parser.add_argument(
        "--no-first-book-fallback", action="store_true",
        help="听书：找不到指定书时不打开书架第一本",
    )
    parser.add_argument(
        "--max-daily-minutes", type=float, default=None,
        help="WeeklyReadingFlow：单日补读分钟上限",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="SundayLotteryFlow/WeeklyReadingFlow：忽略日期门禁或已完成凭据强制执行",
    )
    return parser


def _build_runtime(client: Any, *, verbose: bool):
    keys = DEFAULT_FEATURE_KEYS
    catalog = FeatureCatalog.from_feature_keys(
        keys,
        rois={"game_ocr_online_play": (0, 800, 720, 480)},
    )
    runtime_config = getattr(client, "config", None)
    foreground_probe = None
    if runtime_config is not None and runtime_config.adb_path:
        foreground_probe = DeviceProbe(
            SubprocessShellRunner(runtime_config.adb_path, runtime_config.adb_address)
        )
    observer = DeviceScreencapGuard(
        LoggingObserver(
            MaaPageObserver(
                client, catalog, target_package=keys.qq_reader_package,
                foreground_probe=foreground_probe,
            ),
            verbose=verbose,
        ),
        log=_retry_log,
    )
    locator = MaaFeatureLocator(client, catalog, observer=observer)
    device = MaaDeviceController(client, locator)
    recognizer = PageStateRecognizer(build_default_state_definitions(keys))
    return keys, observer, device, recognizer


def _captcha_guard_from_config(config: Any):
    """把 CLI 使用的验证码配置传给直接构造的任务定义。"""
    if config.captcha.solver == "manual":
        return ManualCaptchaGuard()
    return None


def _run_system_task(
    client: Any,
    task: str,
    *,
    keys: Any,
    observer: Any,
    recognizer: PageStateRecognizer,
) -> int:
    if task == "LaunchQQReader":
        print("[system] 启动 QQ 阅读", flush=True)
        if not client.start_app(keys.qq_reader_package):
            print("[system] start_app 返回失败", file=sys.stderr, flush=True)
            return 2
        time.sleep(3)
    observation = observer.observe(None)
    decision = recognizer.evaluate(observation)
    print(
        f"[system] state={decision.state.value} "
        f"verdict={decision.verdict.value} confidence={decision.confidence:.3f}",
        flush=True,
    )
    print(f"[system] ocr={list(observation.ocr_texts[:20])}", flush=True)
    return 0


def _retry_log(message: str) -> None:
    print(f"[retry] {message}", flush=True)


def run_device_preflight(client, config, policy, *, adb_probe=run_adb, log=None):
    """Start-before-run device smoke preflight (issue #12). Returns (ok, detail)."""
    _log = log if log is not None else (lambda m: None)
    result = adb_probe(config.machine.adb_path, "devices", timeout=15.0)
    listed = result is not None and config.machine.adb_address in (result.stdout or "")
    if not listed:
        output = (
            (result.stdout or "").strip() if result is not None else "<adb call failed>"
        )
        return (
            False,
            "adb devices 未列出设备 " + config.machine.adb_address
            + "（输出: " + output + "）；请确认模拟器已启动、配置里的 adb 地址正确，"
            "或重启 adb（adb kill-server && adb start-server）后重试",
        )
    run_with_retry(client.connect, policy, log=_retry_log)
    try:
        shot = client.screencap()
    except Exception as exc:  # noqa: BLE001 - 预检把任何截屏异常转为可读失败详情
        return (
            False,
            "冒烟截屏失败 " + type(exc).__name__ + ": " + str(exc)
            + "；adb 在线不代表截屏可用，请检查模拟器画面/重启模拟器后重试",
        )
    return (
        True,
        "冒烟截屏正常 " + str(getattr(shot, "width", "?"))
        + "x" + str(getattr(shot, "height", "?")),
    )


def _run_reading_task(
    config_path: str,
    minutes: Optional[float],
    book_title: str = "",
    *,
    timeout_seconds: Optional[float] = None,
) -> int:
    """正文页禁止截图，使用按 Activity 计时的自动阅读流程。"""
    duration = math.ceil(float(minutes)) if minutes is not None else 35
    if duration < 1:
        print("[配置错误] 阅读分钟必须 > 0", file=sys.stderr, flush=True)
        return 2
    command = [
        sys.executable,
        str(_ROOT / "scripts" / "auto_read_30min.py"),
        "--config", str(config_path),
        "--minutes", str(duration),
        "--skip-claim",
    ]
    if book_title:
        command.extend(("--book", book_title))
    effective_timeout = (
        timeout_seconds if timeout_seconds is not None else _ACTIVE_TIMEOUT_SECONDS
    )
    print(f"[reading] 正文保护页按 Activity 看护 {duration} 分钟", flush=True)
    proc = subprocess.Popen(command, cwd=str(_ROOT), creationflags=_NO_WINDOW)
    try:
        if effective_timeout is not None and effective_timeout > 0:
            return proc.wait(timeout=effective_timeout)
        return proc.wait()
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        print(
            f"[outcome] TIMEOUT\n[reason] 自动阅读任务达到独立超时（{effective_timeout / 60.0:g} 分钟），已停止阅读子进程",
            flush=True,
        )
        return EXIT_TIMEOUT


_HANDOFF_EXIT_CODES = {
    HandoffVerdict.READY: EXIT_SUCCESS,
    HandoffVerdict.CAPTCHA: EXIT_BLOCKED_BY_CAPTCHA,
    HandoffVerdict.UNSAFE: EXIT_HANDOFF_UNSAFE,
}


def _write_handoff_report(path: str, report: Dict[str, Any]) -> None:
    if not path:
        return
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        print(f"[handoff] 报告写入失败: {exc}", flush=True)


def _run_handoff_check(args: argparse.Namespace, policy: BackoffPolicy, config: Any) -> int:
    """QQR-53：两项任务之间确认现场。验证码 → 10；无法确认书架 → 20。"""
    print(f"[handoff] 启动 {args.next_task or '下一项'} 前检查现场", flush=True)
    client = build_maa_client(config)
    try:
        run_with_retry(client.connect, policy, log=_retry_log)
        result = check_handoff(
            client,
            package=config.machine.package_name,
            evidence_dir=Path(config.machine.screenshot_dir) / "handoff",
        )
    except Exception as exc:  # noqa: BLE001 - 设备异常时不放行下一项
        reason = f"交接检查异常 {type(exc).__name__}: {exc}"
        print(f"[handoff] verdict=UNSAFE reason={reason}", flush=True)
        _write_handoff_report(
            args.handoff_report,
            {"verdict": "UNSAFE", "reason": reason, "next_task": args.next_task},
        )
        return EXIT_DEVICE_ERROR
    finally:
        client.close()
    report = {
        "verdict": result.verdict.value,
        "reason": result.reason,
        "frame": result.frame.value,
        "actions": list(result.actions),
        "last_ocr": list(result.last_ocr[:40]),
        "evidence": str(result.evidence) if result.evidence else None,
        "next_task": args.next_task,
    }
    print(
        f"[handoff] verdict={result.verdict.value} frame={result.frame.value} "
        f"reason={result.reason}",
        flush=True,
    )
    print(f"[handoff] actions={list(result.actions)}", flush=True)
    print(f"[handoff] ocr={list(result.last_ocr[:20])}", flush=True)
    if result.evidence:
        print(f"[evidence] {result.evidence}", flush=True)
    _write_handoff_report(args.handoff_report, report)
    return _HANDOFF_EXIT_CODES[result.verdict]


def _prepare_audiobook_shelf(config: Any, policy: BackoffPolicy) -> None:
    """听书开播前确认起点无验证码/遮罩弹窗并尽量归位到书架。"""
    machine = getattr(config, "machine", None)
    if machine is None or not getattr(machine, "maa_runtime_dir", None):
        return
    client = build_maa_client(config)
    try:
        run_with_retry(client.connect, policy, log=_retry_log)
        screenshot_dir = getattr(machine, "screenshot_dir", None)
        evidence_dir = Path(screenshot_dir) / "handoff" if screenshot_dir else None
        result = check_handoff(
            client,
            package=machine.package_name,
            evidence_dir=evidence_dir,
        )
        print(
            f"[audiobook-precheck] verdict={result.verdict.value} "
            f"frame={result.frame.value} reason={result.reason}",
            flush=True,
        )
        if result.verdict is HandoffVerdict.CAPTCHA:
            raise RewardCaptchaBlocked(result.reason)
    except RewardCaptchaBlocked:
        raise
    except Exception as exc:  # noqa: BLE001 - 预检异常不阻断旧流程 ADB 恢复
        print(f"[audiobook-precheck] WARN 起点预检异常，继续由旧流程接管: {exc}", flush=True)
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass


def _record_audiobook_success(config: Any, minutes: float) -> None:
    """听书奖励确认后落盘 DailyAudiobookFlow 同日完成凭据。"""
    machine = getattr(config, "machine", None)
    record_dir = getattr(machine, "record_dir", None) if machine is not None else None
    if record_dir is None:
        return
    screenshot_dir = getattr(machine, "screenshot_dir", None)
    after_shot: Optional[Path] = None
    if screenshot_dir:
        shots = sorted(
            Path(screenshot_dir).glob("audiobook_reward_*_after.png"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if shots:
            after_shot = shots[0]
    from qqreader.daily_plan import write_success
    write_success(
        record_dir,
        "DailyAudiobookFlow",
        {
            "minutes": float(minutes),
            "reward_completed": True,
            "screenshot": str(after_shot) if after_shot is not None else "",
        },
    )


def _run_daily_coins_check(args: argparse.Namespace, policy: BackoffPolicy, config: Any) -> int:
    """每日串行终局确认：回到福利页读取今日已获赠币，高于阈值即返回 0。"""
    threshold = int(getattr(args, "coins_threshold", DAILY_COINS_SUCCESS_THRESHOLD))
    print(f"[coins] 终局确认今日已获赠币（阈值 > {threshold}）", flush=True)
    client = build_maa_client(config)
    try:
        run_with_retry(client.connect, policy, log=_retry_log)
        result = check_daily_coins(
            client,
            package=config.machine.package_name,
            threshold=threshold,
            evidence_dir=Path(config.machine.screenshot_dir) / "daily_coins",
        )
    except Exception as exc:  # noqa: BLE001
        reason = f"终局赠币校验异常 {type(exc).__name__}: {exc}"
        print(f"[coins] verdict=UNREADABLE reason={reason}", flush=True)
        _write_handoff_report(
            args.coins_report,
            {
                "verdict": DailyCoinsVerdict.UNREADABLE.value,
                "coins": None,
                "threshold": threshold,
                "passed": False,
                "reason": reason,
                "evidence": None,
            },
        )
        return EXIT_DEVICE_ERROR
    finally:
        client.close()
    report = {
        "verdict": result.verdict.value,
        "coins": result.coins,
        "threshold": result.threshold,
        "passed": result.passed,
        "reason": result.reason,
        "evidence": str(result.evidence) if result.evidence else None,
        "last_ocr": list(result.last_ocr[:40]),
    }
    print(
        f"[coins] verdict={result.verdict.value} coins={result.coins} "
        f"threshold={result.threshold} passed={result.passed} reason={result.reason}",
        flush=True,
    )
    if result.evidence:
        print(f"[evidence] {result.evidence}", flush=True)
    _write_handoff_report(args.coins_report, report)
    if result.passed:
        return EXIT_SUCCESS
    if result.verdict is DailyCoinsVerdict.CAPTCHA:
        return EXIT_BLOCKED_BY_CAPTCHA
    return 1


def _main(args: argparse.Namespace, policy: BackoffPolicy, config: Any) -> int:
    if args.task == HANDOFF_TASK:
        return _run_handoff_check(args, policy, config)
    if args.task == DAILY_COINS_CHECK_TASK:
        return _run_daily_coins_check(args, policy, config)
    timeout_minutes = _resolve_timeout_minutes(args, config)
    if timeout_minutes <= 0:
        print("[配置错误] --timeout-minutes 必须 > 0", file=sys.stderr)
        return 2
    arg_minutes = getattr(args, "minutes", None)
    arg_duration_minutes = getattr(args, "duration_minutes", None)
    reading_minutes = arg_minutes if arg_minutes is not None else arg_duration_minutes
    machine = getattr(config, "machine", None)
    config_record_dir = getattr(machine, "record_dir", None)
    if (
        args.task == "DailyReadingFlow"
        and config_record_dir is not None
        and float(reading_minutes if reading_minutes is not None else 35) >= 35
    ):
        from qqreader.daily_plan import completed_today
        done = completed_today((config_record_dir, _fallback_record_dir()))
        if args.task in done:
            print(f"[outcome] SUCCESS\n[reason] 今日阅读已有完整成功证据: {done[args.task]}", flush=True)
            return EXIT_SUCCESS
    if (
        args.task == "DailyAudiobookFlow"
        and config_record_dir is not None
        and float(reading_minutes if reading_minutes is not None else 35) >= 30
    ):
        from qqreader.daily_plan import completed_today
        done = completed_today((config_record_dir, _fallback_record_dir()))
        if args.task in done:
            print(f"[outcome] SUCCESS\n[reason] 今日听书已有完整成功证据: {done[args.task]}", flush=True)
            return EXIT_SUCCESS
    if args.task == "DailyAdFlow":
        if config_record_dir is not None:
            from qqreader.daily_plan import completed_today
            done = completed_today((config_record_dir, _fallback_record_dir()))
            if args.task in done:
                print(f"[outcome] SUCCESS\n[reason] 今日广告已有完成证据: {done[args.task]}", flush=True)
                return EXIT_SUCCESS
        # Use the same real-device verified ad/captcha path from GUI and cron.
        command = [sys.executable, "-u", str(_ROOT / "scripts" / "mvp_daily.py"),
                   "--config", str(args.config), "--skip-reading", "--skip-claim",
                   "--skip-audiobook", "--skip-game", "--ads-full",
                   "--ad-timeout-minutes", f"{timeout_minutes:g}"]
        proc = subprocess.Popen(command, cwd=str(_ROOT), creationflags=_NO_WINDOW)
        try:
            return proc.wait(timeout=timeout_minutes * 60.0)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, check=False,
                               creationflags=_NO_WINDOW)
            else:
                proc.kill()
            print(
                f"[outcome] TIMEOUT\n[reason] 广告任务达到独立超时（{timeout_minutes:g} 分钟），已停止本任务进程",
                flush=True,
            )
            return EXIT_TIMEOUT
    if args.task == "ClaimAudiobookReward":
        from scripts.daily_all import claim_audiobook_reward
        ok = claim_audiobook_reward(args.config)
        if ok:
            _record_audiobook_success(config, 30.0)
        return 0 if ok else 2
    if args.task == "SundayLotteryFlow":
        from qqreader.daily_plan import weekly_completed, write_success, write_weekly_success
        from qqreader.tasks.sunday_lottery import is_sunday_business_day, run_sunday_lottery

        force_run = bool(getattr(args, "force", False))
        if not force_run and not is_sunday_business_day():
            print("[outcome] SKIPPED", flush=True)
            print("[reason] 非周日业务日，跳过周日固定转盘抽奖", flush=True)
            return EXIT_SUCCESS
        if not force_run and config_record_dir is not None:
            wk_done = weekly_completed(
                (config_record_dir, _fallback_record_dir()), "SundayLotteryFlow"
            )
            if wk_done is not None:
                print(f"[outcome] SUCCESS\n[reason] 本周固定转盘抽奖已有完成凭据: {wk_done}", flush=True)
                return EXIT_SUCCESS
        client = build_maa_client(config)
        try:
            ready, detail = run_device_preflight(client, config, policy)
            print("[preflight] " + detail, flush=True)
            if not ready:
                return EXIT_DEVICE_ERROR
            result = run_sunday_lottery(
                client,
                Path(config.machine.screenshot_dir),
                package=config.machine.package_name,
                force_any_day=force_run,
            )
            print("[result] " + result.reason, flush=True)
            print("[outcome] " + ("SUCCESS" if result.succeeded else "FAILED"), flush=True)
            for item in result.items:
                print(f"  [{item.key}] {item.status} {item.reason}", flush=True)
            if result.all_complete and config_record_dir is not None:
                evidence = {
                    "screenshot": str(result.screenshot or ""),
                    "items": [
                        {
                            "key": item.key,
                            "status": item.status,
                            "spins_done": item.spins_done,
                            "spins_target": item.spins_target,
                            "screenshot": str(item.screenshot or ""),
                        }
                        for item in result.items
                    ],
                }
                write_weekly_success(config_record_dir, "SundayLotteryFlow", evidence)
                write_success(config_record_dir, "SundayLotteryFlow", evidence)
            return EXIT_SUCCESS if result.succeeded else 2
        finally:
            client.close()
    if args.task == "WeeklyReadingFlow":
        from qqreader.daily_plan import (
            completed_today,
            weekly_completed,
            write_success,
            write_weekly_success,
        )
        from qqreader.tasks.weekly_reading import run_weekly_reading

        force_run = bool(getattr(args, "force", False))
        explicit_cap = arg_minutes if arg_minutes is not None else arg_duration_minutes
        max_daily_cfg = getattr(args, "max_daily_minutes", None)
        max_daily = float(max_daily_cfg) if max_daily_cfg is not None else 75.0
        if explicit_cap is None and not force_run and config_record_dir is not None:
            record_dirs = (config_record_dir, _fallback_record_dir())
            wk_done = weekly_completed(record_dirs, "WeeklyReadingFlow")
            if wk_done is not None:
                print(f"[outcome] SUCCESS\n[reason] 本周600分钟阅读奖励已有完成凭据: {wk_done}", flush=True)
                return EXIT_SUCCESS
            done = completed_today(record_dirs)
            if "WeeklyReadingFlow" in done:
                print(f"[outcome] SUCCESS\n[reason] 今日每周阅读补读已有成功证据: {done['WeeklyReadingFlow']}", flush=True)
                return EXIT_SUCCESS
        selection = BookSelection.from_args(args)
        probe_client = build_maa_client(config)
        try:
            ready, detail = run_device_preflight(probe_client, config, policy)
            print("[preflight] " + detail, flush=True)
            if not ready:
                return EXIT_DEVICE_ERROR

            def _weekly_read_runner(planned_minutes: int) -> int:
                read_timeout = min(timeout_minutes * 60.0, (planned_minutes + 12.0) * 60.0)
                return _run_reading_task(
                    args.config,
                    float(planned_minutes),
                    selection.title,
                    timeout_seconds=read_timeout,
                )

            result = run_weekly_reading(
                lambda: build_maa_client(config),
                Path(config.machine.screenshot_dir),
                _weekly_read_runner,
                package=config.machine.package_name,
                max_daily_minutes=max_daily,
                explicit_cap_minutes=float(explicit_cap) if explicit_cap is not None else None,
                initial_client=probe_client,
            )
        finally:
            probe_client.close()
        print("[result] " + result.reason, flush=True)
        print("[outcome] " + ("SUCCESS" if result.succeeded else "FAILED"), flush=True)
        if result.before_screenshot:
            print("[evidence-before] " + str(result.before_screenshot), flush=True)
        if result.after_screenshot:
            print("[evidence-after] " + str(result.after_screenshot), flush=True)
        if config_record_dir is not None and result.succeeded:
            evidence = {
                "verified": True,
                "status": result.status,
                "planned_minutes": result.planned_minutes,
                "before_remaining": result.before_remaining,
                "after_remaining": result.after_remaining,
                "weekly_claimed": result.weekly_claimed,
                "screenshot": str(result.after_screenshot or result.before_screenshot or ""),
            }
            if result.weekly_claimed:
                write_weekly_success(config_record_dir, "WeeklyReadingFlow", evidence)
                write_success(config_record_dir, "WeeklyReadingFlow", evidence)
            elif (
                result.status in ("PROGRESSED", "PACING_COVERED")
                and not result.truncated_by_explicit_cap
            ):
                write_success(config_record_dir, "WeeklyReadingFlow", evidence)
            elif result.truncated_by_explicit_cap:
                print("[weekly-reading] 短时试跑模式（显式 --minutes 截断），不写入当日去重凭据", flush=True)
        return EXIT_SUCCESS if result.succeeded else (result.exit_code or 2)
    if args.task == "DailyExternalAppFlow":
        from qqreader.tasks.external_app import run_external_apps
        client = build_maa_client(config)
        try:
            ready, detail = run_device_preflight(client, config, policy)
            print("[preflight] " + detail, flush=True)
            if not ready:
                return EXIT_DEVICE_ERROR
            try:
                succeeded, reason, results = run_external_apps(
                    client, config.machine, timeout_seconds=timeout_minutes * 60.0)
                outcome = "SUCCESS" if succeeded else "FAILED"
                code = 0 if succeeded else 2
            except TimeoutError as exc:
                succeeded, reason, results = False, str(exc), []
                outcome, code = "TIMEOUT", EXIT_TIMEOUT
            record = Path(config.machine.record_dir) / ("DailyExternalAppFlow_" + time.strftime("%Y%m%d_%H%M%S") + ".json")
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps({"task": args.task, "outcome": outcome,
                                          "reason": reason, "apps": results}, ensure_ascii=False, indent=2), encoding="utf-8")
            print("[outcome] " + outcome, flush=True)
            print("[reason] " + reason, flush=True)
            print("[record] " + str(record), flush=True)
            return code
        finally:
            client.close()
    if args.task == "DailyLevelAdFlow":
        from qqreader.tasks.level_ad import run_level_ads

        client = build_maa_client(config)
        try:
            failure = {}
            ready, detail = run_device_preflight(client, config, policy)
            print("[preflight] " + detail, flush=True)
            if not ready:
                code, outcome, reason = EXIT_DEVICE_ERROR, "DEVICE_ERROR", detail
                failure["code"] = "DEVICE_PREFLIGHT_FAILED"
            else:
                _keys, observer, device, recognizer = _build_runtime(client, verbose=not args.quiet)
                try:
                    succeeded, reason = run_level_ads(
                        client, observer, device, recognizer,
                        package=config.machine.package_name,
                        screenshot_dir=Path(config.machine.screenshot_dir),
                        timeout_seconds=timeout_minutes * 60.0,
                        captcha_guard=_captcha_guard_from_config(config),
                        record_dir=config.machine.record_dir,
                        failure=failure,
                    )
                    if succeeded:
                        code, outcome = 0, "SUCCESS"
                    elif failure.get("code") == "LEVEL_TIMEOUT":
                        code, outcome = EXIT_TIMEOUT, "TIMEOUT"
                    else:
                        code, outcome = 2, "FAILED"
                except RewardCaptchaBlocked as exc:
                    code, outcome, reason = EXIT_BLOCKED_BY_CAPTCHA, "BLOCKED_BY_CAPTCHA", str(exc)
                    failure["code"] = "BLOCKED_BY_CAPTCHA"
            stamp = time.strftime("%Y%m%d_%H%M%S")
            record = Path(config.machine.record_dir) / f"DailyLevelAdFlow_{stamp}.json"
            record.parent.mkdir(parents=True, exist_ok=True)
            payload = {"task": args.task, "outcome": outcome, "reason": reason}
            if failure:
                payload["failure"] = failure
            record.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            print("[outcome] " + outcome, flush=True)
            print("[reason] " + (f"{failure['code']}: " if failure else "") + reason, flush=True)
            print("[record] " + str(record), flush=True)
            _LOG.info("level ad: %s", reason)
            return code
        finally:
            client.close()
    if args.task in LEGACY_NOT_IMPLEMENTED:
        minutes = arg_minutes if arg_minutes is not None else arg_duration_minutes
        selection = BookSelection.from_args(args)
        elapsed = 0.0
        with _task_timeout_scope(timeout_minutes * 60.0):
            if args.task == "DailyReadingFlow":
                if selection.title:
                    code = _run_reading_task(args.config, minutes, selection.title)
                else:
                    code = _run_reading_task(args.config, minutes)
            elif args.task == "DailyAudiobookFlow":
                _prepare_audiobook_shelf(config, policy)
                started_at = time.monotonic()
                code = _run_legacy_task(args.task, config, minutes, selection)
                elapsed = time.monotonic() - started_at
            else:
                code = _run_legacy_task(args.task, config, minutes)
        if args.task == "DailyAudiobookFlow":
            req_minutes = float(minutes if minutes is not None else 35)
            if code != 0:
                if code != EXIT_TIMEOUT and req_minutes >= 30 and elapsed >= 25 * 60:
                    print(
                        f"[post-task] 听书子流程退出码 {code}（已运行 {elapsed / 60:.1f} 分钟），"
                        "尝试停播并核对福利页奖励",
                        flush=True,
                    )
                else:
                    return code
            from scripts.daily_all import claim_audiobook_reward

            print("[post-task] 听书完成，关闭悬浮框并领取听书奖励", flush=True)
            if not claim_audiobook_reward(args.config):
                return 2
            if req_minutes >= 30:
                _record_audiobook_success(config, req_minutes)
            return 0
        if code != 0:
            return code
        if args.task == "DailyReadingFlow":
            client = build_maa_client(config)
            try:
                client.connect()
                print("[post-task] 阅读完成，检查并领取阅读奖励", flush=True)
                result = claim_reading_rewards(
                    client,
                    Path(config.machine.screenshot_dir),
                    evidence_prefix="reading_reward_after_flow",
                )
                print("[result] " + result.reason, flush=True)
                _LOG.info("reading reward: %s", result.reason)
                if result.succeeded and float(minutes if minutes is not None else 35) >= 35:
                    from qqreader.daily_plan import write_success
                    write_success(config.machine.record_dir, args.task, {
                        "minutes": float(minutes if minutes is not None else 35),
                        "reward_completed": True,
                        "reason": result.reason,
                        "screenshot": str(result.after_screenshot or result.before_screenshot or ""),
                    })
                return 0 if result.succeeded else 2
            except RewardCaptchaBlocked:
                raise
            except Exception as exc:
                print(f"[post-task] 阅读奖励领取异常: {exc}", flush=True)
                _LOG.error("reading reward exception: %s", exc)
                return 2
            finally:
                client.close()
        return 0

    game_duration = arg_duration_minutes
    if game_duration is None:
        game_duration = arg_minutes
    if args.task == GAME_TASK_NAME:
        if game_duration is None:
            game_duration = 22.0
        if game_duration <= 0:
            print("[配置错误] 游戏挂机分钟必须 > 0", file=sys.stderr)
            return 2
    client = build_maa_client(config)
    try:
        # 设备冒烟预检（issue #12）：adb 列设备 + 连接 + 一次截屏，失败则任务不启动。
        preflight_ok, preflight_detail = run_device_preflight(client, config, policy)
        _LOG.info("preflight: %s", preflight_detail)
        print("[preflight] " + preflight_detail, flush=True)
        if not preflight_ok:
            started = time.time()
            path = write_failure_record(
                Path(config.machine.record_dir),
                Path(config.machine.screenshot_dir),
                args.task,
                TaskOutcome.DEVICE_ERROR,
                "设备冒烟预检失败: " + preflight_detail,
                started_at=started,
                ended_at=time.time(),
                device_error=preflight_detail,
            )
            print("[outcome] DEVICE_ERROR", flush=True)
            print("[reason] 设备冒烟预检失败，任务未启动: " + preflight_detail, flush=True)
            if path:
                print("[record] " + str(path), flush=True)
            return EXIT_DEVICE_ERROR
        if args.task == "ClaimOneReward":
            result = claim_reading_rewards(
                client,
                Path(config.machine.screenshot_dir),
                evidence_prefix="reading_reward_claim",
            )
            print("[result] " + result.reason, flush=True)
            print("[outcome] " + ("SUCCESS" if result.succeeded else "FAILED"), flush=True)
            if result.before_screenshot:
                print("[evidence-before] " + str(result.before_screenshot), flush=True)
            if result.after_screenshot:
                print("[evidence-after] " + str(result.after_screenshot), flush=True)
            return 0 if result.succeeded else 2
        keys, observer, device, recognizer = _build_runtime(
            client, verbose=not args.quiet
        )
        if args.task in SYSTEM_TASKS:
            return _run_system_task(
                client,
                args.task,
                keys=keys,
                observer=observer,
                recognizer=recognizer,
            )

        recovery = EscalationPolicy()
        captcha_guard = _captcha_guard_from_config(config)
        if args.task == GAME_TASK_NAME:
            definition = build_game_definition(
                keys,
                observer,
                device,
                recovery,
                recognizer,
                timeout_seconds=timeout_minutes * 60.0,
                game_duration_seconds=float(game_duration) * 60.0,
                captcha_guard=captcha_guard,
                navigation_client=client,
            )
        else:
            definition = build_ad_definition(
                keys,
                observer,
                device,
                recovery,
                recognizer,
                timeout_seconds=timeout_minutes * 60.0,
                captcha_guard=captcha_guard,
                navigation_client=client,
            )
        recorder = FileRunRecorder(
            RecordingConfig(
                record_dir=config.machine.record_dir,
                screenshot_dir=config.machine.screenshot_dir,
                retention_days=30,
            )
        )
        print(
            f"[run] task={args.task} timeout={timeout_minutes:g}min "
            f"duration={game_duration if game_duration is not None else '-'}min",
            flush=True,
        )
        # 任务主循环可能因瞬断中断：整体退避重试，每次重试重建 runner。
        run_started = time.time()
        try:
            result = run_with_retry(
                lambda: TaskRunner(
                    definition,
                    RealClock(),
                    config=RunnerConfig(max_steps=args.max_steps),
                    recorder=recorder,
                ).run(),
                policy,
                log=_retry_log,
            )
        except RetryExhaustedError as exc:
            path = write_failure_record(
                Path(config.machine.record_dir),
                Path(config.machine.screenshot_dir),
                args.task,
                TaskOutcome.DEVICE_ERROR,
                "设备/链路瞬断重试耗尽: " + str(exc.last_error),
                started_at=run_started,
                ended_at=time.time(),
                device_error=str(exc.last_error),
            )
            if path:
                print("[record] " + str(path), flush=True)
            _LOG.error("retry exhausted: %s", exc)
            raise
        except MaaClientError as exc:
            path = write_failure_record(
                Path(config.machine.record_dir),
                Path(config.machine.screenshot_dir),
                args.task,
                TaskOutcome.DEVICE_ERROR,
                "MAA 设备级错误（截屏链路不可用）: " + str(exc),
                started_at=run_started,
                ended_at=time.time(),
                device_error=str(exc),
            )
            if path:
                print("[record] " + str(path), flush=True)
            _LOG.error("maa client error: %s", exc)
            raise
        except Exception as exc:
            path = write_failure_record(
                Path(config.machine.record_dir),
                Path(config.machine.screenshot_dir),
                args.task,
                TaskOutcome.FAILED,
                "未预期异常: " + type(exc).__name__ + ": " + str(exc),
                started_at=run_started,
                ended_at=time.time(),
                device_error="",
            )
            if path:
                print("[record] " + str(path), flush=True)
            _LOG.error("unexpected failure: %s: %s", type(exc).__name__, exc)
            raise
        print("[result] " + result.summary(), flush=True)
        print("[outcome] " + result.outcome.value, flush=True)
        print("[reason] " + result.reason, flush=True)
        _LOG.info(
            "outcome=%s reason=%s record=%s",
            result.outcome.value, result.reason, result.record_path,
        )
        if result.record_path:
            print("[record] " + result.record_path, flush=True)
        for event in result.diagnostics[-60:]:
            print("  " + event.render(), flush=True)
        # QQR-53：验证码阻塞 / 超时 / 设备错误各有独立退出码，串行调度据此停下或跳过。
        return exit_code_for_outcome(result.outcome)
    finally:
        client.close()


# 退出码语义见 qqreader/runner/exit_codes.py：0=成功；2=任务未成功/参数错误；
# 3=致命错误/未预期异常；10=验证码阻塞；11=超时；12=设备错误；13=取消；
# 20=交接检查无法确认安全起点。
def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    setup_task_file_logging(_ROOT / "runtime" / "logs", args.task)
    _LOG.info("task start argv=%s", " ".join(sys.argv[1:]))
    code = _main_guarded(args)
    # 之前 gui_*.log 只有 "task start" 一行，排查时看不到任务结果。
    _LOG.info("task end exit=%s", code)
    return code


def _main_guarded(args: argparse.Namespace) -> int:
    try:
        policy = BackoffPolicy(max_retries=args.max_retries)
        # 配置缺失等致命错误由 is_retryable 判定为不可重试，直接上抛。
        config = run_with_retry(
            lambda: load_config(args.config), policy, log=_retry_log
        )
        return _main(args, policy, config)
    except RewardCaptchaBlocked as exc:
        print("[outcome] BLOCKED_BY_CAPTCHA", flush=True)
        print(f"[reason] {exc}", flush=True)
        return EXIT_BLOCKED_BY_CAPTCHA
    except RetryExhaustedError as exc:
        print("[outcome] DEVICE_ERROR", flush=True)
        print(
            f"[reason] 设备/链路瞬断重试耗尽：共尝试 {exc.attempts} 次仍失败：{exc.last_error}",
            flush=True,
        )
        print(f"[error] {type(exc.last_error).__name__}: {exc.last_error}", flush=True)
        _LOG.error("retry exhausted: %s", exc)
        return EXIT_DEVICE_ERROR
    except MaaClientError as exc:
        print("[outcome] DEVICE_ERROR", flush=True)
        print(
            f"[reason] MAA 设备级错误（截屏链路不可用）: {exc}；请检查模拟器/重启 adb 后重试",
            flush=True,
        )
        _LOG.error("maa client error: %s", exc)
        return EXIT_DEVICE_ERROR
    except ContractViolation as exc:
        print("[outcome] fatal_contract_violation", flush=True)
        print(f"[reason] 违反运行契约，任务终止: {exc}", flush=True)
        _LOG.error("contract violation: %s", exc)
        return 3
    except FileNotFoundError as exc:
        print("[outcome] fatal_config_missing", flush=True)
        print(f"[reason] 配置文件缺失或路径不可达: {exc}", flush=True)
        _LOG.error("config missing: %s", exc)
        return 3
    except Exception as exc:
        print("[outcome] unexpected_failure", flush=True)
        print(f"[reason] 未预期异常，任务终止: {type(exc).__name__}: {exc}", flush=True)
        _LOG.error("unexpected failure: %s: %s", type(exc).__name__, exc)
        return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
