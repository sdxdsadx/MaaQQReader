"""每日阅读奖励的定向领取与结果验证。"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from ..maa.client import Box, MaaClient
from ..page.blocking_popup import find_blocking_popup

TextBox = tuple[str, Box]


class RewardCaptchaBlocked(RuntimeError):
    """奖励领取遇到验证码，调用方必须停止后续任务。"""


def checked_reward_boxes(client: MaaClient) -> tuple[TextBox, ...]:
    """先检查验证码和遮罩；弹窗关闭得到确认后才返回可点击的页面。"""
    for attempt in range(4):
        shot = client.screencap()
        boxes = client.recognize("OCR", {}, shot).text_boxes()
        if any(marker in text for text, _ in boxes for marker in
               ("安全验证", "拖动下方滑块", "拖动滑块", "滑动验证", "完成拼图")):
            raise RewardCaptchaBlocked("奖励领取遇到验证码，等待人工处理")
        popup = find_blocking_popup(boxes)
        if popup is None:
            return boxes
        if attempt == 3:
            raise RuntimeError("奖励页弹窗关闭后仍存在，停止领取并保留现场")
        client.click(*popup[1])
        time.sleep(1.5)
    raise RuntimeError("奖励页未就绪")

COIN_PATTERN = re.compile(r"今日已获赠币\s*(\d+)")
# 2026-10-23 实机：新版卡片按钮 OCR 为「领20赠币>」
CLAIM_PATTERN = re.compile(r"领\s*\d+\s*赠[币市巾]\s*[>》]?")
# 2026-10-23 实机书架页：「领20赠币>」(y=257) 比卡片标题「本周阅读」(y=270) 更靠上 13px，
# 故卡片判定区间上边界需向上放宽，否则按钮永远落在区间外。
CARD_TOP_MARGIN = 160


@dataclass(frozen=True)
class ReadingRewardClaimResult:
    succeeded: bool
    reason: str
    before_coins: int | None = None
    after_coins: int | None = None
    clicked: int = 0
    before_screenshot: Path | None = None
    after_screenshot: Path | None = None


def parse_coin_total(boxes: Iterable[TextBox]) -> int | None:
    for text, _box in boxes:
        match = COIN_PATTERN.search(text.replace(" ", ""))
        if match:
            return int(match.group(1))
    return None


def reading_card_bounds(boxes: Sequence[TextBox]) -> tuple[int, int] | None:
    # 2026-09-25 的 Maa OCR 把卡片标题末字“币”连续读成“市”。
    # 2026-10-23 实机（奖励中心向下滚动后）OCR 原文：
    #   「每日阅读领赠币」/「今日再读1分钟领20赠币」/「10分钟」「30分钟」「领取」
    # 注意：书架首页也有「本周阅读」，把它当卡片标记会让书架页被判成奖励页
    # （_is_reward_page 也跟着误判），因此这里绝不能匹配「本周阅读」。
    card = next(
        (box for text, box in boxes if re.search(r"每日?阅读领[赠增赞][币市巾]|阅读领[赠增赞][币市巾]|每日阅读.{0,3}赠[币市巾]|领\s*\d+\s*赠[币市巾]", text)),
        None,
    )
    if card is None:
        return None
    top = card[1]
    following = [
        box[1]
        for text, box in boxes
        if box[1] > top and any(marker in text for marker in (
            "每日听书", "每周5天听书", "本周听书", "听书", "看小视频领好礼",
            "玩游戏领赠币", "每日游戏", "等级福利", "限时任务领赠币"))
    ]
    return top, min(following) if following else min(1280, top + 460)


def reading_claim_buttons(boxes: Sequence[TextBox]) -> tuple[TextBox, ...]:
    bounds = reading_card_bounds(boxes)
    if bounds is None:
        return ()
    top, bottom = bounds
    return tuple(
        (text, box)
        for text, box in boxes
        if (text.strip() in {"领取", "立即领取"} or CLAIM_PATTERN.fullmatch(text.strip()))
        and top - CARD_TOP_MARGIN < box[1] < bottom
    )


def reading_rewards_complete(boxes: Sequence[TextBox]) -> bool:
    """卡片上出现明确的“已领”证据才算完成。

    2026-11-17 09:09 实机：同一张「每日阅读领赠币」卡片上同时有
    「今日任务已完成」和两个可点的「领取」，说明该文案只表示“当天的阅读时长
    任务已完成”，与奖励是否领取无关。历史版本据此判定完成，直接跳过了领取。
    """
    bounds = reading_card_bounds(boxes)
    if bounds is None:
        return False
    top, bottom = bounds
    texts = [text for text, box in boxes if top - CARD_TOP_MARGIN <= box[1] < bottom]
    joined = " ".join(texts)
    claimed_count = sum(text.strip() == "已领取" for text in texts)
    return (
        re.search(r"今日已?领\s*\d+\s*赠[币市巾]", joined) is not None
        or claimed_count >= 2
    )


def reading_task_done(boxes: Sequence[TextBox]) -> bool:
    """卡片里是否出现「今日任务已完成」这类阅读任务状态文案。

    只作为“领取后没有可点按钮”时的辅助说明，不能单独证明奖励已到账。
    """
    bounds = reading_card_bounds(boxes)
    if bounds is None:
        return False
    top, bottom = bounds
    return any(
        marker in text
        for text, box in boxes
        if top <= box[1] < bottom
        for marker in ("今日任务已完成", "每日阅读已完成", "今日阅读已完成")
    )


def _boxes(client: MaaClient) -> tuple[TextBox, ...]:
    return checked_reward_boxes(client)


def _click_box(client: MaaClient, box: Box) -> None:
    x, y, width, height = box
    client.click(x + width // 2, y + height // 2)


def _is_reward_page(boxes: Sequence[TextBox]) -> bool:
    text = " ".join(item[0] for item in boxes)
    # 2026-10-23：不再用「本周阅读」判断奖励页——书架首页也有「本周阅读 N 分钟」，
    # 会造成“把书架当奖励页”的死循环。
    return ("今日已获赠币" in text or "每日阅读领赠币" in text
            or "今日还可领" in text
            or re.search(r"今日已?领\s*\d+\s*赠[币市巾]", text) is not None)


def _open_reward_page(client: MaaClient) -> tuple[TextBox, ...]:
    from ..reward.nav import goto_reward_page

    client.start_app("com.qq.reader")
    time.sleep(3)
    # 统一导航优先点真正的时长卡按钮；每步重拍、先处理遮罩，UNKNOWN 不盲返。
    if goto_reward_page(client, sleep=time.sleep):
        return _boxes(client)
    raise RuntimeError("无法从当前页面进入阅读奖励页")


def _reward_entry_box(boxes: Sequence[TextBox]) -> Box | None:
    """书架/首页上的奖励入口，按可靠度排序取第一个。

    2026-10-23 实机书架 OCR：「本周阅读」「493」「分钟」「再读1分钟」「领20赠币>」。
    旧实现用 next() 取“第一个匹配”，会先命中「本周阅读」并点开阅读统计页，
    进不去奖励中心。这里改成显式优先级。
    """
    priorities = (
        lambda text: "兑赠币" in text,
        lambda text: CLAIM_PATTERN.search(text) is not None,
        lambda text: "今日还可领" in text,
        lambda text: "本周" in text and "阅读" in text,
    )
    for matched in priorities:
        for text, box in boxes:
            if matched(text):
                return box
    return None


def _show_reading_card(client: MaaClient, *, down_swipes: int = 6, up_swipes: int = 8) -> tuple[TextBox, ...]:
    """定位「每日阅读领赠币」卡片。

    2026-10-23 实机：从书架点「领20赠币>」进入奖励中心后，签到区在上方，
    阅读卡在**首屏之下**。旧实现只朝顶部方向滑动（swipe 300→1100），
    永远滑不到卡片，于是报「奖励页未找到阅读奖励卡片」。这里先向下找，
    再回顶部向上找，两个方向都覆盖。
    """
    for index in range(down_swipes):
        boxes = _boxes(client)
        if reading_card_bounds(boxes) is not None:
            return boxes
        client.swipe(360, 1100, 360, 320, 500)
        time.sleep(1.1)
    go_top = next(
        (box for text, box in _boxes(client) if text.strip() == "回到顶部"),
        None,
    )
    if go_top is not None:
        _click_box(client, go_top)
        time.sleep(1.2)
    for index in range(up_swipes):
        boxes = _boxes(client)
        if reading_card_bounds(boxes) is not None:
            return boxes
        client.swipe(360, 320, 360, 1100, 500)
        time.sleep(1.1)
    raise RuntimeError("奖励页未找到阅读奖励卡片（已上下各滚动一遍；尝试：每日阅读领赠币 / 领N赠币）")


def _card_rows_visible(boxes: Sequence[TextBox]) -> bool:
    """卡片内能看到档位行（分钟标签或领取/已领取按钮）时返回 True。"""
    bounds = reading_card_bounds(boxes)
    if bounds is None:
        return False
    top, bottom = bounds
    for text, box in boxes:
        if not (top - CARD_TOP_MARGIN <= box[1] < bottom):
            continue
        stripped = text.strip()
        if (stripped in {"领取", "立即领取", "已领取"}
                or CLAIM_PATTERN.fullmatch(stripped)
                or re.search(r"\d+\s*分钟", stripped)):
            return True
    return False


def _reveal_reading_rows(client: MaaClient, boxes: Sequence[TextBox],
                         *, max_swipes: int = 3) -> tuple[TextBox, ...]:
    """把卡片里的 10/30 分钟档位行滚进屏幕。

    2026-11-17 实机：奖励页把「每日阅读领赠币」卡片摆在屏幕最底部，
    首屏只露出标题和「今日任务已完成」，而两档「领取」按钮在屏幕之外。
    旧实现把“看不到按钮”当成“没有奖励可领”，于是从不点击。
    这里用小幅上滑把档位行带进可见区，滑完重新识别卡片。
    """
    for _ in range(max(0, int(max_swipes))):
        if _card_rows_visible(boxes):
            return boxes
        client.swipe(360, 1000, 360, 720, 400)
        time.sleep(1.0)
        boxes = _boxes(client)
        if reading_card_bounds(boxes) is None:
            boxes = _show_reading_card(client)
    return boxes


def _prepare_reading_card(client: MaaClient) -> tuple[TextBox, ...]:
    """定位阅读卡并保证档位行可见，便于随后判定/点击。"""
    return _reveal_reading_rows(client, _show_reading_card(client))


def reading_card_texts(boxes: Sequence[TextBox]) -> tuple[str, ...]:
    """奖励页“每日阅读领赠币”卡片内的 OCR 文案（用于失败诊断）。"""
    bounds = reading_card_bounds(boxes)
    if bounds is None:
        return ()
    top, bottom = bounds
    return tuple(text for text, box in boxes if top - CARD_TOP_MARGIN <= box[1] < bottom)


def _save_evidence(client: MaaClient, path: Path) -> Path | None:
    """保存证据截图：**先写带时间戳的新文件**，固定名只做尽力兼容。

    2026-11-23 实机：固定名 ``reading_reward_after_flow_before.png`` 带了一套非继承的
    显式 ACL，写入报 ``[Errno 13] Permission denied``；而写证据这一步原本没有兜底，
    于是 35 分钟阅读做完后崩在「领取前截图」，20 赠币没领、task exit=2。
    证据截图永远不该把业务判失败，所以：
      1. 时间戳文件名（唯一、永不覆盖）优先，失败只告警；
      2. 固定名作为兼容副本尽力而为，失败只告警；
      3. 返回真正落盘的路径；两者都失败返回 None，调用方如实留空。
    """
    image = client.screencap()
    stamped = path.with_name(
        f"{path.stem}_{time.strftime('%Y%m%d_%H%M%S')}{path.suffix}"
    )
    written: Path | None = None
    try:
        image.save(stamped)
        written = stamped
    except Exception as exc:  # noqa: BLE001 - 证据失败不得中断领取
        print(f"[reading-reward] WARN 证据截图写入失败（时间戳名）{stamped.name}: {exc}",
              flush=True)
    try:
        image.save(path)
        written = written or path
    except Exception as exc:  # noqa: BLE001 - 固定名被占/被拒只告警
        print(f"[reading-reward] WARN 固定名证据跳过 {path.name}: {exc}", flush=True)
    return written


def _refresh_reward_page(client: MaaClient) -> tuple[TextBox, ...]:
    """返回再进入奖励页，让服务器同步后的阅读时长重新渲染。"""
    client.click_key(4)
    time.sleep(1.5)
    _open_reward_page(client)
    return _prepare_reading_card(client)


def claim_reading_rewards(
    client: MaaClient,
    screenshot_dir: Path,
    *,
    evidence_prefix: str = "reading_reward_claim",
    sync_retries: int = 3,
    sync_wait_seconds: float = 20.0,
) -> ReadingRewardClaimResult:
    """领取每日阅读 10/30 分钟两档奖励，并用页面状态或币值增长验收。

    阅读刚结束时服务器可能还没同步阅读时长，此时两档按钮都不可领。
    2026-09-23 实测第 1 次 35 分钟阅读结束约 30 秒后领取即失败，第 2 次
    同一张卡两档都可领。因此没有可领按钮时，等待并刷新奖励页再判定。
    """
    screenshot_dir = Path(screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    # 2026-10-23 实机：新版「本周阅读」卡片就在书架页，奖励中心只有听书/邀请/小视频，
    # 跳过去反而找不到阅读卡。当前页能识别到卡片时就地领取。
    boxes = _boxes(client)
    if reading_card_bounds(boxes) is None:
        _open_reward_page(client)
    boxes = _prepare_reading_card(client)
    for _ in range(max(0, int(sync_retries))):
        if reading_rewards_complete(boxes) or reading_claim_buttons(boxes):
            break
        print(
            "[reading-reward] 阅读奖励暂不可领，等待时长同步后刷新："
            + " / ".join(reading_card_texts(boxes)),
            flush=True,
        )
        time.sleep(float(sync_wait_seconds))
        boxes = _refresh_reward_page(client)
    # 证据截图降级为 WARN：写不进去也继续领奖励（2026-11-23 死因）
    before_path = _save_evidence(
        client, screenshot_dir / f"{evidence_prefix}_before.png")
    before = parse_coin_total(boxes)
    buttons = reading_claim_buttons(boxes)

    # 只有“明确已领”且没有可点按钮时才跳过；2026-11-17 实机同时存在
    # 「今日任务已完成」和两个「领取」，旧实现在这里直接返回成功。
    if reading_rewards_complete(boxes) and not buttons:
        return ReadingRewardClaimResult(
            True,
            "每日阅读奖励已领取，无需重复点击",
            before,
            before,
            before_screenshot=before_path,
            after_screenshot=before_path,
        )
    if not buttons and reading_task_done(boxes):
        # 档位行确实不在页面上（已领完只留任务状态），保留旧行为避免误判失败。
        return ReadingRewardClaimResult(
            True,
            "每日阅读任务已完成且没有可领按钮，按已领取处理",
            before,
            before,
            before_screenshot=before_path,
            after_screenshot=before_path,
        )

    clicked = 0
    # 2026-09-29 实机：最后一帧 OCR 把「今日已获赠币」和数字拆成两个框，读不到
    # 数字；点击过程中每帧都读，保留最后一次读到的值作为领取后的币值。
    after = before
    for _ in range(4):
        buttons = reading_claim_buttons(boxes)
        if not buttons:
            break
        _click_box(client, buttons[0][1])
        clicked += 1
        time.sleep(2)
        boxes = _prepare_reading_card(client)
        coins = parse_coin_total(boxes)
        if coins is not None:
            after = coins

    complete = reading_rewards_complete(boxes)
    remaining = len(reading_claim_buttons(boxes))
    if clicked and not complete and remaining == 0:
        # 领完后卡片可能只去掉按钮、不显示「已领取」，先刷新再看一次，
        # 避免单帧 OCR 掉字把“没领到”当成“领到了”。
        boxes = _refresh_reward_page(client)
        complete = reading_rewards_complete(boxes)
        remaining = len(reading_claim_buttons(boxes))
        coins = parse_coin_total(boxes)
        if coins is not None:
            after = coins

    after_path = _save_evidence(
        client, screenshot_dir / f"{evidence_prefix}_after.png")
    grew = before is not None and after is not None and after > before
    claimed_clear = clicked > 0 and remaining == 0
    if complete or grew or claimed_clear:
        if complete:
            detail = "页面显示已领取"
        elif grew:
            detail = f"赠币 {before} → {after}"
        else:
            detail = f"点击 {clicked} 次后卡片已无领取按钮"
        return ReadingRewardClaimResult(
            True,
            f"每日阅读奖励领取成功：{detail}",
            before,
            after,
            clicked,
            before_path,
            after_path,
        )
    return ReadingRewardClaimResult(
        False,
        "每日阅读奖励未达到可领取状态，或点击后缺少币值/已领取证据；卡片文案："
        + (" / ".join(reading_card_texts(boxes)) or "<未识别到阅读卡>"),
        before,
        after,
        clicked,
        before_path,
        after_path,
    )
