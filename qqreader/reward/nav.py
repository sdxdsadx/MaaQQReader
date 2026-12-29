"""QQ 阅读奖励页统一 OCR 导航。

三个入口只依赖 :class:`qqreader.maa.client.MaaClient` 的截图、OCR、点击、
滑动和返回键能力，可由批处理脚本复用，也便于用假客户端离线回归。

验证码优先于背景奖励页文案：一旦识别到验证码，本模块立即停止点击并返回
失败，把控制权交给 CaptchaGuard，避免遮罩后仍可见的奖励页文字绕过守卫。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from ..maa.client import Box, MaaClient, MaaClientError
from ..page.blocking_popup import find_blocking_popup
from ..page.captcha_markers import CAPTCHA_MARKERS

OcrBox = Tuple[str, Box]
Sleep = Callable[[float], None]

_CAPTCHA_MARKERS = CAPTCHA_MARKERS
_SYSTEM_INSTALL_MARKERS = ("安装未知应用", "允许来自此来源的应用")
_REWARD_MARKERS = (
    "今日已获赠币",
    "今日还可领",
    "已连续签到",
    "每日阅读领赠币",
    "签到提醒",
    "看小视频领好礼",
    "玩游戏领赠币",
    "每看完1次",
    "获奖记录",
    "明日再来",
)
_SHELF_ENTRY_MARKERS = (
    "兑赠币",
    "签到领赠币",
    "分钟领",
    "本周阅读时长",
    # 2026-09-22 实机新版书架：顶部时长卡会显示
    # “38分钟 / 再读10分钟领20赠币”，不再出现旧版入口文案。
    "再读",
)
_INTRO_MARKERS = ("继续阅读", "开始阅读", "免费阅读", "阅读全文")
_BOOKSTORE_MARKERS = ("男生", "女生", "同人", "出版", "听书", "免费", "排行榜", "本周强推", "今日必读", "高分必读", "书库", "全场听书得赠币")
_PROFILE_MARKERS = ("我的账户", "阅币", "阅读故事", "浏览历史", "游戏中心", "付费会员")
_LEVEL_MARKERS = ("用户等级", "等级福利", "提升等级")
_BODY_CHAPTER = re.compile(r"第\s*\d+\s*章")
_SHELF_CHAPTER_PROGRESS = re.compile(r"\d+\s*章\s*/\s*\d+\s*章")
_CLOSE_TEXTS = frozenset(("X", "x", "×"))


def _is_scrolled_shelf(boxes: Sequence[OcrBox]) -> bool:
    """书架下滑后顶部时长领币卡滚出屏幕，仅剩左上角「书架」标题与书籍进度/底栏。"""
    has_top_header = any(
        t.strip().startswith("书架") and b[0] < 220 and b[1] < 130
        for t, b in boxes
    )
    if not has_top_header:
        return False
    if any(_SHELF_CHAPTER_PROGRESS.search(t) for t, _ in boxes):
        return True
    bottom_tabs = {
        t.strip()
        for t, b in boxes
        if b[1] > 1150 and t.strip() in {"书架", "书城", "发现", "我的"}
    }
    return len(bottom_tabs) >= 2

#: 导航失败诊断目录（仓库内约定位置，调用方可用 ``diag_dir`` 覆盖）。
DEFAULT_NAV_DIAG_DIR = (
    Path(__file__).resolve().parents[2] / "runtime" / "screenshots" / "nav_diag"
)
_UNSET: object = object()


class NavOutcome(str, Enum):
    """奖励页导航的结束原因：把验证码 / 设备故障 / 未知页分开，不再只给裸 False。"""

    OK = "ok"
    UNKNOWN = "unknown_page"
    CAPTCHA = "captcha"
    DEVICE = "device_capture_failed"


@dataclass(frozen=True)
class NavStep:
    """导航过程中的一帧：步号、页面归类、OCR 全文，以及仅用于失败留证的截图。"""

    step: int
    page: str
    texts: Tuple[str, ...] = ()
    shot: Optional[object] = None


@dataclass(frozen=True)
class RewardNavResult:
    """一次奖励页导航的完整结果（含失败原因与诊断目录）。"""

    outcome: NavOutcome
    reason: str
    steps: Tuple[NavStep, ...] = ()
    last_ocr: Tuple[str, ...] = ()
    evidence: Optional[Path] = None

    @property
    def ok(self) -> bool:
        return self.outcome is NavOutcome.OK

    @property
    def blocked_by_captcha(self) -> bool:
        return self.outcome is NavOutcome.CAPTCHA

    @property
    def device_failed(self) -> bool:
        return self.outcome is NavOutcome.DEVICE


def _ocr(client: MaaClient) -> List[OcrBox]:
    shot = client.screencap()
    result = client.recognize("OCR", {}, shot)
    return [(text, box) for text, box in result.text_boxes()]


def _joined(boxes: Sequence[OcrBox]) -> str:
    return " ".join(text for text, _ in boxes)


def _contains_any(text: str, markers: Sequence[str]) -> bool:
    return any(marker in text for marker in markers)


def _find(boxes: Sequence[OcrBox], markers: Sequence[str]) -> Optional[OcrBox]:
    for item in boxes:
        if _contains_any(item[0], markers):
            return item
    return None


def _shelf_reward_button(boxes: Sequence[OcrBox]) -> Optional[OcrBox]:
    """优先定位书架顶部时长卡右侧的领币按钮，排除底部悬浮领币图标。"""
    for item in boxes:
        label, (x, y, _, _) = item
        if x >= 420 and y < 1150 and re.fullmatch(r"(?:领\s*\d+\s*赠币|签到领赠币)\s*[>＞›]?", label.strip()):
            return item
    return None


def _tap(client: MaaClient, item: OcrBox) -> bool:
    _, (x, y, width, height) = item
    return client.click(x + width // 2, y + height // 2)


def _sleep(delay: float, sleep: Sleep) -> None:
    if delay > 0:
        sleep(delay)


def _tap_blocking_popup(client: MaaClient, boxes: Sequence[OcrBox]) -> bool:
    """书架运营海报点 X、奖励页签到弹窗点「我知道了」；没有弹窗返回 False。"""
    popup = find_blocking_popup(boxes)
    if popup is None:
        return False
    _, (x, y) = popup
    client.click(x, y)
    return True


def find_row_button(
    client: MaaClient,
    row_markers: Sequence[str],
    labels: Sequence[str],
    *,
    row_gap: int = 45,
    boxes: Optional[Sequence[OcrBox]] = None,
) -> Optional[OcrBox]:
    """重新截图，返回与 ``row_markers`` 同一行（纵向相差 ≤ ``row_gap``）的按钮框。

    奖励页多行都有「立即领取」，只认目标任务那一行；有验证码时返回 None。
    """
    if boxes is None:
        boxes = _ocr(client)
    if _contains_any(_joined(boxes), _CAPTCHA_MARKERS):
        return None
    rows = [box for text, box in boxes if _contains_any(text, row_markers)]
    for text, box in boxes:
        if text.strip() in labels and any(abs(box[1] - row[1]) <= row_gap for row in rows):
            return text, box
    return None


def dismiss_blocking_popup(client: MaaClient) -> Optional[Tuple[str, Tuple[int, int]]]:
    """重新截图；有每日弹窗就点关闭并返回 (按钮, 坐标)，验证码或无弹窗返回 None。

    只点一次，不在这里确认结果：调用方下一步会重新观测页面。
    """
    boxes = _ocr(client)
    if _contains_any(_joined(boxes), _CAPTCHA_MARKERS):
        return None
    popup = find_blocking_popup(boxes)
    if popup is None:
        return None
    client.click(*popup[1])
    return popup


def _classify_page(text: str, boxes: Sequence[OcrBox]) -> str:
    """把一帧 OCR 归类成页面名，只用于诊断；分支判断仍走下面的显式条件。"""
    if _contains_any(text, _CAPTCHA_MARKERS):
        return "验证码"
    if "确定退出QQ阅读" in text:
        return "退出确认框"
    if _contains_any(text, _SYSTEM_INSTALL_MARKERS):
        return "系统安装权限页"
    if _find(boxes, ("放弃奖励", "坚持退出")) is not None:
        return "广告挽留弹窗"
    if find_blocking_popup(boxes) is not None:
        return "弹窗遮罩"
    if _contains_any(text, _REWARD_MARKERS):
        return "奖励页"
    if _shelf_reward_button(boxes) is not None or _find(boxes, _SHELF_ENTRY_MARKERS) is not None or _is_scrolled_shelf(boxes):
        return "书架"
    if sum(marker in text for marker in _BOOKSTORE_MARKERS) >= 2:
        return "书城"
    if sum(marker in text for marker in _PROFILE_MARKERS) >= 2:
        return "我的页"
    if sum(marker in text for marker in _LEVEL_MARKERS) >= 2:
        return "用户等级页"
    if _BODY_CHAPTER.search(text):
        return "正文页"
    if _find(boxes, ("跳过",)) is not None:
        return "开屏页"
    if _find(boxes, _INTRO_MARKERS) is not None:
        return "书籍简介页"
    return "未知页"


def _write_nav_diag(
    diag_dir: Optional[Path],
    outcome: NavOutcome,
    reason: str,
    steps: Sequence[NavStep],
) -> Optional[Path]:
    """失败留证：每一步一张截图 + OCR 全文 + 步号，另写 summary.txt。

    写证据永远不能改变导航结论，任何异常只告警。
    """
    if diag_dir is None:
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder = Path(diag_dir) / f"nav_{stamp}_{outcome.value}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001 - 证据失败不得影响导航结论
        print(f"[nav] WARN 无法创建诊断目录 {folder}: {exc}", flush=True)
        return None
    summary = [f"outcome={outcome.value}", f"reason={reason}", ""]
    for item in steps:
        first = item.texts[0] if item.texts else ""
        summary.append(f"[step {item.step:02d}] page={item.page} first={first}")
    try:
        (folder / "summary.txt").write_text("\n".join(summary), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[nav] WARN summary.txt 写入失败: {exc}", flush=True)
    for item in steps:
        stem = f"step_{item.step:02d}"
        try:
            (folder / f"{stem}.txt").write_text("\n".join(item.texts), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"[nav] WARN {stem}.txt 写入失败: {exc}", flush=True)
        if item.shot is None:
            continue
        try:
            item.shot.save(folder / f"{stem}.png")
        except Exception as exc:  # noqa: BLE001
            print(f"[nav] WARN {stem}.png 写入失败: {exc}", flush=True)
    print(f"[nav] 诊断已保存：{folder}", flush=True)
    return folder


def goto_reward_page_result(
    client: MaaClient,
    *,
    max_steps: int = 12,
    settle_seconds: float = 1.5,
    entry_retap_steps: int = 4,
    sleep: Sleep = time.sleep,
    diag_dir: Optional[Path] = _UNSET,  # type: ignore[assignment]
) -> RewardNavResult:
    """从常见落地页导航到奖励页，返回带失败原因的完整结果。

    分支顺序为：验证码阻塞 → 退出弹窗 → 广告挽留弹窗 → 运营/签到弹窗 → 奖励页确认
    → 开屏跳过 → 简介继续阅读 → 书架奖励入口 → 书城切书架 → 正文页返回。未知页等待
    重拍，不盲返。达到 ``max_steps`` 仍未确认奖励页返回 ``NavOutcome.UNKNOWN``；验证码
    返回 ``NavOutcome.CAPTCHA``；设备截图/识别故障返回 ``NavOutcome.DEVICE``。所有非
    成功结果都会把每一步的截图与 OCR 全文落到 ``diag_dir``，用于复盘「福利页导航假
    阴性」（2026-12-10 / 2026-12-11 连续两天同根因）。

    奖励页文案在遮罩处理完后就立即确认：2026-12-11 实机中福利页自带右上角 X，
    旧顺序先点那个 X，把已经到达的页面又关掉，最终只返回 False。现在奖励页可见且
    没有弹窗遮罩就算到达，不再被页面自身控件带走。

    点过书架入口后 ``entry_retap_steps`` 轮内仍看到书架只等待、不重点：页面切换
    慢时书架会多停留一会儿，过早重点会打开两层奖励页（2026-10-06 实机
    mfa_20261006_205809_33602f6e）。
    """
    if diag_dir is _UNSET:
        diag_dir = DEFAULT_NAV_DIAG_DIR
    steps: List[NavStep] = []

    def finish(outcome: NavOutcome, reason: str) -> RewardNavResult:
        evidence = _write_nav_diag(diag_dir, outcome, reason, steps)
        return RewardNavResult(
            outcome=outcome,
            reason=reason,
            steps=tuple(steps),
            last_ocr=steps[-1].texts if steps else (),
            evidence=evidence,
        )

    def reached() -> RewardNavResult:
        return RewardNavResult(
            outcome=NavOutcome.OK,
            reason="已确认奖励页",
            steps=tuple(
                NavStep(step=item.step, page=item.page, texts=item.texts) for item in steps
            ),
            last_ocr=steps[-1].texts if steps else (),
        )

    steps_since_entry_tap: Optional[int] = None
    shelf_scroll_ups = 0
    for index in range(max_steps):
        if steps_since_entry_tap is not None:
            steps_since_entry_tap += 1
        try:
            shot = client.screencap()
            recognized = client.recognize("OCR", {}, shot)
        except MaaClientError as exc:
            # 2026-12-11 09:56 MAA 内核 adb 截屏 status=4000：设备瞬时故障，
            # 不能当成「页面不存在」，要让上层能分开处理。
            return finish(NavOutcome.DEVICE, f"设备截图/识别失败：{exc}")
        boxes = [(text, box) for text, box in recognized.text_boxes()]
        text = _joined(boxes)
        steps.append(
            NavStep(
                step=index + 1,
                page=_classify_page(text, boxes),
                texts=tuple(item_text for item_text, _ in boxes),
                shot=shot,
            )
        )
        if _contains_any(text, _CAPTCHA_MARKERS):
            return finish(NavOutcome.CAPTCHA, "奖励页导航遇到验证码，已停止点击与返回")

        # 旧领奖导航反复 BACK 会困在退出确认框；先取消，再重新确认背景页。
        if "确定退出QQ阅读" in text:
            cancel = next((item for item in boxes if item[0].strip() == "取消"), None)
            if cancel is None:
                return finish(NavOutcome.UNKNOWN, "退出确认框没有可点的「取消」")
            _tap(client, cancel)
            _sleep(settle_seconds, sleep)
            continue

        # 误点版本更新跳入 Android 系统「安装未知应用」权限页时立即返回，避免滞留超时。
        if _contains_any(text, _SYSTEM_INSTALL_MARKERS):
            client.click_key(4)
            _sleep(settle_seconds, sleep)
            continue

        # 广告退出确认框会透出背景奖励页，必须先处理遮罩。
        give_up = _find(boxes, ("放弃奖励", "坚持退出"))
        if give_up is not None:
            _tap(client, give_up)
            _sleep(settle_seconds, sleep)
            continue
        # 每日弹窗透出背景奖励页 / 书架文案，必须先关掉再确认页面。
        if _tap_blocking_popup(client, boxes):
            _sleep(settle_seconds, sleep)
            continue
        # 遮罩处理完就能看到奖励页文案时立即成功：页面自带的 X / 跳过 / 入口都在
        # 后面，先点它们会把已经到达的福利页关掉（2026-12-11 假阴性根因）。
        if _contains_any(text, _REWARD_MARKERS):
            return reached()

        # 720x1280 顶部 y<=35 为 Android 状态栏（2026-12-28 实机把通知图标误识为 X），
        # 不能当作页面/广告关闭按钮点击。
        close = next(
            (
                item
                for item in boxes
                if item[0].strip() in _CLOSE_TEXTS and 35 < item[1][1] < 400
            ),
            None,
        )
        if close is not None:
            _tap(client, close)
            _sleep(settle_seconds, sleep)
            continue

        skip = _find(boxes, ("跳过",))
        if skip is not None:
            _tap(client, skip)
            _sleep(settle_seconds, sleep)
            continue
        intro = _find(boxes, _INTRO_MARKERS)
        if intro is not None:
            _tap(client, intro)
            _sleep(settle_seconds, sleep)
            continue

        # 书架顶部卡片同时包含说明文案和蓝色“签到领赠币”按钮；说明文案
        # 本身在部分版本不可点击。优先点击按钮，找不到时才退回卡片文案。
        entry = _shelf_reward_button(boxes) or _find(boxes, _SHELF_ENTRY_MARKERS)
        if entry is not None:
            if steps_since_entry_tap is None or steps_since_entry_tap >= entry_retap_steps:
                _tap(client, entry)
                steps_since_entry_tap = 0
            _sleep(settle_seconds, sleep)
            continue

        if shelf_scroll_ups < 3 and _is_scrolled_shelf(boxes):
            shelf_scroll_ups += 1
            client.swipe(360, 380, 360, 1080, 500)
            _sleep(settle_seconds, sleep)
            continue

        bookstore_hits = sum(marker in text for marker in _BOOKSTORE_MARKERS)
        profile_hits = sum(marker in text for marker in _PROFILE_MARKERS)
        bottom_tabs = {
            t.strip()
            for t, b in boxes
            if b[1] > 1150 and t.strip() in {"书架", "书城", "发现", "我的"}
        }
        if bookstore_hits >= 2 or profile_hits >= 2 or (len(bottom_tabs) >= 2 and "书架" in bottom_tabs):
            shelf = next((b for t, b in boxes if t.strip() == "书架" and b[1] > 1150), None)
            if shelf is not None:
                # 底部标签文字可能落在 tab 命中区外缘，点击其上方图标区更稳定。
                client.click(shelf[0] + shelf[2] // 2, shelf[1] - 28)
            else:
                client.click(70, 1250)
            _sleep(settle_seconds, sleep)
            continue

        # 从 DailyLevelAdFlow 结束后若仍停在「用户等级」子页，按 BACK 退回「我的」页再回书架进福利页。
        if sum(marker in text for marker in _LEVEL_MARKERS) >= 2:
            client.click_key(4)
            _sleep(settle_seconds, sleep)
            continue

        # 正文（第 N 章）显式走 BACK；无法确认的页面停止导航，交给
        # 上层页面状态确认。否则刚进入奖励页但 OCR 文案变化时会被关掉。
        if _BODY_CHAPTER.search(text):
            client.click_key(4)
            _sleep(settle_seconds, sleep)
            continue
        # H5 过渡帧可能只有时间、电量符号；在同一预算内等待，不能立刻失败或返回。
        _sleep(settle_seconds, sleep)
    last_page = steps[-1].page if steps else "无画面"
    return finish(NavOutcome.UNKNOWN, f"{max_steps} 步内未确认奖励页（最后页面：{last_page}）")


def goto_reward_page(client: MaaClient, **kwargs: object) -> bool:
    """兼容旧调用：到达奖励页返回 True，否则 False；要看原因用 :func:`goto_reward_page_result`。"""
    return goto_reward_page_result(client, **kwargs).ok  # type: ignore[arg-type]


def ensure_reward_page(
    client: MaaClient,
    *,
    package: str = "com.qq.reader",
    diag_dir: Optional[Path] = _UNSET,  # type: ignore[assignment]
    initial_steps: int = 6,
    retry_steps: int = 12,
    start_wait: float = 3.5,
    sleep: Sleep = time.sleep,
) -> RewardNavResult:
    """进入福利页；若非验证码且非设备故障失败，则冷启一次 App 后重试。"""
    if diag_dir is _UNSET:
        diag_dir = DEFAULT_NAV_DIAG_DIR
    nav = goto_reward_page_result(
        client, max_steps=initial_steps, diag_dir=diag_dir, sleep=sleep
    )
    if not nav.ok and not nav.blocked_by_captcha and not nav.device_failed:
        client.start_app(package)
        _sleep(start_wait, sleep)
        nav = goto_reward_page_result(
            client, max_steps=retry_steps, diag_dir=diag_dir, sleep=sleep
        )
    return nav


def save_screenshot_safe(
    client: MaaClient,
    path: Path,
    *,
    tag: str = "reward",
) -> Optional[Path]:
    """尽力保存截图存证；失败仅告警并返回 None，不中断业务流程。"""
    try:
        shot = client.screencap()
        shot.save(path)
        return path
    except Exception as exc:  # noqa: BLE001 - 存证失败不中断业务判断
        print(f"[{tag}] WARN 截图保存失败 {path.name}: {exc}", flush=True)
        return None


def find_watch_entry(
    client: MaaClient,
    *,
    max_scrolls: int = 8,
    settle_seconds: float = 1.0,
    sleep: Sleep = time.sleep,
) -> Optional[OcrBox]:
    """在奖励页逐屏查找「立即观看」；位于底部时先回到中段。"""
    toward_top: Optional[bool] = None
    for scroll_no in range(max_scrolls + 1):
        boxes = _ocr(client)
        text = _joined(boxes)
        if _contains_any(text, _CAPTCHA_MARKERS):
            return None
        if _tap_blocking_popup(client, boxes):
            # 签到弹窗盖在奖励页上时滑动无效：本轮只关弹窗、不滑动；
            # 仍占用一轮循环，弹窗关不掉时不会无限点击。
            _sleep(settle_seconds, sleep)
            continue
        watch = _find(boxes, ("立即观看",))
        if watch is not None:
            return watch
        if scroll_no < max_scrolls:
            if toward_top is None:
                toward_top = _contains_any(
                    text, ("抽奖回馈", "回到顶部", "连续签到180天", "玩游戏领赠币", "游戏任意充值")
                )
            if toward_top:
                # 手指向下滑，页面内容回到更靠上的视频任务区域。
                client.swipe(360, 400, 360, 1100, 500)
            else:
                client.swipe(360, 1150, 360, 400, 500)
            _sleep(settle_seconds, sleep)
    return None


def back_to_reward(
    client: MaaClient,
    *,
    max_steps: int = 8,
    settle_seconds: float = 1.5,
    sleep: Sleep = time.sleep,
) -> bool:
    """从广告逐层退出到奖励页；优先放弃按钮、顶部 X，最后才 BACK。"""
    for _ in range(max_steps):
        boxes = _ocr(client)
        text = _joined(boxes)
        if _contains_any(text, _CAPTCHA_MARKERS):
            return False

        give_up = _find(boxes, ("放弃奖励", "坚持退出"))
        if give_up is not None:
            _tap(client, give_up)
            _sleep(settle_seconds, sleep)
            continue
        # 每日弹窗透出背景奖励页 / 书架文案，必须先关掉再确认页面。
        if _tap_blocking_popup(client, boxes):
            _sleep(settle_seconds, sleep)
            continue
        # 720x1280 顶部 y<=35 为 Android 状态栏（2026-12-28 实机把通知图标误识为 X），
        # 不能当作页面/广告关闭按钮点击。
        close = next(
            (
                item
                for item in boxes
                if item[0].strip() in _CLOSE_TEXTS and 35 < item[1][1] < 400
            ),
            None,
        )
        if close is not None:
            _tap(client, close)
            _sleep(settle_seconds, sleep)
            continue
        if _contains_any(text, _REWARD_MARKERS):
            return True

        client.click_key(4)
        _sleep(settle_seconds, sleep)
    return False


__all__ = [
    "DEFAULT_NAV_DIAG_DIR",
    "NavOutcome",
    "NavStep",
    "RewardNavResult",
    "back_to_reward",
    "dismiss_blocking_popup",
    "ensure_reward_page",
    "find_row_button",
    "find_watch_entry",
    "goto_reward_page",
    "goto_reward_page_result",
    "save_screenshot_safe",
]
