"""广告 MVP —— 严格按用户指定流程执行，逐步截图留证。

## 用户指定流程（本文件逐条实现）

  1. 进福利页，点「立即观看」进广告页
  2. 点创意按钮（了解详情 / 立即下载 …，文案随广告主变）
  3. 等待 35 秒（浏览计费需累计满 30 秒）
  4. 点左上角返回广告页
  5. 确认是否「获得奖励」
  6. 确认后，点右上角 X 退出广告页
  7. 截图识别，决定是否要处理滑动验证

## 关键实测坐标（Maa 720x1280；device = Maa / 0.8）

  - 「立即观看」          (553, 579~597)
  - 创意按钮（回退坐标）    (359, 1163)
  - 落地页左上 `<` 返回      (30, 53)
  - **广告容器右上 X**      **(685, 109)**  ← OCR box(676,100,18,18)
                            ⚠️ 曾误写成 (688,136)，差 27px 点空 → 退不出去

## 实测踩坑（写进代码，别再犯）

  1. **创意按钮文案不固定**：京东＝「了解详情」，大众点评＝「立即下载」。
     只认「了解详情」→ 点空 → 计费不启动 → 永远拿不到奖励。
  2. **未获得奖励就点 X** → 弹「现在退出就没有奖励哦 / 点击去浏览 / 放弃奖励」。
     必须点「点击去浏览」继续浏览，点「放弃奖励」＝白干。
  3. **广告页不会自动关闭**，被动等待无效，必须点右上 X (685,109)。
  4. **浏览时间要累计满 30 秒**，不足时回「浏览时间不足 30 秒 / 暂未获得奖励哦」。
  5. **「恭喜」有多种写法**：恭喜获得奖励 / 恭喜已获得奖励 / 恭喜你已获得奖励。
     2026-11-23 补充：广告创意自己就印着「恭喜已获得奖励」「恭喜发财大吉大利」，
     所以文案只能当**候选信号**；必须累计浏览满 30 秒且有二次计时证据才允许
     离开浏览，是否到账只看回福利页后的礼物/赠币增长。
  6. **滑块验证必须过**：不过验证，广告 SDK 的「恭喜已获得奖励」只是界面文案，
     福利页的礼物/赠币**不会结算**（实测连跑 2 轮 190→190、0/12→0/12）。
     步骤7调用live_captcha_auto.py子进程；耗尽或异常才保存现场并返回21。
  7. **禁止「直接关 / 直接重启」**：点 X 与强杀重启默认都关闭，必须显式
     `--allow-close` / `--allow-restart` 才执行（用户 2026-10-25 要求）。
     卡住就停在原地留截图证据，交人工判断。

  8. **死页受控重启兜底（2026-11-23 用户批准）**：X 连点 8 轮 + BACK 都退不出，
     或页面要求登录第三方账号（抖音授权）才结算时，走 `--bounded-restart`：
     force-stop QQ阅读 → monkey 启动 → goto_welfare 回福利页。2026-11-24 起
     额度按用途分账：启动前清残留 1 次（residue）、运行中死页 3 次（deadpage），
     互不吃额度；额度用尽只 force-stop、不启动（不留死页污染下一轮），再判失败
     退出（exit 23）。2026-11-25 起 deadpage 与关页阶梯改为「每次运行独立额度
     ＋每日总上限」（deadpage 2/次·8/天，关页阶梯 3/次·18/天，2026-12-05 上调），右上 X 最多探测
     MAX_X_CLICKS=2 次。重启只
     恢复现场，不计礼物、不放宽 PASS 判据（PASS 仍只认账户数字增长）。抖音/
     第三方授权页一律不打开、不登录、不点「立即领取」。

用法：
    python scripts/mvp_ad_flow.py [--wait 35] [--tag f3] [--adb emulator-5562]
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from qqreader.config import load_config  # noqa: E402
from qqreader.maa.factory import build_maa_client  # noqa: E402
from qqreader.page.blocking_popup import CLOSE_GLYPHS, find_blocking_popup  # noqa: E402
from qqreader.runner.handoff import FrameKind, classify_frame  # noqa: E402

from adb_guard import ensure_device, resolve_device  # noqa: E402

LOG_DIR = ROOT / "runtime" / "logs" / "adflow"

K_GRANTED = ("恭喜获得奖励", "恭喜已获得奖励", "恭喜你已获得奖励", "恭喜获得")
K_CAPTCHA = ("安全验证", "拖动下方滑块", "拖动滑块", "滑动验证", "完成拼图")
K_INSUFFICIENT = "浏览时间不足"
# 计费窗口（2026-11-23）：浏览必须累计满这个秒数才可能结算。屏幕上的
# 「恭喜…奖励」文案不算证据——广告创意本身就可能原样印着这句。
WATCH_MIN_SECONDS = 30.0
K_EXIT_DIALOG = ("现在退出就没有奖励哦", "现在离开没有奖励哦")
# 福利（奖励）页特征文案 + 书架顶部「本周阅读」卡片右侧入口按钮（Maa 720x1280）。
# 实测 2026-10-26：点 (620,160) 进奖励中心；(600,188) 会打开一本书。
WELFARE_KEYS = ("今日已获赠币", "每日阅读领赠币", "今日还可领",
                "完成小视频任务领好礼", "看小视频领好礼", "玩游戏领赠币", "获奖记录")
WATCH_ROW_ANCHORS = ("完成小视频任务领好礼", "看小视频领好礼", "每看完1次", "获得1个礼物")
SHELF_CARD_BTN = (620, 160)
# 创意按钮：按优先级排列，文案随广告主变化。
# 实测补充（2026-10-25）：京东这条广告的底部按钮是「立即抢购」，不在旧词表里，
# 导致脚本跳过"二次计时"→ 必须把电商类 CTA 全收进来。
K_CREATIVE = ("了解详情", "立即下载", "查看详情", "点击查看", "了解更多",
              "立即购买", "立即体验", "下载体验", "Shop Now",
              "立即抢购", "立即领取", "立即前往", "立即参与", "立即安装",
              "马上抢购", "马上去看", "去看看", "去逛逛", "免费下载",
              "点击下载", "打开应用", "查看详情", "领取福利")

# 底部提示文案（不是按钮，禁止点）：点它等于点空白，会触发「现在退出」弹窗
K_NOT_BUTTON = ("进入详情页", "第三方应用", "广告", "现在退出", "放弃奖励",
                "跳过", "关闭", "看30秒", "可获得奖励", "领取奖励", "浏览30秒",
                # 2026-11-24：这类按钮点了会拉起微信/第三方 App，绝不当代点。
                "允许打开微信", "打开微信", "点击允许")

LEFT_BACK = (30, 53)      # 左上 `<`：落地页返回广告容器
RIGHT_CLOSE = (685, 109)  # 右上 X：彻底退出广告
PKG = "com.qq.reader"

# ---------------------------------------------------------------------------
# 死页受控重启兜底（2026-11-23 用户批准；整批最多 1 次）
#
# 实机背景（实例 4，13:19–13:34）：穿山甲直播间广告
# com.byazt.dv.Stub_Standard_Portrait_Activity 连点 8 轮 X 都退不出、BACK 也被
# 拦，之后只能在剩下的轮数里空转、0 收益。人工 `am force-stop` + `monkey` 重启
# QQ 阅读后立刻恢复正常奖励视频。因此把它做成一级兜底：
#
#   X 连点失败 → BACK 失败 → force-stop + monkey 启动 + goto_welfare 回福利页
#
# 规矩（2026-11-24 起按用途分账）：residue（启动前清残留）1 次、deadpage（运行
# 中死页）3 次，互不吃额度；该用途额度用尽只 force-stop 不启动，再直接判失败
# 退出（EXIT_DEAD_PAGE）；重启只恢复现场，不计礼物、不放宽 PASS 判据（PASS 仍只认
# 账户数字增长）。「需要登录第三方账号才结算」的页面（抖音授权）一律不点、
# 不登录、不代登。
# ---------------------------------------------------------------------------

K_THIRD_PARTY_LOGIN = ("打开抖音", "抖音登录", "抖音授权", "立即打开抖音",
                       "抖音账号", "使用抖音账号", "授权并登录", "抖音一键登录")

# ---------------------------------------------------------------------------
# 单页浏览型广告（2026-11-24）
#
# 实机背景（实例 4，12:24–12:33，连跑 4 次全 0 收益）：优量汇/穿山甲把素材换成
# **单页浏览型**——落地页只有「查看内容，获取奖励」「浏览广告8秒 可获得奖励」，
# 十几秒后变成「已浏览页面15秒，可获得奖励」，全程**没有**视频二次计时（剩余 N 秒）。
#
# 旧逻辑只认视频二次计时，于是「等 40s → 退回容器」白等 40 秒；判「获得奖励：❌」
# 之后 8 轮点右上角 X（那是创意里画的假按钮）全落空，最后烧掉一个 deadpage 重启
# 额度还 0 收益。三天同一个故障。
#
# 正确做法：识别到这类页面就不点「点击允许打开微信」、留在页面按 2–3 秒轮询，
# 命中结算文案 / ◆N(N>0) / 回福利页后账户数字上涨才算领到；到点没结算只判
# 「该轮未结算」，**不是死页**，关页交给关页阶梯。
# ---------------------------------------------------------------------------

K_SINGLE_PAGE = ("查看内容，获取奖励", "查看内容,获取奖励")
SINGLE_PAGE_TIMING_RE = re.compile(r"(浏览广告\s*\d+\s*秒|已浏览页面\s*\d+\s*秒)")
K_SINGLE_PAGE_REWARD = ("已获得", "领取成功", "奖励已发放", "已发放")
SINGLE_PAGE_COUNTER_RE = re.compile(r"[◆◇◈]\s*(\d+)")
# 绝不点击：点了会拉起微信 / 跳第三方 App（用户 2026-11-24 明确要求）。
K_WECHAT_OPEN = ("允许打开微信", "打开微信", "点击允许")
SINGLE_PAGE_POLL_SECONDS = 25.0
SINGLE_PAGE_POLL_GAP = 2.5

# 2026-11-24：额度按用途分账。根因是「启动前清残留」和「运行中撞死页」共用
# 同一份 1 次额度——启动清理花光后真正的死页只能被拒，app 被留在死页上，
# 之后每轮都读不到福利页基线，连续失败一整天（11-23/11-24 实测）。
RESTART_BUDGET_MAX = {"residue": 1, "deadpage": 3}
RESTART_SCOPES = ("residue", "deadpage")
DEFAULT_RESTART_SCOPE = "deadpage"
EXIT_DEAD_PAGE = 23             # 死页额度用尽（2026-12-05 起也用于「关页阶梯当日额度用尽且本轮未结算」）

class LadderDailyQuotaExhausted(RuntimeError):
    """2026-12-05：关页阶梯「当日」额度用尽且本轮未结算 → 结束本次广告运行。

    现场（12-05 close_ladder_ledger.jsonl / bounded_restart_ledger.jsonl 原文）：
    09:20 起阶梯 12/12 用尽（denied、budget_scope=daily、attempted=false），之后每轮
    照旧走受控重启，09:21–09:35 连烧 5 次，礼物 (11,12)→(11,12)、赠币 174→174 零增长，
    最后靠广告独立超时 30 分钟收场（exit=11），第 12 个礼物没拿到。现在这种情形直接以
    EXIT_DEAD_PAGE 结束本次运行，由外层「停止本轮、保留现场」，不再空转到超时。
    """

RESTART_LEDGER = LOG_DIR / "bounded_restart_ledger.jsonl"


def default_batch_key(dev: str = "") -> str:
    """整批标识：同一天 + 同一设备，用来把受控重启额度锁定在 1 次。"""
    day = time.strftime("%Y%m%d")
    safe = re.sub(r"[^0-9A-Za-z]+", "-", str(dev or "device")).strip("-") or "device"
    return f"{day}_{safe}"


@dataclasses.dataclass
class RestartOutcome:
    attempted: bool = False   # 真的执行了 force-stop + 启动
    denied: bool = False      # 本批额度已用尽，拒绝重启
    recovered: bool = False   # 重启后确认回到福利页
    reason: str = ""
    activity_before: str = ""
    activity_after: str = ""
    before_shot: str = ""
    after_shot: str = ""
    scope: str = ""           # residue=启动前清残留 / deadpage=运行中死页
    app_stopped: bool = False  # 额度用尽时只 force-stop、不启动
    # 2026-11-25：额度被拒卡在哪一层（run / daily / batch=旧口径），以及额度快照
    budget_scope: str = ""
    run_id: str = ""
    quota: str = ""


class RestartBudget:
    """按用途分账的受控重启额度；用 O_CREAT|O_EXCL 令牌文件做原子领取。

    每次调用 mvp_ad_flow.py 都是独立进程（一次调用最多结算 1 个礼物），额度
    不能只放在进程内存里，否则每次调用都会「重置」、等于无限重启。

    2026-11-24：额度按用途分账（scope）——
      residue  只给「启动前有广告残留」，整批 1 次；
      deadpage 给「X+BACK 退不出」和「需登录第三方账号才结算」，整批 3 次。
    历史令牌 bounded_restart_<batch>_<n>.token 没有 scope，只允许 residue 认领，
    deadpage 绝不认领（否则旧的启动清理会吃掉死页额度），也不删除用户文件。
    """

    def __init__(self, directory=None, batch: str = "", limit=None,
                 scope: str = DEFAULT_RESTART_SCOPE):
        self.directory = Path(directory) if directory else LOG_DIR
        self.batch = batch or default_batch_key()
        self.scope = scope if scope in RESTART_SCOPES else DEFAULT_RESTART_SCOPE
        self.limit = max(1, int(limit if limit is not None
                                else RESTART_BUDGET_MAX[self.scope]))

    def token_path(self, index: int) -> Path:
        return self.directory / (f"bounded_restart_{self.batch}_"
                                 f"{self.scope}_{index}.token")

    def legacy_token_path(self, index: int) -> Path:
        """2026-11-24 之前的无 scope 令牌（只归 residue 认领）。"""
        return self.directory / f"bounded_restart_{self.batch}_{index}.token"

    def _slot_paths(self, index: int) -> list:
        """第 index 个额度格子的候选文件名。

        residue 的旧令牌是**同一个额度格子的另一种文件名**，不是额外额度：
        格子被任一文件占住就算已用，所以 residue 永远只有 limit 次。
        deadpage 不认旧令牌（否则旧的启动清理会吃掉死页额度）。
        """
        paths = [self.token_path(index)]
        if self.scope == "residue":
            paths.append(self.legacy_token_path(index))
        return paths

    def used(self) -> int:
        return sum(1 for index in range(1, self.limit + 1)
                   if any(path.exists()
                          for path in self._slot_paths(index)))

    def claim(self) -> bool:
        """领到额度返回 True；该用途额度已用尽返回 False（绝不退化成无限重启）。"""
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            log(f"  受控重启额度目录不可用（{type(exc).__name__}: {exc}）→ 不重启")
            return False
        for index in range(1, self.limit + 1):
            paths = self._slot_paths(index)
            if any(path.exists() for path in paths):
                continue                      # 这个格子已经用掉了
            for path in paths:
                try:
                    fd = os.open(str(path),
                                 os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    continue                  # 被别的进程抢先占了这个文件名
                except OSError as exc:
                    log(f"  受控重启额度领取失败"
                        f"（{type(exc).__name__}: {exc}）→ 不重启")
                    return False
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " +
                             self.scope + "\n")
                return True
        return False


def third_party_login_required(rows) -> str:
    """识别「需要登录第三方账号才结算」的页面（抖音授权等）。

    只识别、绝不点击：「打开抖音 / 抖音登录 / 抖音账号」这些词条永远不是
    可点按钮。命中就放弃这条广告，交给受控重启兜底。
    """
    joined = texts(rows)
    for marker in K_THIRD_PARTY_LOGIN:
        if marker in joined:
            return marker
    return ""


def _save_shot(client, name: str) -> str:
    """把当前画面存成 {name}.png，返回路径（失败返回空串，不中断流程）。"""
    path = LOG_DIR / f"{name}.png"
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        frame = client.screencap()
        if hasattr(frame, "save"):
            frame.save(path)
        else:
            data = getattr(frame, "data", None)
            if not data:
                return ""
            path.write_bytes(data)
        log(f"    [图] {path.name}")
        return str(path)
    except Exception as exc:  # noqa: BLE001
        log(f"    (截图失败 {type(exc).__name__})")
        return ""


def _write_restart_ledger(out: RestartOutcome, tag: str) -> None:
    """每次重启/拒绝都落一行 JSON 账：时间、原因、Activity、截图。"""
    record = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tag": tag,
        "reason": out.reason,
        "scope": out.scope,
        "attempted": out.attempted,
        "denied": out.denied,
        "recovered_welfare": out.recovered,
        "activity_before": out.activity_before,
        "activity_after": out.activity_after,
        "app_stopped": out.app_stopped,
        "before_shot": out.before_shot,
        "after_shot": out.after_shot,
        "budget_scope": out.budget_scope,
        "status": (QUOTA_DAILY_EXHAUSTED_MSG if out.denied and out.budget_scope == "daily"
                   else QUOTA_RUN_EXHAUSTED_MSG if out.denied and out.budget_scope == "run"
                   else ""),
        "run_id": out.run_id,
        "quota": out.quota,
        # 重启不是结算：礼物账与 PASS 判据都不受影响。
        "counted_as_grant": False,
        "verdict_effect": "none",
    }
    try:
        RESTART_LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(RESTART_LEDGER, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        log(f"    重启台账写入失败：{type(exc).__name__}: {exc}")


def bounded_restart(client, adb: str, dev: str, *, reason: str, tag: str = "br",
                    budget: RestartBudget = None,
                    scope: str = "") -> RestartOutcome:
    """死页受控重启：force-stop QQ阅读 + monkey 启动 + goto_welfare 回福利页。

    - 额度按用途分账：residue（启动前清残留）1 次、deadpage（运行中死页）3 次；
      用尽只记 BOUNDED_RESTART_REFUSED，绝不退化成无限重启；
    - 重启不是结算：不写礼物账、不改 PASS 判据，recovered 只表示「回到福利页」；
    - 不重启模拟器、不碰第三方账号登录。
    """
    scope = scope or (budget.scope if budget is not None
                      else DEFAULT_RESTART_SCOPE)
    out = RestartOutcome(reason=reason, scope=scope)
    if not adb:
        log("  受控重启缺少 adb 地址 → 不重启")
        out.denied = True
        _write_restart_ledger(out, tag)
        return out
    budget = budget if budget is not None else RestartBudget(
        batch=default_batch_key(dev), scope=scope)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out.run_id = str(getattr(budget, "run_id", "") or "")
    out.activity_before = activity(adb, dev)
    out.before_shot = _save_shot(client, f"{tag}_bounded_restart_{stamp}_before")
    log(f"  受控重启（{_budget_text(budget)}）：{stamp} 原因「{reason}」")
    log(f"    重启前 Activity: {out.activity_before[:100]}")
    if not budget.claim():
        out.denied = True
        out.budget_scope, note = _quota_note(budget)
        out.quota = _budget_text(budget)
        log("    BOUNDED_RESTART_REFUSED 受控重启额度已用尽 → 不重启，判该轮失败")
        log(f"    QUOTA_EXHAUSTED kind={scope} scope={out.budget_scope} attempted=false：{note}")
        _write_restart_ledger(out, tag)
        return out
    out.attempted = True
    out.quota = _budget_text(budget)
    log("    BOUNDED_RESTART_USED 受控重启 QQ阅读（force-stop + monkey 启动；模拟器不动）")
    restart_app(adb, dev)
    out.activity_after = activity(adb, dev)
    out.after_shot = _save_shot(client, f"{tag}_bounded_restart_{stamp}_after")
    try:
        rows = goto_welfare(client)
    except Exception as exc:  # noqa: BLE001
        log(f"    重启后回福利页异常：{type(exc).__name__}: {exc}")
        rows = []
    out.recovered = bool(rows) and has(rows, WELFARE_KEYS)
    log(f"    重启后 Activity: {out.activity_after[:100]}")
    log(f"    回福利页：{'✅ 是' if out.recovered else '❌ 否'}")
    _write_restart_ledger(out, tag)
    return out


# ---------------------------------------------------------------------------
# 关页阶梯（2026-11-24）：X 点不动时按序试「左上 <」→「BACK」→「HOME + am start」
#
# 为什么另起一套额度：deadpage 的 3 个令牌是「最后手段」（force-stop 重启 App）。
# 今天这个 batch 的 deadpage 已经 3/3 用完，结果 X 点不动就只能留在死页。关页
# 阶梯正常情况下根本不该烧 deadpage：单页广告的真关闭按钮是左上 `<`，再不行
# BACK、再不行 HOME + am start 回前台。整批 6 次，单独记账，**绝不碰 deadpage
# 的令牌**（文件名都不是同一批）。
# ---------------------------------------------------------------------------

CLOSE_LADDER_MAX = 6   # 旧口径（整批 6 次）：只给 CloseLadderBudget 兼容旧调用/旧单测，_main 已不用
CLOSE_LADDER_LEDGER = LOG_DIR / "close_ladder_ledger.jsonl"
HOME_ACTIVITY = "com.qq.reader/com.qq.reader.activity.MainFlutterActivity"

# ---------------------------------------------------------------------------
# 额度口径：每次运行独立额度 ＋ 每日总上限（2026-11-25）
#
# 现场（11-25，台账原文）：令牌按「日期+设备」批键记账，09:48–10:00 一次 DailyAdFlow
# 就把 close_ladder 6/6、deadpage 3/3 烧光；之后 10:32/10:48/10:59/11:10 的重跑全部
# denied、attempts=0，一次都没真试就判 FAIL，只能人工重置令牌——11-23 起第 3 天同一根因。
# 现在：每次进程运行（一次 mvp_ad_flow.py 调用，run_id 区分）独立领 close_ladder 3 次、
# deadpage 2 次；另设每日总上限 close_ladder 18 次、deadpage 8 次防跑飞（2026-12-05
# 由 12/6 上调，理由见下方常量注释）。两层都用
# O_CREAT|O_EXCL 令牌原子领取：先查本次运行余量 → 领每日令牌 → 领本次运行令牌。
# 11-25 之前的旧批键令牌（close_ladder_<batch>_<n> / bounded_restart_<batch>_deadpage_<n>）
# 按「同一个每日格子的另一种文件名」计入当日上限（真实发生过的尝试不能一笔勾销），
# 不删除、不改名。residue（启动前清残留 1 次/天批）维持原样，不走这里。
# ---------------------------------------------------------------------------
CLOSE_LADDER_RUN_MAX = 3
# 2026-12-05：每日上限 12 → 18。依据：每天要拿满 12 个礼物，而右上 X 是素材
# 自画的假按钮（11-24 实测），每关一个广告页至少要烧 1 次关页阶梯 —— 12 次等于
# 零余量，只要有一条素材不结算（12-05 sig=943bd7cf50ce55ec），当天必然拿不满
# 12/12，之后每轮都是 denied。多给的 6 次是「素材不结算 → 关页换下一条」的重试
# 余量，不是放松判据（PASS 仍只认账户数字增长）。
CLOSE_LADDER_DAILY_MAX = 18
DEADPAGE_RUN_MAX = 2
# 2026-12-05：每日上限 6 → 8，同样为素材不结算的重试留余量（每次运行 2 次不变）。
DEADPAGE_DAILY_MAX = 8
QUOTA_DAILY_EXHAUSTED_MSG = "当天额度已耗尽，需人工重置"
QUOTA_RUN_EXHAUSTED_MSG = "本次运行额度已用尽（下次运行重新计，不需人工）"

# ---------------------------------------------------------------------------
# 右上 X 只探测 MAX_X_CLICKS 次（2026-11-25）
#
# 依据：11-24 实机（12:24–12:33 四轮、13:23、13:51）单页浏览型广告的右上角 X 是广告
# 素材自己画在创意里的假按钮，8 个候选坐标轮流点全部无效，真关闭在左上 `<`（阶梯①）。
# 11-25 09:48–11:11 每轮仍是 8 次 X 全落空，每轮白烧约 32 秒（8 × 4s）。所以 X 最多
# 探测 2 次（保留给少数真 X 的视频广告：前两个候选 (685,109)/(676,120) 就是历史上
# 一点就退的真 X），之后直接进关页阶梯；日志与台账如实写「X轮数=N」。
# ---------------------------------------------------------------------------
MAX_X_CLICKS = 2

# 关页阶梯每次尝试：点击/按键 → 等 0.6s（300–800ms 区间）读 Activity → OCR 复核；
# 同一级没退出就原地再试 1 次，两次都失败才降级（2026-11-25）。
LADDER_SETTLE_SECONDS = 0.6
LADDER_TRIES_PER_LEVEL = 2
LADDER_CONFIRM_POLLS = 3
LADDER_CONFIRM_GAP = 0.8
# 左上 `<` 的有效区域（Maa 720x1280 坐标，中心点 x<95、30<=y<160）：
# 同一栏里的 `×`（≈113,69）与状态栏都排除在外。
LEFT_ARROW_ZONE = (95, 160)
UIA_DUMP_REMOTE = "/sdcard/qqr_ladder_uidump.xml"


# ---------------------------------------------------------------------------
# 结算前的安全验证（2026-11-24d）
#
# 实机（13:24:54）：单页广告用左上 `<` 关掉后**立刻**弹「安全验证／拖动下方滑块完成
# 拼图」。这是广告 SDK 结算回调的前置校验——13:31 用一次 BACK 把它丢掉，等于主动
# 放弃结算。旧代码只在步骤 7（关页之后）查一次，且 close_ad 一看验证码就 `return
# False`（当成「关不掉」），两处都会把验证框丢掉。
#
# 现在：关页成功后的 CAPTCHA_WATCH_SECONDS 秒内主动盯弹层，命中就交项目自带的
# slide 求解器（config captcha.solver=slide、max_attempts 按配置），
# **绝不 BACK / 取消 / 丢框**；过完再轮询账户数字确认结算。
# ---------------------------------------------------------------------------

CAPTCHA_WATCH_SECONDS = 30.0        # 关页后主动盯验证弹层的窗口
CAPTCHA_WATCH_GAP = 1.5             # 轮询间隔
CAPTCHA_CLEAN_POLLS_TO_STOP = 6     # 连续 6 次干净（≈9s）才提前收工，不空等满 30s
CAPTCHA_SLIDE_ROUNDS = 6            # 每次求解尝试内部的滑动轮数（被拒后拼图会重新随机化）
# 2026-12-08：原来给 3 轮，与 scripts/live_captcha_auto.py 的 --max-rounds 默认 6 不一致；
# 验证弹窗渲染约 7s，3 轮等不到轨道就用尽 → 实跑两次各 8.0s 后 BLOCKED_BY_CAPTCHA。
CAPTCHA_SOLVER_DEADLINE = 180.0     # 单次求解的硬截止；超时杀整棵进程树

# ---------------------------------------------------------------------------
# 「素材侧不结算」跳过名单（2026-11-24d）
#
# 同一创意（OCR 文案签名 + 广告 Activity）连续 CREATIVE_SKIP_MAX_STRIKES 次无结算
# → 当日跳过：识别到就直接用左上 `<` 关页换下一条，不再每轮白等 25~30s。
# 跳过**不吃** deadpage / close_ladder 额度（它不是死页，只是不值得再等）。
# ---------------------------------------------------------------------------

CREATIVE_SKIP_MAX_STRIKES = 2
CREATIVE_SKIP_DIR = ROOT / "runtime" / "records"


@dataclasses.dataclass
class LadderOutcome:
    success: bool = False
    level: str = ""            # left_arrow / back / home_restart / none
    attempts: int = 0
    used: int = 0              # 本批已用阶梯次数（含本次）
    denied: bool = False       # 阶梯额度用尽
    reason: str = ""
    shots: list = dataclasses.field(default_factory=list)
    activity_before: str = ""
    activity_after: str = ""
    # 2026-11-25：如实记录 X 轮数、是否真的动手、额度卡在哪一层、逐次 activity 对照
    x_clicks: int = 0          # 进阶梯前右上 X 实际点了几次（X轮数）
    attempted: bool = False    # 领到额度并真的动手了（denied/skip 时为 False）
    budget_scope: str = ""     # 额度被拒卡在哪一层：run / daily / batch(旧口径) / error
    quota: str = ""            # 额度快照：本次运行 n/3，今日 m/12
    run_id: str = ""
    tries: int = 0             # 各级点击/按键总次数（同级重试也算）
    steps: list = dataclasses.field(default_factory=list)


class CloseLadderBudget:
    """关页阶梯的独立额度（整批 CLOSE_LADDER_MAX 次）。

    令牌文件名 close_ladder_<batch>_<n>.token，与
    bounded_restart_<batch>_deadpage_<n>.token 不是同一批文件：这里既不读也不写
    deadpage 的令牌，deadpage 也用不到阶梯的额度。
    """

    def __init__(self, directory=None, batch: str = "", limit: int = CLOSE_LADDER_MAX):
        self.directory = Path(directory) if directory else LOG_DIR
        self.batch = batch or default_batch_key()
        self.limit = max(1, int(limit))

    def token_path(self, index: int) -> Path:
        return self.directory / f"close_ladder_{self.batch}_{index}.token"

    def used(self) -> int:
        return sum(1 for i in range(1, self.limit + 1) if self.token_path(i).exists())

    def claim(self) -> bool:
        """领到一次阶梯额度返回 True；整批用完返回 False。"""
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            log(f"  关页阶梯额度目录不可用（{type(exc).__name__}: {exc}）→ 不用阶梯")
            return False
        for index in range(1, self.limit + 1):
            path = self.token_path(index)
            if path.exists():
                continue
            try:
                fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                continue
            except OSError as exc:
                log(f"  关页阶梯额度领取失败（{type(exc).__name__}: {exc}）→ 不用阶梯")
                return False
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " ladder\n")
            return True
        return False


def default_run_id() -> str:
    """本进程的运行标识（时分秒-pid）：一次 mvp_ad_flow.py 调用一个，独立领额度。"""
    return f"{time.strftime('%H%M%S')}-{os.getpid()}"


def _safe_id(value) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "-", str(value or "")).strip("-") or "run"


class RunDailyBudget:
    """每次运行独立额度 ＋ 每日总上限（2026-11-25），O_CREAT|O_EXCL 原子领取。

    kind="close_ladder"：本次运行令牌 close_ladder_<batch>_<run>_<n>.token（n≤3），
                         每日令牌   daily_close_ladder_<day>_<n>.token（n≤12）；
    kind="deadpage"    ：本次运行令牌 bounded_restart_<batch>_<run>_deadpage_<n>.token（n≤2），
                         每日令牌   daily_deadpage_<day>_<n>.token（n≤6）。
    被拒时 last_denied_scope 写明卡在 run 还是 daily。每日格子 n 若已被 11-25 之前的
    旧批键令牌占住同样算已用（同一格子的另一种文件名，不是额外额度，也不删文件）。
    """

    KINDS = ("close_ladder", "deadpage")

    def __init__(self, kind: str, directory=None, batch: str = "", run_id: str = "",
                 run_limit=None, daily_limit=None):
        self.kind = kind if kind in self.KINDS else "close_ladder"
        self.scope = self.kind
        self.directory = Path(directory) if directory else LOG_DIR
        self.batch = batch or default_batch_key()
        self.day = self.batch.split("_", 1)[0]
        self.run_id = _safe_id(run_id or default_run_id())
        if self.kind == "deadpage":
            run_default, daily_default = DEADPAGE_RUN_MAX, DEADPAGE_DAILY_MAX
        else:
            run_default, daily_default = CLOSE_LADDER_RUN_MAX, CLOSE_LADDER_DAILY_MAX
        self.run_limit = max(1, int(run_limit if run_limit is not None else run_default))
        self.daily_limit = max(1, int(daily_limit if daily_limit is not None
                                      else daily_default))
        self.limit = self.run_limit          # 兼容旧日志里的 budget.limit
        self.last_denied_scope = ""

    def run_token_path(self, index: int) -> Path:
        if self.kind == "deadpage":
            return self.directory / (f"bounded_restart_{self.batch}_{self.run_id}"
                                     f"_deadpage_{index}.token")
        return self.directory / f"close_ladder_{self.batch}_{self.run_id}_{index}.token"

    def daily_token_path(self, index: int) -> Path:
        return self.directory / f"daily_{self.kind}_{self.day}_{index}.token"

    def legacy_daily_path(self, index: int) -> Path:
        """11-25 之前的整批令牌（同一每日格子的另一种文件名）。"""
        if self.kind == "deadpage":
            return self.directory / f"bounded_restart_{self.batch}_deadpage_{index}.token"
        return self.directory / f"close_ladder_{self.batch}_{index}.token"

    def _daily_slot_taken(self, index: int) -> bool:
        return (self.daily_token_path(index).exists()
                or self.legacy_daily_path(index).exists())

    def run_used(self) -> int:
        return sum(1 for i in range(1, self.run_limit + 1)
                   if self.run_token_path(i).exists())

    def daily_used(self) -> int:
        return sum(1 for i in range(1, self.daily_limit + 1) if self._daily_slot_taken(i))

    def used(self) -> int:
        return self.run_used()

    def describe(self) -> str:
        return (f"本次运行 {self.run_used()}/{self.run_limit}，"
                f"今日 {self.daily_used()}/{self.daily_limit}，run_id={self.run_id}")

    def _create(self, path: Path, note: str) -> bool:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False                      # 被别的进程抢先占了这个格子
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {note} run={self.run_id}\n")
        return True

    def claim(self) -> bool:
        """领到返回 True；被拒返回 False 并在 last_denied_scope 写明 run / daily。"""
        self.last_denied_scope = ""
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            run_slot = next((i for i in range(1, self.run_limit + 1)
                             if not self.run_token_path(i).exists()), None)
            if run_slot is None:
                self.last_denied_scope = "run"
                return False
            daily_ok = False
            for i in range(1, self.daily_limit + 1):
                if self._daily_slot_taken(i):
                    continue
                if self._create(self.daily_token_path(i), f"{self.kind} daily"):
                    daily_ok = True
                    break
            if not daily_ok:
                self.last_denied_scope = "daily"
                return False
            for i in range(run_slot, self.run_limit + 1):
                if self._create(self.run_token_path(i), f"{self.kind} run"):
                    return True
            # 每日格子已领、本次运行格子却被占（同一 run_id 并发，理论上不会发生）：
            # 按 run 拒绝，宁可少试也不越过上限。
            self.last_denied_scope = "run"
            return False
        except OSError as exc:
            log(f"  {self.kind} 额度令牌领取失败（{type(exc).__name__}: {exc}）→ 按拒绝处理")
            self.last_denied_scope = "error"
            return False


def _budget_text(budget) -> str:
    if budget is None:
        return ""
    if hasattr(budget, "describe"):
        return budget.describe()
    return f"整批 {budget.used()}/{budget.limit}"


def _quota_note(budget):
    """额度被拒时的 (scope, 明确状态)；旧口径整批额度返回 batch。"""
    if budget is None:
        return "", ""
    scope = getattr(budget, "last_denied_scope", None)
    if scope is None:
        return "batch", "整批额度已用尽（旧口径）"
    if scope == "daily":
        return "daily", QUOTA_DAILY_EXHAUSTED_MSG
    if scope == "run":
        return "run", QUOTA_RUN_EXHAUSTED_MSG
    if scope == "error":
        return "error", "额度令牌不可用，按拒绝处理"
    return scope, ""


def _write_ladder_ledger(out: LadderOutcome, tag: str) -> None:
    """关页阶梯的账：哪一级关掉的、用了几次、截图；不记礼物、不影响判据。"""
    record = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tag": tag,
        "kind": "close_ladder",
        "reason": out.reason,
        "level": out.level,
        "success": out.success,
        "attempts": out.attempts,
        "used": out.used,
        "denied": out.denied,
        "activity_before": out.activity_before,
        "activity_after": out.activity_after,
        "shots": out.shots,
        # 2026-11-25：X 轮数、是否真试、额度卡在哪层、逐次 activity 前后对照
        "x_clicks": out.x_clicks,
        "attempted": out.attempted,
        "budget_scope": out.budget_scope,
        "status": (QUOTA_DAILY_EXHAUSTED_MSG if out.denied and out.budget_scope == "daily"
                   else QUOTA_RUN_EXHAUSTED_MSG if out.denied and out.budget_scope == "run"
                   else ""),
        "quota": out.quota,
        "run_id": out.run_id,
        "tries": out.tries,
        "steps": out.steps,
        "counted_as_grant": False,
        "verdict_effect": "none",
        "deadpage_tokens_touched": False,
    }
    try:
        CLOSE_LADDER_LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(CLOSE_LADDER_LEDGER, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        log(f"    关页阶梯台账写入失败：{type(exc).__name__}: {exc}")


def _on_welfare(client) -> bool:
    try:
        return has(ocr_rows(client), WELFARE_KEYS)
    except Exception:  # noqa: BLE001
        return False


def home_and_relaunch(adb: str, dev: str, wait: float = 6.0) -> bool:
    """keyevent 3（HOME）→ am start 主界面 → 不行再用 launcher intent 兜底。

    只重启 Activity：**不 force-stop、不重启模拟器、不动别的包**。
    2026-11-24 实机（12:57）：HOME 之后 `am start -n …MainFlutterActivity` 并不
    总能把 QQ阅读 拉回前台（焦点还停在 lawnchair），阶梯③ 因此误判失败、白白落到
    dead page。这里补一级 launcher intent（monkey -p PKG -c LAUNCHER，本项目一直在
    用，不杀进程），并读 Activity 复核。
    """
    if not adb:
        return False
    try:
        subprocess.run([adb, "-s", dev, "shell", "input keyevent 3"],
                       capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"    HOME 键发送失败：{type(exc).__name__}: {exc}")
        return False
    time.sleep(1.2)
    try:
        subprocess.run([adb, "-s", dev, "shell", "am start -n " + HOME_ACTIVITY],
                       capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"    am start 失败：{type(exc).__name__}: {exc}")
    time.sleep(wait)
    act = activity(adb, dev)
    # 2026-11-24b：本包内的广告 Activity（com.byazt.dv.Stub_Standard_Portrait_
    # Activity）也含 PKG 字样 → 只看「本包」会假绿（实机 13:08：报「✅ 已回主界面」
    # 时人还在广告页）。必须同时要求「不在广告容器」。
    if PKG in act and not in_ad(act):
        return True
    log("    am start 未回前台（或仍在广告 Activity）→ 用 launcher intent 兜底（不 force-stop）")
    try:
        subprocess.run([adb, "-s", dev, "shell",
                        f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1"],
                       capture_output=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"    launcher intent 失败：{type(exc).__name__}: {exc}")
        return False
    time.sleep(10.0)
    act = activity(adb, dev)
    if PKG in act and not in_ad(act):
        return True
    # 最后一级（不 force-stop、不杀进程、不动 deadpage）：CLEAR_TASK 重开主界面，
    # 把本包内的广告 Activity 从任务栈里弹掉。实机 13:08 只靠 am start 会被
    # 系统恢复成同一个广告 Activity。
    log("    仍在广告 Activity → CLEAR_TASK 重开主界面（不 force-stop）")
    try:
        subprocess.run([adb, "-s", dev, "shell",
                        "am start -n " + HOME_ACTIVITY + " -f 0x10008000"],
                       capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"    CLEAR_TASK 启动失败：{type(exc).__name__}: {exc}")
        return False
    time.sleep(9.0)
    act = activity(adb, dev)
    return bool(PKG in act and not in_ad(act))


def parse_uia_left_close_nodes(xml_text: str) -> list:
    """解析 uiautomator dump：左上角 clickable=true 的节点 → 真正的返回/关闭控件。

    坐标换算到 Maa 720 宽坐标系（按根节点宽度缩放）；只要中心点落在 LEFT_ARROW_ZONE
    内、且不是整块大容器的节点。带 back/返回/close/关闭/nav 字样的优先，其次面积小的。
    """
    text = xml_text or ""
    start = text.find("<hierarchy")
    end = text.rfind("</hierarchy>")
    if start < 0 or end < 0:
        return []
    try:
        root = ET.fromstring(text[start:end + len("</hierarchy>")])
    except ET.ParseError:
        return []
    boxes = []
    for node in root.iter("node"):
        m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", node.get("bounds", ""))
        if m:
            boxes.append((node, *map(int, m.groups())))
    if not boxes:
        return []
    width = boxes[0][3] if boxes[0][1] == 0 else max(b[3] for b in boxes)
    if width <= 0:
        return []
    scale = 720.0 / width
    zone_x, zone_y = LEFT_ARROW_ZONE
    found = []
    for node, x1, y1, x2, y2 in boxes:
        if node.get("clickable") != "true" or x2 <= x1 or y2 <= y1:
            continue
        cx, cy = round((x1 + x2) / 2 * scale), round((y1 + y2) / 2 * scale)
        w, h = (x2 - x1) * scale, (y2 - y1) * scale
        if cx >= zone_x or cy >= zone_y or cy <= 35 or w > 360 or h > 200:
            continue
        label = (node.get("content-desc") or node.get("text")
                 or node.get("resource-id") or node.get("class") or "")
        hint = any(k in label.lower() for k in ("back", "返回", "close", "关闭", "nav"))
        found.append({"center": (cx, cy), "bounds": [x1, y1, x2, y2],
                      "label": label[:60], "hint": hint, "area": w * h})
    found.sort(key=lambda n: (not n["hint"], n["area"], n["center"][1], n["center"][0]))
    return found


def uia_left_close_nodes(adb: str, dev: str, timeout: float = 20.0) -> list:
    """adb shell uiautomator dump → 左上可点击节点；失败/超时返回 []（交 OCR 补位）。"""
    if not adb:
        return []
    try:
        proc = subprocess.run(
            [adb, "-s", dev, "shell",
             f"uiautomator dump {UIA_DUMP_REMOTE} >/dev/null 2>&1; cat {UIA_DUMP_REMOTE}"],
            capture_output=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"    uiautomator dump 失败（{type(exc).__name__}）→ 交 OCR 定位")
        return []
    raw = getattr(proc, "stdout", b"") or b""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    nodes = parse_uia_left_close_nodes(raw if isinstance(raw, str) else "")
    if nodes:
        log(f"    uiautomator：左上可点击节点 {len(nodes)} 个，首选 {nodes[0]['bounds']}"
            f"「{nodes[0]['label']}」→ {nodes[0]['center']}")
    else:
        log("    uiautomator：左上没有可点击节点（或 dump 不可用）→ 交 OCR 定位")
    return nodes


def _locate_left_arrow(client, adb: str, dev: str, tried=()):
    """每次点击前**重新**定位左上 `<`：uiautomator 可点击 bounds → OCR → 固定点兜底。

    绝不复用上一次的定位结果；同级重试时优先换一个本级还没点过的候选。
    返回 (point, source, label)。
    """
    cands = []
    for node in uia_left_close_nodes(adb, dev):
        cands.append((tuple(node["center"]), "uiautomator", node["label"]))
    try:
        rows = ocr_rows(client)
    except Exception:  # noqa: BLE001
        rows = []
    bpt, blab = find_back_button(rows)
    if bpt is not None and blab != "fallback":
        cands.append((tuple(bpt), "OCR", blab))
    cands.append((tuple(LEFT_BACK), "固定点兜底", "fallback"))
    done = {tuple(t) for t in tried}
    for pt, source, label in cands:
        if pt not in done:
            return pt, source, label
    return cands[0]


def _ladder_try(client, adb: str, dev: str, level: str, k: int, action,
                point=None, source: str = "") -> dict:
    """阶梯里的一次尝试：动作 → 等 LADDER_SETTLE_SECONDS → 读 Activity → OCR 复核。

    「已关掉」的判据（不放宽）：OCR 见到福利页文案（与旧判据相同）；或 Activity 已离开
    广告容器且画面是结算前置的安全验证（这正是关页成功后的弹层，绝不能再按 BACK 丢掉）。
    返回一条台账 step：activity 前后对照、是否离开广告容器、失败原因。
    """
    before = activity(adb, dev) if adb else ""
    action()
    time.sleep(LADDER_SETTLE_SECONDS)
    after = activity(adb, dev) if adb else ""
    left_ad = bool(after) and PKG in after and not in_ad(after)
    welfare = captcha = False
    for poll in range(LADDER_CONFIRM_POLLS):
        rows = ocr_rows(client)
        welfare = has(rows, WELFARE_KEYS)
        captcha = has(rows, K_CAPTCHA)
        if welfare or (captcha and left_ad):
            break
        if poll + 1 < LADDER_CONFIRM_POLLS:
            time.sleep(LADDER_CONFIRM_GAP)
            if adb:
                after = activity(adb, dev)
                left_ad = bool(after) and PKG in after and not in_ad(after)
    closed = bool(welfare or (captcha and left_ad))
    if closed:
        why = "福利页文案已出现" if welfare else "已离开广告容器且弹出结算前置安全验证"
    elif before and after and before == after:
        why = "Activity 未变化（同一窗口仍在前台），OCR 无福利页文案"
    elif left_ad:
        why = "Activity 已离开广告容器，但 OCR 未见福利页/安全验证"
    elif after and in_ad(after):
        why = "Activity 换了窗口但仍在广告容器"
    else:
        why = "Activity 不可读且 OCR 无福利页文案"
    log(f"    → {'✅ 已关' if closed else '❌ 未退出'}：{why}；"
        f"Activity {before[-60:] or '?'} → {after[-60:] or '?'}")
    return {"at": time.strftime("%H:%M:%S"), "level": level, "try": k,
            "point": list(point) if point else None, "source": source,
            "activity_before": before, "activity_after": after,
            "left_ad": left_ad, "welfare": welfare, "captcha": captcha,
            "closed": closed, "reason": why}


def close_ladder(client, adb: str, dev: str, tag: str = "x",
                 budget=None, reason: str = "", x_clicks: int = 0) -> LadderOutcome:
    """关页阶梯：左上 < → BACK → HOME + am start，三级全失败才算 dead page。

    每一步都截图；额度由调用方传入（_main 用 RunDailyBudget：每次运行 3 次 + 每日
    12 次，2026-11-25；旧调用不传时仍是整批 CloseLadderBudget），**不动** deadpage 的
    bounded_restart_* 令牌。
    2026-11-25：今天 6 次阶梯 3 成 3 败（固定点 (30,53) ＋ OCR 只定位一次）。现在左上 `<`
    每次点击前都重新定位（uiautomator 可点击 bounds 优先、OCR 补充、固定点兜底），点后
    0.6s 读 Activity，同级没退出原地再试 1 次，两次都失败才降级 BACK（同样 2 次），再不行
    才 HOME+am start；台账逐次记 activity 前后对照与失败原因。
    """
    out = LadderOutcome(reason=reason, x_clicks=int(x_clicks or 0))
    budget = budget if budget is not None else CloseLadderBudget(
        batch=default_batch_key(dev))
    out.run_id = str(getattr(budget, "run_id", "") or "")
    out.activity_before = activity(adb, dev) if adb else ""
    # 2026-11-24：前台根本不是 QQ阅读（桌面/别的 App）时，关页阶梯无从下手，
    # 领了额度也只是空烧。这种情况直接跳过，不写令牌。
    if out.activity_before and PKG not in out.activity_before:
        out.level = "skipped_not_foreground"
        out.reason = f"{reason}（前台不是 {PKG}，不烧关页阶梯额度）"
        log(f"  跳过关页阶梯：前台是 {out.activity_before[-40:]}，不是 {PKG}")
        _write_ladder_ledger(out, tag)
        return out
    if not budget.claim():
        out.denied = True
        out.budget_scope, note = _quota_note(budget)
        out.quota = _budget_text(budget)
        log(f"  关页阶梯额度已用尽（{out.quota}）→ 不走阶梯，交 dead page 兜底；X轮数={out.x_clicks}")
        log(f"  QUOTA_EXHAUSTED kind=close_ladder scope={out.budget_scope} attempted=false：{note}")
        _write_ladder_ledger(out, tag)
        return out
    out.attempted = True
    out.used = budget.used()
    out.quota = _budget_text(budget)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    log(f"  === 关页阶梯（{out.quota}；X轮数={out.x_clicks}）===")

    def _closed(suffix: str, msg: str) -> LadderOutcome:
        out.shots.append(_save_shot(client, f"{tag}_ladder_{stamp}_{suffix}_ok"))
        out.success = True
        out.activity_after = activity(adb, dev) if adb else ""
        log(msg)
        _write_ladder_ledger(out, tag)
        return out

    # 第 1 级：左上 <（单页广告右上 X 是创意里画的假按钮，真关闭在左上）
    out.attempts += 1
    out.level = "left_arrow"
    out.shots.append(_save_shot(client, f"{tag}_ladder_{stamp}_1_leftarrow"))
    tried_pts = []
    for k in range(1, LADDER_TRIES_PER_LEVEL + 1):
        pt, source, label = _locate_left_arrow(client, adb, dev, tried_pts)
        tried_pts.append(tuple(pt))
        log(f"  阶梯①-{k}：点左上 @ {pt}（{source}「{label}」，点击前重新定位）")
        step = _ladder_try(client, adb, dev, "left_arrow", k,
                           lambda p=pt: client.click(*p), point=pt, source=source)
        out.steps.append(step)
        out.tries += 1
        if step["closed"]:
            return _closed("1_leftarrow", f"  ✅ 阶梯①-{k}：左上 @ {pt}（{source}）关掉广告页")

    # 第 2 级：BACK 一层（同级同样最多 2 次）
    out.attempts += 1
    out.level = "back"
    out.shots.append(_save_shot(client, f"{tag}_ladder_{stamp}_2_back"))
    for k in range(1, LADDER_TRIES_PER_LEVEL + 1):
        log(f"  阶梯②-{k}：BACK")
        step = _ladder_try(client, adb, dev, "back", k,
                           lambda: client.click_key(4), source="keyevent 4")
        out.steps.append(step)
        out.tries += 1
        if step["closed"]:
            return _closed("2_back", f"  ✅ 阶梯②-{k}：BACK 关掉广告页")

    # 第 3 级：HOME + am start 回前台（不 force-stop、不重启模拟器）
    out.attempts += 1
    out.level = "home_restart"
    out.shots.append(_save_shot(client, f"{tag}_ladder_{stamp}_3_home"))
    log("  阶梯③：keyevent 3(HOME) → am start 主界面")
    act_b3 = activity(adb, dev) if adb else ""
    relaunched = home_and_relaunch(adb, dev)
    act_a3 = activity(adb, dev) if adb else ""
    log(f"    回主界面：{'✅ 是' if relaunched else '❌ 否'}；Activity={act_a3[:100]}")
    rows = []
    if relaunched:
        try:
            rows = goto_welfare(client)
        except Exception as exc:  # noqa: BLE001
            log(f"    阶梯③后 goto_welfare 异常：{type(exc).__name__}: {exc}")
            rows = []
    ok3 = bool(relaunched and has(rows, WELFARE_KEYS))
    out.tries += 1
    out.steps.append({"at": time.strftime("%H:%M:%S"), "level": "home_restart", "try": 1,
                      "point": None, "source": "keyevent 3 + am start",
                      "activity_before": act_b3, "activity_after": act_a3,
                      "left_ad": bool(act_a3) and PKG in act_a3 and not in_ad(act_a3),
                      "welfare": ok3, "captcha": False, "closed": ok3,
                      "reason": ("回主界面并进福利页" if ok3 else
                                 "HOME+am start 后未回前台" if not relaunched else
                                 "回了前台但福利页文案未出现")})
    if ok3:
        return _closed("3_home", "  ✅ 阶梯③：HOME + am start 后回到福利页")

    out.level = "none"
    out.activity_after = activity(adb, dev) if adb else ""
    out.shots.append(_save_shot(client, f"{tag}_ladder_{stamp}_4_failed"))
    out.quota = _budget_text(budget)
    log(f"  ⛔ 关页阶梯三级全失败（{out.quota}；尝试 {out.tries} 次）→ 才算 dead page")
    _write_ladder_ledger(out, tag)
    return out


def _restart_hook_factory(client, adb, dev, args, budget):
    """给 close_ad 的兜底钩子：只有显式 --bounded-restart 才允许重启。"""
    def hook(reason: str) -> bool:
        if not getattr(args, "bounded_restart", False):
            log("  ⛔ 未开启 --bounded-restart → 不做受控重启，交人工")
            return False
        out = bounded_restart(client, adb, dev, reason=reason,
                              tag=getattr(args, "tag", "br"), budget=budget)
        return bool(out.recovered)
    return hook


def stop_app_only(adb: str, dev: str) -> bool:
    """只 force-stop QQ 阅读：不启动、不回福利页、不刷广告。

    2026-11-24：死页额度用尽后直接退出会把 app 留在
    com.byazt.dv.Stub_Standard_Portrait_Activity 死页上，下一轮连福利页基线都
    读不出来（当天 10:30 的 exit=5 BASELINE_UNREADABLE 就是这么来的）。只停
    不启，下一轮就是干净冷启。
    """
    if not adb:
        log("  DEAD_PAGE_STOPPED_APP 失败：缺少 adb 地址，无法 force-stop")
        return False
    try:
        proc = subprocess.run([adb, "-s", dev, "shell", f"am force-stop {PKG}"],
                              capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"  DEAD_PAGE_STOPPED_APP 失败：{type(exc).__name__}: {exc}")
        return False
    if getattr(proc, "returncode", 0) not in (0, None):
        log(f"  DEAD_PAGE_STOPPED_APP 返回码 {proc.returncode}（adb 未确认）")
        return False
    time.sleep(2.0)
    log(f"  DEAD_PAGE_STOPPED_APP 已 am force-stop {PKG}（只停不启，下一轮冷启）")
    return True


def _dead_page_exit(client, adb: str, dev: str, tag: str, where: str,
                    scope: str = DEFAULT_RESTART_SCOPE, budget=None):
    """死页且该用途的受控重启额度用尽：留证据 → 只停 app → 判失败退出。

    额度用尽不等于可以把 app 丢在死页上：先 force-stop（不启动、不回福利页、
    不刷广告），下一轮才是干净冷启。台账记 attempted=false / denied=true /
    app_stopped=true，仍 counted_as_grant=false、verdict_effect="none"。
    """
    act = activity(adb, dev) if adb else ""
    if adb and not in_ad(act):
        return None
    rows = []
    try:
        rows = ocr_rows(client)
    except Exception:  # noqa: BLE001
        rows = []
    if has(rows, WELFARE_KEYS):
        return None
    _save_shot(client, f"{tag}_dead_page_{time.strftime('%Y%m%d_%H%M%S')}")
    log(f"  ⛔ 死页（{where}）且 {scope} 额度已用尽 → 不再重试")
    log(f"  Activity: {act[:110] if adb else '<no adb>'}")
    log(f"  画面: {texts(rows)[:160]}")
    bscope, note = _quota_note(budget)
    if note:
        log(f"  QUOTA_EXHAUSTED kind={scope} scope={bscope} attempted=false：{note}")
    log("VERDICT: FAIL 广告页退不出，受控重启额度已用尽"
        "（residue 1 次/天；deadpage 每次运行 2 次、每日 8 次）"
        + (f"：{note}" if note else ""))
    stopped = stop_app_only(adb, dev)
    out = RestartOutcome(reason=f"死页额度用尽：{where}", denied=True,
                         app_stopped=stopped, scope=scope)
    out.budget_scope = bscope
    out.run_id = str(getattr(budget, "run_id", "") or "")
    out.quota = _budget_text(budget)
    out.activity_before = act
    out.activity_after = activity(adb, dev) if adb else ""
    _write_restart_ledger(out, tag)
    return EXIT_DEAD_PAGE


def reenter_ad(client, attempts: int = 4) -> bool:
    """受控重启回到福利页后，重新点「立即观看/去完成」换一条广告。"""
    for _ in range(attempts):
        pt, label = find_watch_button(ocr_rows(client))
        if pt is not None:
            log(f"  重新点「{label}」@ {pt} 换一条广告")
            client.click(*pt)
            time.sleep(4.0)
            return True
        time.sleep(2.0)
    log("  ⚠️ 重启后没找到「立即观看/去完成」→ 本轮放弃")
    return False



def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class AdCaptchaBlocked(RuntimeError):
    pass


def block_for_captcha(client, rows, frame=None):
    path = LOG_DIR / ("captcha_blocked_" + time.strftime("%Y%m%d_%H%M%S") + ".png")
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (frame if frame is not None else client.screencap()).save(path)
    except Exception as exc:
        log(f"  验证码留图失败，仍保持阻塞：{exc}")
    raise AdCaptchaBlocked(f"BLOCKED_BY_CAPTCHA: 验证码阻塞，需人工；截图={path}；OCR={texts(rows)}")


def _read_ocr_frame(client, frame, params=None) -> list:
    return [[t, list(b)] for t, b in
            client.recognize("OCR", params or {}, frame).text_boxes()]


def captcha_solver_settings(config_path=None):
    """按配置读 captcha.solver / captcha.max_attempts（默认 slide / 2）。"""
    solver, attempts = "slide", 2
    try:
        cfg = load_config(config_path) if config_path else None
        cap = getattr(cfg, "captcha", None) if cfg is not None else None
        if cap is not None:
            solver = str(getattr(cap, "solver", solver) or solver)
            attempts = int(getattr(cap, "max_attempts", attempts) or attempts)
    except Exception as exc:  # noqa: BLE001
        log(f"  (读 captcha 配置失败 {type(exc).__name__}: {exc} → 用默认 {solver}/{attempts})")
    return solver, max(1, attempts)


def captcha_slide_rounds(config_path=None) -> int:
    """每次求解尝试传给子进程的轮数：captcha.slide_rounds，未配置时用 6。

    与 scripts/live_captcha_auto.py 的 --max-rounds 默认值对齐（2026-12-08）。
    """
    rounds = CAPTCHA_SLIDE_ROUNDS
    try:
        cfg = load_config(config_path) if config_path else None
        cap = getattr(cfg, "captcha", None) if cfg is not None else None
        if cap is not None:
            rounds = int(getattr(cap, "slide_rounds", rounds) or rounds)
    except Exception as exc:  # noqa: BLE001
        log(f"  (读 captcha.slide_rounds 失败 {type(exc).__name__}: {exc}"
            f" → 用默认 {rounds})")
    return max(1, rounds)


def _kill_tree(pid) -> None:
    """taskkill /T /F：venv 的 python.exe 是启动器，真正干活的是它的子进程。"""
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))],
                       capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001
        log(f"    taskkill 失败：{type(exc).__name__}: {exc}")


def _run_solver_once(config_path, rounds: int, deadline: float):
    """跑一次 live_captcha_auto.py：流式打印 + 硬截止 + 杀整棵进程树。

    2026-11-24 教训（13:24:56 调起后一直没返回、没有 _after.png）：
    `subprocess.run(timeout=240)` 对 venv 的 python.exe 启动器无效——超时只杀启动器，
    真进程还攥着管道，`communicate()` 等 EOF 永远不返回；而且 `capture_output`
    把求解器输出全缓冲，卡住时一行日志都看不到。改成 Popen + 读线程 + taskkill /T /F。
    """
    cfg = config_path or str(ROOT / "configs" / "qqreader.local.json")
    command = [sys.executable, str(ROOT / "scripts" / "live_captcha_auto.py"),
               "--config", str(cfg), "--max-rounds", str(int(rounds)),
               "--settle", "2.5"]
    log("  " + " ".join(command))
    t0 = time.time()
    proc = subprocess.Popen(command, cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", bufsize=1,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    tail = []

    def _pump():
        try:
            for line in proc.stdout:
                line = (line or "").rstrip()
                if not line:
                    continue
                tail.append(line)
                log("    | " + line)
        except Exception:  # noqa: BLE001
            pass

    th = threading.Thread(target=_pump, daemon=True)
    th.start()
    timed_out = False
    while proc.poll() is None:
        if time.time() - t0 > deadline:
            timed_out = True
            log(f"  ⏱ 求解器超过 {deadline:.0f}s 未结束 → taskkill /T /F 杀整棵进程树")
            _kill_tree(proc.pid)
            break
        time.sleep(0.5)
    try:
        proc.wait(timeout=15)
    except Exception:  # noqa: BLE001
        _kill_tree(proc.pid)
    th.join(timeout=5.0)
    rc = proc.poll()
    log(f"  求解返回 rc={rc}{'（超时强杀）' if timed_out else ''}，"
        f"用时 {time.time() - t0:.1f}s，日志 {len(tail)} 行")
    return rc, timed_out, tail


def run_captcha_solver(client, config_path, deadline: float = CAPTCHA_SOLVER_DEADLINE):
    """按配置跑 slide 求解器：max_attempts 次尝试，每次 CAPTCHA_SLIDE_ROUNDS 轮滑动。

    每次尝试后都重新 OCR 复核；验证码文案消失才算通过（「提交即通过」禁止）。
    全程**不按 BACK、不点取消**——验证框是结算的前置校验，丢掉就等于放弃结算。
    """
    solver, attempts = captcha_solver_settings(config_path)
    rounds = captcha_slide_rounds(config_path)
    if solver != "slide":
        log(f"  ⚠️ captcha.solver={solver}（本项目只有 slide 求解器，不接外部验证码服务）"
            f" → 仍用 slide")
    t0 = time.time()
    last_rows, last_tail = [], []
    for attempt in range(1, attempts + 1):
        left = deadline - (time.time() - t0)
        if left <= 5.0:
            log("  ⏱ 求解总预算已用完 → 停止尝试")
            break
        log(f"  === 验证码求解 第 {attempt}/{attempts} 次"
            f"（每次 {rounds} 轮滑动，solver={solver}）===")
        rc, timed_out, tail = _run_solver_once(config_path, rounds, left)
        last_tail = tail
        time.sleep(2.0)
        last_rows = ocr_rows(client)
        if not timed_out and rc == 0 and last_rows and not has(last_rows, K_CAPTCHA):
            log(f"  ✅ 第 {attempt} 次求解后复核：验证码已消失")
            return True, last_rows, last_tail
        log(f"  ❌ 第 {attempt} 次求解后复核：验证码仍在"
            f"（rc={rc}{'，超时' if timed_out else ''}）→ 不当作通过")
    return False, last_rows, last_tail


def step7_captcha(client, config_path):
    """验证码现场 → 项目自带 slide 求解器 → 复核消失。绝不 BACK / 取消 / 丢框。"""
    frame = None
    rows = []
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        frame = client.screencap()
        rows = _read_ocr_frame(client, frame)
        if rows and not has(rows, K_CAPTCHA):
            return rows
        if not rows:
            raise RuntimeError("步骤7前OCR为空，不能确认验证码现场")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        frame.save(LOG_DIR / f"captcha_cli_{stamp}_before.png")
        log("CAPTCHA_PATH=scripts/live_captcha_auto.py (subprocess, sendevent, 流式)")
        ok, _rows2, tail = run_captcha_solver(client, config_path)
        frame = client.screencap()
        rows = _read_ocr_frame(client, frame)
        frame.save(LOG_DIR / f"captcha_cli_{stamp}_after.png")
        log("  处理后OCR：" + texts(rows)[:200])
        if ok:
            return rows
        solved_line = any("SOLVED" in ln for ln in tail)
        log(f"  求解未确认通过（solver_solved_line={solved_line}）→ 保持阻塞，不按 BACK")
    except Exception as exc:  # noqa: BLE001
        log(f"  专用CLI求解异常，保持阻塞：{type(exc).__name__}: {exc}")
    block_for_captcha(client, rows, frame)


def wait_captcha_after_close(client, adb, dev, config_path=None, tag: str = "x",
                             watch: float = None, gap: float = None):
    """关页成功后主动盯 CAPTCHA_WATCH_SECONDS 秒，接住「结算前置安全验证」。

    返回 (seen, rows)。命中就交 step7_captcha：**绝不 BACK / 取消 / 丢框**。
    连续 CAPTCHA_CLEAN_POLLS_TO_STOP 次干净（且至少 9s）就提前收工。
    """
    watch = CAPTCHA_WATCH_SECONDS if watch is None else float(watch)
    gap = CAPTCHA_WATCH_GAP if gap is None else float(gap)
    t0 = time.time()
    clean = 0
    polls = 0
    rows = []
    while time.time() - t0 < watch:
        rows = ocr_rows(client)
        polls += 1
        if has(rows, K_CAPTCHA):
            log(f"  ⚠️ 关页后 {time.time() - t0:.1f}s 出现安全验证"
                f"（结算前置校验）→ 交 slide 求解器，**不按 BACK**")
            _save_shot(client, f"{tag}_captcha_after_close_{time.strftime('%Y%m%d_%H%M%S')}")
            rows = step7_captcha(client, config_path)
            _save_shot(client, f"{tag}_captcha_after_close_solved")
            log(f"  ✅ 安全验证已过：{texts(rows)[:120]}")
            return True, rows
        clean += 1
        if clean >= CAPTCHA_CLEAN_POLLS_TO_STOP and time.time() - t0 >= 9.0:
            log(f"  关页后 {time.time() - t0:.0f}s 内 {polls} 次轮询未见安全验证 → 收工")
            return False, rows
        time.sleep(gap)
    log(f"  关页后 {watch:.0f}s 窗口内未见安全验证（{polls} 次轮询）")
    return False, ocr_rows(client)



def ocr_rows(client, params=None) -> list:
    try:
        frame = client.screencap()
        rows = _read_ocr_frame(client, frame, params)
    except Exception as exc:
        log(f"  (OCR 失败 {type(exc).__name__})")
        return []
    return rows


def texts(rows) -> str:
    return " | ".join(t for t, _ in rows)


def has(rows, needles) -> bool:
    j = texts(rows)
    return any(n in j for n in needles)


def find(rows, needle):
    hits = []
    for text, box in rows:
        if needle in text:
            x, y, w, h = box
            hits.append(((x + w // 2, y + h // 2), text, y))
    if not hits:
        return None, None
    hits.sort(key=lambda t: -t[2])
    return hits[0][0], hits[0][1]


def find_watch_button(rows):
    """定位小视频广告卡右侧入口按钮（「立即观看」或新版「去完成」）。

    福利页上方「限时任务领赠币」也有「去完成」按钮，因此必须锚定在
    小视频礼物卡的 y 带内查找，严禁无锚点全局匹配「去完成」。
    """
    pt, label = find(rows, "立即观看")
    if pt is not None:
        return pt, label
    anchor_y = None
    for text, box in rows:
        if any(anchor in text for anchor in WATCH_ROW_ANCHORS):
            anchor_y = box[1]
            break
    if anchor_y is None:
        return None, None
    hits = []
    for text, box in rows:
        t = text.strip()
        if t not in ("去完成", "立即观看"):
            continue
        x, y, w, h = box
        cx, cy = x + w // 2, y + h // 2
        if cx >= 450 and (anchor_y - 60) <= cy <= (anchor_y + 140):
            hits.append((abs(cy - anchor_y), (cx, cy), t))
    if not hits:
        return None, None
    hits.sort(key=lambda item: item[0])
    return hits[0][1], hits[0][2]


def find_creative(rows):
    """找广告创意按钮（底部 CTA）。优先命中底部（y 大）的那个，避免点到标题里的同名字。

    词表匹配失败时退化为「屏幕最下方那个短文本按钮」，但排除提示语/退出类文案
    （K_NOT_BUTTON），否则会点到「进入详情页或第三方应用」这种纯标签，等于点空白
    → 直接弹「现在退出就没有奖励哦」，二次计时根本没开始。
    """
    from qqreader.tasks.level_ad import carrier_ad_landing
    if carrier_ad_landing(rows):
        return None, None  # Never click an authentication submit button.

    if third_party_login_required(rows):
        return None, None  # 第三方账号登录页（抖音授权等）：绝不代登、绝不打开 App
    best = None
    for kw in K_CREATIVE:
        for text, box in rows:
            if kw in text and len(text) <= 12:
                x, y, w, h = box
                cx, cy = x + w // 2, y + h // 2
                if cy < 220:        # 顶部状态栏/角标区域不算
                    continue
                score = (cy, -len(text))
                if best is None or score > best[0]:
                    best = (score, (cx, cy), text)
    if best:
        return best[1], best[2]

    # 兜底：词表全不中（如「立即抢购」「限时秒杀」等新 CTA）→ 取最下方可点短文本
    pool = []
    for text, box in rows:
        t = text.strip()
        if not t or len(t) > 10:
            continue
        if any(k in t for k in K_NOT_BUTTON):
            continue
        if t in ("X", "x", "×", "+", "<", ">", "广告"):
            continue
        # 2026-11-24：单页广告上的「◆0」是奖励计数，不是按钮；纯数字/纯符号
        # 一律不进兜底创意池，否则会白点一次（实测 12:32 那帧就会被点）。
        if len(t) < 2 or re.fullmatch(r"[◆◇◈●○•·\-—\s]*\d{1,4}", t):
            continue
        x, y, w, h = box
        cx, cy = x + w // 2, y + h // 2
        if cy < 560:            # 只要屏幕下半部（720 空间的 CTA 区）
            continue
        pool.append((cy, cx, cx, cy, t))
    if pool:
        pool.sort(reverse=True)
        _, _, cx, cy, t = pool[0]
        return (cx, cy), f"{t}(兜底)"
    return None, None


def find_corner_x(rows):
    """广告容器的关闭 X。实测：不同广告主的 X 位置不同（快手≈(700,40)，
    京东≈(685,109)），且 OCR 常把它读成 "X"/"×"/"✕"/"x"。所以放宽到
    屏幕顶部 25%、右半屏，取最靠上最靠右的那个。"""
    best = None
    for text, box in rows:
        t = text.strip()
        if t in ("X", "x", "×", "✕", "╳") and len(t) == 1:
            x, y, w, h = box
            cx, cy = x + w // 2, y + h // 2
            # 720x1280 顶部 y<=35 为 Android 状态栏，不能当作广告关闭 X。
            if cx > 560 and y > 35 and cy < 320:
                score = (cy, -cx)
                if best is None or score < best[0]:
                    best = (score, (cx, cy))
    return best[1] if best else None


def find_back_button(rows):
    """识别「返回」按钮的真实位置（不写死坐标）。

    实测：广告落地页左上角是 `< ×` 合并框，`<` 在 (30,53)、`×` 在 (65,53)。
    点 `<` 才是"返回广告容器"，点 `×` 只是关掉落地页。文字识别常把它们
    拆开或合并，所以这里按 token 集合找，并取最靠左上（y 优先）的那个。
    找不到任何标记时回退到 LEFT_BACK。
    """
    cands = []
    for text, box in rows:
        t = text.strip()
        if not t:
            continue
        low = t.lower()
        # 2026-11-25：同一个 `<` 在同一页上会被 OCR 交替读成「<」和平假名「く」
        # （ads_daily.log 11:10:59 读「<」、11:11:02 起读「く」），漏掉「く」就只剩固定点。
        hit = (
            t in ("<", "‹", "〈", "←", "返回", "《", "＜", "く")
            or "返回" in t
            or low in ("back", "arrow_back")
        )
        if not hit:
            continue
        x, y, w, h = box
        cx, cy = x + w // 2, y + h // 2
        # 720x1280 顶部 y<=35 为 Android 状态栏，排除通知图标被误识为 </く 导致误点状态栏。
        if y > 35 and cy <= 220 and cx <= 300:          # 只在左上角区域取
            cands.append((cy, cx, cx, cy, t))
    if cands:
        cands.sort()
        _, _, cx, cy, t = cands[0]
        return (cx, cy), t
    return LEFT_BACK, "fallback"


# 二次计时的判据：点完底部 CTA 后，广告会切到落地页并出现「继续浏览 N 秒可获得奖励」
# 或倒计时「剩余 N」。注意不能只匹配「看30秒」——那是点之前就有的提示语，
# 用它判断会假绿（看起来计时了，其实一下都没浏览）。
K_TIMING = ("继续浏览", "秒可获得奖励", "秒后可获得奖励", "剩余")


def timing_started(rows) -> bool:
    return has(rows, K_TIMING)


def single_page_ad(rows) -> str:
    """识别「单页浏览型」广告：只停在页面上浏览就计费，没有视频二次计时。

    命中任一特征就返回命中的原文（写日志/台账用），否则返回空串。
    """
    joined = texts(rows)
    for marker in K_SINGLE_PAGE:
        if marker in joined:
            return marker
    m = SINGLE_PAGE_TIMING_RE.search(joined)
    return m.group(1) if m else ""


def single_page_strong(marker: str) -> bool:
    """是不是「只有单页广告才有」的标志（视频激励广告不会印这些）。

    2026-11-24 实机：「浏览广告9秒可获得奖励」也含「秒可获得奖励」，会让
    ``timing_started`` 判成「二次计时已启动」。单靠它分不清单页/视频，所以
    只有「查看内容，获取奖励」「已浏览页面N秒」这两个独占标志才凌驾于计时判定。
    """
    return bool(marker) and (marker in K_SINGLE_PAGE
                             or marker.startswith("已浏览页面"))


def single_page_settled(rows) -> tuple:
    """单页广告的**页面**结算信号：结算文案 或 页面计数 ◆N(N>0)。

    这只是页面信号；账户是否真到账仍只看回福利页后的礼物/赠币（PASS 判据不动）。
    """
    joined = texts(rows)
    for marker in K_SINGLE_PAGE_REWARD:
        if marker in joined:
            return True, f"settle_text:{marker}"
    m = SINGLE_PAGE_COUNTER_RE.search(joined)
    if m and int(m.group(1)) > 0:
        return True, f"counter:{m.group(1)}"
    return False, ""


@dataclasses.dataclass
class SinglePageOutcome:
    seen: bool = False
    marker: str = ""
    settled: bool = False
    settle_reason: str = ""
    seconds: float = 0.0
    polls: int = 0
    left_page: bool = False            # 页面自己关了 → 回到容器/福利页
    wechat_button_seen: bool = False   # 画面上出现过「允许打开微信」，但一次都没点
    before_shot: str = ""
    after_shot: str = ""


def watch_single_page(client, limit=None, gap=None, tag: str = "sp") -> SinglePageOutcome:
    """单页浏览型广告：留在页面按 2–3 秒轮询，**一个按钮都不点**。

    用户口径：这类页面只浏览；「点击允许打开微信」「立即领取」跳第三方一律不做。
    到点没结算 → settled=False，由上层判「该轮未结算」，绝不当死页。
    """
    limit = SINGLE_PAGE_POLL_SECONDS if limit is None else float(limit)
    gap = SINGLE_PAGE_POLL_GAP if gap is None else float(gap)
    out = SinglePageOutcome(seen=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rows = ocr_rows(client)
    out.marker = single_page_ad(rows) or "单页浏览型"
    out.wechat_button_seen = has(rows, K_WECHAT_OPEN)
    out.before_shot = _save_shot(client, f"{tag}_singlepage_{stamp}_before")
    log(f"  识别为单页浏览型广告（命中「{out.marker}」）→ 留在页面浏览，"
        f"不点「允许打开微信」")
    t_start = time.time()
    while time.time() - t_start < limit:
        time.sleep(gap)
        rows = ocr_rows(client)
        out.polls += 1
        out.seconds = time.time() - t_start
        if has(rows, K_WECHAT_OPEN):
            out.wechat_button_seen = True
        ok, why = single_page_settled(rows)
        if ok:
            out.settled, out.settle_reason = True, why
            log(f"  ✅ 单页广告出现结算信号（{why}）@ {out.seconds:.1f}s："
                f"{texts(rows)[:110]}")
            break
        if has(rows, WELFARE_KEYS):
            out.left_page = True
            log(f"  页面自行关闭并回到福利页 @ {out.seconds:.1f}s")
            break
        log(f"    ... 单页浏览 {out.seconds:.0f}s：{texts(rows)[:90]}")
    out.after_shot = _save_shot(client, f"{tag}_singlepage_{stamp}_after")
    if not out.settled:
        log(f"  单页浏览 {out.seconds:.0f}s 到点未见结算信号 → 该轮未结算"
            f"（不是死页；关页按阶梯走）")
    return out


# ---------------------------------------------------- 互动/直播广告（下滑浏览型）
# 2026-11-24b 实机（13:06，实例 4）：穿山甲直播间广告落地页写着
# 「需要下滑浏览更多才能领取奖励哦」，没有任何二次计时；广告自带的退出确认是
# 「继续观看 / 坚持退出」。这类素材必须**滑动浏览**才计费，所以单独一条分支：
# 只滑动、只轮询，一个按钮都不点（绝不点「进入直播间」拉起第三方 App）。

K_SWIPE = ("下滑浏览", "下滑查看更多", "下滑浏览更多", "上滑浏览更多")


def needs_swipe(rows) -> bool:
    """广告页提示「下滑浏览（更多）才能领取奖励」→ 必须滑动才计费。"""
    return has(rows, K_SWIPE)


def swipe_up(adb: str, dev: str, times: int = 3, duration_ms: int = 420) -> int:
    """在广告页中部上滑（= 页面往下翻），只滑动、不点任何按钮。"""
    done = 0
    if not adb:
        return done
    for _ in range(max(1, times)):
        try:
            subprocess.run([adb, "-s", dev, "shell",
                            "input swipe 360 900 360 340 %d" % duration_ms],
                           capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as exc:  # noqa: BLE001
            log(f"    滑动失败：{type(exc).__name__}: {exc}")
            return done
        done += 1
        time.sleep(2.5)
    return done


@dataclasses.dataclass
class SwipeOutcome:
    """互动/直播广告一轮的结论：只在页面看结算信号，不碰按钮。"""

    settled: bool = False
    settle_reason: str = ""
    left_page: bool = False
    seconds: float = 0.0
    swipes: int = 0
    before_shot: str = ""
    after_shot: str = ""


def watch_swipe_ad(client, adb: str, dev: str, tag: str = "sw",
                   limit: float = 25.0, gap: float = 2.5) -> SwipeOutcome:
    """互动/直播广告：留在页面滑动浏览并在页面上找结算信号，不点任何按钮。"""
    out = SwipeOutcome()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out.before_shot = _save_shot(client, f"{tag}_swipe_{stamp}_before")
    log("  识别为互动/直播广告（提示「下滑浏览…才能领取奖励」）→ 滑动浏览，"
        "不点「进入直播间」、不拉起任何第三方 App")
    out.swipes = swipe_up(adb, dev, times=3)
    t0 = time.time()
    while time.time() - t0 < limit:
        rows = ocr_rows(client)
        ok, why = single_page_settled(rows)
        if ok:
            out.settled = True
            out.settle_reason = why
            out.seconds = time.time() - t0
            log(f"  ✅ 滑动后出现结算信号（{why}）@ {out.seconds:.1f}s：{texts(rows)[:100]}")
            out.after_shot = _save_shot(client, f"{tag}_swipe_{stamp}_after")
            return out
        if has(rows, WELFARE_KEYS):
            out.left_page = True
            out.seconds = time.time() - t0
            log("  互动广告自行关闭并回到福利页（未见结算文案）")
            out.after_shot = _save_shot(client, f"{tag}_swipe_{stamp}_after")
            return out
        time.sleep(gap)
    out.seconds = time.time() - t0
    log(f"  滑动 {out.swipes} 次、浏览 {out.seconds:.0f}s 到点仍未结算 → "
        f"该轮未结算（不是死页；关页交阶梯）")
    out.after_shot = _save_shot(client, f"{tag}_swipe_{stamp}_after")
    return out


def congrats_noise(rows) -> list:
    """画面上有「恭喜」字样、但不是结算文案（多为广告创意自带）。"""
    return [text for text, _ in rows
            if "恭喜" in text and not any(k in text for k in K_GRANTED)]


def granted_now(rows) -> bool:
    """只有明确的结算文案才算「获得奖励」。

    2026-11-23 实机：广告创意本身写着「恭喜发财大吉大利」，旧判据最后那句
    ``"恭喜" in texts(...)`` 把它当成结算提示 → 点「立即观看」7 秒后就「结束浏览」→
    计费没跑完 → 复核 礼物 (0,12)→(0,12)、赠币 50→50，三次尝试全废。
    屏幕文本只作辅助信号，是否真到账只看福利页账户数字。
    """
    reward_rows = [(text, box) for text, box in rows if "恭喜获得限时奖励" not in text]
    return has(reward_rows, K_GRANTED)


@dataclasses.dataclass
class WatchProgress:
    """累计浏览时长 + 二次计时证据。

    2026-11-23 实机（实例 4）：那条广告的左上角角标和底部面板都原样印着
    「恭喜已获得奖励」，中间是创意「超值优惠 / 好物惊喜购 / 惊喜福利送不停」。
    ``granted_now`` 只认文案，于是点「立即观看」7 秒就判「已出现结算文案 →
    结束浏览」，计费没跑完 → 礼物 (0,12)→(0,12)、赠币 50→50，三次尝试全废。
    因此结算文案降级为候选信号：只有累计浏览满 ``WATCH_MIN_SECONDS`` 且拿到
    二次计时证据（继续浏览 N 秒 / 剩余 N）才允许离开浏览；是否真到账只看
    回福利页后的礼物/赠币增长。
    """

    seconds: float = 0.0
    timing_seen: bool = False

    def add(self, dt: float) -> None:
        if dt and dt > 0:
            self.seconds += float(dt)

    def note_timing(self, rows) -> bool:
        if timing_started(rows):
            self.timing_seen = True
        return self.timing_seen

    def charge_window_met(self) -> bool:
        return self.seconds >= WATCH_MIN_SECONDS

    def may_end_browse(self, rows) -> tuple[bool, str]:
        """(能否据此结束浏览, 原因码)。结算文案单独出现永远返回 False。"""
        if not granted_now(rows):
            return False, "no_settle_text"
        if not self.charge_window_met():
            return False, (
                f"settle_text_before_{WATCH_MIN_SECONDS:.0f}s({self.seconds:.1f}s)")
        if not self.timing_seen:
            return False, "settle_text_without_timer_evidence"
        return True, "settle_text_after_full_watch"


def settlement_verdict(*, settled_text: bool, watched_seconds: float,
                       timing_seen: bool, gift_up: bool, coin_up: bool) -> str:
    """结算判据：PASS 只认账户数字增长，文案永远不能单独算出 PASS。"""
    if gift_up or coin_up:
        return "PASS"
    if settled_text and watched_seconds >= WATCH_MIN_SECONDS and timing_seen:
        return "PARTIAL"
    return "FAIL"


def exit_dialog_button(rows):
    if has(rows, K_EXIT_DIALOG):
        for label in ("放弃奖励", "放弃领取"):
            point, _ = find(rows, label)
            if point is not None:
                return point
    if has(rows, (*K_EXIT_DIALOG, "确定要退出")):
        for text, (x, y, w, h) in rows:
            if text.strip() == "坚持退出":
                return x + w // 2, y + h // 2
    return None


def parse_gift(rows):
    for text, _ in rows:
        m = re.search(r"礼物\s*[（(]\s*(\d+)\s*/\s*(\d+)\s*[)）]", text)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


def parse_coin(rows):
    for text, _ in rows:
        m = re.search(r"今日已获赠币\s*(\d+)", text)
        if m:
            return int(m.group(1))
    return None


def activity(adb: str, dev: str) -> str:
    try:
        p = subprocess.run(
            [adb, "-s", dev, "shell", "dumpsys window | grep mCurrentFocus"],
            capture_output=True, text=True, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return (p.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001
        return f"<err {exc}>"


# 广告 Activity 特征。实测补齐（2026-10-26）：拼多多互动广告落在**本包内**的
# com.byazt.dv.Stub_Standard_Portrait_Activity，旧判据只认 ADActivity/Rewardvideo
# → 误报「已退出」，于是后面 6 次 BACK 全打在广告页上（daily_mvp3 的 FAIL 根因）。
AD_ACT_KEYS = ("ADActivity", "Rewardvideo", "Stub_Standard_Portrait", "byazt",
               "openadsdk", "tt_open_ad", "Kuaishou", "SplashAd")


def in_ad(act: str) -> bool:
    return any(k in act for k in AD_ACT_KEYS)


def _close_candidates(rows) -> list:
    """按「OCR 文本/控件中心点 → 角标 X」生成关闭候选，坐标去重、顺序稳定。"""
    cands: list[tuple[int, int, str]] = []
    for word in ("关闭广告", "跳过广告", "免看此广告", "立即关闭", "关闭"):
        pt, label = find(rows, word)
        if pt is None or label in ("跳过",):
            continue
        x, y = pt
        if y <= 35:
            continue
        for dx, dy in ((0, 0), (0, -10), (0, 10), (-10, 0), (10, 0)):
            cands.append((x + dx, max(36, y + dy), label if not (dx or dy) else label + "·偏"))
    fx = find_corner_x(rows)
    if fx:
        cands.append((fx[0], fx[1], "X·OCR"))
    # 实测有效 X 只有几个像素的差别：(676,120) 一点就退，而 (685,109) 全部点空，
    # 所以兜底表按 10px 粒度铺开，但每个坐标只会被点一次。
    for c in (RIGHT_CLOSE, (676, 120), (685, 109), (700, 45), (690, 60),
              (660, 45), (705, 115), (668, 112), (684, 128)):
        cands.append((c[0], c[1], "X"))
    seen: set[tuple[int, int]] = set()
    uniq: list[tuple[int, int, str]] = []
    for x, y, label in cands:
        if (x, y) in seen:
            continue
        seen.add((x, y))
        uniq.append((x, y, label))
    return uniq


def _focus_pkg(act: str) -> str:
    """从 mCurrentFocus 里取出前台包名。"""
    m = re.search(r"u0\s+([A-Za-z0-9_.]+)/", act or "")
    return m.group(1) if m else ""


def force_stop_foreign_ad(adb: str, dev: str) -> str:
    """只在广告落在**别的包**时才 force-stop 它；本包内的广告 Activity 一律不碰。"""
    if not adb:
        return ""
    pkg = _focus_pkg(activity(adb, dev))
    if not pkg:
        log("  读不到前台包名 → 跳过 force-stop")
        return ""
    if pkg == PKG:
        log(f"  广告 Activity 在 {PKG} 进程内 → 不 force-stop 本包")
        return ""
    log(f"  第三方广告进程 {pkg} 退不出 → am force-stop {pkg}（不碰 {PKG}）")
    try:
        subprocess.run([adb, "-s", dev, "shell", f"am force-stop {pkg}"],
                       capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(2.0)
    except Exception as exc:  # noqa: BLE001
        log(f"  force-stop {pkg} 失败：{exc}")
    return pkg


def bring_pkg_to_front(adb: str, dev: str) -> bool:
    """让 QQ 阅读自己的 launcher Activity 回到前台（不杀进程、不重启模拟器）。"""
    if not adb:
        return False
    try:
        subprocess.run([adb, "-s", dev, "shell",
                        f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1"],
                       capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(2.5)
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"  回前台失败：{exc}")
        return False


_CREATIVE_STOPWORDS = ("广告", "安全验证", "拖动下方滑块", "拖动滑块", "完成拼图",
                       "关闭", "跳过", "返回", "书架", "书城", "我的", "发现",
                       "下载", "安装")


def creative_skip_file(day: str = "") -> Path:
    return CREATIVE_SKIP_DIR / f"ad_creative_skip_{day or time.strftime('%Y%m%d')}.json"


def _normalize_creative_entry(entry) -> dict:
    """把一条创意记录收敛成自洽状态（2026-11-24e）。

    规则：``settled_at`` 一旦存在（当天这条创意真结算过），它就**不再是**「该跳过」的：
    strikes 归零、skip=False。历史文件里出现过 settled_at 与 skip=true 并存
    （14:57:55 真结算之后又被打上 2 个 strike），读进来就地收敛，不信任旧字段。
    """
    if not isinstance(entry, dict):
        return {}
    try:
        strikes = max(0, int(entry.get("strikes") or 0))
    except (TypeError, ValueError):
        strikes = 0
    entry["strikes"] = strikes
    if entry.get("settled_at"):
        entry["strikes"] = 0
        entry["skip"] = False
    else:
        entry["skip"] = bool(entry.get("skip")) and strikes >= CREATIVE_SKIP_MAX_STRIKES
    return entry


def load_creative_skips(day: str = "") -> dict:
    try:
        data = json.loads(creative_skip_file(day).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("creatives"), dict):
            for entry in data["creatives"].values():
                _normalize_creative_entry(entry)
            return data
    except Exception:  # noqa: BLE001
        pass
    return {"day": day or time.strftime("%Y%m%d"), "creatives": {}}


def save_creative_skips(data: dict) -> None:
    """原子落盘：先写同目录临时文件再 os.replace，绝不留下半截 JSON。

    ``settled_at`` / ``strikes`` / ``skip`` 三个字段永远在同一次写里一起更新
    ——不允许先写 settled_at 再回头清 strikes（今天那条自相矛盾的记录就是这么来的）。
    """
    try:
        CREATIVE_SKIP_DIR.mkdir(parents=True, exist_ok=True)
        for entry in data.get("creatives", {}).values():
            _normalize_creative_entry(entry)
        target = creative_skip_file(str(data.get("day") or ""))
        tmp = target.with_suffix(target.suffix + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except Exception as exc:  # noqa: BLE001
        log(f"  (创意跳过名单写入失败 {type(exc).__name__}: {exc})")


_CLOCK_RE = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)")
_CREATIVE_GLYPH_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")


def _normalize_creative_text(text: str) -> str:
    """落地页 OCR 归一化：去掉屏上时间、数字噪声与标点，只留稳定字形。

    计时器（浏览广告7秒）、计数（◆0）、状态栏时间（1:24 / 9:37）、价格库存
    每秒都在变；不归一化的话同一条素材每轮都算出新签名，跳过名单学不到东西。
    """
    t = (text or "").strip()
    if not t:
        return ""
    t = _CLOCK_RE.sub(" ", t)                     # 9:37 / 10:30 这种状态栏时间
    t = re.sub(r"\d+", "#", t)                    # 天数 / 倒计时 / 库存 / 价格
    return "".join(ch for ch in t
                   if ch == "#" or _CREATIVE_GLYPH_RE.match(ch))


def _has_glyph(token: str) -> bool:
    """token 里至少有一个字母/汉字才算证据（纯符号 `< ×` 不算）。"""
    return bool(_CREATIVE_GLYPH_RE.search(token or ""))


def _act_class(act: str) -> str:
    m = re.search(r"([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)", act or "")
    return m.group(2) if m else (act or "")[-40:]


def _act_pkg(act: str) -> str:
    """从 `mCurrentFocus=Window{..u0 pkg/Activity}` 里取广告包名。"""
    m = re.search(r"([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)", act or "")
    return m.group(1) if m else ""


def _creative_tokens(rows) -> list:
    """签名的**稳定文案证据**；空列表表示这帧没有可用文案（调用方不要硬造签名）。

    2026-12-01：真实广告位（com.qq.e.tg.RewardvideoPortraitADActivity、
    com.byazt.dv.Stub_Standard_Portrait_Activity）的落地帧只有「广告 / 反馈 /
    上滑或点击领取 / 商品标题」这类短文案，旧实现过滤后 hints 常常为空，
    签名只剩 Activity 一条 → 不同素材撞成同一个 sig，或者干脆没有 sig。
    """
    hints = []
    for raw, _box in rows:
        t = (raw or "").strip()
        if len(t) < 3 or len(t) > 14:
            continue
        if re.fullmatch(r"[\d:#.\s]+", t):
            continue
        if any(k in t for k in _CREATIVE_STOPWORDS):
            continue
        if any(k in t for k in K_WECHAT_OPEN):
            continue
        t = re.sub(r"\d+", "#", t)
        if _has_glyph(t):
            hints.append(t)
    if hints:
        return sorted(set(hints))[:4]
    # 兜底：整帧归一化（去屏上时间、去数字噪声、去标点），最多 6 条。
    fallback = set()
    for raw, _box in rows:
        n = _normalize_creative_text(raw)
        if len(n) >= 2 and _has_glyph(n):
            fallback.add(n)
    return sorted(fallback)[:6]


def creative_signature(rows, act: str = "") -> str:
    """创意签名 = 归一化落地文案 + 广告容器 Activity + 包名。

    计时器每秒在变（浏览广告7秒→4秒→1秒）、计数 ◆0、时间 1:24 都不稳定，
    必须先归一化，否则同一条素材每次都被当成新创意，跳过名单永远不生效。

    2026-12-01：真实广告位（RewardvideoPortraitADActivity / Stub_Standard_
    Portrait_Activity）以前只有「单页浏览型」「邀请类落地页」两处会算签名，
    其余分支的素材记账恒为 none（no_creative_signature）→ 跳过名单对这类素材
    永远学不到东西，坏素材每天被重复踩。现在主循环读完落地帧就先算一次签名，
    包名也进 blob：同一素材跨轮/跨日一致，不同素材能区分。
    """
    joined = texts(rows)
    marker = re.sub(r"\d+", "#", single_page_ad(rows) or "")   # 只有计时行时 marker 也含数字
    skel = ""
    m = SINGLE_PAGE_TIMING_RE.search(joined)
    if m:
        skel = re.sub(r"\d+", "#", m.group(1))
    tokens = _creative_tokens(rows)
    blob = "|".join([marker, skel] + tokens) + "||" + _act_pkg(act) + "/" + _act_class(act)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 2026-11-27 新形态：无二次计时的「邀好友助力」内置推广落地页
#
# 09:47–10:32 那批 29 次调用（exit=4 × 29，最后被包装器按 45 分钟独立超时停掉）
# 每次都是同一条链：点「立即观看」→ 焦点落在
# com.qq.reader.activity.WebBrowserForFullScreenContents（不是 com.qq.e.tg.ADActivity）
# → 点「立即参与」→ 落到「得10天 再得10天 / 邀朋友,最高得 / 300天会员 / 好友需为新账号」
# 这页 → 二次计时从未启动 → 等满 40 秒 → 退回容器 → 关页正常回福利页 →
# 礼物 (0,12)→(0,12)、赠币 90→90。
#
# 因为这类页面既没有计时行也没有单页浏览标记，旧的记账链拿不到创意签名，每轮都是
# 「素材记账：none（no_creative_signature）strikes=0 skip=False」——既不记 strike
# 也不进跳过名单，于是同一条素材可以无限空转。
#
# 修法：给这类落地页按**同一套**签名规则（creative_signature + 同一份当日跳过名单）
# 建立可复用签名，strike 仍在最终账户复核后由 finalize_creative_accounting 落；
# 连续 CREATIVE_SKIP_MAX_STRIKES 次无结算后，下一轮认出签名就直接收敛（不等 40 秒、
# 不再换广告），verdict 明确写 AD_INVENTORY_UNAVAILABLE。
# PASS 判据一字未改：这条路只在账户数字确实没涨时才走到，也不把这类页面算成礼物。
NO_TIMED_INVITE_MARKERS = ("邀好友", "邀朋友", "邀请好友", "好友助力",
                           "新朋友", "即邀请成功", "已邀请", "每邀1位")
NO_TIMED_INVITE_MIN_MARKERS = 2
VERDICT_NO_TIMED_CREATIVE = "AD_INVENTORY_UNAVAILABLE"


def invite_landing_page(rows) -> bool:
    """「邀好友助力」这类没有二次计时的 QQ阅读内置推广落地页。

    福利容器页自己也写着「邀好友助力，最高得300天会员」（2026-11-27 10:32:06 实机帧），
    所以先排除带福利页特征的帧，别把容器页当素材；再要求至少两条邀请类文案同屏。
    """
    if not rows:
        return False
    joined = texts(rows)
    if not joined:
        return False
    if any(key in joined for key in WELFARE_KEYS):
        return False
    hit = sum(1 for marker in NO_TIMED_INVITE_MARKERS if marker in joined)
    return hit >= NO_TIMED_INVITE_MIN_MARKERS


def creative_entry(sig: str, day: str = "") -> dict:
    """读一条创意记录（已收敛）；不存在返回空 dict。只读，不落盘。"""
    return dict(load_creative_skips(day)["creatives"].get(sig) or {})


def note_creative_settled(sig: str, act: str = "", sample: str = "") -> dict:
    """记「这条创意当天真结算了」：settled_at + strikes=0 + skip=False，一次原子写。"""
    data = load_creative_skips()
    entry = data["creatives"].setdefault(sig, {
        "strikes": 0, "skip": False,
        "first_seen": time.strftime("%Y-%m-%d %H:%M:%S")})
    entry["activity"] = _act_class(act)
    entry["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if sample:
        entry["sample"] = sample[:160]
    entry["settled_at"] = entry["last_seen"]
    entry["strikes"] = 0
    entry["skip"] = False
    data["creatives"][sig] = entry
    save_creative_skips(data)      # 一次写：settled_at 与 strikes/skip 同步落盘
    return entry


def note_creative_strike(sig: str, act: str = "", sample: str = "",
                         reason: str = "") -> dict:
    """记一次「素材侧无结算」strike；当天已结算过的创意**永不**记，原记录不动。

    调用方必须先过 creative_strike_gate：拿不到「关页链路正常走完 + 账户数字复核过」
    这两条事实就不许调用本函数 —— 流程的错不能算到素材头上。
    """
    data = load_creative_skips()
    entry = data["creatives"].setdefault(sig, {
        "strikes": 0, "skip": False,
        "first_seen": time.strftime("%Y-%m-%d %H:%M:%S")})
    if entry.get("settled_at"):
        log(f"  (创意 {sig} 当天已结算（{entry['settled_at']}）→ 不记 strike)")
        return entry
    entry["activity"] = _act_class(act)
    entry["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if sample:
        entry["sample"] = sample[:160]
    entry["strikes"] = int(entry.get("strikes") or 0) + 1
    entry["skip"] = entry["strikes"] >= CREATIVE_SKIP_MAX_STRIKES
    if reason:
        entry["last_strike_reason"] = reason
    data["creatives"][sig] = entry
    save_creative_skips(data)
    return entry


def note_creative_result(sig: str, settled: bool, act: str = "", sample: str = "") -> dict:
    """兼容旧调用：settled=True 走结算（清 strikes），否则走 strike（已结算则不记）。"""
    if settled:
        return note_creative_settled(sig, act, sample)
    return note_creative_strike(sig, act, sample)


def is_creative_skipped(sig: str) -> bool:
    """当天该跳过吗？已结算（settled_at 有值）的创意永远返回 False。"""
    entry = _normalize_creative_entry(
        dict(load_creative_skips()["creatives"].get(sig) or {}))
    if entry.get("settled_at"):
        return False
    return bool(entry.get("skip"))


def creative_strike_gate(*, settled_signal: bool = False, gift_up: bool = False,
                         coin_up: bool = False, close_chain_ok: bool = False,
                         captcha_clear: bool = False,
                         account_checked: bool = False) -> tuple:
    """strike 闸门（2026-11-24e）：只有「结算链正常走完 + 账户数字复核后确实没涨」才准记。

    返回 (allowed, reason)。以下任一情况一律不记 strike —— 那是流程的错，不是素材的错：

      · 关页没正常收尾（阶梯三级全失败 / dead page 重启或额度被拒 / 还在广告页）；
      · 验证码没解开、还留在画面上；
      · 账户数字没读到（等于没复核）；
      · 账户数字已经涨了（那是结算，不是 strike）；
      · 页面自己报了结算信号、只是账户还没涨 —— 更可能是读数时序问题，
        不为这个拉黑一条会结算的素材。
    """
    if gift_up or coin_up:
        return False, "account_grew"
    if settled_signal:
        return False, "settle_signal_before_account_read"
    if not close_chain_ok:
        return False, "close_chain_not_clean"
    if not captcha_clear:
        return False, "captcha_left_unpassed"
    if not account_checked:
        return False, "account_not_available"
    return True, "chain_ok_no_growth"


def finalize_creative_accounting(sig: str, *, act: str = "", sample: str = "",
                                 settled_signal: bool = False,
                                 gift_up: bool = False, coin_up: bool = False,
                                 close_chain_ok: bool = False,
                                 captcha_clear: bool = False,
                                 account_checked: bool = False) -> dict:
    """轮次收尾的**唯一**记账点：settled 与 strike 互斥，且都在最终账户 OCR 之后。

    返回 {"action": settled|strike|none, "reason", "entry", "strikes", "skip"}。
    """
    if not sig:
        return {"action": "none", "reason": "no_creative_signature",
                "entry": {}, "strikes": 0, "skip": False}
    if gift_up or coin_up:
        entry = note_creative_settled(sig, act, sample)
        return {"action": "settled", "reason": "account_grew", "entry": entry,
                "strikes": 0, "skip": False}
    allowed, why = creative_strike_gate(
        settled_signal=settled_signal, gift_up=gift_up, coin_up=coin_up,
        close_chain_ok=close_chain_ok, captcha_clear=captcha_clear,
        account_checked=account_checked)
    if not allowed:
        entry = creative_entry(sig)
        return {"action": "none", "reason": why, "entry": entry,
                "strikes": int(entry.get("strikes") or 0),
                "skip": bool(entry.get("skip")) and not entry.get("settled_at")}
    entry = note_creative_strike(sig, act, sample, reason=why)
    return {"action": "strike", "reason": why, "entry": entry,
            "strikes": int(entry.get("strikes") or 0),
            "skip": bool(entry.get("skip")) and not entry.get("settled_at")}


def creative_close_chain_ok(*, page_back_on_welfare: bool, exiting: bool,
                            restarts_in_run: int = 0) -> bool:
    """2026-12-01：关页链路正常 = 本轮最终回到福利页（含受控重启成功恢复）。

    以前硬要求「本轮受控重启次数 == 0」，于是一走兜底就永远学不到东西：
    「阶梯三级全失败 → 受控重启拉回福利页 → 礼物/赠币没涨」这种轮次被判成
    「链路不干净」→ 不记 strike → 同一条坏素材天天被重踩（11-30 09:46/09:49、
    12-01 09:23/09:27 各烧掉 2/6 受控重启额度，素材记账全是 none）。

    现在的判据（AUTO-MAS 口径）：本轮最终回到福利页 + 验证码已清 + 账户数字已复核
    未涨。`restarts_in_run` 只留证据（日志照写），不再一票否决。
    阶梯全失败且重启也没恢复的轮次早就 return 23，走不到记账点；
    settled_at 互斥（当天已结算的创意恒不 strike、恒不 skip）不受影响。
    """
    return bool(page_back_on_welfare or exiting)


def restarts_during_run(tag: str, since: str = "") -> int:
    """数本轮在「受控重启台账」里留下几次记录（含被拒）。

    死页重启、额度被拒都说明这一轮的关页链路不是正常收尾 —— 这种轮次一律不记
    strike（2026-11-24e）。只读台账，不动任何令牌。
    """
    try:
        if not RESTART_LEDGER.exists():
            return 0
        count = 0
        for line in RESTART_LEDGER.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if tag and rec.get("tag") != tag:
                continue
            if since and str(rec.get("at") or "") < since:
                continue
            count += 1
        return count
    except Exception:  # noqa: BLE001
        return 0


def close_skipped_creative(client, adb: str, dev: str, tag: str = "x") -> bool:
    """跳过素材时关页：只点一次左上 `<`，**不领 close_ladder 额度、不动 deadpage**。

    这不是死页，只是不值得再等 25~30s；关不掉就直接返回，把页面交给外层正常流程。
    """
    rows = ocr_rows(client)
    pt, label = find_back_button(rows)
    tried = set()
    for point in (pt, LEFT_BACK, (52, 69)):
        if point is None or tuple(point) in tried:
            continue
        tried.add(tuple(point))
        log(f"  跳过素材 → 点左上「{label}」@ ({point[0]}, {point[1]})（不领阶梯额度）")
        client.click(*point)
        time.sleep(2.5)
        rows = ocr_rows(client)
        act_now = activity(adb, dev) if adb else ""
        if has(rows, WELFARE_KEYS) or (PKG in act_now and not in_ad(act_now)):
            log("  ✅ 跳过素材：已离开广告页")
            return True
    log("  ⚠️ 跳过素材时没关掉页面 → 交外层正常关页流程")
    return False


def close_ad(client, adb: str, dev: str, tag: str = "x", rounds: int = 8,
             restart_hook=None, ladder_budget=None, config_path=None,
             settled: bool = False) -> bool:
    """**优先点 X** 关闭广告（用户 2026-10-26 明确要求），BACK 只作最后兜底。

    成功判据是「福利页文案出现」（WELFARE_KEYS），不是「Activity 名字变了」——
    广告 SDK 会在本包内换 Activity，看名字会假绿（拼多多那次就是这么骗过去的）。
    2026-11-25：rounds 只是整个循环的保护上限；右上 X（关闭候选）最多点
    MAX_X_CLICKS 次就进关页阶梯（X 是素材假按钮，11-24 实测），日志写「X轮数=N」。
    """
    from qqreader.tasks.level_ad import carrier_ad_landing, webview_landing_close
    # 同坐标绝不连点第二次（2026-11-23：8 轮都在 (448,459) 空点，白烧 40 秒）
    tried: set[tuple[int, int]] = set()
    escalated = False
    refocused = False      # 已经用 launcher intent 把 QQ阅读 拉回过一次前台
    x_clicks = 0           # 2026-11-25：右上 X（关闭候选）实际点击次数 = X轮数
    for i in range(rounds):
        rows = ocr_rows(client)
        if has(rows, K_CAPTCHA):
            # 2026-11-24d：这里原来直接 `return False` —— 等于把「结算前的安全验证」
            # 当成「关不掉」，13:24 就是这样把验证框丢掉的。现在当场过验证再继续。
            log("  画面上有安全验证（结算前置校验）→ 先过验证，不丢框、不按 BACK")
            step7_captcha(client, config_path)
            continue
        quit_point = exit_dialog_button(rows)
        quit_confident = quit_point is not None
        if quit_point is None and has(rows, ("坚持退出",)):
            # 2026-11-24b 实机（13:08）：穿山甲直播间/互动广告的退出确认只有
            # 「继续观看 / 坚持退出」两个按钮、**没有任何退出文案** → 旧判据全程漏判，
            # 8 轮 X 全打在弹窗上，白烧 4 个关页阶梯额度。这里按按钮兜底识别。
            for text, (qx, qy, qw, qh) in rows:
                if text.strip() == "坚持退出":
                    quit_point = (qx + qw // 2, qy + qh // 2)
                    break
        if quit_point is not None:
            # 2026-11-24b 两条实机教训：
            # ① **有退出文案**的真弹窗立刻点，不探 activity（2026-11-20 的教训：
            #    探测又慢又可能把状态带跑）；
            # ② 只有按钮、没有文案时先看一眼前台：人已经在桌面（launcher）时，画面
            #    残留的按钮不该点（老用例：不空点、不烧额度）；同一个坐标也只点一次
            #    （实机 13:08 白烧 4 个阶梯额度就是这个）。
            if not quit_confident:
                act_dlg = activity(adb, dev) if adb else ""
                if act_dlg and "launcher" in act_dlg.lower():
                    log(f"  画面有「坚持退出」，但前台是桌面（{act_dlg[-40:]}）→ 不点，先恢复前台")
                    quit_point = None
            if quit_point is not None:
                if tuple(quit_point) in tried:
                    log("  退出确认仍在，但同坐标已点过 → 不再重复点，交给候选/阶梯")
                else:
                    tried.add(tuple(quit_point))
                    log(f"  识别到广告退出确认，点击「坚持退出」@ {quit_point}")
                    client.click(*quit_point)
                    time.sleep(3.0)
                    continue
        if carrier_ad_landing(rows):
            log("  运营商认证广告浏览35秒后关闭/返回, 不填写手机号")
            time.sleep(35)
            rows = ocr_rows(client)
            if carrier_ad_landing(rows):
                box = webview_landing_close(rows)
                if box is not None:
                    x, y, w, h = box
                    client.click(x + w // 2, y + h // 2)
                else:
                    client.click_key(4)
                time.sleep(2.5)
            continue
        if has(rows, WELFARE_KEYS):
            log(f"  已在福利页（第{i + 1}轮）")
            wait_captcha_after_close(client, adb, dev, config_path, tag)
            return True
        # X 只在**广告容器层**有效：人已经被带到京东落地页/登录页/浏览器时，
        # 点容器右上角那个 X 全是空点（daily_mvp5 第2轮点 676,120 无效就是这个）。
        # 所以先 BACK 一层回容器（只退一层，不关业务），下一轮再点 X。
        act_now = activity(adb, dev) if adb else ""
        if act_now and not in_ad(act_now):
            # 2026-11-24：人根本不在 QQ阅读 里（例如阶梯③ HOME 后停在桌面）时，
            # 一路按 BACK 是纯空转（实测白按 8 次、每次 3 秒，还又烧掉一个关页
            # 阶梯额度）。先拉回前台；拉不回来就说明这儿没有广告页，直接返回，
            # 一个额度都不花。
            if PKG not in act_now:
                if refocused:
                    log(f"  仍不在 {PKG}（{act_now[-40:]}）→ 当前没有广告页，直接返回")
                    return False
                refocused = True
                log(f"  当前不在 {PKG}（{act_now[-40:]}）→ launcher intent 拉回前台")
                bring_pkg_to_front(adb, dev)
                time.sleep(2.0)
                if has(ocr_rows(client), WELFARE_KEYS):
                    return True
                if PKG not in activity(adb, dev):
                    log("  拉不回前台 → 当前没有广告页，直接返回（不烧阶梯/重启额度）")
                    return False
                continue
            log(f"  当前不在广告容器（{act_now[-46:]}）→ BACK 一层回容器再点 X")
            client.click_key(4)
            time.sleep(2.5)
            continue

        # ②③ 关闭候选：OCR 文本/控件中心点优先，坐标互不重复
        target = None
        for cand in _close_candidates(rows):
            if (cand[0], cand[1]) not in tried:
                target = cand
                break
        if target is not None:
            tried.add((target[0], target[1]))
            x_clicks += 1
            log(f"  第{i + 1}轮：点「{target[2]}」@ ({target[0]}, {target[1]})"
                f"（X轮数={x_clicks}/{MAX_X_CLICKS}）")
            client.click(target[0], target[1])
        else:
            # 候选点全试过仍退不出 → 分级兜底，不再同坐标空转
            if not escalated:
                escalated = True
                log(f"  {len(tried)} 个候选点都试过仍退不出 → 分级兜底")
                _pkg = force_stop_foreign_ad(adb, dev)
                if _pkg:
                    log(f"  已 force-stop 第三方广告进程 {_pkg}")
                bring_pkg_to_front(adb, dev)
            log(f"  第{i + 1}轮：兜底 BACK")
            client.click_key(4)
        time.sleep(3.0)

        if has(ocr_rows(client), WELFARE_KEYS):
            log("  ✅ 已退出广告并回到福利页")
            wait_captcha_after_close(client, adb, dev, config_path, tag)
            return True
        if x_clicks >= MAX_X_CLICKS:
            log(f"  X轮数={x_clicks} 已达上限 MAX_X_CLICKS={MAX_X_CLICKS}"
                "（右上 X 是素材假按钮，11-24 实测）→ 不再点 X")
            break

    # 2026-11-24：X 点不动时**不再**直接烧 deadpage 额度。先走关页阶梯
    # （左上 < → BACK → HOME + am start），阶梯有独立额度（2026-11-25 起每次运行
    # 3 次 + 每日 18 次），三级全失败才算 dead page、才动 deadpage 的令牌。
    log(f"  ⚠️ X轮数={x_clicks} 未退出 → 关页阶梯（左上 < → BACK → HOME+am start）")
    ladder = close_ladder(client, adb, dev, tag, budget=ladder_budget,
                          reason="广告页 X 点不动", x_clicks=x_clicks)
    if ladder.success:
        log("  ✅ 关页阶梯已关掉广告页并回到福利页")
        wait_captcha_after_close(client, adb, dev, config_path, tag)
        return True
    if not ladder.denied:
        client.click_key(4)
        time.sleep(2.0)
        if has(ocr_rows(client), WELFARE_KEYS):
            wait_captcha_after_close(client, adb, dev, config_path, tag)
            return True
    # 2026-12-05：关页阶梯「当日额度」用尽、本轮又没结算 → 直接结束本次广告运行。
    # 现场：阶梯 12/12 用尽后每轮照旧烧受控重启（09:21–09:35 共 5 次），礼物/赠币
    # 一条没涨，最后靠 30 分钟独立超时收场（exit=11）。这种情形继续兜底只是空转，
    # 交给外层按 exit=23「额度耗尽、停止本轮、保留现场」处理，退出码语义不变。
    if ladder.denied and ladder.budget_scope == "daily" and not settled:
        log(f"  ⛔ 关页阶梯当日额度已用尽（{ladder.quota}）且本轮未结算 → "
            "不再受控重启，直接结束本次广告运行")
        log(f"  QUOTA_EXHAUSTED kind=close_ladder scope=daily attempted=false："
            f"{QUOTA_DAILY_EXHAUSTED_MSG}")
        raise LadderDailyQuotaExhausted(
            f"关页阶梯当日额度已用尽（{ladder.quota}），本轮未结算")
    # 阶梯全失败 = 死页（2026-11-23 穿山甲直播间广告实测）：受控重启兜底
    if restart_hook is not None:
        log("  关页阶梯全失败 → 受控重启兜底（deadpage 额度：每次运行 2 次 + 每日 8 次）")
        if restart_hook("关页阶梯全失败仍退不出"):
            log("  ✅ 受控重启后已回到福利页")
            wait_captcha_after_close(client, adb, dev, config_path, tag)
            return True
    return False


def shot(client, tag: str) -> None:
    try:
        s = client.screencap()
        data = getattr(s, "data", None)
        if data:
            (LOG_DIR / f"{tag}.png").write_bytes(data)
            log(f"    [图] {tag}.png")
    except Exception as exc:  # noqa: BLE001
        log(f"    (截图失败 {type(exc).__name__})")


def restart_app(adb: str, dev: str) -> None:
    log("  强杀重启 QQ 阅读")
    subprocess.run([adb, "-s", dev, "shell", f"am force-stop {PKG}"],
                   capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(3)
    subprocess.run([adb, "-s", dev, "shell",
                    f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1"],
                   capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(13)


def goto_welfare(client, rounds: int = 6):
    """定位福利（奖励）页。

    活体实证（2026-10-26）：旧版只认「领394赠币 / 更多惊喜奖励」，新版书架
    OCR 里这两个文案都不存在 → 连按 8 次返回键、卡在书架死循环。
    真实入口＝书架顶部「本周阅读」卡片右侧那块按钮，Maa 坐标 **(620,160)**
    （点它才进奖励中心；点 (600,188) 会打开一本书）。

    奖励页特征文案：今日已获赠币 / 每日阅读领赠币 / 今日还可领 / 看小视频领好礼。
    """
    rows = ocr_rows(client)
    for i in range(rounds):
        kind = classify_frame(rows)
        if kind is FrameKind.CAPTCHA:
            return rows
        if kind is FrameKind.UPGRADE_DIALOG:
            x, y, w, h = next(box for label, box in rows if label.strip() == "取消")
            point = (x + w // 2, y + h // 2)
            log(f"  识别到可取消的安装提示，点击取消 @ {point}")
            client.click(*point)
            time.sleep(2.0)
            rows = ocr_rows(client)
            continue
        popup = find_blocking_popup(rows) if kind is FrameKind.BLOCKING_POPUP else None
        if (popup is None and has(rows, ("付费会员专属活动",))
                and has(rows, ("每月23号超级会员日",)) and has(rows, ("立即参与",))):
            # Whole-frame OCR reads an "X" in the artwork and misses the real button.
            # Search only the centered close-button region under this known poster.
            close_rows = ocr_rows(client, {"roi": [300, 915, 120, 115]})
            for label, (x, y, w, h) in close_rows:
                if label.strip() in CLOSE_GLYPHS:
                    popup = label, (x + w // 2, y + h // 2)
                    break
        if popup is not None:
            label, point = popup
            log(f"  关闭遮挡福利入口的弹窗「{label}」@ {point}")
            client.click(*point)
            time.sleep(2.0)
            rows = ocr_rows(client)
            continue
        if has(rows, WELFARE_KEYS):
            pt, _ = find(rows, "我知道了")           # 签到成功等浮层
            if pt is not None:
                log(f"  关浮层 @ {pt}")
                client.click(*pt)
                time.sleep(1.5)
                rows = ocr_rows(client)
            return rows
        if has(rows, ("书架", "书城", "发现", "我的")):
            log(f"  第{i + 1}次尝试：书架 → 「本周阅读」卡片进福利页")
            client.click(70, 1252)                   # 底部「书架」tab
            time.sleep(2.5)
            rows = ocr_rows(client)
            if has(rows, WELFARE_KEYS):
                continue
            client.click(*SHELF_CARD_BTN)            # 顶部卡片右侧按钮
        else:
            # 未知页也先找 X 关（用户要求优先点 X），找不到才按返回键
            fx = find_corner_x(rows)
            if fx:
                log(f"  第{i + 1}次尝试：未知页 → 点 X @ {fx}")
                client.click(*fx)
            else:
                log(f"  第{i + 1}次尝试：未知页 → 返回键")
                client.click_key(4)
        time.sleep(3.0)
        rows = ocr_rows(client)
    return rows


def read_counters(client):
    rows = ocr_rows(client)
    gift, coin = parse_gift(rows), parse_coin(rows)
    for _ in range(4):
        if gift is not None:
            break
        client.swipe(360, 1150, 360, 500, 400)
        time.sleep(2.0)
        rows = ocr_rows(client)
        gift = parse_gift(rows)
        if coin is None:
            coin = parse_coin(rows)
    return gift, coin, rows


def _main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "qqreader.local.json"))
    ap.add_argument("--wait", type=float, default=35.0)
    ap.add_argument("--rounds", type=int, default=4, help="浏览尝试轮数")
    ap.add_argument("--tag", default="f3")
    ap.add_argument("--adb", default="")
    ap.add_argument("--skip-captcha", action="store_true")
    ap.add_argument("--stop-at-quota", action="store_true",
                    help="福利页实读礼物已满时直接结束")
    ap.add_argument("--mode", choices=("browse", "video"), default="browse",
                    help="browse=点创意浏览30秒；video=让视频自然播完（才计礼物）")
    # 用户 2026-10-25 明确要求：默认「不许自己点 X 关广告」「不许动辄强杀重启」。
    # 这两件危险动作必须显式开开关才执行，否则只记录、交给人判断。
    ap.add_argument("--allow-close", action="store_true",
                    help="允许自动点右上 X 关闭广告（默认禁止）")
    ap.add_argument("--allow-restart", action="store_true",
                    help="允许强杀重启 QQ 阅读（默认禁止）")
    ap.add_argument("--bounded-restart", action="store_true",
                    help="受控重启：广告页退不出且本批次已 >=2 次失败时，重启一次 QQ 阅读")
    # 2026-11-25：额度令牌与两份台账的目录（默认 LOG_DIR）；实机 probe 指向独立目录，
    # 绝不碰真实令牌。--run-id 默认按进程生成（时分秒-pid），每次运行独立领额度。
    ap.add_argument("--ledger-dir", default="",
                    help="额度令牌 + close_ladder/bounded_restart 台账目录（默认 LOG_DIR）")
    ap.add_argument("--run-id", default="", help="本次运行标识（默认 时分秒-pid）")
    args = ap.parse_args()

    global RESTART_LEDGER, CLOSE_LADDER_LEDGER
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ledger_dir = Path(args.ledger_dir) if args.ledger_dir else LOG_DIR
    ledger_dir.mkdir(parents=True, exist_ok=True)
    RESTART_LEDGER = ledger_dir / "bounded_restart_ledger.jsonl"
    CLOSE_LADDER_LEDGER = ledger_dir / "close_ladder_ledger.jsonl"
    run_id = _safe_id(args.run_id or default_run_id())
    cfg = load_config(args.config)
    if args.adb:
        cfg = dataclasses.replace(
            cfg, machine=dataclasses.replace(cfg.machine, adb_address=args.adb))
        log(f"adb 地址覆盖为 {args.adb}")
    adb, dev = cfg.machine.adb_path, cfg.machine.adb_address
    # Maa 之前必须确保设备在线：MuMu 实例重启后 adb 会掉线，
    # 不先 connect 的话 build_maa_client().connect() 直接 4000 失败。
    # resolve_device 分层自愈（connect → 重启 server → MuMuManager 拉起实例/纠正端口），
    # 并在 MuMu 换端口时返回真实 serial，避免整条流程死在第一步。
    real = resolve_device(adb, dev,
                          vm_index=getattr(cfg.machine, "emulator_vm_index", None))
    if real is None:
        log("✗ adb 设备不可用，退出")
        return 2
    if real != dev:
        log(f"⚠️ 配置 adb_address={dev} 已失效 → 实际使用 {real}")
        dev = real
        cfg = dataclasses.replace(
            cfg, machine=dataclasses.replace(cfg.machine, adb_address=real))
    t0 = time.time()
    # 额度按用途分账，令牌文件跨进程生效：
    #   residue  = 启动前清残留，整批（同一天、同一设备）1 次，维持原样；
    #   deadpage = 运行中死页 / 需登录第三方账号：每次运行 2 次 + 每日 8 次（12-05 由 6 上调）。
    residue_budget = RestartBudget(directory=ledger_dir, batch=default_batch_key(dev),
                                   scope="residue")
    budget = RunDailyBudget("deadpage", directory=ledger_dir,
                            batch=default_batch_key(dev), run_id=run_id)
    # 关页阶梯：独立额度（每次运行 3 次 + 每日 18 次），与上面两个用途完全分账。
    ladder_budget = RunDailyBudget("close_ladder", directory=ledger_dir,
                                   batch=default_batch_key(dev), run_id=run_id)
    log(f"额度目录 {ledger_dir}；关页阶梯 {ladder_budget.describe()}；"
        f"deadpage {budget.describe()}")

    with build_maa_client(cfg) as client:
        act = activity(adb, dev)
        if PKG not in act:
            log(f"QQ 阅读未在前台（{act[:60]}）→ 启动")
            subprocess.run([adb, "-s", dev, "shell",
                            f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1"],
                           capture_output=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            time.sleep(13)
            act = activity(adb, dev)      # 冷启后必须重读：可能直接恢复出残留广告页
            log(f"  启动后焦点：{act[:80]}")
        rows = ocr_rows(client)
        if has(rows, K_CAPTCHA):
            rows = step7_captcha(client, args.config)
        if in_ad(act):
            log("启动前有广告/验证码残留")
            if args.allow_restart:
                restart_app(adb, dev)
            elif args.bounded_restart:
                out = bounded_restart(client, adb, dev, reason="启动前有广告残留",
                                      tag=args.tag, budget=residue_budget,
                                      scope="residue")
                if out.denied:
                    # 2026-11-24：residue 额度用完时先试关页阶梯（独立额度，2026-11-25 起
                    # 每次运行 3 次 + 每日 12 次；不 force-stop、不动 deadpage），还不成才判死页。
                    lad = close_ladder(client, adb, dev, args.tag,
                                       budget=ladder_budget,
                                       reason="启动前有广告残留（residue 额度已用尽）")
                    if not lad.success:
                        return _dead_page_exit(client, adb, dev, args.tag,
                                              "启动前有广告残留", scope="residue",
                                              budget=residue_budget)
                rows = ocr_rows(client)
            else:
                log("  ⛔ 已禁用强杀重启 → 从当前画面继续尝试")

        if has(rows, K_EXIT_DIALOG) or exit_dialog_button(rows) is not None:
            log("启动时仍有未完成广告退出弹窗, 先退出该条广告再读基线")
            hook = _restart_hook_factory(client, adb, dev, args, budget)
            if (not args.allow_close or has(rows, K_CAPTCHA)
                    or not close_ad(client, adb, dev, args.tag, restart_hook=hook,
                                    ladder_budget=ladder_budget)):
                shot(client, f"{args.tag}_residual_ad")
                log("未能回到福利页, 保留现场")
                return 3

        # ---------- 0. 福利页 + 基线 ----------
        log("=== 步骤0：定位福利页并读基线 ===")
        welfare_rows = goto_welfare(client)
        shot(client, f"{args.tag}_0_welfare")
        if classify_frame(welfare_rows) is FrameKind.CAPTCHA:
            welfare_rows = step7_captcha(client, args.config)
        base_gift, base_coin, rows = read_counters(client)
        shot(client, f"{args.tag}_0b_baseline")
        log(f"  基线：礼物 {base_gift}　赠币 {base_coin}")
        if base_gift is None:
            # 读不到计数就没有基线，点「立即观看」只会再叠加一次无效尝试
            log("  ⛔ 福利页读不出礼物计数 → 不回点「立即观看」")
            shot(client, f"{args.tag}_0c_baseline_missing")
            log("  VERDICT: BASELINE_UNREADABLE 基线不可读")
            return 5
        if (args.stop_at_quota and has(welfare_rows, WELFARE_KEYS)
                and base_gift and base_gift[0] == base_gift[1] > 0):
            log(f"礼物：{base_gift} → {base_gift}")
            log("VERDICT: PASS 福利页礼物计数已满")
            return 0

        # ---------- 1. 「立即观看 / 去完成」 ----------
        log("=== 步骤1：点「立即观看」 ===")
        rows = ocr_rows(client)
        pt, label = find_watch_button(rows)
        if pt is None:                      # 先滚回顶部（可能停在中段）
            for _ in range(3):
                client.swipe(360, 500, 360, 1250, 300)
                time.sleep(1.8)
            rows = ocr_rows(client)
            pt, label = find_watch_button(rows)
        for _ in range(2):
            if pt is not None:
                break
            client.swipe(360, 1150, 360, 500, 400)
            time.sleep(2.5)
            rows = ocr_rows(client)
            pt, label = find_watch_button(rows)
        if pt is None:
            log("❌ 找不到「立即观看」：" + texts(rows)[:200])
            return 3
        log(f"  点「{label}」@ {pt}")
        client.click(*pt)
        time.sleep(6.0)
        shot(client, f"{args.tag}_1_adpage")
        log(f"  Activity: {activity(adb, dev)[:110]}")

        # ---------- 2~5. 视频模式：让激励视频自然播完 ----------
        granted = False
        watch = WatchProgress()
        single_page_marker = ""     # 本轮是否被识别为单页浏览型（写总结用）
        creative_side_no_settle = False   # 本轮按「素材侧不结算」收尾（不是流程失败）
        creative_skip_sig = ""
        creative_skip_strikes = 0        # 该创意已累计几次无结算
        # 2026-11-24e：结算信号 / 创意签名 / 原文都只做记录，记账留到账户复核之后
        creative_act = ""
        creative_sample = ""
        creative_settle_signal = False   # 页面报过结算信号（不代表已到账）
        rows_landing = None       # 本轮补点前的落地页原帧（2026-11-27 无计时素材签名用）
        no_timer_landing = False  # 本轮认出「无二次计时的邀请类落地页」
        if args.mode == "video":
            log("=== 视频模式：不点创意，等视频自然播完（剩余倒计时归零） ===")
            deadline = time.time() + args.wait * 3
            while time.time() < deadline:
                rows = ocr_rows(client)
                j = texts(rows)
                watch.note_timing(rows)
                _ok_v, _why_v = watch.may_end_browse(rows)
                if _ok_v:
                    granted = True
                    log(f"  结算文案 + 累计浏览 {watch.seconds:.0f}s → 视频播完，奖励触发")
                    break
                if granted_now(rows):
                    log(f"  ⚠️ 画面有结算文案但{_why_v} → 不据此结束视频等待")
                if has(rows, K_EXIT_DIALOG):
                    pt2, _ = find(rows, "点击去浏览")
                    log(f"  退出确认弹窗 → 点「点击去浏览」@ {pt2}")
                    if pt2:
                        client.click(*pt2)
                    time.sleep(5)
                    continue
                act = activity(adb, dev)
                if not in_ad(act):
                    log(f"  广告已自行结束：{act[:90]}")
                    break
                left = time.time() - t0
                log(f"  ... 广告播放中（{left:.0f}s）{j[:60]}")
                time.sleep(6.0)
                watch.add(6.0)
            shot(client, f"{args.tag}_3_video_end")

        # ---------- 2~5. 浏览模式：点创意 → 等 35s → 回容器确认 ----------
        fail_streak = 0      # 连续「点创意后没起二次计时」次数，用来识别互动广告
        # granted retains the video branch result; browse starts with False above.
        for rnd in range(1, (args.rounds if args.mode == "browse" else 0) + 1):
            log(f"=== 第 {rnd} 轮：点创意浏览 ===")
            rows = ocr_rows(client)
            j = texts(rows)

            login_marker = third_party_login_required(rows)
            if login_marker:
                # 用户明确要求：抖音（授权/登录类）广告一律不打开、不登录、不代登。
                log(f"  ⛔ 页面要求登录第三方账号（命中「{login_marker}」）→ 不点、不登录")
                if not args.bounded_restart:
                    log("  ⛔ 未开启 --bounded-restart → 保留现场，交人工")
                    break
                out = bounded_restart(client, adb, dev,
                                      reason=f"需要登录第三方账号才结算：{login_marker}",
                                      tag=args.tag, budget=budget,
                                      scope="deadpage")
                if out.denied:
                    code = _dead_page_exit(client, adb, dev, args.tag,
                                           "第三方登录页", scope="deadpage",
                                           budget=budget)
                    if code:
                        return code
                    break
                if not out.recovered:
                    code = _dead_page_exit(client, adb, dev, args.tag,
                                           "第三方登录页重启后未回福利页")
                    if code:
                        return code
                    break
                fail_streak = 0
                if not reenter_ad(client):
                    break
                continue

            watch.note_timing(rows)
            _ok_b, _why_b = watch.may_end_browse(rows)
            if _ok_b:
                granted = True
                log(f"  结算文案 + 累计浏览 {watch.seconds:.0f}s → 结束浏览（{_why_b}）")
                break
            if granted_now(rows):
                log(f"  ⚠️ 画面出现结算文案，但{_why_b} → 不结束浏览，继续累计计费")
            _noise = congrats_noise(rows)
            if _noise:
                log(f"  画面里的「恭喜」不是结算文案（{_noise[0][:30]}）→ 继续等计费")

            if has(rows, K_EXIT_DIALOG):
                pt2, _ = find(rows, "点击去浏览")
                log(f"  「现在退出就没有奖励哦」→ 点「点击去浏览」@ {pt2}")
                if pt2:
                    client.click(*pt2)
                    for i in range(int(args.wait // 5)):
                        time.sleep(5.0)
                        watch.add(5.0)
                        log(f"    ... {int((i + 1) * 5)}s")
                    client.click(*LEFT_BACK)
                    time.sleep(3.5)
                    rows = ocr_rows(client)
                    granted = granted_now(rows)
                continue

            cpt, clab = find_creative(rows)
            if cpt is None:
                log("  未找到创意按钮，回容器再找")
                client.click(*LEFT_BACK)
                time.sleep(3.0)
                rows = ocr_rows(client)
                cpt, clab = find_creative(rows)
            if cpt is None:
                log("  ❌ 仍无创意按钮，画面：" + texts(rows)[:180])
                break

            log(f"  点创意「{clab}」@ {cpt}，等待 {args.wait:.0f}s")
            client.click(*cpt)
            time.sleep(2.5)
            shot(client, f"{args.tag}_2_r{rnd}_landing")

            # 用户要求：点完底部按钮后必须确认「二次计时」真的起来了，
            # 否则后面的 35 秒全是白等（等到时间也没奖励）。
            rows2 = ocr_rows(client)
            j2 = texts(rows2)
            started = timing_started(rows2)
            log(f"  二次计时：{'✅ 已启动' if started else '❌ 未启动'}（{j2[:110]}）")
            # 2026-12-01：真实广告位签名。读完落地帧立刻按同一套规则算一次，
            # 后面「单页浏览型 / 滑屏型 / 计时已启动 / 计时未启动」全都共用它，
            # 素材记账不再因为「走不到那两处调用」而恒为 none。整屏只有视频、
            # 一个可用字形都没有的帧不硬造签名，免得把整类视频广告算成同一条。
            act_frame = activity(adb, dev)
            _tokens = _creative_tokens(rows2)
            _frame_sig = creative_signature(rows2, act_frame)
            if _frame_sig and _tokens:
                creative_skip_sig = _frame_sig
                creative_act = act_frame
                creative_sample = texts(rows2)
                log(f"  素材签名（落地帧）sig={creative_skip_sig}"
                    f" activity={_act_class(act_frame)} tokens={len(_tokens)}")
            else:
                log("  落地帧没有可用文案（整屏视频）→ 本轮不造素材签名，避免误伤同类广告")
            # 2026-11-24b 实机教训（12:50 那轮）：「浏览广告9秒可获得奖励」这种写法
            # 命中 K_TIMING 的「秒可获得奖励」→ 被当成「二次计时已启动」→ 单页分支
            # 永远进不去。所以单页判定放在计时判定**之前**判，且独占标志
            # （查看内容，获取奖励 / 已浏览页面N秒）出现时不管 started 都按单页处理。
            sp_marker = single_page_ad(rows2)
            if sp_marker and (not started or single_page_strong(sp_marker)):
                # 单页浏览型（优量汇/穿山甲）：没有视频二次计时，停在页面上浏览就计费。
                # 绝不点「点击允许打开微信」；到点没结算只判该轮未结算，**不是死页**。
                single_page_marker = sp_marker
                act_sp = activity(adb, dev)
                creative_skip_sig = creative_signature(rows2, act_sp)
                # 记录用的原始材料（activity + OCR 原文），只做诊断，不参与判定
                creative_act = act_sp
                creative_sample = texts(rows2)
                if is_creative_skipped(creative_skip_sig):
                    # 同一创意连续 2 次无结算 → 当日跳过：不等 30s、不领任何额度
                    creative_side_no_settle = True
                    log(f"  ⏭ 该创意连续 {CREATIVE_SKIP_MAX_STRIKES} 次无结算 → 当日跳过"
                        f"（素材侧不结算，sig={creative_skip_sig}）")
                    shot(client, f"{args.tag}_2d_r{rnd}_creative_skipped")
                    close_skipped_creative(client, adb, dev, args.tag)
                    break
                sp = watch_single_page(client, tag=args.tag)
                if sp.settled:
                    granted = True
                    # 2026-11-24e：这里以前立刻落 settled_at —— 那时还没复核账户数字，
                    # 同一轮后面还可能被打上 strike（今天 14:57 那条矛盾记录就是这么来的）。
                    # 现在只置标志；结算/记 strike 一律等最终账户 OCR 之后交给
                    # finalize_creative_accounting 一次写清，两个状态永不并存。
                    creative_settle_signal = True
                    log(f"  单页浏览型出现结算信号（{sp.settle_reason}）→ "
                        f"记本轮已结算（settled_at 等最终账户复核后再落）")
                    shot(client, f"{args.tag}_2d_r{rnd}_singlepage_settled")
                    break
                if sp.left_page:
                    log("  单页广告自行关闭并回到福利页（未见结算文案）→ 直接复核账户数字")
                    break
                log("  单页浏览型到点未结算 → 该轮按未结算收尾（不当死页，关页交阶梯）；"
                    "strike 等最终账户复核、且关页链路正常走完后才判")
                break

            if needs_swipe(rows2):
                # 2026-11-24b 实机（13:06 穿山甲直播间广告）：落地页写着
                # 「需要下滑浏览更多才能领取奖励哦」，没有二次计时；必须滑动
                # 几下才计费。只滑动，不点「进入直播间」、不拉起第三方。
                sw = watch_swipe_ad(client, adb, dev, tag=args.tag)
                if sw.settled:
                    single_page_marker = "下滑浏览型"
                    log(f"  互动广告出现结算信号（{sw.settle_reason}）→ 记本轮已结算"
                        f"（账户数字仍按复核读数判 PASS）")
                    shot(client, f"{args.tag}_2e_r{rnd}_swipe_settled")
                    break
                if sw.left_page:
                    log("  互动广告自行关闭 → 直接复核账户数字")
                    break
                log("  互动广告到点未结算 → 该轮按未结算收尾（不当死页，关页交阶梯）")
                break
            if not started:
                cpt2, clab2 = find_creative(rows2)
                rows_landing = rows2   # 补点会弹隐私政策弹窗，签名必须用补点前那一帧
                if cpt2 and tuple(cpt2) != tuple(cpt):
                    log(f"  未进计时 → 补点底部按钮「{clab2}」@ {cpt2}")
                    client.click(*cpt2)
                    time.sleep(3.0)
                    rows2 = ocr_rows(client)
                    started = timing_started(rows2)
                    log(f"  补点后二次计时：{'✅ 已启动' if started else '❌ 仍未启动'}"
                        f"（{texts(rows2)[:110]}）")
                shot(client, f"{args.tag}_2b_r{rnd}_retry_cta")
            if not started:
                # 有的广告（京东/荣耀这类电商视频）点 CTA 后根本不出「继续浏览
                # N 秒」计时器，但视频自己播完照样给奖励。2026-10-26 10:01
                # 实测：原逻辑在这里立刻点返回退回容器，把还在播的视频打断，
                # 10:01:44 才弹出来的「恭喜获得奖励」白丢 —— 礼物 6→6、赠币
                # 86→86 一分没结算，然后 8 轮 X 退不出去。先让视频播完。
                # 2026-11-27：无二次计时 + 邀请类落地页 → 这条素材永远不会结算。用与单页浏览型
                # 同一套签名/当日跳过名单记账（strike 仍在最终账户复核后才落）；名单里已经有它
                # 就当场收敛：不等 40 秒、不再跑后面的轮数，也不为测试去刷真实广告。
                landing_rows = rows_landing if invite_landing_page(rows_landing) else rows2
                if invite_landing_page(landing_rows):
                    no_timer_landing = True
                    act_nt = activity(adb, dev)
                    creative_skip_sig = creative_signature(landing_rows, act_nt)
                    creative_act = act_nt
                    creative_sample = texts(landing_rows)
                    log(f"  无二次计时 + 邀请类落地页 → 按素材记账 sig={creative_skip_sig} "
                        f"activity={_act_class(act_nt)}；strike 等最终账户复核后再落")
                    if is_creative_skipped(creative_skip_sig):
                        log(f"  ⏭ 该素材已连续 {CREATIVE_SKIP_MAX_STRIKES} 次无结算 → 当场收敛"
                            "（素材侧不可用，不是流程失败；不等 40s、不再换广告）")
                        shot(client, f"{args.tag}_2f_r{rnd}_no_timed_creative")
                        close_skipped_creative(client, adb, dev, args.tag)
                        break
                # 2026-12-01：真实广告位的坏素材走的就是这条链（X 是素材假按钮、
                # 阶梯三级全失败、只能靠受控重启拉回福利页）。当日名单已经认领它
                # 就当场收敛：不再等 40 秒、不再换广告、也不再空转烧额度。
                if is_creative_skipped(creative_skip_sig):
                    creative_side_no_settle = True
                    log(f"  ⏭ 该素材当日已记满 {CREATIVE_SKIP_MAX_STRIKES} 次无结算"
                        f"（sig={creative_skip_sig}）→ 无二次计时直接收敛，"
                        "不等 40s、不再换广告")
                    shot(client, f"{args.tag}_2g_r{rnd}_skipped_no_timer")
                    close_skipped_creative(client, adb, dev, args.tag)
                    break
                log("  计时未启动 → 先等视频自然播完（最多 40s），别打断计费")
                got_self = False
                for _ in range(8):
                    time.sleep(5.0)
                    watch.add(5.0)
                    rows3 = ocr_rows(client)
                    watch.note_timing(rows3)
                    _ok_s, _why_s = watch.may_end_browse(rows3)
                    if _ok_s:
                        log(f"  ✅ 视频播完 + 累计 {watch.seconds:.0f}s 出现结算文案 → {texts(rows3)[:110]}")
                        got_self = True
                        break
                    if granted_now(rows3):
                        log(f"  ⚠️ 有结算文案但{_why_s} → 继续累计，不早退")
                    if K_INSUFFICIENT in texts(rows3):
                        log("  提示「浏览时间不足」→ 需继续浏览，按原逻辑退回重试")
                        break
                if got_self:
                    granted = True
                    shot(client, f"{args.tag}_2c_r{rnd}_selfplay_granted")
                    break                     # 奖励已到手 → 直接去步骤5/6 退出
                fail_streak += 1
                log(f"  ⚠️ 二次计时未启动（连续 {fail_streak} 次）→ 退回容器")
                client.click(*LEFT_BACK)
                time.sleep(3.0)
                if fail_streak >= 2 and args.allow_close:
                    # 京东/拼多多那类**互动广告**根本没有「继续浏览 N 秒」机制，
                    # 同一条广告再试一百轮也不给奖励 → 点 X 退出，回福利页
                    # 重新点「立即观看」换一条广告（用户口径：广告优先点 X）。
                    log("  连续 2 次无计时 → 判定互动广告，退出换一条广告")
                    if close_ad(client, adb, dev, args.tag,
                                restart_hook=_restart_hook_factory(
                                    client, adb, dev, args, budget),
                                ladder_budget=ladder_budget, settled=granted):
                        pt_w, lb_w = None, ""
                        for _ in range(4):
                            rows_w = ocr_rows(client)
                            pt_w, lb_w = find_watch_button(rows_w)
                            if pt_w is not None:
                                break
                            time.sleep(2.0)
                        if pt_w is not None:
                            log(f"  重新点「{lb_w}」@ {pt_w} 换广告")
                            client.click(*pt_w)
                            time.sleep(4.0)
                            fail_streak = 0
                            log(f"  新广告画面：{texts(ocr_rows(client))[:120]}")
                    elif args.bounded_restart:
                        # 死页且受控重启额度已用尽 → 直接收尾失败，不再空转到轮数用尽
                        code = _dead_page_exit(client, adb, dev, args.tag, "互动广告退不出",
                                               budget=budget)
                        if code:
                            return code
                continue

            for i in range(int(args.wait // 5)):
                time.sleep(5.0)
                watch.add(5.0)
                log(f"    ... {int((i + 1) * 5)}s")
            shot(client, f"{args.tag}_3_r{rnd}_after_wait")

            # 用户步骤4：时间到 → 先「识别返回按钮位置」再点返回，绝不直接关广告
            log("  时间到 → 识别返回按钮位置")
            rows = ocr_rows(client)
            bpt, blab = find_back_button(rows)
            log(f"  返回按钮「{blab}」@ {bpt} → 点击返回")
            client.click(*bpt)
            time.sleep(3.5)
            rows = ocr_rows(client)
            shot(client, f"{args.tag}_4_r{rnd}_back")
            log(f"  Activity: {activity(adb, dev)[:100]}")
            log(f"  画面：{texts(rows)[:150]}")
            watch.note_timing(rows)
            granted, _why_back = watch.may_end_browse(rows)
            if granted_now(rows) and not granted:
                log(f"  ⚠️ 返回后有结算文案但{_why_back} → 不判定获得奖励")
            # 返回未生效（还停在落地页）→ 依次试其余候选位，不跳步直接关广告
            if not granted and in_ad(activity(adb, dev)):
                for alt in (LEFT_BACK, (65, 53)):
                    if not in_ad(activity(adb, dev)):
                        break
                    log(f"  返回未生效 → 试候选位 {alt}")
                    client.click(*alt)
                    time.sleep(3.0)
                    rows = ocr_rows(client)
                    log(f"    画面：{texts(rows)[:120]}")
                    granted, _why_alt = watch.may_end_browse(rows)
                    if granted:
                        break
            shot(client, f"{args.tag}_4b_r{rnd}_back_confirmed")
            log(f"  回到广告容器确认结算：{'✅ 资料齐全' if granted else '❌ 否'}"
                f"（累计 {watch.seconds:.0f}s，二次计时 {'有' if watch.timing_seen else '无'}）")
            if granted:
                break
            if K_INSUFFICIENT in texts(rows):
                log("  提示「浏览时间不足」→ 下一轮继续补时间")

        # ---------- 5. 确认奖励 ----------
        log("=== 步骤5：确认奖励 ===")
        log(f"  获得奖励：{'✅ 是' if granted else '❌ 否'}")
        shot(client, f"{args.tag}_5_confirm")

        # ---------- 6. 优先点 X 退出广告（默认禁止，需 --allow-close） ----------
        log("=== 步骤6：退出广告页（优先点 X，BACK 仅最后兜底）===")
        exiting = False
        if not args.allow_close:
            log("  ⛔ 已禁用自动关闭（用户要求：不许动辄直接关/直接退）→ 交给人处理")
        else:
            # 旧版只看 Activity 名字判断「已退出」，拼多多把 Activity 换成包内
            # Stub_Standard_Portrait 就骗过了 → 现在统一走 close_ad（判据=福利页文案）
            exiting = close_ad(client, adb, dev, args.tag,
                              restart_hook=_restart_hook_factory(
                                  client, adb, dev, args, budget),
                              ladder_budget=ladder_budget, settled=granted)
            log(f"  退出结果：{'✅ 已回福利页' if exiting else '⚠️ 未回福利页'}")
        act = activity(adb, dev)
        log(f"  最终 Activity: {act[:110]}")
        shot(client, f"{args.tag}_6_exited")

        # ---------- 7. 处理滑块验证（必须过，否则奖励不结算） ----------
        log("=== 步骤7：滑块验证（不过验证奖励不结算）===")
        rows = ocr_rows(client)
        need_captcha = has(rows, K_CAPTCHA)
        log(f"  需要处理滑块验证：{'⚠️ 是' if need_captcha else '否'}")
        log(f"  Activity: {activity(adb, dev)[:110]}")
        log(f"  画面：{texts(rows)[:180]}")

        if need_captcha:
            rows = step7_captcha(client, args.config)
        shot(client, f"{args.tag}_7_final")

        # 卡住时：先受控重启一次（本批次最多 1 次），否则原地留证据交人工
        if in_ad(activity(adb, dev)):
            if args.bounded_restart:
                out = bounded_restart(client, adb, dev, reason="步骤7后仍在广告页",
                                      tag=args.tag, budget=budget,
                                      scope="deadpage")
                if out.denied:
                    return _dead_page_exit(client, adb, dev, args.tag,
                                           "步骤7后仍在广告页", scope="deadpage",
                                           budget=budget)
            else:
                log("  ⛔ 仍在广告页 → 保持现状，请人工接管")

        # ---------- 复核 ----------
        log("=== 复核：回福利页读数字 ===")
        # 人还在广告页时先点 X 关掉；直接连按返回键会一直打在广告容器上（实测 6 次全空）
        if in_ad(activity(adb, dev)) or not has(ocr_rows(client), WELFARE_KEYS):
            try:
                close_ad(client, adb, dev, args.tag,
                         restart_hook=_restart_hook_factory(client, adb, dev, args, budget),
                         ladder_budget=ladder_budget, settled=granted)
            except LadderDailyQuotaExhausted as exc:
                # 2026-12-05：收尾阶段阶梯日额度用尽 → 不再空转受控重启，但必须先把
                # 账户数字读完再判（礼物真涨了就照常 PASS，不把已到账的礼物判丢）。
                log(f"  收尾关页跳过受控重启：{exc}")
        welfare_rows = goto_welfare(client)
        if classify_frame(welfare_rows) is FrameKind.CAPTCHA:
            welfare_rows = step7_captcha(client, args.config)
        end_gift, end_coin, rows = read_counters(client)
        if args.stop_at_quota and not has(welfare_rows, WELFARE_KEYS):
            end_gift = None
        shot(client, f"{args.tag}_8_end")

        log("=" * 62)
        log(f"耗时 {time.time() - t0:.0f}s")
        log(f"礼物：{base_gift} → {end_gift}")
        log(f"赠币：{base_coin} → {end_coin}")
        log(f"出现奖励提示：{granted}")
        log(f"出现滑块验证：{need_captcha}")

        gift_up = bool(base_gift and end_gift and end_gift[0] > base_gift[0])
        coin_up = bool(base_coin is not None and end_coin is not None
                       and end_coin > base_coin)
        log(f"礼物增加={gift_up} 赠币增加={coin_up}")
        log(f"累计浏览 {watch.seconds:.0f}s，二次计时证据"
            f"{'有' if watch.timing_seen else '无'}")
        log("单页浏览型：" + (f"是（{single_page_marker}）" if single_page_marker else "否"))
        # ---------- 素材记账：settled 与 strike 互斥，且只在最终账户 OCR 之后 ----------
        # 2026-11-24e 的教训（AUTO-MAS 核过）：同一条创意既写了 settled_at（14:57:55
        # 真结算），又被标 skip=true / strikes=2（r12 明明 11→12 真涨）。原因是 strike
        # 在轮次中途就落盘、且不区分「流程失败」和「素材不结算」。现在：
        #   · 有账户增长 → 只记 settled（清 strikes、skip=False）；
        #   · 没增长     → 先过闸门：关页链路正常收尾、验证码没留、账户数字读到，
        #                  才允许记 1 个 strike；死页/阶梯全失败/验证码没过一律不记。
        run_stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0))
        restarts_in_run = restarts_during_run(args.tag, run_stamp)
        final_act = activity(adb, dev)
        page_back_on_welfare = bool(not in_ad(final_act)) and has(welfare_rows, WELFARE_KEYS)
        # 2026-12-01：受控重启成功回福利页也算链路正常（见 creative_close_chain_ok）。
        close_chain_ok = creative_close_chain_ok(
            page_back_on_welfare=page_back_on_welfare,
            exiting=exiting,
            restarts_in_run=restarts_in_run)
        captcha_clear = bool(not has(rows, K_CAPTCHA))
        account_checked = bool(end_gift is not None)
        creative_book = finalize_creative_accounting(
            creative_skip_sig,
            act=creative_act, sample=creative_sample,
            settled_signal=creative_settle_signal,
            gift_up=gift_up, coin_up=coin_up,
            close_chain_ok=close_chain_ok,
            captcha_clear=captcha_clear,
            account_checked=account_checked,
        )
        creative_skip_strikes = int(creative_book.get("strikes") or 0)
        creative_side_no_settle = bool(creative_book.get("skip"))
        log(f"  素材记账：{creative_book.get('action')}（{creative_book.get('reason')}）"
            f" strikes={creative_skip_strikes} skip={creative_side_no_settle}"
            f" sig={creative_skip_sig or 'n/a'}")
        log(f"    闸门事实：关页链路正常={close_chain_ok}"
            f"（回福利页={page_back_on_welfare} 已关页={exiting} 本轮重启={restarts_in_run}）"
            f" 验证码已清={captcha_clear} 账户已复核={account_checked}")
        if creative_book.get("action") == "strike" and creative_side_no_settle:
            log(f"  → 该创意已累计 {creative_skip_strikes} 次无结算，余下批次直接跳过"
                f"（素材侧不结算，不烧额度）")

        verdict = settlement_verdict(
            settled_text=granted,
            watched_seconds=watch.seconds,
            timing_seen=watch.timing_seen,
            gift_up=gift_up,
            coin_up=coin_up,
        )
        if verdict == "PASS":
            log("VERDICT: PASS 奖励实际到账（账户数字增长）")
            return 0
        if verdict == "PARTIAL":
            log("VERDICT: PARTIAL 结算文案已出现但账户数字未增长（按未结算处理）")
            return 4
        if no_timer_landing:
            log("VERDICT: FAIL " + VERDICT_NO_TIMED_CREATIVE + " 无二次计时的邀请类落地页"
                f"（sig={creative_skip_sig or 'n/a'}"
                f" 记账={creative_book.get('action')}/{creative_book.get('reason')}"
                f" strikes={creative_skip_strikes}）"
                "：素材侧永远不会结算、账户数字未增长，不计入礼物、不放宽 PASS")
            return 4
        if creative_side_no_settle:
            log("VERDICT: FAIL 素材侧不结算：账户数字未增长"
                f"（创意 sig={creative_skip_sig or 'n/a'} 已连续 "
                f"{creative_skip_strikes or CREATIVE_SKIP_MAX_STRIKES} 次无结算，"
                "当日跳过；不是流程失败）")
            return 4
        log("VERDICT: FAIL 未结算：账户数字未增长")
        return 4


def main() -> int:
    try:
        return _main()
    except LadderDailyQuotaExhausted as exc:
        # 2026-12-05：额度耗尽仍走专用码（EXIT_DEAD_PAGE），绝不改判 SUCCESS。
        log(f"VERDICT: FAIL {exc}（当日关页阶梯额度已用尽，需等次日重置，本日不再重跑）")
        return EXIT_DEAD_PAGE
    except AdCaptchaBlocked as exc:
        log(str(exc))
        return 21


if __name__ == "__main__":
    raise SystemExit(main())
