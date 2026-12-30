"""自动阅读脚本（以老版本 `_run_direct_reading` 为样本重构）。

## 为什么这样设计

老版本（备份 `gui/maa_qq_reader_gui.py:71-74`）的结论：

> QQ 阅读正文页启用 FLAG_SECURE，不能把"自动阅读"按钮是否响应作为唯一成功
> 条件。每段停留不超过 15 分钟，返回书架后重新进书，确保即使自动翻页失效
> 也能稳定累计在线阅读时长。

本脚本按老版本重建，**不回读正文页**：

1. 总时长切成 ≤ `SEGMENT_MINUTES`（默认 15）的段，每段重新进书 —— 保证服务端
   稳定累计时长，且单段失败只损失一段。
2. 每段的动作链：启动 App → 关拦路弹窗 → 回书架 → OCR 识别目标书并点击 →
   等 `ReaderPageActivity` → 盲点「自动阅读」（best-effort）→ 按分钟 dwell 计时
   → 返回可截图页面。
3. **唯一成功判据：`ReaderPageActivity` 停留满本段时长。** 不依赖按钮响应、
   toast、翻页证据。
4. 目标书由书架 OCR 选定，所以不需要「事后扫正文页顶部 OCR 白名单」这种校不到
   实处的校验 —— 选书本身就是白名单。

## 2026-09-21 实机修正（两处关键缺陷）

* **界面判据换通道**：原实现用 `uiautomator dump` 找「书架」文本。但 QQ 阅读主界面
  是 Flutter，渲染成单层 canvas，dump 出来 **没有任何 text 节点**（实测返回空），
  于是 `return_to_shelf` 必然抛「未能回到 QQ 阅读书架」。改用 **Maa 截图 + OCR**
  后，「书架」可稳定读到。附带好处：Maa 截图走独立通道，不像裸 adb 那样依赖
  「命令一结束就被回收的 adb server」。
* **封面模板这条路废弃**：`reading_target_uchiha_cover.png` 实测是**正文页截图**
  （FLAG_SECURE 下抓出来是空白/损坏图），对书架封面做 TemplateMatch 恒为
  `hit=False score=None`。改为**全屏 OCR 精确匹配书名**，实测稳定命中：
  `'宇智波：从扉间人柱力开始' box=(138, 590, 310, 27)`。
* **新增拦路弹窗处理**：实测会上三种弹窗，原脚本全无处理 ——
  升级提示「安装新版本/已下载新版本，是否安装？」、退出确认「确定退出QQ阅读？」、
  运营活动弹窗。统一由 `dismiss_blocking_dialogs()` 点「取消/关闭」类按钮处理，
  **绝不点确认类**，保证不改变被测环境（尤其不点「安装」造成版本变更）。

目标书与识别参数见下方 `TARGET_*` 常量。

用法：
    py -3.10 scripts/auto_read_30min.py --minutes 35
    py -3.10 scripts/auto_read_30min.py --minutes 35 --segment-minutes 15
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if _reconfigure is not None:
        _reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qqreader.config import load_config
from qqreader.page.blocking_popup import find_blocking_popup
from qqreader.tasks.book_rewind import RewindStatus, rewind_finished_book_to_start

LOG = ROOT / "runtime" / "logs" / "auto_read.log"

# 老版本 DIRECT_READING_DWELL_SEGMENT_MINUTES
SEGMENT_MINUTES = 15

# 目标书识别（与 pipeline ReadingFindBook / ReadingFindBookByTitleTerminal 对齐）
#
# 注意：`reading_target_uchiha_cover.png` 已废弃 —— 实测该文件是**正文页截图**
# （FLAG_SECURE 下抓出来是空白/损坏图），对书架封面做 TemplateMatch 永远 score=0
# （2026-09-21 实测 hit=False score=None）。因此模板匹配这条路彻底移除，
# 改为「全屏 OCR 精确匹配书名」，实测在书架上稳定命中：
#   '宇智波：从扉间人柱力开始' box=(138, 590, 310, 27)
TARGET_TITLE_PATTERN = r"宇智波.*扉间人柱力|宇智波：从扉间人柱力开始"

# 书架页判据。
#
# **不能只用「书架」二字**：底部导航栏的「书架」tab 在书城/发现/广场等**所有**
# 页面都存在，用它判断恒为 True，判据形同虚设。2026-09-21 实测就是这样：
# 流程卡在「广场」（社区书评页），OCR 读到书评文本，但 `is_on_shelf()` 因为
# 底部 tab 有「书架」而误判成功，随后书源校验才把它拦下（幸好守门有效）。
#
# 改用**书架页独有**的文本：顶部时长区/笔记/书籍进度行。
SHELF_ONLY_MARKERS = (
    "本周未开始阅读",
    "再读",          # 「再读 8 分钟领 20 赠币」
    "时长兑赠币",     # 「时长兑赠币，立即领取」
    "我的笔记",
)
# 书籍进度行，如「84章/372章」「25章/543章·更新至…」。QQR-55：旧判据是子串
# 「章/」，2026-09-27 误中书城活动横幅「勋章/装扮限时返场」，把排行榜页当成书架。
SHELF_PROGRESS_PATTERN = re.compile(r"\d+章/\d+章")
# 明显不属于书架的页面特征（出现即判定不在书架）
NON_SHELF_MARKERS = (
    "关注", "广场", "一键三连",
    "分享", "热门话题", "回复",
)
# 奖励页独有文案。奖励页也有「今日再读7分钟领20赠币」，含书架判据「再读」，
# 必须先排除（2026-09-29 实机 run daily_20260929_111500_9cb3bb10：关掉签到弹窗后
# 停在奖励页，被判成书架 → 白名单拒绝 exit 3）。
REWARD_PAGE_MARKERS = ("今日已获赠币", "每日阅读领赠币", "看小视频领好礼", "签到提醒", "获奖记录")
# 书城首页/排行榜的频道与榜单文案；命中 2 个以上即判定为书城，不是书架。
# 与 qqreader/reward/nav.py::_BOOKSTORE_MARKERS 保持同步（含 16 周年子页词）。
BOOKSTORE_MARKERS = (
    "男生", "女生", "同人", "出版", "听书", "免费",
    "排行榜", "本周强推", "今日必读", "高分必读", "书库", "全场听书得赠币",
)
# 回书架时确认不了页面的受控重试次数（每次都重新截图确认）。
SHELF_CONFIRM_ATTEMPTS = 3
SHELF_RECHECK_SECONDS = 3.0
CAPTCHA_MARKERS = ("安全验证", "请在下图依次点击", "拖动下方滑块", "拖动滑块", "滑动验证", "完成拼图")
# 底部导航栏的最小 y（720×1280；书架 tab OCR box=(70,1250,38,26)）。
BOTTOM_NAV_MIN_Y = 1150

# ---------------------------------------------------------------- 界面坐标
#
# 一律用**屏幕比例**表示，不再出现像素常量。
#
# 2026-10-25 实机事故：原实现 `AUTO_READ_TAPS = ((360,640),(450,1214),(360,1125))`
# 是 720×1280 时代的坐标。设备换成 900×1600 后这三个点全部落空：
#   * 真正的「自动阅读」在「设置」面板里（实测设备坐标 (450,1452)），三个盲点
#     一个都没碰到 → 自动阅读从头到尾没被打开，只能靠脚本自己 swipe 硬凑时长；
#   * 盲点还落在正文中部（y≈1214 / 1125），那里可能压着正文内嵌的
#     「看小视频领好礼」广告位 → 一点就跳出 ReaderPageActivity，
#     dwell() 随即抛「已离开正文页」，整轮 35 分钟直接失败（exit 2）。
#
# 现在改为语义坐标 + 运行时按 `wm size` 换算，分辨率变化不再失效。
TOOLBAR_TRIGGER = (0.500, 0.500)      # 正文中部：唤出底部工具栏
BOTTOM_SETTINGS = (0.626, 0.955)      # 底部工具栏「设置」（第 3 个按钮）
PANEL_AUTOREAD = (0.500, 0.908)       # 设置面板「自动阅读」（居中一行）
PANEL_DISMISS = (0.500, 0.300)        # 面板没自动收起时，点正文上方空白
VIEW_ORIGINAL = (0.694, 0.880)        # 老版本「查看原文」备用入口

# 「自动阅读」开启后的滚动自检：隔这么久抓两帧比较正文区变化。
AUTOREAD_PROBE_SECONDS = 10.0
AUTOREAD_PROBE_MIN_RATIO = 0.03
# 自动阅读疑似停摆时的复查周期（分钟）
AUTOREAD_RECHECK_MINUTES = 3

PACKAGE = "com.qq.reader"
READER_ACTIVITY = "ReaderPageActivity"

# --- 拦路弹窗（2026-09-21 实测新增，脚本原先完全没有处理）---
# 1) QQ 阅读 V8.5.6 升级提示：「安装新版本 / 已下载新版本，是否安装？」
#    按钮「安装」在左半 (0,1205,360,1280)、「取消」在右半 (360,1205,720,1280)
UPGRADE_DIALOG_MARKERS = ("安装新版本", "已下载新版本", "是否安装")
# 2) 退出确认：「确定退出QQ阅读？」 取消 (510,1226,56,31)
EXIT_DIALOG_MARKERS = ("退出QQ阅读", "退出 QQ 阅读", "退出软件", "确定退出", "是否退出")
EXIT_DIALOG_CANCELS = {"取消", "暂不退出", "继续使用"}
# 3) 活动弹窗（中秋等运营活动），点右上角 X 关闭
ACTIVITY_DIALOG_MARKERS = ("限时返场", "免费读一年", "活动书单", "找兔子")
# 关闭类按钮文本（点这些不会改变被测环境），按优先级排列：弹窗自带的「取消 / 暂不」优先于页面上可能存在的「X」。
# 以前是 set，tuple(set) 的顺序随进程哈希随机，升级弹窗叠在书城页上时可能先点到 X。
DISMISS_TEXTS = ("取消", "暂不", "以后再说", "关闭", "×", "X", "x", "跳过")

_client = None
_adb_path = ""
_adb_address = ""
#: 设备短边 / 720。坐标都按 720×1280 写；1080×1920 设备上是 1.5。
_device_scale = 1.0
# 失败现场截图目录（来自配置 machine.screenshot_dir）。
_evidence_dir: Path | None = None


def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# --------------------------------------------------------------- adb 基础


def adb(*args: str, timeout: int = 20) -> str:
    """原始 adb 调用；返回 stdout 文本（失败返回空串）。"""
    try:
        result = subprocess.run(
            [_adb_path, "-s", _adb_address, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"adb 调用异常: {exc}")
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.decode("utf-8", errors="replace")


def to_device(x: int, y: int) -> tuple[int, int]:
    """720×1280 坐标系（Maa 截图 / OCR 框）→ 设备像素；``input tap`` 不经过 Maa 的缩放。"""
    return int(round(x * _device_scale)), int(round(y * _device_scale))


def tap(x: int, y: int) -> None:
    dx, dy = to_device(x, y)
    adb("shell", "input", "tap", str(dx), str(dy))


def swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
    a, b = to_device(x1, y1)
    c, d = to_device(x2, y2)
    adb("shell", "input", "swipe", str(a), str(b), str(c), str(d), str(duration_ms))


def long_press(x: int, y: int, duration_ms: int = 1200) -> None:
    swipe(x, y, x, y, duration_ms)


_screen_size: tuple[int, int] | None = None


def screen_size() -> tuple[int, int]:
    """当前设备逻辑分辨率（优先取 override，其次物理）。"""
    global _screen_size
    if _screen_size is None:
        out = adb("shell", "wm", "size", timeout=15)
        m = re.search(r"Override size:\s*(\d+)x(\d+)", out)
        if m is None:
            m = re.search(r"Physical size:\s*(\d+)x(\d+)", out)
        if m is None:
            # 兜底：读不到就按 900×1600（当前实例），至少不崩
            log(f"⚠ 未能读到 wm size（原始输出 {out.strip()[:80]!r}），按 900x1600 处理")
            _screen_size = (900, 1600)
        else:
            _screen_size = (int(m.group(1)), int(m.group(2)))
        log(f"设备分辨率：{_screen_size[0]}x{_screen_size[1]}")
    return _screen_size


def tap_frac(fx: float, fy: float) -> None:
    """按屏幕比例点击：``(0.5, 0.5)`` = 屏幕正中（已为设备像素，不经 _device_scale）。"""
    w, h = screen_size()
    adb("shell", "input", "tap", str(int(round(fx * w))), str(int(round(fy * h))))


def swipe_up() -> None:
    """正文区上滑一屏（纵向滚动模式），避让正文中部/底部的广告与评论热点。"""
    w, h = screen_size()
    x = int(round(0.5 * w))
    y1 = int(round(0.66 * h))
    y2 = int(round(0.22 * h))
    adb("shell", "input", "swipe", str(x), str(y1), str(x), str(y2), "500")


def press_back() -> None:
    adb("shell", "input", "keyevent", "4")


def launch_app() -> None:
    adb("shell", "monkey", "-p", PACKAGE, "-c",
        "android.intent.category.LAUNCHER", "1", timeout=30)


def capture_available() -> bool:
    """ADB 当前能否截到 PNG（正文页 FLAG_SECURE 时为否）。"""
    try:
        result = subprocess.run(
            [_adb_path, "-s", _adb_address, "exec-out", "screencap", "-p"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    data = result.stdout
    return result.returncode == 0 and len(data) > 100 and data.startswith(b"\x89PNG")


def reader_focus() -> str:
    return adb("shell", "dumpsys", "window", timeout=15)


def reader_is_foreground(focus: str | None = None) -> bool:
    """仅当 mCurrentFocus 或 mFocusedApp 明确指向 ReaderPageActivity 时返回 True。"""
    text = reader_focus() if focus is None else focus
    for key in ("mCurrentFocus", "mFocusedApp"):
        lines = [line for line in text.splitlines() if line.strip().startswith(key + "=")]
        if lines:
            return any(
                re.search(r"com\.qq\.reader/(?:com\.qq\.reader)?\.activity\.ReaderPageActivity(?:[\s}])", line)
                for line in lines
            )
    return False


def wait_reader_page(timeout: float = 8.0) -> bool:
    """等待进入 QQ 阅读受保护的正文页。"""
    deadline = time.monotonic() + max(0.5, timeout)
    while time.monotonic() < deadline:
        if reader_is_foreground():
            return True
        time.sleep(0.4)
    return False


_LAST_OCR_CAPTURE_FAILED = False


def ocr_boxes() -> list[tuple[str, tuple[int, int, int, int]]]:
    """用 Maa 截图 + OCR 取全屏文本框。

    为什么不用 uiautomator：QQ 阅读主界面是 Flutter，渲染成单层 canvas，
    `uiautomator dump` 拿不到任何 text 节点（实测返回空），因此原先基于
    UI 层级的「书架」判据必然失败。而 **截图通道是好的**（书架页可截图），
    OCR 能稳定读出「书架」「宇智波：从扉间人柱力开始」等文本。

    Maa 的截图/OCR 走独立通道，不依赖会随命令结束而消失的 adb server，
    比裸 adb 更可靠。
    """
    global _LAST_OCR_CAPTURE_FAILED
    _LAST_OCR_CAPTURE_FAILED = False
    if _client is None:
        return []
    try:
        shot = _client.screencap()
        result = _client.recognize("OCR", {}, shot)
        boxes = list(result.text_boxes())
    except Exception as exc:  # noqa: BLE001 - OCR 失败按「读不到」处理
        _LAST_OCR_CAPTURE_FAILED = True
        log(f"OCR 读取失败：{exc}")
        return []
    # 每次新帧都检查，包括关弹窗、回书架、点击书目和中断恢复的内部复查。
    # 放在异常捕获之外，不能把验证码阻塞吞成空 OCR 后继续普通恢复。
    if any(marker in text for text, _ in boxes for marker in CAPTCHA_MARKERS):
        record_page_evidence("阅读导航检测到验证码", boxes)
        raise ReadingBlockedByCaptcha("阅读导航检测到验证码，停止自动操作并等待人工")
    return boxes


def find_text(
    boxes: list[tuple[str, tuple[int, int, int, int]]], needle: str
) -> tuple[str, tuple[int, int, int, int]] | None:
    """在 OCR 结果里找包含 needle 的框（忽略空白差异）。

    单字符关闭符号（×/X/x）强制排除 Android 状态栏（720x1280 下 y<=35），
    防止把系统通知图标误点为弹窗关闭按钮。
    """
    compact = needle.replace(" ", "")
    is_single_close = compact in {"×", "X", "x"}
    for text, box in boxes:
        if is_single_close and box[1] <= 35:
            continue
        if compact and compact in text.replace(" ", ""):
            return text, box
    return None


def find_any(
    boxes: list[tuple[str, tuple[int, int, int, int]]], needles: tuple[str, ...]
) -> tuple[str, tuple[int, int, int, int]] | None:
    for needle in needles:
        hit = find_text(boxes, needle)
        if hit is not None:
            return hit
    return None


def tap_box(box: tuple[int, int, int, int]) -> None:
    """点 OCR 框中心。box 是 (x, y, w, h)。"""
    x, y, w, h = box
    tap(x + w // 2, y + h // 2)


def dismiss_blocking_dialogs() -> int:
    """关掉拦路弹窗，返回关闭数量。

    三类（2026-09-21 实机遇全）：
      1. 升级提示「安装新版本 / 已下载新版本，是否安装？」—— 必须点「取消」，
         不能点「安装」，否则会改动被测环境版本。
      2. 退出确认「确定退出QQ阅读？」—— 点「取消」。
      3. 运营活动弹窗（中秋找玉兔等）—— 点右上角 X。
      4. 每日弹窗（2026-09-29）：书架居中运营海报点海报下方 X，奖励页
         「签到成功」点「我知道了」，识别见 ``qqreader.page.blocking_popup``。

    只点「取消 / 关闭」类按钮，绝不点确认类，保证不改变被测环境。
    """
    closed = 0
    for _ in range(3):  # 可能连续弹多个
        boxes = ocr_boxes()
        if not boxes:
            return closed
        all_text = " ".join(t for t, _ in boxes)
        # 4) 每日弹窗（2026-09-29 新增）：书架居中运营海报点下方 X，奖励页签到
        #    弹窗点「我知道了」。按版式识别，不依赖每期都变的活动文案。
        #    升级 / 退出确认框叠在上面时先由下面的分支点它的「取消」。
        topmost_dialog = any(
            m in all_text for m in UPGRADE_DIALOG_MARKERS + EXIT_DIALOG_MARKERS
        )
        popup = None if topmost_dialog else find_blocking_popup(boxes)
        if popup is not None:
            label, (x, y) = popup
            tap(x, y)
            log(f"已关闭每日弹窗（点「{label}」@({x},{y})）")
            closed += 1
            time.sleep(2.0)
            continue

        # 书城页的横幅本身就写着「勋章/装扮限时返场」「免费读一年」，不是弹窗。
        # 2026-09-27 实机：把它当活动弹窗后，在书城页盲点 (307,764) / 点任意「X」。
        activity = (
            any(m in all_text for m in ACTIVITY_DIALOG_MARKERS)
            and classify_page(boxes) != "书城"
        )
        is_dialog = (
            any(m in all_text for m in UPGRADE_DIALOG_MARKERS)
            or any(m in all_text for m in EXIT_DIALOG_MARKERS)
            or activity
        )
        if not is_dialog:
            return closed

        hit = find_any(boxes, DISMISS_TEXTS)
        if hit is None:
            # 活动弹窗有时只有图形 X，没有文本：退到右上角固定点
            if activity:
                tap(307, 764)
                log("活动弹窗未见关闭文本，已点右上角关闭位")
                closed += 1
                time.sleep(2.0)
                continue
            log(f"检测到弹窗但找不到关闭按钮：{all_text[:80]!r}")
            return closed

        text, box = hit
        tap_box(box)
        log(f"已关闭拦路弹窗（点「{text}」）")
        closed += 1
        time.sleep(2.0)
    return closed


def dismiss_exit_dialog() -> bool:
    """兼容旧调用：QQ 阅读按返回键偶尔弹「退出QQ阅读」，点取消。"""
    boxes = ocr_boxes()
    if not boxes:
        return False
    all_text = " ".join(t for t, _ in boxes)
    if not any(marker in all_text for marker in EXIT_DIALOG_MARKERS):
        return False
    hit = find_any(boxes, tuple(EXIT_DIALOG_CANCELS))
    if hit is None:
        return False
    text, box = hit
    tap_box(box)
    log(f"检测到退出确认弹窗，已点「{text}」")
    return True


def return_to_capturable(max_backs: int = 6) -> None:
    """离开 FLAG_SECURE 正文页，回到 Maa 能截图的页面。

    实测路径（2026-09-21）：从正文页按返回，第一次退出阅读器回到 App 主页；
    此时若继续按返回会弹「确定退出QQ阅读？」。**弹出该确认框本身就是
    「已经在 App 主页、已可截图」的信号** —— 所以撞到它就点「取消」收手，
    而不是继续按返回（原实现把每次返回都当"要退 App"，连点 6 次后误判失败）。
    """
    if capture_available():
        return
    for attempt in range(1, max_backs + 1):
        press_back()
        time.sleep(1.8)
        # BACK 可能只取消选文或停止自动滚动，正文仍受保护。
        # 此时 Maa OCR 会陷入截屏重连；先确认可截图，再识别退出确认框。
        if not capture_available() and reader_is_foreground():
            continue
        # 出现退出确认框 = 已退到 App 主页（可截图），点取消即可
        if dismiss_exit_dialog():
            time.sleep(1.2)
            if capture_available():
                log(f"已返回可截图页面（返回 {attempt} 次，已取消退出确认）")
                return
            continue
        if capture_available():
            log(f"已返回可截图页面（返回 {attempt} 次）")
            return
    raise RuntimeError("多次返回后 QQ 阅读仍禁止截图")


def is_on_shelf() -> bool:
    """当前是否停在书架页。

    判据必须用**书架页独有**的文本：底部导航栏的「书架」tab 在所有页面都存在，
    单看它会把书城/广场等页面误判成书架（2026-09-21 实测踩过）。
    同时，命中任何 `NON_SHELF_MARKERS` 的社区/发现类页面特征即直接否定。
    """
    return classify_page(ocr_boxes()) == "书架"


def classify_page(boxes: list[tuple[str, tuple[int, int, int, int]]]) -> str:
    """把一帧 OCR 归为「书架 / 书城 / 奖励页 / 弹窗 / 其他 / 无文本」，供判定和失败记录共用。"""
    if not boxes:
        return "无文本"
    # 弹窗遮住书名时 OCR 仍读得到书架文案；不能当成书架去做白名单校验。
    if find_blocking_popup(boxes) is not None:
        return "弹窗"
    texts = [t.replace(" ", "") for t, _ in boxes]
    joined = " ".join(texts)
    if any(marker in joined for marker in NON_SHELF_MARKERS):
        return "其他"
    if any(marker in joined for marker in REWARD_PAGE_MARKERS):
        return "奖励页"
    if sum(marker in joined for marker in BOOKSTORE_MARKERS) >= 2:
        return "书城"
    if any(marker in joined for marker in SHELF_ONLY_MARKERS):
        return "书架"
    if any(SHELF_PROGRESS_PATTERN.search(text) for text in texts):
        return "书架"
    return "其他"


def go_to_shelf_tab(boxes: list[tuple[str, tuple[int, int, int, int]]] | None = None) -> bool:
    """点底部导航栏里 OCR 实际看到的「书架」tab，返回是否判定为书架。

    看不到底部 tab（排行榜等二级页）就不点：旧实现按固定坐标 (89,1242) 盲点，
    2026-09-27 实机在排行榜二级页上点到的是空白处。
    """
    if boxes is None:
        boxes = ocr_boxes()
    tab = next(
        (box for text, box in boxes if text.strip() == "书架" and box[1] >= BOTTOM_NAV_MIN_Y),
        None,
    )
    if tab is None:
        log("未看到底部「书架」tab，不点击")
        return False
    x, y, w, h = tab
    tap(x + w // 2, y + h // 2)
    time.sleep(2.5)
    dismiss_blocking_dialogs()
    return is_on_shelf()


def return_to_shelf(max_backs: int = 4) -> None:
    """确保停在书架页（而不是同样可截图的奖励页/书城页/广场页）。"""
    return_to_capturable(max_backs=max_backs + 2)
    dismiss_blocking_dialogs()
    for attempt in range(0, max_backs + 1):
        boxes = ocr_boxes()
        page = classify_page(boxes)
        if page == "书架":
            if attempt:
                log(f"已返回书架（额外返回 {attempt} 次）")
            return
        if page == "书城":
            # 书城是主页 tab，返回键只会弹「确定退出」；直接点书架 tab 并重新确认。
            if go_to_shelf_tab(boxes):
                log("书城页 → 已点底部「书架」tab 并确认书架")
                return
        if attempt >= max_backs:
            break
        press_back()
        time.sleep(1.5)
        dismiss_blocking_dialogs()
    # 兜底：返回键在「广场/发现」等 tab 上不切页，必须点底部「书架」tab
    if go_to_shelf_tab():
        log("已通过底部「书架」tab 回到书架")
        return
    raise RuntimeError("未能回到 QQ 阅读书架")


# ------------------------------------------------------------- 选书与计时


class BookNotAllowed(RuntimeError):
    """书架上找不到白名单书目 —— 不静默继续，由 main 以 exit(3) 退出。"""


class ReadingBlockedByCaptcha(RuntimeError):
    """选书确认中出现验证码；保留页面，不走普通失败清理。"""


ALLOWED_BOOK_KEYWORDS = ("宇智波",)
FINISHED_BOOK_MARKERS = ("已读完整本", "已读完")
# 本次运行实际使用的书名关键词；GUI「小说书名」经 run_task.py 以 --book 传入。
_allowed_keywords: tuple[str, ...] = ALLOWED_BOOK_KEYWORDS


def parse_book_keywords(raw: str | None) -> tuple[str, ...]:
    """把 ``--book`` 参数拆成关键词；为空时退回默认白名单。

    多个关键词可用 ``/`` 或 ``|`` 分隔，任一命中即可；空白一律忽略，
    与 ``find_text`` 的比较方式一致。
    """
    if not raw:
        return ALLOWED_BOOK_KEYWORDS
    parts = [part.replace(" ", "").strip() for part in re.split(r"[/|｜]", raw)]
    keywords = tuple(part for part in parts if part)
    return keywords or ALLOWED_BOOK_KEYWORDS


def record_page_evidence(
    reason: str,
    boxes: list[tuple[str, tuple[int, int, int, int]]],
    *,
    save_screenshot: bool = True,
) -> None:
    """失败现场：页面类型、完整 OCR 与截图（QQR-55：不能只留下 exit 3）。"""
    page = classify_page(boxes)
    full = " | ".join(t for t, _ in boxes) or "（无文本）"
    log(f"现场记录：{reason}；页面类型={page}；完整 OCR：{full}")
    if not save_screenshot or _client is None or _evidence_dir is None:
        return
    if _adb_path and not capture_available():
        log("现场截图跳过：当前页面禁止截屏，避免 Maa OCR 长时间重连超时")
        return
    try:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = _evidence_dir / "auto_read" / f"{stamp}_{page}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        _client.screencap().save(target)
        log(f"现场截图：{target}")
    except Exception as exc:  # noqa: BLE001 - 证据失败不改变结论
        log(f"现场截图保存失败：{exc}")


def confirm_allowed_book_on_shelf(attempts: int = SHELF_CONFIRM_ATTEMPTS) -> str:
    """先确认真的在书架，再做白名单校验（QQR-55）。

    * 书架列表可能延迟加载：未见书名时先等待并重拍，预算耗尽仍未找到才拒绝；
    * 受控次数内始终确认不了书架 → ``RuntimeError``（exit 2），不当成白名单拒绝；
    * 每次都重新截图确认，不盲点其他书。
    """
    boxes: list[tuple[str, tuple[int, int, int, int]]] = []
    page = "无文本"
    why = "尚未识别到白名单书目"
    for attempt in range(1, attempts + 1):
        boxes = ocr_boxes()
        if any(marker in text for text, _ in boxes for marker in CAPTCHA_MARKERS):
            record_page_evidence("选书确认遇到验证码，等待人工处理", boxes)
            raise ReadingBlockedByCaptcha("选书确认遇到验证码，停止点击并等待人工处理")
        page = classify_page(boxes)
        if page == "书架":
            box, why = locate_allowed_book_ui(boxes)
            if box is not None:
                return why
            if attempt < attempts:
                log(f"第 {attempt}/{attempts} 次：书架尚未识别到指定书名，等待列表加载后重拍")
                time.sleep(SHELF_RECHECK_SECONDS)
            continue
        log(f"第 {attempt}/{attempts} 次确认：当前页面是「{page}」不是书架，回书架后重新确认")
        dismiss_blocking_dialogs()
        try:
            return_to_shelf()
        except ReadingBlockedByCaptcha:
            raise
        except RuntimeError as exc:
            log(f"回书架未成功：{exc}")
    if page == "书架":
        record_page_evidence("等待并重拍后，书架仍未识别到白名单书目", boxes)
        raise BookNotAllowed(f"{why}（{attempts} 次确认后仍未找到）")
    record_page_evidence("多次回书架后仍无法确认书架", boxes)
    raise RuntimeError(f"{attempts} 次回书架后仍无法确认书架（最后页面：{page}）")


def _same_column_below(
    book_box: tuple[int, int, int, int],
    other_box: tuple[int, int, int, int],
    *,
    max_dy: int = 110,
    max_dx: int = 100,
) -> bool:
    dy = other_box[1] - book_box[1]
    return 0 < dy <= max_dy and abs(other_box[0] - book_box[0]) <= max_dx


def is_book_finished_on_shelf(
    boxes: list[tuple[str, tuple[int, int, int, int]]],
    book_box: tuple[int, int, int, int],
) -> bool:
    """判断书架上指定书目框正下方同列是否标有「已读完整本/已读完」。"""
    for text, box in boxes:
        if not _same_column_below(book_box, box):
            continue
        compact = text.replace(" ", "")
        if any(marker in compact for marker in FINISHED_BOOK_MARKERS):
            return True
    return False


def _has_shelf_badge_below(
    boxes: list[tuple[str, tuple[int, int, int, int]]],
    book_box: tuple[int, int, int, int],
) -> bool:
    for text, box in boxes:
        if not _same_column_below(book_box, box):
            continue
        compact = text.replace(" ", "")
        if any(marker in compact for marker in FINISHED_BOOK_MARKERS) or SHELF_PROGRESS_PATTERN.search(compact):
            return True
    return False


def locate_allowed_book_entry(
    boxes: list[tuple[str, tuple[int, int, int, int]]] | None = None,
) -> tuple[tuple[int, int, int, int] | None, str, bool]:
    """在书架上定位白名单书目，返回 ``(box 或 None, 说明, 是否已读完)``。

    多关键词时优先选择未读完的书目；若命中的白名单书目全部已读完，仍保留
    白名单约束返回首个已读完条目并标记 ``finished=True``，由 ``dwell`` 改用
    向后回翻维持阅读计费（2026-12-30 实测：已读完末页继续前翻每段仅计 3 分钟，
    回翻则 5/5 分钟全额结算）。同关键词存在封面字与书名行时优先选带状态行的书名框。
    """
    if boxes is None:
        boxes = ocr_boxes()
    if not boxes:
        return None, "OCR 未读到任何文本", False
    first_finished: tuple[tuple[int, int, int, int], str] | None = None
    for keyword in _allowed_keywords:
        compact_kw = keyword.replace(" ", "")
        if not compact_kw:
            continue
        matches = [
            (text, box)
            for text, box in boxes
            if compact_kw in text.replace(" ", "")
        ]
        if not matches:
            continue
        matches.sort(key=lambda item: 0 if _has_shelf_badge_below(boxes, item[1]) else 1)
        text, box = matches[0]
        finished = is_book_finished_on_shelf(boxes, box)
        message = f"书架书名 OCR {text!r}"
        if not finished:
            return box, message, False
        if first_finished is None:
            first_finished = (box, message)
    if first_finished is not None:
        return first_finished[0], f"{first_finished[1]}（已读完整本）", True
    sample = " | ".join(t for t, _ in boxes[:8]) or "未识别到书名"
    return None, f"书架未识别到白名单书目（允许：{'/'.join(_allowed_keywords)}）：{sample!r}", False


def locate_allowed_book_ui(
    boxes: list[tuple[str, tuple[int, int, int, int]]] | None = None,
) -> tuple[tuple[int, int, int, int] | None, str]:
    """在书架上用 OCR 定位白名单书目，返回 (box 或 None, 说明)。"""
    box, message, _finished = locate_allowed_book_entry(boxes)
    return box, message


def _verify_book_allowed(client=None) -> tuple[bool, str]:
    """书源校验：书架上的目标书是否属于自动阅读白名单。"""
    box, message = locate_allowed_book_ui()
    if box is None:
        return False, f"当前书不在自动阅读白名单: {message}"
    return True, message


def click_target_book(max_attempts: int = 3) -> bool:
    """在书架上确认白名单书目并点击，返回该书是否标记为「已读完整本」。

    判定与点击用的是同一份 OCR 结果，所以 **不可能**点到白名单以外的书
    —— 选书本身就是守门。多次仍识别不到白名单书目时抛 `BookNotAllowed`，
    由 main 以 exit(3) 退出、不静默继续。
    """
    last = ""
    for attempt in range(1, max_attempts + 1):
        dismiss_blocking_dialogs()
        hit_box, message, finished = locate_allowed_book_entry()
        if hit_box is None:
            last = message
            log(f"第 {attempt}/{max_attempts} 次：{message}，回到书架后重试")
            try:
                return_to_shelf()
            except ReadingBlockedByCaptcha:
                raise
            except RuntimeError:
                press_back()
                time.sleep(2.0)
            continue

        if finished:
            res = rewind_finished_book_to_start(
                hit_box,
                _allowed_keywords,
                ocr_boxes=ocr_boxes,
                long_press=long_press,
                tap_box=tap_box,
                press_back=press_back,
                wait_reader_page=wait_reader_page,
                sleep=time.sleep,
                log=log,
            )
            if res.status == RewindStatus.CAPTCHA_BLOCKED:
                raise ReadingBlockedByCaptcha(res.reason)
            if res.status == RewindStatus.REWINDED:
                log(f"已将「已读完整本」书目重置回开头（{res.chapter_label}），改用正向阅读")
                return False
            log(f"已读完整本回跳开头未完成（{res.reason}），回退为向后回翻维持阅读结算")
            try:
                return_to_shelf()
            except ReadingBlockedByCaptcha:
                raise
            except RuntimeError:
                press_back()
                time.sleep(1.5)
            refreshed_box, refreshed_msg, _refreshed_finished = locate_allowed_book_entry()
            if refreshed_box is None:
                last = refreshed_msg
                log(f"第 {attempt}/{max_attempts} 次：回退后未重新定位到白名单书目（{refreshed_msg}）")
                continue
            hit_box = refreshed_box
            message = refreshed_msg

        tap_box(hit_box)
        log(f"已点击白名单书目（{message}）box={hit_box}")
        if finished:
            log("检测到「已读完整本」，本段改用向后回翻维持阅读时长结算")
        if wait_reader_page(8.0):
            return finished
        # 未直接进正文：老版本「查看原文」备用入口（比例坐标，随分辨率换算）
        tap_frac(*VIEW_ORIGINAL)
        log("未直接进入正文页，已点「查看原文」备用入口")
        if wait_reader_page(8.0):
            return finished
        log(f"第 {attempt}/{max_attempts} 次点击后仍未进入正文页")
        last = "点击后未进入正文页"
    raise BookNotAllowed(f"{last}（{max_attempts} 次尝试均失败）")


_WIN_CAPTURE_WARNED = False


def _win_capture():
    """懒加载 Windows 侧抓屏模块（``scripts/win_capture.py``）。

    正文页有 FLAG_SECURE，ADB 截不到图，只能走 Windows 侧抓模拟器窗口。
    win_capture.py 自身对 Pillow 做惰性导入，因此这里必须同时校验 PIL.ImageGrab/ImageChops，
    缺失 Pillow 时优雅降级为 None，避免调用 grab_emulator() 时直接抛 ModuleNotFoundError。
    """
    global _WIN_CAPTURE_WARNED
    try:
        from PIL import ImageChops, ImageGrab  # noqa: F401
        import win_capture  # 直接运行脚本时 scripts/ 已在 sys.path
        return win_capture
    except ImportError as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name != "win_capture":
            if not _WIN_CAPTURE_WARNED:
                _WIN_CAPTURE_WARNED = True
                log(f"Windows 侧抓屏不可用（不影响计时）：{exc}")
            return None
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        try:
            from PIL import ImageChops, ImageGrab  # noqa: F401
            import win_capture
            return win_capture
        except ImportError as exc2:
            if not _WIN_CAPTURE_WARNED:
                _WIN_CAPTURE_WARNED = True
                log(f"Windows 侧抓屏不可用（不影响计时）：{exc2}")
            return None


def probe_auto_scrolling(seconds: float = AUTOREAD_PROBE_SECONDS) -> bool | None:
    """抓两帧比较正文区变化，判断「自动阅读」是否真的在滚动。

    返回 ``True``（在滚）/ ``False``（没动）/ ``None``（无法判断：窗口被遮挡等）。
    """
    wc = _win_capture()
    if wc is None:
        return None
    before = wc.grab_emulator()
    if before is None:
        return None
    time.sleep(seconds)
    after = wc.grab_emulator()
    if after is None:
        return None
    ratio = wc.content_change_ratio(before, after)
    log(f"自动阅读滚动自检：正文区变化 {ratio:.1%}（阈值 {AUTOREAD_PROBE_MIN_RATIO:.0%}）")
    return ratio >= AUTOREAD_PROBE_MIN_RATIO


def _snap():
    """当前模拟器画面（Windows 侧抓屏，绕开 FLAG_SECURE）。"""
    wc = _win_capture()
    if wc is None:
        return None
    return wc.grab_emulator()


def _bottom_ratio(before, after) -> float:
    """下半屏（55%~100%）变化率；工具栏/设置面板/自动阅读浮条都在这一段。

    不能只看正文区（15%~80%）：工具栏是覆盖式的，正文几乎不动，用正文区
    判断会得出「点了没反应」的错误结论（2026-10-25 实测：唤出工具栏时
    全画面变化 1.45%、下半屏 1.59%，而正文区只有 0.0%）。
    """
    wc = _win_capture()
    if wc is None or before is None or after is None:
        return -1.0
    return wc.content_change_ratio(before, after, top_frac=0.55, bottom_frac=1.0)


def _tap_expect(pt: tuple[float, float], label: str, min_ratio: float = 0.01,
                retries: int = 2) -> bool:
    """点一下**并确认这一步真的生效**，不生效就重点。

    老实现把三次点击当一条不可分的中继打出去，中间不检查，所以只要第一下
    落在过渡画面/弹窗上，后面两下就全打在正文里 —— 表现就是「点了没反应」。
    """
    for attempt in range(1, retries + 1):
        before = _snap()
        tap_frac(*pt)
        time.sleep(1.6)
        after = _snap()
        ratio = _bottom_ratio(before, after)
        if ratio < 0:
            log(f"「{label}」已点击（抓屏不可用，无法确认画面变化）")
            return True
        log(f"「{label}」第 {attempt} 次：下半屏变化 {ratio:.2%}")
        if ratio >= min_ratio:
            return True
    log(f"❌「{label}」连续 {retries} 次点击画面均无变化")
    return False


def enable_auto_read() -> bool:
    """点开「自动阅读」，并逐步验证每一步真的生效。

    源逻辑上的坑（2026-10-25 实机确认）：

    1. **自动阅读是开关，不是按钮。** 已经开着的时候再点一次会把它关掉。
       主流程每段都会重新进书，进书后自动阅读状态可能已被保留 —— 老实现
       无条件点击，等于把开着的关掉，然后 probe 到 0.0% 变化再重试，
       又关又开反复。所以这里**先探测**：正文在滚就直接返回，一次都不点。
    2. **工具栏是覆盖层，正文不动。** 判断「这一步生效了吗」必须看下半屏，
       看正文区会恒为 0%（我的上一版就踩了这个坑）。
    3. **每一步都要能单独重试。** 三次点击不能当一条不可分中继。

    入口链（实机逐步确认）：点正文中部唤出工具栏 → 「设置」（第 3 个按钮）
    → 面板居中「自动阅读」→ 面板自动收起，底部出现「自动阅读中 · 设置」浮条。
    """
    # ① 先探测：无 Windows 抓屏时无法核验菜单与滚动变化，跳过盲点直接主动翻页
    if _win_capture() is None:
        log("Windows 侧抓屏不可用，跳过盲点自动阅读，本段直接使用脚本主动翻页")
        return False

    # ② 已经在滚就绝不再点（避免把开启态点成关闭态）
    if probe_auto_scrolling() is True:
        log("✅ 正文已在自动滚动，「自动阅读」本来就是开着的 —— 跳过点击，避免反向关闭")
        return True

    # ② 逐步点击，每步都确认生效
    if not _tap_expect(TOOLBAR_TRIGGER, "唤出底部工具栏"):
        log("工具栏唤不出来，本段回退为脚本主动翻页")
        return False
    if not _tap_expect(BOTTOM_SETTINGS, "打开设置面板"):
        # 工具栏可能刚自动收起，重新唤出再进设置
        if not _tap_expect(TOOLBAR_TRIGGER, "重新唤出工具栏"):
            return False
        if not _tap_expect(BOTTOM_SETTINGS, "打开设置面板"):
            return False
    if not _tap_expect(PANEL_AUTOREAD, "点击自动阅读"):
        return False

    # ③ 端到端确认：正文是不是真的在滚
    if probe_auto_scrolling() is True:
        log("✅ 已开启「自动阅读」（正文在自动滚动）")
        return True

    log("⚠ 点击链走完但正文没滚动，补点一次「自动阅读」")
    tap_frac(*PANEL_AUTOREAD)
    time.sleep(1.6)
    if probe_auto_scrolling() is True:
        log("✅ 已开启「自动阅读」（补点后正文在自动滚动）")
        return True
    log("❌ 「自动阅读」未生效，本段回退为脚本主动翻页")
    return False


def recover_reader_page(attempt: int, max_attempts: int = 2) -> None:
    """正文中断先留证据；只在确认安全页面后重新进入白名单书，验证码不恢复。"""
    focus = reader_focus()
    focus_lines = [line.strip() for line in focus.splitlines()
                   if line.strip().startswith(("mCurrentFocus=", "mFocusedApp="))]
    focus_summary = " | ".join(focus_lines or ["未读到前台焦点"])
    log("正文前台中断：" + focus_summary)
    if "BookRewardFlutterActivity" in focus_summary and _adb_path and not capture_available():
        log("检测到 BookRewardFlutterActivity 阻塞截屏，先返回退出浮层再核验页面")
        press_back()
        time.sleep(1.5)
        if reader_is_foreground():
            return
        if not capture_available():
            try:
                return_to_capturable(max_backs=4)
            except RuntimeError:
                pass
            if reader_is_foreground():
                return
    for check in range(3):
        boxes = ocr_boxes()
        record_page_evidence(
            "阅读正文中断",
            boxes,
            save_screenshot=not _LAST_OCR_CAPTURE_FAILED,
        )
        if any(marker in text for text, _ in boxes for marker in CAPTCHA_MARKERS):
            raise ReadingBlockedByCaptcha("阅读中断后检测到验证码，停止翻页并等待人工")
        if reader_is_foreground():
            return  # 短暂焦点变化已经恢复，重新计满被中断的分钟。
        page = classify_page(boxes)
        if page in ("书架", "书城", "奖励页", "弹窗"):
            if attempt > max_attempts:
                raise RuntimeError("正文重复中断，已耗尽本段受控重入次数")
            dismiss_blocking_dialogs()
            return_to_shelf()
            why = confirm_allowed_book_on_shelf()
            log(f"正文中断恢复 {attempt}/{max_attempts}：{why}")
            click_target_book()
            if not wait_reader_page():
                raise RuntimeError("正文中断恢复后仍未确认前台正文页")
            return
        # UNKNOWN 不点击；重新截图确认，保留具体现场供后续排障。
        if check < 2:
            time.sleep(SHELF_RECHECK_SECONDS)
    raise RuntimeError("正文中断后无法确认安全页面，未继续翻页或累计时长")


def dwell(minutes: int, segment: int, segments: int, autoread: bool = False,
          recoveries: int = 3, reverse_swipe: bool = False) -> None:
    """在正文页停留计时，并在掉出正文页时尝试自愈。

    2026-10-25 改：

    * 「离开正文页」不再直接判整轮失败。老实现一抛 ``RuntimeError``，35 分钟
      任务就因为一次误触广告全废（``已离开正文页`` → exit 2）。现在先尝试
      「返回可截图页 → 回书架 → 重新进书 → 重开自动阅读」，最多 ``recoveries``
      次，仍不行才失败。
    * 自动阅读确实开着时不再叠加上滑（两边同时动会互相打断），只有当自动阅读
      没开起来、或每 ``AUTOREAD_RECHECK_MINUTES`` 分钟复查发现停摆时，才回退
      为脚本主动翻页。
    * 已读完整本书目在末页继续前翻会触发服务端每段 3 分钟上限，``reverse_swipe=True``
      时改为向后回翻 ``(360, 350) -> (360, 1050)``。
    """
    used_recoveries = 0
    for minute in range(1, minutes + 1):
        while True:
            interrupted = False
            for _ in range(3):
                if not reader_is_foreground():
                    interrupted = True
                    break
                if not autoread:
                    if reverse_swipe:
                        swipe(360, 350, 360, 1050, 500)
                    else:
                        swipe(360, 1050, 360, 350, 500)
                time.sleep(18)
                if not reader_is_foreground():
                    interrupted = True
                    break
            if not interrupted:
                time.sleep(6)
                interrupted = not reader_is_foreground()
            if not interrupted:
                break
            used_recoveries += 1
            recover_reader_page(used_recoveries, max_attempts=recoveries)
            if autoread:
                autoread = enable_auto_read()

        # 自动阅读可能中途停摆（换章边界、被弹窗打断），定期复查
        if autoread and minute % AUTOREAD_RECHECK_MINUTES == 0:
            verdict = probe_auto_scrolling(6.0)
            if verdict is False:
                log("自动阅读疑似停摆（多为章末边界），先翻一页跨过去再复查")
                swipe_up()
                time.sleep(3)
                if probe_auto_scrolling(8.0) is True:
                    log("✅ 跨过章末后自动阅读已恢复，继续自动模式")
                else:
                    log("翻页后仍未见滚动，回退为脚本主动翻页")
                    autoread = False
        mode = "自动阅读" if autoread else ("主动回翻" if reverse_swipe else "主动翻页")
        log(
            f"正文停留 第 {segment}/{segments} 段：{minute}/{minutes} 分钟"
            f"（本段剩 {minutes - minute} 分钟，{mode}）"
        )


def segments_for(minutes: int, segment_minutes: int) -> list[int]:
    """把总时长切成每段不超过 segment_minutes 的时长列表。"""
    if segment_minutes < 1:
        raise ValueError("segment_minutes 必须 >= 1")
    out: list[int] = []
    remaining = minutes
    while remaining > 0:
        take = min(segment_minutes, remaining)
        out.append(take)
        remaining -= take
    return out or [0]


def main() -> int:
    global _client, _adb_path, _adb_address, _evidence_dir, _allowed_keywords, _device_scale
    parser = argparse.ArgumentParser(description="QQ 阅读自动阅读（dwell 计时）")
    parser.add_argument("--minutes", type=int, default=30, help="总阅读时长（分钟）")
    parser.add_argument("--config", type=Path, default=ROOT / "configs" / "qqreader.local.json",
                        help="本机配置文件")
    parser.add_argument("--segment-minutes", type=int, default=SEGMENT_MINUTES,
                        help="单段停留上限，默认 15（老版本值）")
    parser.add_argument("--skip-claim", action="store_true",
                        help="完成阅读后不自动领取每日阅读奖励")
    parser.add_argument("--book", default="",
                        help="书架上要读的书名关键词，多个用 / 分隔；默认「宇智波」")
    args = parser.parse_args()
    _allowed_keywords = parse_book_keywords(args.book)
    if args.minutes < 1:
        log("--minutes 必须 >= 1")
        return 2

    config = load_config(args.config)
    from qqreader.runner.exit_codes import EXIT_BLOCKED_BY_CAPTCHA
    _adb_path = config.machine.adb_path
    _adb_address = config.machine.adb_address
    _evidence_dir = Path(config.machine.screenshot_dir)
    # 界面判据与选书改走 Maa 截图 + OCR：QQ 阅读主界面是 Flutter，
    # uiautomator 拿不到 text 节点（实测返回空）；Maa 截图通道正常且
    # 不依赖会随命令结束消失的 adb server。
    from qqreader.maa.factory import build_maa_client

    _client = build_maa_client(config)
    _client.connect()
    log("Maa 通道已连接（截图 + OCR 可用）")
    from qqreader.maa.display import device_scale, query_display
    _device_scale = device_scale(query_display(_adb_path, _adb_address))
    if _device_scale != 1.0:
        log(f"设备分辨率不是 720 宽：adb 点击 / 滑动坐标按 ×{_device_scale:g} 换算")

    plan = segments_for(args.minutes, args.segment_minutes)
    log(f"=== 自动阅读 {args.minutes} 分钟开始（{len(plan)} 段：{plan}）===")
    log(f"目标书名关键词：{'/'.join(_allowed_keywords)}")

    try:
        return_to_capturable()
        for index, dwell_minutes in enumerate(plan, start=1):
            log(f"--- 第 {index}/{len(plan)} 段：{dwell_minutes} 分钟 ---")
            launch_app()
            time.sleep(3.0)
            dismiss_blocking_dialogs()
            return_to_shelf()
            why = confirm_allowed_book_on_shelf()
            log(f"书源校验通过：{why}")
            book_finished = click_target_book()
            autoread = enable_auto_read()
            dwell(dwell_minutes, index, len(plan), autoread=autoread, reverse_swipe=book_finished)
            return_to_capturable()
            log(f"第 {index}/{len(plan)} 段完成，已返回可截图页面")
    except KeyboardInterrupt:
        log("用户中断，尝试返回可截图页面")
        try:
            return_to_capturable()
        except ReadingBlockedByCaptcha as exc:
            log(f"BLOCKED_BY_CAPTCHA：{exc}")
            return EXIT_BLOCKED_BY_CAPTCHA
        except RuntimeError as exc:
            log(f"中断清理失败：{exc}")
        return 130
    except ReadingBlockedByCaptcha as exc:
        log(f"BLOCKED_BY_CAPTCHA：{exc}")
        return EXIT_BLOCKED_BY_CAPTCHA
    except BookNotAllowed as exc:
        log(f"❌ 书源校验/选书失败（exit 3）：{exc}")
        try:
            return_to_capturable()
        except ReadingBlockedByCaptcha as exc:
            log(f"BLOCKED_BY_CAPTCHA：{exc}")
            return EXIT_BLOCKED_BY_CAPTCHA
        except RuntimeError:
            pass
        return 3
    except RuntimeError as exc:
        log(f"❌ 自动阅读失败：{exc}")
        try:
            return_to_capturable()
        except ReadingBlockedByCaptcha as exc:
            log(f"BLOCKED_BY_CAPTCHA：{exc}")
            return EXIT_BLOCKED_BY_CAPTCHA
        except RuntimeError:
            pass
        return 2
    finally:
        if _client is not None:
            _client.close()

    log(f"=== 自动阅读完成：正文页累计停留 {sum(plan)} 分钟 ===")
    if not args.skip_claim:
        claim = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "run_task.py"),
                "--config",
                str(args.config),
                "--task",
                "ClaimOneReward",
                "--timeout-minutes",
                "4",
            ],
            cwd=str(ROOT),
            timeout=5 * 60,
            check=False,
        )
        if claim.returncode != 0:
            log(f"❌ 阅读完成，但自动领取奖励失败（exit={claim.returncode}）")
            return 4
        log("阅读奖励自动领取/已领取状态验证成功")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
