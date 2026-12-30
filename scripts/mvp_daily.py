"""每日固定流程 MVP：阅读 → 领阅读奖励 → 听书 → 广告 → 游戏。

为什么单独写这个编排器，而不是直接用 `daily_all.py`：
`daily_all.py` 走 Daily{Audiobook,Ad,Game}Flow，其中听书依赖一份不存在的
legacy `run_maa_ad.py`（`run_task.py:570` 明写 SKIPPED），所以整条 `daily_all.py`
必然 exit=2；广告/听书/阅读的真实可用实现散在三个脚本里。这个 MVP 只做编排：
每段调**已经实测通过**的实现，各自独立判据、独立落盘，一段失败不影响其它段。

判据（先写对，再看结果；每条都附实测反例，别再退回旧写法）：
  阅读  PASS = auto_read_30min.py exit 0 **且**日志有「自动阅读完成」**且读满 30 分钟**。
               只跑 3 分钟 → SKIP（旧版「跑通就 PASS」，3 分钟也绿，是假绿）
  领奖  PASS = 赠币数字**真涨**。点了但没涨 → SKIP（旧版点一下就 PASS）
  听书  PASS = 进度 mm:ss/mm:ss 向前走，**且**（今日已听 ≥30 分钟 或 本次播满
               1800s 或 福利页显示已完成态）。只播 45 秒 → SKIP。
               （旧判据 `dumpsys audio` 找 state:started 已证伪：设备上有 41 处
               历史残留恒 True；只查 media_session state=3 也不行，退出后仍残留）
  广告  PASS = 礼物真实增长到目标（--ads-full 刷满 12/12）。ads_daily.log 必须是
               **今天**写的，否则跨天读到昨天的 12/12 会直接假 PASS
  游戏  PASS = 挂满 N 分钟后福利页赠币上涨 **或** 卡片变「明日再来/已领取」；
               挂机期间每 60s 抽查，只认「Activity 仍是 H5GameActivity」这一
               正面证据（旧版用 `or not has(书架/书城/我的)` 反证，崩回桌面也判
               还在游戏里）
总 VERDICT：有 FAIL → FAIL；零段 PASS → INCOMPLETE；否则 PASS n/m 段完成。
（旧版「无 FAIL 即 PASS」：2026-10-26 12:34 四段全 SKIP、当天一个任务都没做，
 照样打 VERDICT PASS）

用法：
  python scripts\\mvp_daily.py          # 裸跑 = 按每日任务全长（阅读30/听书30/游戏20/广告刷满）
  python scripts\\mvp_daily.py --quick  # 只验链路：3分钟/60秒/0分钟/1个广告，未达时长的段判 SKIP
  python scripts\\mvp_daily.py --skip-reading --skip-audiobook   # 只跑广告 + 游戏
  python scripts\\mvp_daily.py --skip-reading --game-minutes 20  # 跳过阅读，真挂 20 分钟
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from adb_guard import resolve_device  # noqa: E402
from qqreader.config import load_config  # noqa: E402
from qqreader.maa.factory import build_maa_client  # noqa: E402

# 复用广告 MVP 已经跑通的 OCR / 导航原语，避免重复实现
from mvp_ad_flow import (AdCaptchaBlocked, find, goto_welfare, has, ocr_rows,  # noqa: E402
                         parse_gift, texts)

LOG_DIR = ROOT / "runtime" / "logs" / "daily"
PKG = "com.qq.reader"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 听书链路坐标（Maa 720x1280 空间；实测 2026-10-26 设备 wm size 也是 720x1280，
# 因此这套坐标对 Maa click 与 adb input tap 同时成立）。
# 活体实测（2026-10-26 01:08）：
#   福利页「去听书」按钮 = OCR 文本 (562,450) 中心 ≈ (602,463)
#   专区首排「真人听书·精彩演绎」下第一张卡 = (150,560) → 进详情页
#   详情页播放键 = (360,690) → 进度从 00:00/13:45 走到 00:02/13:44
#   注意 (360,760) 落在底部功能行（加书架/定时/倍速），点了没反应。
AUDIO_ENTRY = (602, 463)        # 福利页「去听书」（OCR 找不到时的兜底）
AUDIO_FIRST_CARD = (150, 560)   # 听书专区首排第一张卡片
AUDIO_PLAY = (360, 690)         # 详情页播放键（实测）
# 游戏链路（2026-10-26 02:54 实测，720x1280）：
#   福利页上滑两屏 → 卡片「玩游戏领赠币+20赠币 / 任一在线游戏20分钟即可领取」
#   卡片右侧按钮「去玩游戏」@ (550, 890)（点卡片文字 (177,935) 无反应）
#   → 弹「游戏中心功能使用说明」：「确认并进入」(473,1205)
#   → H5GameActivity「阅文游戏」：「我已阅读并同意」(266,886)
#   → 底部 tab 首页/福利/在线玩/我的，「在线玩」@ (468,1228)
#   → 在线玩列表每行右侧「在线玩」按钮 → 游戏详情页 → 再点底部「在线玩」真进游戏
GAME_CARD = "玩游戏领赠币"
GAME_ENTRY_BTN = "去玩游戏"
# 进度必须是 "mm:ss/mm:ss"。裸 "1:04" 是状态栏时钟——上一版用它当证据，
# 导致"进度前进=True"的假绿，必须要求带总时长的斜杠格式。
PROGRESS_RE = re.compile(r"(\d{1,2}:\d{2})\s*/\s*(\d{1,2}:\d{2})")


LOG_FILE = LOG_DIR / "mvp_daily.txt"


def log(msg: str) -> None:
    """同时 print 和**自己写 UTF-8 文件**。

    PowerShell 5.1 的 Tee-Object 默认写 UTF-16，跟 Out-File -Encoding UTF8 混用
    会让日志前半 UTF-8、后半 UTF-16 → 全部乱码，监督进程也抓不到关键字。
    """
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "mvp_daily.txt", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def sh(cmd: list, timeout: float = 60) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           errors="replace", creationflags=_NO_WINDOW)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as exc:  # noqa: BLE001
        return f"<{type(exc).__name__}: {exc}>"


# --------------------------------------------------------------- 归位（关键）
# 实现已上移到 adb_guard.ensure_home（mvp_ad_flow 也要用同一套），这里只做转接，
# 保证本文件内的调用自动带上本文件的 log 格式。
def focus_activity(adb: str, dev: str) -> str:
    from adb_guard import focus_activity as _impl
    return _impl(adb, dev)


def ensure_home(adb: str, dev: str, tries: int = 3) -> str:
    """把 QQ 阅读拉回主页（MainFlutterActivity），不杀进程。

    实测（2026-10-26）三种页面都不吃同一种手段，必须 am start launcher + BACK 交替：
      听书页 QRAudioFlutterActivity 吃 BACK、不吃 am start 之外的手段；
      正文页 ReaderPageActivity 只吃 BACK（am start 不 pop 任务栈）；
      广告页 com.byazt.dv.Stub_Standard_Portrait_Activity 同样需要 BACK 退栈。
    """
    from adb_guard import ensure_home as _impl
    return _impl(adb, dev, tries=tries, log=log)


# --------------------------------------------------------------------------- 阅读
def step_reading(minutes: int, py: str, adb: str, dev: str) -> dict:
    log(f"=== 段1 阅读：auto_read_30min.py --minutes {minutes} --skip-claim ===")
    ensure_home(adb, dev)          # 不在书架页时 auto_read 会直接失败退出
    log_path = LOG_DIR / f"reading_{minutes}m.log"
    cmd = [py, str(ROOT / "scripts" / "auto_read_30min.py"),
           "--minutes", str(minutes), "--skip-claim"]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=minutes * 60 + 300,
                       errors="replace", cwd=str(ROOT), creationflags=_NO_WINDOW)
    out = (r.stdout or "") + (r.stderr or "")
    log_path.write_text(out, encoding="utf-8", errors="replace")
    # 实际结束标记（auto_read_30min.py:936）= "=== 自动阅读完成：正文页累计停留 N 分钟 ==="
    finished = "自动阅读完成" in out
    ran_ok = r.returncode == 0 and finished
    # 判据分三档：链路失败=FAIL；跑通但没读满 30 分钟=SKIP（任务没完成，不能算 PASS）；
    # 读满 30 分钟=PASS。旧版只要「跑通」就 PASS，--read-minutes 3 也能绿 —— 假绿。
    if not ran_ok:
        ok = False
    elif minutes < 30:
        ok = None
        log(f"   只读了 {minutes} 分钟（每日任务 30）→ 链路 OK，但不算完成，判 SKIP")
    else:
        ok = True
    log(f"   exit={r.returncode} 出现结束标记={finished} 耗时={time.time() - t0:.0f}s → "
        f"{'SKIP' if ok is None else ('PASS' if ok else 'FAIL')}（日志 {log_path}）")
    return {"step": "reading", "ok": ok, "rc": r.returncode,
            "evidence": {"minutes": minutes, "end_marker": finished,
                         "log": str(log_path)}}


def claim_reading_rewards(client, adb: str, dev: str) -> dict:
    """领每日阅读 10/30 分钟奖励。

    auto_read_30min.py 走的是 --skip-claim（内部调 legacy run_task.py，不可靠），
    所以领奖放到编排层：福利页顶部「10分钟 / 30分钟」两行右侧各有「领取」。
    实测 2026-10-26 02:51 福利页：领取 @ (197,220) 与 (483,220)。
    """
    log("=== 段1b 领每日阅读奖励 ===")
    ensure_home(adb, dev)
    _rows, page_ok = open_welfare(client, adb, dev)
    if not page_ok:
        log("   福利页始终没加载出来 → SKIP")
        if adb:
            ensure_home(adb, dev)
        return {"step": "reading_claim", "ok": None, "skipped": True,
                "evidence": {"page_ok": False}}
    before = _welfare_coins(client, tries=6, gap=2.0)
    # 阅读档位（10分钟/30分钟）的位置随滚动变：福利页顶部时在 y≈1174，上滑一屏后
    # 在 y≈233（2026-10-26 03:14 两次实测）。写死 y 带必然点空 —— 那次「点领取 0 次」
    # 就是这么来的。改为上滑一屏 + 用「10分钟/30分钟」当锚点找它右侧同高的「领取」。
    subprocess.run([adb, "-s", dev, "shell", "input", "swipe",
                    "360", "1000", "360", "470", "280"], capture_output=True,
                   creationflags=_NO_WINDOW)
    time.sleep(2.6)
    got = 0
    for _ in range(3):
        rows = ocr_rows(client)
        clicked = False
        for key in ("10分钟", "30分钟"):
            p = None
            for text, box in rows:          # 精确匹配，避开「每日听书30分钟」子串
                if text.strip() == key:
                    p = box_center(box)
                    break
            if p is None:
                continue
            q, ql = find_band(rows, "领取", p[1] - 45, p[1] + 70,
                              x0=max(0, p[0] - 110), x1=p[0] + 110,
                              exclude=DONE_WORDS)
            if q is None:
                log(f"   「{key}」旁没有「领取」（可能已领）")
                continue
            log(f"   「{key}」→ 点「{ql}」@ {q}")
            client.click(*q)
            time.sleep(3.5)
            got += 1
            clicked = True
            break
        if not clicked:
            break
    after = _welfare_coins(client, tries=6, gap=2.0)
    changed = before is not None and after is not None and after > before
    # 判据只能认赠币真涨。旧版 `ok = got > 0 or changed`：只要点了一下就 PASS，
    # 点到假按钮/点空也一样绿（2026-10-26 领奖虚报「3 次」那次就是这么混过去的）。
    if changed:
        ok = True
        log(f"   点领取 {got} 次，赠币 {before} → {after} → PASS")
    elif got > 0:
        ok = None
        log(f"   点领取 {got} 次，但赠币 {before} → {after} 没涨 → 不算领取成功，判 SKIP")
    else:
        ok = None
        log(f"   没有可点的「领取」，赠币 {before} → {after} → SKIP（今日已领完）")
    if adb:
        ensure_home(adb, dev)
    return {"step": "reading_claim", "ok": True if ok else None,
            "evidence": {"clicks": got, "coins_before": before, "coins_after": after,
                         "coin_gain": changed}}


# --------------------------------------------------------------------------- 听书
def _dev_now(adb: str, dev: str) -> float:
    from datetime import datetime
    out = sh([adb, "-s", dev, "shell", "date", "+%m-%d %H:%M:%S"], 30)
    try:
        return datetime.strptime(out.strip()[:14], "%m-%d %H:%M:%S").timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def audio_playing(adb: str, dev: str) -> bool:
    """是否真的在出声 —— QQ阅读 的 media session 处于 state=3 **且 updated 新鲜**。

    三条被实测证伪的写法（别再退回去）：
      1) dumpsys audio 全文找 "state:started" → 设备上有 41 处历史残留，恒 True（假绿）；
      2) 只取最后一条 "player piid" 行找 state:started → state 在**后续行**，
         那一行本身永远不含它，恒 False（2026-10-26 10:00 实测：
         进度 00:00→00:03→02:53 明明在播，它一路 False）；
      3) 只看 media_session 的 state=3 → QQ阅读 退出后 session 仍留 state=3
         （实测 updated=36046257，几小时前的旧状态），同样会假绿。
    所以必须拿 updated 和当前 elapsedRealtime 比新鲜度。
    """
    ms = sh([adb, "-s", dev, "shell", "dumpsys media_session"], 60)
    if "package=com.qq.reader" not in ms:
        return False
    m = re.search(r"state=PlaybackState \{state=3,[^}]*updated=(\d+)", ms)
    if not m:
        return False
    up = sh([adb, "-s", dev, "shell", "cat /proc/uptime"], 30)
    try:
        now_ms = float(up.split()[0]) * 1000.0
    except Exception:  # noqa: BLE001
        return False
    return 0 <= (now_ms - int(m.group(1))) < 20000


def progress_of(rows) -> str | None:
    joined = " ".join(str(t) for t in rows)
    m = PROGRESS_RE.search(joined)
    return m.group(0) if m else None


def wait_text(client, needle: str, tries: int = 6, delay: float = 2.0):
    """福利页/专区是懒加载的，点完入口立刻截图常常还没有目标文案。"""
    rows = ocr_rows(client)
    for _ in range(tries):
        pt, label = find(rows, needle)
        if pt is not None:
            return pt, rows
        time.sleep(delay)
        rows = ocr_rows(client)
    return None, rows


def scroll_find(client, needle: str, swipes: int = 3):
    """福利页可滚动：入口卡片常被滚到下方，首屏 OCR 永远看不到。

    顺序：等懒加载 → 上滑翻下方 → 都没找到就滑回顶部再查一次。
    （daily_mvp4 听书失败就是这个原因：连进三次福利页，三次「去听书」都在屏幕外）
    """
    pt, rows = wait_text(client, needle, tries=2)
    if pt is not None:
        return pt, rows
    for _ in range(swipes):
        client.swipe(360, 1000, 360, 520, 350)       # 上滑看下面
        time.sleep(1.6)
        rows = ocr_rows(client)
        pt, _ = find(rows, needle)
        if pt is not None:
            log(f"  上滑后找到「{needle}」@ {pt}")
            return pt, rows
    for _ in range(4):
        client.swipe(360, 420, 360, 1150, 350)       # 滑回顶部
        time.sleep(1.2)
    rows = ocr_rows(client)
    pt, _ = find(rows, needle)
    return pt, rows


# 「领取」是「已领取」的子串 —— 领完之后按钮文案变成「已领取」，子串匹配会继续
# 命中，同一次领奖被连点 3 次（2026-10-26 10:41 实测：日志虚报「点领取 3 次」，
# 实际只领了 1 次，白耗 8s）。所有找「领取」的地方都必须排除完成态文案。
DONE_WORDS = ("已领", "明日再来", "已完成", "已获得", "已达标", "已兑换")


def find_band(rows, needle: str, y0: int, y1: int, x0: int = 0, x1: int = 9999,
              exclude=()):
    """在指定 y/x 带内找文本。

    福利页同一屏有多个「领取」「去玩游戏」：全局 find 取最靠下的那个，
    会点到隔壁卡片（实测点「领取」会领错任务）。带内查找才能锁到目标卡片。

    exclude: 命中文本含这些词就跳过，用来排除「已领取」这类完成态按钮。
    """
    best = None
    for text, box in rows:
        if needle not in text:
            continue
        if any(w in text for w in exclude):
            continue
        x, y, w, h = box
        cx, cy = x + w // 2, y + h // 2
        if y0 <= y <= y1 and x0 <= cx <= x1:
            if best is None or y > best[2]:
                best = ((cx, cy), text, y)
    return (best[0], best[1]) if best else (None, None)


def box_center(box):
    x, y, w, h = box
    return (x + w // 2, y + h // 2)


def open_welfare(client, adb: str = "", dev: str = "", tries: int = 3):
    """进福利页，并确认页面真的加载完（出现「今日已获赠币」）。

    goto_welfare 只在命中 WELFARE_KEYS 时算成功；它六轮都点不到会**静默返回
    最后一次 OCR** —— 调用方拿到的是书架/空白，接着所有 find 全落空，表现成
    「领取 0 次」「找不到去听书」「赠币 None」的假失败（2026-10-26 03:02 实测）。
    """
    rows = ocr_rows(client)
    for i in range(tries):
        rows = goto_welfare(client)
        pt, rows2 = wait_text(client, "今日已获赠币", tries=4, delay=1.5)
        if pt is not None:
            return rows2, True
        log(f"   福利页没加载出来（第{i + 1}次）→ 归位重进")
        if adb:
            ensure_home(adb, dev)
    return rows, False


def tap_box(client, box, wait: float = 3.0):
    pt = box_center(box)
    client.click(*pt)
    time.sleep(wait)
    return pt


# 听书任务卡状态（daily_all.py 里同款判据，这里内联，避免 import legacy 模块）
def _nearby_claim(rows, markers=("每日听书", "已听")):
    """与任务卡同一行的「领取/立即领取」按钮框。"""
    cards = [it for it in rows if any(m in it[0] for m in markers)]
    claims = [it for it in rows if it[0].strip() in {"领取", "立即领取"}]
    for _t, card_box in cards:
        near = [c for c in claims if abs(c[1][1] - card_box[1]) < 150]
        if near:
            return near[0]
    return None


def _audiobook_claimed(rows) -> bool:
    """听书卡同排出现「已领20赠币 / 明日再来」= 今天已经领过。"""
    cards = [it for it in rows if "每日听书" in it[0] or "已听" in it[0]]
    done = [it for it in rows
            if "已领20赠币" in it[0] or it[0].strip() == "明日再来"]
    return any(abs(d[1][1] - c[1][1]) < 150 for c in cards for d in done)


def _heard_minutes(rows):
    for text, _box in rows:
        m = re.search(r"已听(\d+)分钟", text)
        if m:
            return int(m.group(1))
    return None


def audiobook_already_done(client):
    """听书任务今天已完成时，入口不再是「去听书」而是同排「立即领取」。

    实测 2026-10-26 02:51 福利页：
        每日听书30分钟+20赠币 / 已听44分钟 / 立即领取 @ (550,444)
    旧代码只在福利页找「去听书」，三轮落空 → 整段假 FAIL。
    返回 (state, evidence)，state ∈ {None, "claimed", "claimed_unverified",
                                    "already", "done_no_button"}
    """
    rows = ocr_rows(client)
    heard = _heard_minutes(rows)
    claim = _nearby_claim(rows)
    if claim is not None:
        _t, box = claim
        pt = tap_box(client, box, wait=4.0)
        after = ocr_rows(client)
        ok = _audiobook_claimed(after)
        log(f"  听书今日已完成（已听 {heard} 分钟）→ 点「立即领取」@ {pt} 领取确认={ok}")
        return ("claimed" if ok else "claimed_unverified"), {"heard_minutes": heard,
                                                            "claim_at": pt, "verified": ok}
    if _audiobook_claimed(rows):
        log(f"  听书今日奖励已领过（已听 {heard} 分钟）")
        return "already", {"heard_minutes": heard}
    if heard is not None and heard >= 30:
        log(f"  听书今日已达 {heard} 分钟，但没有「立即领取」按钮")
        return "done_no_button", {"heard_minutes": heard}
    return None, {"heard_minutes": heard}


AUDIO_CITY_TAB = (247, 1253)      # 底部「书城」
AUDIO_TAB_BAND = (20, 95, 400, 570)  # 书城顶部「听书」tab 的搜索带 (y0,y1,x0,x1)
AUDIO_CHANNEL_KEYS = ("高分必听", "真人听书", "全场听书得赠币", "书库", "播至")
AUDIO_CARD = (150, 545)           # 听书频道首排第一本书


def enter_audio_page(client, adb: str, dev: str):
    """进听书播放页：书城 → 顶部「听书」频道 → 首本书 → 播放页。

    2026-10-26 03:16 实测：这条入口**不依赖福利页任务状态**。福利页的「去听书」
    在任务完成后会变成「明日再来」，卡片本身点了没反应（点 (140,489) 页面完全
    不动），所以旧逻辑在完成态下永远进不去听书页。
    书城顶部固定有「漫剧 | 听书」两个频道，点「听书」@ (477,52) 秒开，
    内有「高分必听 / 真人听书·精彩演绎 / 全场听书得赠币」。
    """
    ensure_home(adb, dev)
    log(f"  书城 tab @ {AUDIO_CITY_TAB}")
    client.click(*AUDIO_CITY_TAB)
    time.sleep(3.2)
    rows = ocr_rows(client)
    if not has(rows, ("漫剧", "听书", "书城")):
        client.click(*AUDIO_CITY_TAB)
        time.sleep(3.0)
        rows = ocr_rows(client)

    y0, y1, x0, x1 = AUDIO_TAB_BAND
    pt, lbl = find_band(rows, "听书", y0, y1, x0=x0, x1=x1)
    if pt is None:
        pt = (477, 52)
        lbl = "听书(兜底)"
    log(f"  顶部「{lbl}」@ {pt}")
    client.click(*pt)
    time.sleep(4.5)
    rows = ocr_rows(client)
    in_channel = has(rows, AUDIO_CHANNEL_KEYS)
    if not in_channel:                        # WebView 懒加载，再给一次机会
        client.click(*pt)
        time.sleep(4.0)
        rows = ocr_rows(client)
        in_channel = has(rows, AUDIO_CHANNEL_KEYS)
    log(f"  听书频道={in_channel}")

    log(f"  点首排书卡 @ {AUDIO_CARD}")
    client.click(*AUDIO_CARD)
    time.sleep(5.0)
    rows = ocr_rows(client)
    in_player = progress_of(rows) is not None or has(rows, ("真人听书", "第1集"))
    return in_channel, in_player, rows


def leave_audio(client, adb: str, dev: str) -> dict:
    """退出听书并停播。

    实测（2026-10-26 03:18）：
      · 播放页 BACK 会弹「将听书加入书架」挽留 → 必须点「取消」(160,1198)
      · 退到书架后再 BACK 会弹「退出QQ阅读?」→ 点「取消」(162,1204)，不能真退
      · 听书的迷你播放条不是每页都有 UI，OCR 抓不到；停播最可靠的是媒体键
        `input keyevent 127`（实测 state=3 → state=2），浮条随之消失
    """
    stopped = False
    for i in range(4):
        client.click_key(4)
        time.sleep(1.6)
        rows = ocr_rows(client)
        if has(rows, ("将听书加入书架",)):
            p, _ = find(rows, "取消")
            if p:
                log(f"  挽留弹窗 → 取消 @ {p}")
                client.click(*p)
                time.sleep(1.5)
            continue
        if has(rows, ("退出QQ阅读",)):
            p, _ = find(rows, "取消")
            if p:
                log(f"  退出确认 → 取消 @ {p}")
                client.click(*p)
                time.sleep(1.2)
            stopped = True
            break
        if has(rows, ("书架", "书城", "我的")) and progress_of(rows) is None:
            stopped = True
            break

    # 停播：媒体键对听书一定生效，比找浮条 UI 可靠
    for _ in range(2):
        subprocess.run([adb, "-s", dev, "shell", "input", "keyevent", "127"],
                       capture_output=True, creationflags=_NO_WINDOW)
        time.sleep(1.2)
        if not audio_playing(adb, dev):
            break
    still = audio_playing(adb, dev)
    log(f"  停播完成={not still}")
    ensure_home(adb, dev)
    return {"left": stopped, "stopped": not still}


def step_audiobook(client, adb: str, dev: str, play_seconds: int) -> dict:
    """听书：福利页「去听书」→ 专区首排卡片 → 详情页播放键 (360,690) → 播放 N 秒。"""
    log(f"=== 段2 听书：进专区 → 选书 → 播放 {play_seconds}s ===")
    ensure_home(adb, dev)                            # 防上一段/上次残留停在播放页
    # goto_welfare 会「自认为成功」（WELFARE_KEYS 在别的页面也能命中，实测出现过
    # 报成功但人还在书架/落地页），所以用福利页独有的「去听书」当落地条件，
    # 三轮进不去才算失败，而不是拿一个过期坐标硬点。
    # 注意：今天听书任务已完成时入口会变成「立即领取」，必须先判完成态再找入口，
    # 否则必然三轮落空 → 假 FAIL（2026-10-26 正式轮就是这么红的）。
    # 这里曾经是「3 轮进福利页找『去听书』，找不到就归位重进」，每轮 ~30s。
    # 但无论找到没找到，下面都改走书城听书频道（福利页卡在完成态下是死的），
    # 而 pt 赋值后从没被读取 —— 纯死代码，白耗 90s + 3 次归位（2026-10-26
    # 09:56 实测：3 轮全落空后才走书城）。现在只进一次福利页拿完成态。
    pt = None
    done_state, done_ev = None, {}
    _wrows, page_ok = open_welfare(client, adb, dev)
    if page_ok:
        done_state, done_ev = audiobook_already_done(client)
        if done_state is None:
            # 实测（2026-10-26 12:40，探针 _probe_welfare_screens.py 翻 5 屏到底）：
            # 听书赠币卡领完之后会**整张撤下**，福利页只剩好评卡/充值卡/抽奖/签到，
            # 所以 heard_minutes 必然读不到。这不是故障，此时只能靠播放时长判定。
            log("   福利页已无听书任务卡（今日领完即撤卡）→ 改用播放时长判定完成度")
    else:
        log("  福利页没加载出来 → 跳过完成态判定，直接走书城听书频道")

    if done_state:
        log(f"  听书任务今日已完成（{done_state}）→ 奖已领；按要求仍进听书页实测播放")

    # 旧路径（福利页「去听书」）只在任务未完成时存在；无论有没有，都改走书城
    # 听书频道 —— 完成态下福利卡片是死的（实测点标题页面纹丝不动）。
    in_zone, in_player, rows = enter_audio_page(client, adb, dev)
    p0 = progress_of(rows)
    if p0 is None and not in_player:
        log("  首本书没进播放页 → 换右侧一张再试")
        client.click(AUDIO_CARD[0] + 160, AUDIO_CARD[1])
        time.sleep(4.5)
        rows = ocr_rows(client)
        p0 = progress_of(rows)
    if p0 is None:                                    # 没进详情页，右移一格再试
        log("  未出现进度条 → 换一张卡再试")
        client.click(AUDIO_FIRST_CARD[0] + 160, AUDIO_FIRST_CARD[1])
        time.sleep(4.5)
        rows = ocr_rows(client)
        p0 = progress_of(rows)
    log(f"  详情页进度={p0}")

    # 详情页可能是「上次播放残留、进来就在播」的状态（实测 03:02/13:44 仍在走），
    # 这时再点一次播放键会把音频暂停 → 进度不动被误判 FAIL。先双采样确认。
    time.sleep(4.0)
    p_tick = progress_of(ocr_rows(client))
    already = bool(p0 and p_tick and p0 != p_tick)
    log(f"  二次采样={p_tick} 已在播放={already}")
    if already:
        p1 = p_tick
        log("  已在播放 → 不再点播放键（点了会暂停）")
    else:
        log(f"  点播放键 @ {AUDIO_PLAY}")
        client.click(*AUDIO_PLAY)
        time.sleep(5.0)
        p1 = progress_of(ocr_rows(client))
    playing = audio_playing(adb, dev)
    log(f"  播放中：进度={p1} audio_playing={playing}")

    # 长时间播放必须分片轮询：旧版直接 time.sleep(1800) 盲等，中途弹「加入书架」
    # 或断流也要等满 30 分钟才发现，白耗半小时还判 FAIL。现在每 60s 抽查进度，
    # 连续 3 次不动即判定播放中断并提前止损（游戏段同款保活思路）。
    p_start = p1          # 锁存起始进度：轮询里 p1 会被刷新，末尾比较必须用这个
    if play_seconds > 90:
        deadline = time.time() + play_seconds
        stalled = 0
        while time.time() < deadline:
            time.sleep(min(60.0, max(1.0, deadline - time.time())))
            rows_i = ocr_rows(client)
            pi = progress_of(rows_i)
            playing_i = audio_playing(adb, dev)
            if pi and pi == p1:
                stalled += 1
                log(f"    轮询：进度停在 {pi}（{stalled}/3）audio={playing_i} "
                    f"剩余 {max(0, int(deadline - time.time()))}s")
                if stalled >= 3:
                    log("  连续 3 次进度不动 → 播放已中断，提前结束")
                    break
            else:
                stalled = 0
                p1 = pi or p1
                log(f"    轮询：进度 {pi} audio={playing_i} "
                    f"剩余 {max(0, int(deadline - time.time()))}s")
    else:
        time.sleep(play_seconds)
    rows2 = ocr_rows(client)
    p2 = progress_of(rows2)
    still = audio_playing(adb, dev)
    # 判据：进度必须是真实的 mm:ss/mm:ss，且离开 00:00 并向前走
    advanced = bool(p_start and p2 and p_start != p2 and not p2.startswith("00:00"))
    # 链路证据（进度前进）≠ 任务完成。每日听书任务要求 30 分钟，靠福利页
    # 「已听N分钟」判定；今日累计已听够 30 分钟，或本次真播满 30 分钟，才算 PASS。
    # 否则只证明链路通 → SKIP（旧版播 45 秒就判 PASS，属于假绿）。
    heard = (done_ev or {}).get("heard_minutes")
    # 注意 heard 可能为 None：听书卡领过之后会撤下/变成「已领20赠币」，这时
    # 读不到「已听N分钟」（2026-10-26 12:33 实测 heard=None）。所以**完成态**
    # 同样是任务完成的证据，否则今天明明已听够 69 分钟也会被判 SKIP。
    done_ok = ((heard is not None and heard >= 30)
               or done_state in ("claimed", "already", "claimed_unverified"))
    if not advanced:
        ok = False
    elif done_ok or play_seconds >= 1800:
        ok = True
    else:
        ok = None
        log(f"  已听 {heard} 分钟 < 30 且本次只播 {play_seconds}s → 任务未完成，判 SKIP")
    log(f"  复核：进度={p2} audio={still} 前进={advanced} 已听={heard}分钟 "
        f"完成态={done_state} → {'SKIP' if ok is None else ('PASS' if ok else 'FAIL')}")

    # 收尾：退出播放页（挽留/退出确认都要点取消）→ 媒体键停播 → 归位
    left = leave_audio(client, adb, dev)
    return {"step": "audiobook", "ok": ok,
            "evidence": {"in_zone": in_zone, "p0": p0, "p1": p1, "p2": p2,
                         "audio_playing": still, "advanced": advanced,
                         "play_seconds": play_seconds, "done_state": done_state,
                         **done_ev, **left}}


# --------------------------------------------------------------------------- 广告
GIFT_PAIR_RE = re.compile(r"礼物：\((\d+),\s*(\d+)\)\s*→\s*\((\d+),\s*(\d+)\)")
GIFT_SINGLE_RE = re.compile(r"礼物：\s*\((\d+),\s*(\d+)\)")
GIFT_FINAL_RE = re.compile(r"礼物：(?:None|\(\d+,\s*\d+\))\s*→\s*\((\d+),\s*(\d+)\)$", re.MULTILINE)


# --- 子进程输出解码 / PARSE_ERROR（2026-11-22 修复：外层读不到内层结果）---------


def _repair_mojibake(txt: str) -> str:
    """UTF-8 字节被按 GBK 解码会得到「绀煎搧」这类乱码；能还原就还原。"""
    if "礼物" in txt or "绀煎搧" not in txt:
        return txt
    try:
        fixed = txt.encode("gbk", "ignore").decode("utf-8", "ignore")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return txt
    return fixed if "礼物" in fixed else txt


# --- 广告空转收敛与超时边界（2026-11-29 调优）-----------------------------------
#: 单轮 mvp_ad_flow.py 子进程超时（秒）：覆盖 35s 观看 + 最慢 180s 滑块求解 + 导航冗余，
#: 从 480s（8 分钟）收紧至 270s（4.5 分钟），减少单轮卡死空等。
AD_ROUND_TIMEOUT_SECONDS = 270
#: 连续 N 轮返回 AD_INVENTORY_UNAVAILABLE（无二次计时/无结算素材）即提前停止，
#: 避免实机连续 36 轮空转 31–45 分钟；普通无涨干广告不触发此熔断。
AD_INVENTORY_CONSECUTIVE_LIMIT = 3
#: 连续 N 轮单次子进程超时即提前收尾，避免整批无限重试。
AD_ROUND_TIMEOUT_CONSECUTIVE_LIMIT = 2
#: 单独运行 mvp_daily.py 时广告段默认总超时（分钟）。
DEFAULT_AD_FLOW_TIMEOUT_MINUTES = 30.0


def _decode_console(raw: bytes | str) -> tuple[str, str]:
    """按字节显式解码子进程输出：先 UTF-8，再 GBK，绝不用默认 locale。"""
    if isinstance(raw, str):
        return _repair_mojibake(raw), "str"
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    for codec in ("utf-8", "gbk"):
        try:
            return _repair_mojibake(raw.decode(codec)), codec
        except UnicodeDecodeError:
            continue
    return _repair_mojibake(raw.decode("utf-8", "replace")), "utf-8?replace"


def _combine_console_output(stdout, stderr) -> bytes | str:
    """兼容真实 bytes 输出与单元测试中的 str 桩输出。"""
    if isinstance(stdout, str) or isinstance(stderr, str):
        def _to_str(chunk) -> str:
            if not chunk:
                return ""
            if isinstance(chunk, bytes):
                return _decode_console(chunk)[0]
            return str(chunk)

        return _to_str(stdout) + _to_str(stderr)
    return (stdout or b"") + (stderr or b"")


def _record_parse_error(attempts: int, codec: str, rc, last: str, run_log: Path) -> None:
    """解析失败必须留证据，并且不得被当成「这一轮没涨」。"""
    lines = [ln for ln in last.splitlines() if ln.strip()]
    tail = "\n".join(lines[-15:])
    try:
        with open(run_log, "a", encoding="utf-8") as f:
            f.write(f"\n----- PARSE_ERROR 第{attempts}次：decode={codec} rc={rc} -----\n")
            f.write(tail + "\n")
    except OSError:
        pass
    log(f"   PARSE_ERROR 第{attempts}次：内层输出解析不出礼物计数"
        f"（decode={codec}，rc={rc}），原文末尾已追加到 {run_log}")





def live_gift_count(client):
    """读**当前页面**的「礼物 (n/12)」实时值；读不到返回 None（绝不用 12/0 顶替）。

    2026-11-24（连续第 3 天同一故障）：旧实现只解析 ads_daily.log，日志还没写
    或写的是昨天的数时读成 None，上层 cap 默认 12、start 默认 0 —— 页面实数
    2/12 被当成 0/12，目标按 12 算，白刷一整天。
    """
    if client is None:
        return None
    for attempt in range(3):
        try:
            rows = ocr_rows(client)
        except Exception:  # noqa: BLE001
            rows = []
        gift = parse_gift(rows)
        if gift is not None:
            return gift
        try:
            if attempt == 0:
                goto_welfare(client)
                time.sleep(2.0)
            else:
                client.swipe(360, 1150, 360, 500, 400)
                time.sleep(1.5)
        except Exception:  # noqa: BLE001
            time.sleep(1.0)
    return None


def _gift_count(path: Path = None, client=None):
    """礼物计数：给了 client 就读**当前页面实时 OCR**，否则才读日志。

    读不到一律返回 None —— 上层不许再把 None 当成 0/12 去定目标。
    读日志时必须校验是**今天**写的：礼物每天 0 点重置，但 ads_daily.log 会留着
    昨天的「礼物：(12,12)」，不校验日期就会跨天假绿。
    """
    if client is not None:
        return live_gift_count(client)
    if path is None:
        return None
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    today = time.strftime("%Y-%m-%d")
    if time.strftime("%Y-%m-%d", time.localtime(mtime)) != today:
        return None
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    pairs = GIFT_PAIR_RE.findall(txt)
    if pairs:
        _a, _b, c, d = pairs[-1]
        return int(c), int(d)
    singles = GIFT_SINGLE_RE.findall(txt)
    if singles:
        return int(singles[-1][0]), int(singles[-1][1])
    return None


def step_ads(py: str, target: int, full: bool = False, config_path=None,
             client=None, timeout_seconds: float | None = None) -> dict:
    """广告：--ads N 新增 N 个；--ads-full 一直刷到今日上限（12/12）。

    mvp_ad_flow 每拿到 1 个就 VERDICT PASS 收工（内部 break），所以在它外面循环。
    否则 `--ads 8` 实际只涨 1 个 —— 2026-10-26 正式轮「礼物 5→6」就是这么来的。
    """
    log_path = LOG_DIR / "ads.log"
    run_log = LOG_DIR / "ads_daily.log"
    # 2026-11-24：目标数字必须来自**当前页面的实时 OCR**，不再拿旧日志或 12 兜底。
    cur = _gift_count(client=client) if client is not None else None
    if cur is None:
        log("   ⚠️ 福利页实时礼物计数读不到 → 目标改由内层按页面实数判定"
            "（不再默认 12/0）")
        cap = None
        start_n = None
        want = 0 if full else max(1, target)
        goal = None
        mode = ("刷满上限（实时读数不可用，按内层页面实数）" if full
                else f"新增 {want} 个")
    else:
        cap, start_n = cur[1], cur[0]
        want = max(1, cap - start_n) if full else max(1, target)
        goal = min(start_n + want, cap)
        mode = f"刷满上限（{start_n}/{cap}）" if full else f"新增 {want} 个"
    log(f"=== 段3 广告：{mode} → 目标 {goal if goal is not None else '按页面实数'} ===")
    log(f"   起始礼物={cur}")
    if not full and start_n is not None and cap is not None and start_n >= cap:
        log(f"   今日礼物已满 {start_n}/{cap} → 无需再刷")
        return {"step": "ads", "ok": True,
                "evidence": {"already_full": True, "final": start_n, "cap": cap}}

    gains, attempts, dry = 0, 0, 0
    run_log.parent.mkdir(parents=True, exist_ok=True)
    run_log.write_text("", encoding="utf-8")
    parse_errors = 0
    restarts_used = 0      # 只统计内层实际重启次数（额度由 mvp_ad_flow 分账）
    inventory_unavailable_streak = 0
    round_timeout_streak = 0
    total_timed_out = False
    deadline = (
        time.monotonic() + float(timeout_seconds)
        if timeout_seconds is not None and float(timeout_seconds) > 0
        else None
    )
    last = ""
    quota_full = False
    final_count = None
    for i in range(36 if full else min(want * 4 + 6, 36)):
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                total_timed_out = True
                log(f"   广告段达到总超时上限（{float(timeout_seconds) / 60.0:g} 分钟），停止后续空跑")
                break
            round_timeout = min(float(AD_ROUND_TIMEOUT_SECONDS), max(5.0, remaining))
        else:
            round_timeout = AD_ROUND_TIMEOUT_SECONDS
        attempts = i + 1
        # 2026-11-24：第一次就带 --bounded-restart。启动残留清理必须有这个开关
        # 才有权重启，否则前两轮只能 exit 3 白跑（11-24 10:01 的残留清理就是被
        # 这个条件挡掉的，结果额度全被下轮花掉）。额度已在 mvp_ad_flow 按用途
        # 分账并有硬上限（residue 1 次 / deadpage 3 次，跨进程令牌），不会退化成
        # 无限重启。
        bounded = True
        try:
            r = subprocess.run([py, str(ROOT / "scripts" / "mvp_ad_flow.py"),
                                "--config", str(config_path or ROOT / "configs" / "qqreader.local.json"),
                                "--mode", "browse", "--wait", "35",
                                "--rounds", "1", "--allow-close",
                                "--tag", "daily", *(["--stop-at-quota"] if full else []),
                                *(["--bounded-restart"] if bounded else [])],
                               capture_output=True, timeout=round_timeout,
                               cwd=str(ROOT),
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                               creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired as exc:
            round_timeout_streak += 1
            dry += 1
            inventory_unavailable_streak = 0
            last, _codec = _decode_console(_combine_console_output(exc.stdout, exc.stderr))
            last = last.replace("\r\n", "\n").replace("\r", "\n")
            with run_log.open("a", encoding="utf-8", errors="replace") as fh:
                fh.write(
                    f"{'' if attempts == 1 else chr(10)}"
                    f"===== 第{attempts}次（TIMEOUT >{round_timeout:g}s）=====\n{last}"
                )
            log(
                f"   第{attempts}次：单轮广告超过 {round_timeout:g}s 超时"
                f"（连续 {round_timeout_streak}/{AD_ROUND_TIMEOUT_CONSECUTIVE_LIMIT} 次）"
            )
            if round_timeout_streak >= AD_ROUND_TIMEOUT_CONSECUTIVE_LIMIT:
                log_path.write_text(last, encoding="utf-8", errors="replace")
                reason = (
                    f"AD_ROUND_TIMEOUT：连续 {round_timeout_streak} 轮单次广告超过 "
                    f"{round_timeout:g}s，提前停止空跑"
                )
                log(f"   {reason}")
                return {
                    "step": "ads",
                    "ok": False,
                    "rc": 11,
                    "evidence": {
                        "want": want,
                        "goal": goal,
                        "start": start_n,
                        "gains": gains,
                        "final": final_count if full else _gift_count_from_text(last),
                        "attempts": attempts,
                        "parse_errors": parse_errors,
                        "round_timeouts": round_timeout_streak,
                        "reason": reason,
                        "log": str(run_log),
                    },
                }
            continue
        round_timeout_streak = 0
        last, codec = _decode_console(_combine_console_output(r.stdout, r.stderr))
        last = last.replace("\r\n", "\n").replace("\r", "\n")
        with run_log.open("a", encoding="utf-8", errors="replace") as fh:
            fh.write(
                f"{'' if attempts == 1 else chr(10)}"
                f"===== 第{attempts}次（exit={r.returncode}）=====\n{last}"
            )
        if r.returncode == 21 or "BLOCKED_BY_CAPTCHA:" in last:
            log_path.write_text(last, encoding="utf-8", errors="replace")
            raise AdCaptchaBlocked("BLOCKED_BY_CAPTCHA: 验证码阻塞，需人工；日志=" + str(run_log))
        if "BOUNDED_RESTART_USED" in last:
            restarts_used += 1
            log(f"   第{attempts}次：内层执行了受控重启（本批次已用 {restarts_used} 次，"
                f"额度由 mvp_ad_flow 按用途分账）")
        # 23 = mvp_ad_flow.EXIT_DEAD_PAGE：广告死页且本批受控重启额度已用尽。
        # 必须停轮：再重试也不会重启，只会把剩余轮数空转掉。
        if r.returncode in (2, 3, 5, 23):
            log_path.write_text(last, encoding="utf-8", errors="replace")
            if r.returncode == 23:
                log("广告死页且本批受控重启额度已用尽（exit=23），停止本轮，保留现场，不再重试")
            elif r.returncode == 5:
                log("福利页基线读不出（exit=5），停止本轮，保留现场")
            else:
                log("广告入口或设备未就绪，停止本轮，保留现场，禁止快速反复点击")
            return {"step": "ads", "ok": False, "rc": r.returncode,
                    "evidence": {"attempts": attempts, "final": None, "log": str(run_log)}}
        if full:
            # Midnight resets the in-app count, independent of GameFlow's day.
            # Only the latest welfare-page reading can establish a full quota.
            match = GIFT_FINAL_RE.search(last)
            final_count = int(match[1]) if match else None
            if match:
                goal = int(match[2])
            now = final_count
            if final_count is None and "计数已满" in last:
                # 内层自己已判定福利页计数已满：以它作为达标依据（目标仍是 12/12）。
                final_count = now = goal if goal > 0 else cap
            elif final_count is None:
                parse_errors += 1
                _record_parse_error(attempts, codec, r.returncode, last, run_log)
            quota_full = goal is not None and final_count == goal > 0
        else:
            now = _gift_count_from_text(last)
            if now is None:
                parse_errors += 1
                _record_parse_error(attempts, codec, r.returncode, last, run_log)
        got = "礼物增加=True" in last
        if now is None:
            log(f"   第{attempts}次：PARSE_ERROR（内层输出无礼物计数，decode={codec}） 礼物增加={got}")
        else:
            log(f"   第{attempts}次：{now} 礼物增加={got}")
        if got:
            gains += 1
            dry = 0
            inventory_unavailable_streak = 0
        else:
            dry += 1
            if "AD_INVENTORY_UNAVAILABLE" in last:
                inventory_unavailable_streak += 1
            else:
                inventory_unavailable_streak = 0
        if not full and gains >= want:
            log(f"   新增达标 +{gains} → {now}/{goal}")
            break
        if quota_full or (not full and now is not None and goal is not None
                          and now >= goal):
            log(f"   数量已达标 {now}/{goal}")
            break
        if inventory_unavailable_streak >= AD_INVENTORY_CONSECUTIVE_LIMIT:
            log_path.write_text(last, encoding="utf-8", errors="replace")
            reason = (
                f"AD_INVENTORY_UNAVAILABLE：连续 {inventory_unavailable_streak} 轮均为"
                "无二次计时/无结算素材，提前收敛停止空跑"
            )
            log(f"   {reason}")
            return {
                "step": "ads",
                "ok": False,
                "rc": r.returncode or 4,
                "evidence": {
                    "want": want,
                    "goal": goal,
                    "start": start_n,
                    "gains": gains,
                    "final": final_count if full else _gift_count_from_text(last),
                    "attempts": attempts,
                    "parse_errors": parse_errors,
                    "inventory_unavailable_streak": inventory_unavailable_streak,
                    "reason": reason,
                    "log": str(run_log),
                },
            }
        if dry and dry % 3 == 0:
            log(f"   连续 {dry} 次没涨, 下一轮重新进入广告入口, 仍以目标计数验收")
        # No dry-streak cutoff: individual no-fill ads are not quota evidence.
        # The loop budget and the caller's independent timeout remain bounded.

    if full:
        final = final_count
        ok = quota_full
    else:
        final = _gift_count_from_text(last)
        if final is None and start_n is not None:
            final = start_n + gains
        ok = gains >= want or (goal is not None and start_n is not None
                               and goal > start_n and final is not None
                               and final >= goal)
    reason = None
    if not ok and total_timed_out:
        reason = f"AD_FLOW_TIMEOUT：广告段达到总超时上限（{float(timeout_seconds) / 60.0:g} 分钟）"
    elif not ok and parse_errors and parse_errors >= attempts:
        reason = f"PARSE_ERROR：{attempts} 轮内层输出都没有解析出礼物计数（原文见 {run_log}）"
    suffix = f" 原因={reason}" if reason else ""
    log(f"   累计新增 {gains} 个，最终 {final}/{goal} → {'PASS' if ok else 'FAIL'}{suffix}（日志 {run_log}）")
    return {"step": "ads", "ok": ok, "rc": 11 if (not ok and total_timed_out) else 0,
            "evidence": {"want": want, "goal": goal, "start": start_n,
                         "gains": gains, "final": final,
                         "attempts": attempts, "parse_errors": parse_errors,
                         "reason": reason, "log": str(run_log)}}


def _gift_count_from_text(txt: str):
    pairs = GIFT_PAIR_RE.findall(txt)
    if pairs:
        return int(pairs[-1][2])
    singles = GIFT_SINGLE_RE.findall(txt)
    if singles:
        return int(singles[-1][0])
    return None


# --------------------------------------------------------------------------- 游戏
# H5 游戏的启动/适龄覆盖层文案。这些**不是**登录要求 —— 旧版把它们和「登录/实名」
# 混在一个判据里，导致刚进游戏就判 SKIP（2026-10-26 03:29 游戏内、03:31 详情页，
# 连续两次假羊，实际游戏是能玩的）。
GAME_SPLASH = ("适龄提示", "CADPA", "抵制不良游戏", "抵制不良", "审批文号",
               "出版物号", "适度游戏益", "著作权人", "拒绝盗版游戏")
GAME_LOGIN_FORM = ("微信登录", "QQ登录", "手机号登录", "账号登录", "授权登录",
                   "验证码登录", "请登录", "实名认证", "输入手机号", "账号密码")


def _splash_agree(rows):
    """在「适龄提示 / 用户协议」页找真正的「同意」按钮，返回 (坐标, 文案)。

    实测结构（2026-10-26 03:47 第 3 个在线游戏，720x1280）：
        拒绝  y=738 x=197 w=69 h=40
        同意  y=738 x=448 w=70 h=40   ← 点 (483,758) 即过关进到游戏画面
    **必须精确匹配「同意」二字**：页面里还有「与同意用户协议和隐私政策保护。」
    这种长句，点它完全没反应（已白试一次）。
    第 1 个游戏是「我已详细阅读并同意」+「登录游戏」型，勾选框在文案左侧约 28px。
    """
    refuse = None
    for text, box in rows:
        t = str(text).strip()
        b = list(box) + [0, 0, 0, 0]
        if t in ("拒绝", "不同意"):
            refuse = b
        elif t in ("同意", "同意并进入", "同意并登录", "同意并继续", "同意进入"):
            return (b[0] + b[2] // 2, b[1] + b[3] // 2), t
    if refuse is not None:
        return (refuse[0] + 200, refuse[1] + refuse[3] // 2), "拒绝右侧(推定同意)"
    for text, box in rows:
        if "我已详细阅读并同意" in str(text):
            b = list(box) + [0, 0, 0, 0]
            return (max(20, b[0] - 28), b[1] + b[3] // 2), "勾选框"
    return None, ""


def leave_game(client, adb: str, dev: str) -> dict:
    """退出 H5 游戏，处理「确定退出游戏」确认框。

    H5GameActivity 里 BACK 会先弹确认框（不同游戏文案不同），必须点确认才真退；
    连按 BACK 不点确认会一直卡在框里，后面的福利页全是假加载。
    """
    out = {"left": False, "dialog": None}
    for i in range(5):
        client.click_key(4)
        time.sleep(1.8)
        act = focus_activity(adb, dev) if adb else ""
        rows = ocr_rows(client)
        # ★ 千万别把「退出QQ阅读?」当成游戏退出框点确定 —— 那会把主 App 关掉，
        # 后面所有段落全崩（这个挽留框的「取消」在 (162,1204)）。遇到一律点取消。
        if has(rows, ("退出QQ阅读", "再按一次退出", "确认退出QQ阅读")):
            p, lbl = find(rows, "取消")
            if p:
                log(f"   命中「退出QQ阅读」挽留 → 点「{lbl}」@ {p}")
                client.click(*p)
                time.sleep(1.8)
            out["app_quit_guard"] = True
            out["left"] = True
            break
        dlg = None
        for key in ("确定退出", "确认退出", "退出游戏", "是否退出"):
            if has(rows, (key,)):
                dlg = key
                break
        if dlg:
            out["dialog"] = out["dialog"] or dlg
            p, lbl = find(rows, "确定")
            if p is None:
                p, lbl = find(rows, "确认")
            if p:
                log(f"   退出确认框「{dlg}」→ 点「{lbl}」@ {p}")
                client.click(*p)
                time.sleep(2.5)
                continue
        if "H5GameActivity" not in act:
            out["left"] = True
            break
    act = focus_activity(adb, dev) if adb else ""
    out["activity_after"] = act
    log(f"   退出游戏 → Activity={act}")
    return out


def step_game(client, adb: str = "", dev: str = "", minutes: int = 0) -> dict:
    """玩游戏领赠币：福利页卡片 → 去玩游戏 → 两级协议 → 阅文游戏 → 在线玩。

    2026-10-26 02:54 实测链路（旧版只点卡片文字，等于点空白 → 永远 SKIP）：
      福利页上滑两屏 → 「玩游戏领赠币+20赠币 / 任一在线游戏20分钟即可领取」
      点同行右侧「去玩游戏」(550,890) ← 这个才是按钮
      → 「游戏中心功能使用说明」→ 确认并进入
      → H5GameActivity「阅文游戏」→ 我已阅读并同意
      → 底部 tab「在线玩」→ 列表每行右侧「在线玩」→ 游戏详情页 → 底部「在线玩」
    minutes=0 只验证链路可达；>0 真挂游戏计时（任务要求「任一在线游戏20分钟」）。
    """
    _mode = "仅验证链路，不挂机" if not minutes else f"挂机 {minutes} 分钟"
    log(f"=== 段4 游戏：{GAME_CARD}（在线玩 {_mode}）===")
    if adb:
        ensure_home(adb, dev)
    _grows, page_ok = open_welfare(client, adb, dev)
    if not page_ok:
        log("   福利页始终没加载出来 → SKIP")
        return {"step": "game", "ok": None, "skipped": True,
                "evidence": {"page_ok": False}}
    pt, _ = scroll_find(client, GAME_CARD, swipes=4)
    if pt is None:
        log("   滚到底也没「玩游戏领赠币」→ SKIP")
        return {"step": "game", "ok": None, "skipped": True,
                "evidence": {"entry_visible": False}}

    rows = ocr_rows(client)
    card_y = None
    for text, box in rows:
        if GAME_CARD in text:
            card_y = box[1]
            break
    btn, btxt = find_band(rows, GAME_ENTRY_BTN, (card_y or 0) - 70,
                          (card_y or 0) + 90, x0=380)
    if btn is None:
        btn, btxt = (550, (card_y or 890) + 14), "去玩游戏(兜底)"
    log(f"   卡片 y={card_y} → 点「{btxt}」@ {btn}")
    client.click(*btn)
    time.sleep(4.5)
    ev = {"entry_visible": True, "entry_btn": btn, "card_y": card_y}

    # 一级协议：游戏中心功能使用说明
    rows = ocr_rows(client)
    if has(rows, ("游戏中心功能使用说明", "确认并进入")):
        p, lbl = find(rows, "确认并进入")
        if p is None:
            p, lbl = find(rows, "确认")
        if p:
            log(f"   一级协议 → 「{lbl}」@ {p}")
            client.click(*p)
            time.sleep(9.0)
            ev["agreed_game_center"] = True

    # 二级协议：欢迎使用阅文游戏
    for _ in range(2):
        rows = ocr_rows(client)
        if not has(rows, ("我已阅读并同意",)):
            break
        p, lbl = find(rows, "我已阅读并同意")
        log(f"   二级协议 → 「{lbl}」@ {p}")
        client.click(*p)
        time.sleep(8.0)
        ev["agreed_wengame"] = True

    act = focus_activity(adb, dev) if adb else ""
    ev["activity"] = act
    log(f"   当前 Activity={act}")
    rows = ocr_rows(client)
    ev["landed"] = texts(rows)[:160]
    log(f"   画面：{ev['landed']}")

    in_center = "H5GameActivity" in act or has(rows, ("阅游戏", "游戏中心", "在线玩"))
    if not in_center:
        log("   没进游戏中心 → FAIL（链路断在入口）")
        if adb:
            ensure_home(adb, dev)
        return {"step": "game", "ok": False, "evidence": ev}

    # 切到「在线玩」tab
    tab, _ = find_band(rows, "在线玩", 1180, 1280, x0=380, x1=560)
    if tab is None:
        tab = (468, 1228)
    log(f"   底部「在线玩」tab @ {tab}")
    client.click(*tab)
    time.sleep(6.0)
    rows = ocr_rows(client)
    log(f"   在线玩列表：{texts(rows)[:160]}")

    # 在线玩列表是「4 张卡片横排」，每张底部一个「在线玩」按钮（实测 y=941，
    # x≈56/211/365/522）。旧版只点第一个 → 固定撞上「青云诀之伏魔」的
    # 「勾选同意 + 登录游戏」页，永远进不去。改成逐个试，任一进得去即可
    # （任务口径本身就是「任一在线游戏 20 分钟」）。
    #
    # 顺序按 2026-10-26 多轮实测的进入成功率排，不是按屏幕 x 从左到右：
    #   x=395（凌霄）     ：点「同意」直接进，04:17 一次过，最稳；
    #   x=552（第4个）    ：探针实测可直进；
    #   x=86 （青云诀之伏魔→修真大道）：03:50 那轮勾选拔中过，但 04:17
    #                     连续 2 次勾不中就白耗 100s —— 放后面当备胎；
    #   x=241（第2个）    ：公告+适龄叠页，「同意」读不到，基本进不去。
    PARK_X = (395, 552, 86, 241)
    entered, game_name, splash_saw = False, "", False
    for idx, bx in enumerate(PARK_X, 1):
        if idx > 1:
            for _ in range(2):
                client.click_key(4)
                time.sleep(1.2)
            client.click(505, 1244)
            time.sleep(5.0)
        log(f"   试第{idx}个在线游戏 @ ({bx},950)")
        client.click(bx, 950)
        time.sleep(11.0)
        chk_fail = 0
        for k in range(7):
            rows = ocr_rows(client)
            if not has(rows, GAME_SPLASH):
                entered = True
                break
            splash_saw = True
            pt, lbl = _splash_agree(rows)
            if pt is None:
                # 第 2 个游戏是「公告 + 适龄提示」叠页，先把公告关掉才看得到同意
                p4, l4 = find(rows, "关闭")
                if p4:
                    log(f"   适龄页无同意 → 点「{l4}」@ {p4}")
                    client.click(*p4)
                    time.sleep(3.0)
                    continue
                log(f"   适龄页没找到「同意」（第{k + 1}次）→ 等 5s")
                time.sleep(5.0)
                continue
            log(f"   适龄页 → 点「{lbl}」@ {pt}")
            client.click(*pt)
            time.sleep(4.0)
            if lbl == "勾选框":
                p3, l3 = find(ocr_rows(client), "登录游戏")
                if p3:
                    log(f"   勾选后 → 点「{l3}」@ {p3}")
                    client.click(*p3)
                time.sleep(5.0)
                # 「勾选 + 登录游戏」型实测点不准（热区被登录按钮吞掉），
                # 别在这类游戏上耗 7 轮，两次不行就换下一个。
                chk_fail += 1
                if chk_fail >= 2:
                    log("   勾选框点不准（连续 2 次）→ 换下一个游戏")
                    break
        if entered:
            rows = ocr_rows(client)
            game_name = " / ".join(t for t, _ in rows[:6])[:70]
            break
        log(f"   第{idx}个游戏没进去 → 换下一个")
    ev["game_name"] = game_name
    ev["splash_saw"] = splash_saw
    act2 = focus_activity(adb, dev) if adb else ""
    ev["activity_ingame"] = act2
    rows = ocr_rows(client)
    ev["ingame_final"] = texts(rows)[:160]
    log(f"   进入游戏={entered} 游戏={game_name} | Activity={act2}")
    log(f"   游戏内画面：{ev['ingame_final']}")
    if not entered:
        log("   4 个在线游戏都没进到可玩画面 → FAIL")
        if adb:
            for _ in range(3):
                client.click_key(4)
                time.sleep(1.0)
            ensure_home(adb, dev)
        return {"step": "game", "ok": False, "evidence": ev}
    if minutes <= 0:
        log("   已进游戏（minutes=0 只验链路）→ 计时略过，SKIP 待真跑")
        if adb:
            for _ in range(3):
                client.click_key(4)
                time.sleep(1.0)
            ensure_home(adb, dev)
        return {"step": "game", "ok": None, "skipped": True,
                "evidence": {**ev, "note": "链路可达，未计时未领奖"}}

    # 真挂机：**不**点屏幕保活 —— 游戏画面中央多半是付费/开箱按钮，误触一次就是
    # 真金白银。改用系统常亮 + 每分钟 OCR 抽查是否还留在游戏内。
    for cmd in (["settings", "put", "system", "screen_off_timeout", "1800000"],
                ["svc", "power", "stayon", "usb", "true"]):
        subprocess.run([adb, "-s", dev, "shell", *cmd], capture_output=True,
                       creationflags=_NO_WINDOW)
    log(f"   挂游戏 {minutes} 分钟（屏幕常亮，每 60s 抽查是否还在游戏内）")
    t0 = time.time()
    drops = []
    while time.time() - t0 < minutes * 60:
        time.sleep(60)
        act_now = focus_activity(adb, dev) if adb else ""
        rows_now = ocr_rows(client)
        in_h5 = "H5GameActivity" in act_now
        # 掉线判据：必须有正面证据才认「还在游戏里」。旧版写
        # `inside = in_h5 or not has(rows, ("书架","书城","我的"))` —— 后面那半条
        # 是反证逻辑，App 崩回桌面时桌面根本没有这些词，同样判 True，挂 20 分钟
        # 全在桌面也照样「掉线 0 次」（假绿）。
        on_reader_main = ("com.qq.reader" in act_now
                          and has(rows_now, ("书架", "书城", "我的")))
        inside = in_h5 or ("com.qq.reader" in act_now and not on_reader_main)
        if not inside:
            drops.append(round(time.time() - t0))
            log(f"   第{round((time.time()-t0)/60)}分钟：疑似离开游戏（{act_now}）")
    ev["played_seconds"] = round(time.time() - t0)
    ev["drops"] = drops
    log(f"   挂机结束 {ev['played_seconds']}s，掉线抽查 {len(drops)} 次")

    # 回福利页领奖。两个必须改的点（旧版都错了）：
    #   1) before 要在**福利页**取。旧版 ensure_home 之后立刻取，那时在书架页，
    #      根本没有「今日已获赠币」→ before 恒为 None，涨没涨永远判不出。
    #   2) 领取按钮不能写死 y 带。卡片位置随滚动变（03:14 实测顶部 y≈1186，
    #      上滑后 y≈444），要用「玩游戏领赠币」卡片自身的 y 当锚点。
    left = leave_game(client, adb, dev)
    ev.update({f"exit_{k}": v for k, v in left.items()})
    ensure_home(adb, dev)
    _wrows, page_ok2 = open_welfare(client, adb, dev)
    before = _welfare_coins(client, tries=6, gap=2.0)
    after = before
    claimed = False
    claim_label = None
    if not page_ok2:
        log("   挂机后福利页没加载出来 → 无法验收领奖")
    else:
        scroll_find(client, GAME_CARD, swipes=4)
        rows = ocr_rows(client)
        gy = None
        for text_, box_ in rows:
            if GAME_CARD in text_:
                gy = box_[1]
                break
        if gy is None:
            log("   福利页没找到「玩游戏领赠币」卡片 → 无法验收")
        else:
            claim, clbl = find_band(rows, "领取", gy - 80, gy + 100, x0=380,
                                    exclude=DONE_WORDS)
            if claim is None:
                claim, clbl = find_band(rows, "去玩游戏", gy - 80, gy + 100, x0=380)
                clbl = f"{clbl}(任务仍未达成)"
            if claim:
                claim_label = clbl
                log(f"   游戏卡 y={gy} → 点「{clbl}」@ {claim}")
                client.click(*claim)
                time.sleep(4.5)
                after = _welfare_coins(client, tries=6, gap=2.0)
                # 双证据：①赠币数字真涨了 ②卡片按钮变成「明日再来/已领取」。
                # 只用 ① 会被 before=None 坑死（04:17 实测：明明领到了却判 FAIL）。
                done_hint = None
                for text_, box_ in ocr_rows(client):
                    if any(k in text_ for k in ("明日再来", "已领取", "已完成")) \
                            and gy - 80 <= box_[1] <= gy + 140:
                        done_hint = text_
                        break
                claimed = bool(
                    (before is not None and after is not None and after > before)
                    or done_hint)
                if done_hint:
                    ev["card_after_claim"] = done_hint
                    log(f"   卡片已变「{done_hint}」→ 领取成功")
            else:
                log(f"   游戏卡 y={gy} 附近既无「领取」也无「去玩游戏」")
    ok = claimed
    log(f"   赠币 {before} → {after} 领取确认={claimed} → {'PASS' if ok else 'FAIL'}")
    if adb:
        ensure_home(adb, dev)
    return {"step": "game", "ok": ok,
            "evidence": {**ev, "coins_before": before, "coins_after": after,
                         "claimed": claimed, "claim_label": claim_label}}


def _welfare_coins(client, tries: int = 5, gap: float = 1.5):
    """福利页「今日已获赠币NN」里的数字，用来当领奖的硬证据。

    两个坑（2026-10-26 04:17 / 04:19 两次实测）：
      1) 页面刚落地时 WebView 还没渲染出顶部数字 → 单次读拿到 None；
      2) 页面被 scroll_find 滑下去之后，顶部那行不在屏内 → 同样读 None。
    所以必须「先滑回顶部 + 多次重试」，否则 before 永远是 None，
    明明领到了也会判 FAIL。
    """
    for i in range(tries):
        rows = ocr_rows(client)
        for text, box in rows:
            if "今日已获赠币" not in text:
                continue
            # ① 数字和标签在同一个 OCR 框里
            m = re.search(r"(\d+)", text.split("赠币", 1)[-1])
            if m:
                return int(m.group(1))
            # ② 更常见：OCR 把「今日已获赠币」和数字拆成两个框 —— 取同一行
            #    标签右侧紧邻的纯数字框（2026-10-26 04:19 实测：这就是
            #    before 恒为 None 的真根因，不是加载慢）
            bx, by, _bw, _bh = box
            cands = []
            for t2, b2 in rows:
                if re.fullmatch(r"\d{1,6}", (t2 or "").strip()) \
                        and abs(b2[1] - by) < 45 and b2[0] >= bx:
                    cands.append((b2[0], int(t2)))
            if cands:
                return min(cands)[1]      # x 最小 = 紧贴标签右侧那个
            break
        if i == 0:
            for _ in range(2):                   # 滑回福利页顶部
                client.swipe(360, 430, 360, 1180, 320)
                time.sleep(0.7)
        time.sleep(gap)
    return None


# --------------------------------------------------------------------------- main
def _main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "qqreader.local.json"))
    # 默认值 = 每日任务的真实要求，裸跑一次就是真做完（旧默认是 3/45/0/1 这种
    # 测试值：只读 3 分钟、听 45 秒就判 PASS，任务压根没完成 —— 典型假绿）。
    # 想快速验链路就加 --quick，未达任务时长的段会判 SKIP 而不是 PASS。
    ap.add_argument("--read-minutes", type=int, default=30,
                    help="阅读分钟数（每日任务 30）")
    ap.add_argument("--ads", type=int, default=0,
                    help="本次新增广告数；0 = 刷满今日上限 12")
    ap.add_argument("--ads-full", action="store_true",
                    help="广告一直循环到今日上限（12/12）")
    ap.add_argument("--ad-timeout-minutes", type=float,
                    default=DEFAULT_AD_FLOW_TIMEOUT_MINUTES,
                    help="广告段总超时（分钟，默认 30）")
    ap.add_argument("--play-seconds", type=int, default=1800,
                    help="听书实际播放秒数（每日任务 30 分钟 = 1800）")
    ap.add_argument("--quick", action="store_true",
                    help="快速验证链路：阅读 3 分钟 / 听书 60 秒 / 游戏 0 分钟；"
                         "这些段达不到任务时长，判 SKIP 不判 PASS")
    ap.add_argument("--skip-reading", action="store_true")
    ap.add_argument("--skip-claim", action="store_true",
                    help="跳过领每日阅读 10/30 分钟奖励（与 --skip-reading 独立）")
    ap.add_argument("--skip-audiobook", action="store_true")
    ap.add_argument("--skip-ad", action="store_true")
    ap.add_argument("--skip-game", action="store_true")
    ap.add_argument("--game-minutes", type=int, default=20,
                    help="游戏挂机分钟数（每日任务 20）；0=只验证链路可达")
    args = ap.parse_args()
    if args.quick:
        args.read_minutes, args.play_seconds, args.game_minutes = 3, 60, 0
        args.ads = 1

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    # 日志是 append 模式（要保留历史排错），所以每轮开头写一条带日期的分隔线，
    # 否则跨天以后整份文件连成一片，分不清哪段属于哪一天。
    log("#" * 62)
    log(f"# 运行 {time.strftime('%Y-%m-%d %H:%M:%S')}  "
        f"args={' '.join(sys.argv[1:]) or '(无，按每日任务全长跑)'}")
    py = sys.executable
    cfg = load_config(args.config)
    adb, dev = cfg.machine.adb_path, cfg.machine.adb_address
    vm = getattr(cfg.machine, "emulator_vm_index", None)
    real = resolve_device(adb, dev, vm_index=vm)
    if real is None:
        log("✗ adb 不可用，终止")
        return 2
    if real != dev:
        log(f"⚠️ adb_address {dev} → 实际 {real}")
        dev = real

    results: list[dict] = []
    t_all = time.time()

    if not args.skip_reading:
        results.append(step_reading(args.read_minutes, py, adb, dev))

    # 这个条件决定「要不要建 MaaClient」，按真正需要 client 的段来判断。
    # 旧版误用 not skip_reading：--skip-reading 会连带跳过 reading_claim，
    # 尽管 --skip-claim 是独立开关（2026-10-26 10:43 实测：全跳过时 0s 就退出，
    # claim 段根本没跑，等于领奖被静默吞掉）。
    if not args.skip_audiobook or not args.skip_game or not args.skip_claim:
        ensure_home(adb, dev)
        with build_maa_client(cfg) as client:
            if not args.skip_claim:
                results.append(claim_reading_rewards(client, adb, dev))
            if not args.skip_audiobook:
                results.append(step_audiobook(client, adb, dev, args.play_seconds))
            # 广告放游戏之前：段号才和「段3 广告 / 段4 游戏」对得上；而且游戏段
            # 真挂 20 分钟后页面残留多，广告（子进程+自带归位）在干净状态更稳。
            if not args.skip_ad:
                results.append(step_ads(py, args.ads, full=args.ads_full or args.ads <= 0,
                                        config_path=args.config, client=client,
                                        timeout_seconds=args.ad_timeout_minutes * 60.0))
            if not args.skip_game:
                results.append(step_game(client, adb, dev, args.game_minutes))

    # 其余段全跳过时，单独跑广告也得能跑（--only-ads 场景）
    if not args.skip_ad and not any(r.get("step") == "ads" for r in results):
        results.append(step_ads(py, args.ads, full=args.ads_full or args.ads <= 0,
                                config_path=args.config,
                                timeout_seconds=args.ad_timeout_minutes * 60.0))

    # ---- 汇总 ----
    log("=" * 62)
    graded = [r for r in results if r["ok"] is not None]
    fail = [r["step"] for r in graded if not r["ok"]]
    skip = [r["step"] for r in results if r["ok"] is None]
    for r in results:
        state = "SKIP" if r["ok"] is None else ("PASS" if r["ok"] else "FAIL")
        log(f"  {r['step']:<10} {state}")
    log(f"耗时 {time.time() - t_all:.0f}s")
    # 旧版只要没有 FAIL 就打「全段通过」——2026-10-26 12:34 实测四段全 SKIP、
    # 当天一个任务都没做，照样 VERDICT PASS。这是最误导的一种假绿，必须区分
    # 「真完成」和「什么都没干」。
    n_pass = sum(1 for r in results if r["ok"] is True)
    if fail:
        verdict = f"FAIL 未通过: {fail}"
    elif n_pass == 0:
        verdict = "INCOMPLETE 本轮没有任何段真正完成（见下方跳过原因）"
    else:
        verdict = f"PASS {n_pass}/{len(graded)} 段完成"
    log(f"VERDICT: {verdict}")
    for item in results:
        evidence = item.get("evidence", {})
        if item["step"] == "ads" and item["ok"] and evidence.get("final", 0) >= 12:
            from qqreader.daily_plan import write_success
            receipt = write_success(cfg.machine.record_dir, "DailyAdFlow", evidence)
            log(f"广告完成记录：{receipt}")
    if skip:
        log(f"未完成/跳过: {skip}")
    (LOG_DIR / "mvp_daily_summary.json").write_text(
        json.dumps({"verdict": verdict, "results": results,
                    "seconds": round(time.time() - t_all)},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"   汇总：{LOG_DIR / 'mvp_daily_summary.json'}")
    return 0 if not fail else 1


def main() -> int:
    try:
        return _main()
    except AdCaptchaBlocked as exc:
        log(str(exc))
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / "mvp_daily_summary.json").write_text(
            json.dumps({"verdict": "BLOCKED_BY_CAPTCHA", "reason": str(exc),
                        "results": [{"step": "ads", "ok": False, "rc": 21}]}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        return 21


if __name__ == "__main__":
    raise SystemExit(main())
