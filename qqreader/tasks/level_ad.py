"""等级页的两项广告共用已验证的广告适配器，按各自任务行验收。"""
from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from ..captcha.guard import ManualCaptchaGuard
from ..page.feature_keys import DEFAULT_FEATURE_KEYS
from ..page.states import PageState
from ..recovery.policy import EscalationPolicy
from ..runner.handoff import RETENTION_MARKERS, HandoffVerdict, check_handoff
from ..runtime.clock import CancellationToken, RealClock
from ..runtime.context import TaskContext
from .ad import build_ad_definition
from .reading_reward import RewardCaptchaBlocked, checked_reward_boxes


def level_row(boxes, kind):
    pattern = (
        r"赢\s*\d+[-－–]\d+\s*赠币|^领赠币$"
        if kind == "coin"
        else r"(?:看小视频|完成小视频任务).*[+＋]\s*5\s*积分"
    )
    return next((box for text, box in boxes if re.search(pattern, text)), None)


def level_row_done(boxes, kind):
    row = level_row(boxes, kind)
    return row is not None and any(
        text.strip() in {"今日已完成", "明日再来", "已领取", "已完成", "今日已达上限"}
        and box[0] >= 480 and abs(box[1] - row[1]) <= 65 for text, box in boxes)


def level_row_button(boxes, kind):
    row = level_row(boxes, kind)
    labels = ("立即领取",) if kind == "coin" else ("看小视频", "去完成")
    return next((box for text, box in boxes if row is not None and text.strip() in labels
                 and box[0] >= 480 and abs(box[1] - row[1]) <= 65), None)


def is_level_page(text):
    return any(marker in text for marker in ("用户等级", "提升等级", "等级福利", "当前等级"))


def blank_shop_ad_close(boxes, screenshot):
    """Known empty shop landing page; status-bar OCR is not a countdown."""
    if not any("海量爆款好物" in text and box[1] < 120 for text, box in boxes):
        return None
    if not any(text.strip() == "反馈" and box[0] > 600 and box[1] < 120
               for text, box in boxes):
        return None
    if any(text.strip() and box[1] >= 120 for text, box in boxes):
        return None
    close = next((box for text, box in boxes if text.strip().upper() in {"X", "×"}
                  and 60 < box[0] < 170 and 35 < box[1] < 110), None)
    if close is None:
        return None
    try:
        image = screenshot.to_bgr()
        height, width = image.shape[:2]
        if height < 500 or width < 300:
            return None
        body = image[120:height - 40, 20:width - 20]
        if float((body > 245).all(axis=2).mean()) < 0.9995:
            return None
    except Exception:
        return None
    return close


def coin_card_removed(boxes):
    """10-28实机：领币后整张赢赠币卡移除；必须看全福利区和积分区。"""
    return (level_row(boxes, "coin") is None
            and level_row(boxes, "points") is not None
            and any(text.strip() == "用户等级" and box[1] < 120 for text, box in boxes)
            and any(text.strip() == "等级福利" and 0 <= box[1] < 500 for text, box in boxes))


def cash_exit_button(boxes):
    """10-28真实广告挽留弹窗；只允许放弃，不进入现金或下载入口。"""
    texts = [text.strip() for text, _ in boxes]
    if (not any("退出后将失去" in text and "现金" in text for text in texts)
            or "去领现金" not in texts):
        return None
    return next((box for text, box in boxes if text.strip() == "放弃现金"
                 and 80 < box[0] < 350 and 700 < box[1] < 1150), None)


def experience_exit_button(boxes):
    """Skip a positively identified experience-only ad; never accelerate it."""
    texts = [text.strip() for text, _ in boxes]
    if "坚持退出" in texts and any("领取奖励" in text or "确定" in text for text in texts):
        return next(box for text, box in boxes if text.strip() == "坚持退出")
    if "我要加速" not in texts or not any("免看此广告" in text for text in texts):
        return None
    for text, (x, y, width, height) in boxes:
        if "去体验" in text and text.rstrip().endswith("跳过") and y < 100:
            # OCR combines the header and skip button into one box. Only its
            # rightmost two characters belong to the skip control.
            return (x + width - height * 2, y, height * 2, height)
    return None


def experience_browse_button(boxes):
    text = "".join(label for label, _ in boxes)
    if "去浏览15秒" not in text or "免看此广告" not in text:
        return None
    return next((box for label, box in boxes if label.strip() == "我要加速"), None)


def webview_browse_landing(boxes):
    """第三方 App 内 WebView 的「浏览奖励」落地页（2026-11-07 实机）。

    coin 行广告跳到淘宝/微信 WebView 后停在一个空白页，顶部只有 `く`、`X`，
    正文是「点击允许打开微信 / 查看内容，获取奖励」，页头右侧一行
    「已浏览页面15秒，可获得奖励」。旧判据一个分支都不认这类页面，
    状态停在 UNKNOWN，原地观察 180 秒直到「等级广告单条等待超时」。
    """
    text = "".join(text.strip() for text, _ in boxes)
    return (
        ("已浏览页面" in text and "获得奖励" in text)
        or "点击允许打开微信" in text
        or ("查看内容" in text and "获取奖励" in text)
    )


MINIGAME_LANDING_MARKERS = ("微信小游戏",)


def wechat_minigame_landing(boxes):
    """微信小游戏落地页（2026-11-15 实机帧）。

    coin/points 行广告会直接拉起微信小游戏中心，OCR 全程是：

        ← 首页 微信小游戏 基本信息 榜单 分类 应用 福利 我的 搜索 活动中
        斗破苍穹：异火降世  X 心

    页头唯一的返回是 '←'（X 在右侧 y≈277，不属于页头）。旧判据既不认 '←'，
    也没有任何分支认这页文案，状态停在 UNKNOWN 空转到 180 秒，
    2026-11-15 14:21 那轮 7 个子任务里唯一失败的「等级广告单条等待超时」就是它
    （其后大众点评仍成功）。

    判据只认页面标题「微信小游戏」，并排除等级页与广告页本体：这一页既不是
    QQ阅读的页面，也不含任何可点的领奖按钮，因此只允许返回键/页头返回退出，
    绝不点游戏图标、「活动中」这类内容位，也不改变「看小视频 +5 积分」这条必做项。
    """
    text = _flatten(boxes)
    if not text or is_level_page(text):
        return False
    if any(marker in text for marker in AD_BODY_MARKERS):
        return False
    return any(marker in text for marker in MINIGAME_LANDING_MARKERS)


# 挽留弹窗（退出广告时广告方拿来劝留的浮层）的出口按钮标签直接取自外部应用链路
# 同一张表（runner.handoff.RETENTION_MARKERS 的「坚持退出」，也就是交接记录里
# @AD_RETENTION 的处置），不另立一套；表里没有这个标签时宁可不点。
RETENTION_EXIT_LABELS = tuple(marker for marker in RETENTION_MARKERS if marker == "坚持退出")
# 非直播的现金/体验类挽留层文案。
RETENTION_HINT_MARKERS = ("确定要退出", "温馨提示", "领取奖励", "现在离开")
# 2026-12-10 实机：直播落地页的挽留层是「继续观看」/「再看24秒可得奖励」+「坚持退出」，
# 背后还透出「立即领取」「进入直播间」。
LIVE_RETENTION_HINT_MARKERS = ("继续观看",)
LIVE_RETENTION_RECONTINUE_PATTERN = re.compile(r"再看\s*\d+\s*秒")


def retention_exit_button(boxes, *, live_landing=False):
    """挽留弹窗优先退出，不点击其背后的跳过或去体验。

    ``live_landing=True`` 时额外认 2026-12-10 直播落地页的挽留层文案
    （「继续观看」/「再看N秒可得奖励」），命中后仍只返回「坚持退出」这一个按钮：
    「继续观看」「立即领取」「进入直播间」永远不是可点目标。
    """
    text = "".join(label for label, _ in boxes)
    hints = RETENTION_HINT_MARKERS + (LIVE_RETENTION_HINT_MARKERS if live_landing else ())
    hit = any(marker in text for marker in hints) or (
        live_landing and LIVE_RETENTION_RECONTINUE_PATTERN.search(text) is not None)
    if not hit:
        return None
    return next((box for label, box in boxes if label.strip() in RETENTION_EXIT_LABELS), None)


def browse_wait_seconds(boxes):
    """只读取广告正文的浏览时长，不把状态栏数字当倒计时。"""
    text = "".join(label for label, _ in boxes)
    seconds = [int(value) for value in re.findall(r"(?:浏览广告|浏览页面|浏览|去体验)\s*(\d+)\s*秒", text)]
    return min(60, max([15, *seconds])) + 2


def skip_ready(boxes, elapsed):
    """未出现到账提示时先看足广告，不把倒计时中的跳过当领奖。"""
    text = "".join(label for label, _ in boxes)
    return any(marker in text for marker in ("奖励已领取", "恭喜获得奖励", "恭喜提前获得奖励")) or elapsed >= 35


def ad_load_failed_close(boxes):
    """已确认「广告加载失败」弹窗上的「关闭广告」按钮（2026-11-08 实机）。

    广告 SDK 拉不到素材时，界面停在纯灰遮罩 + 中央白色卡片：
        礼物盒图标
        浏览15秒可获得奖励
        [继续浏览]        ← 蓝色主按钮，点了没用
        关闭广告          ← 灰色文字按钮，唯一的出口
    顶部另有 `く`、`X`、`浏览广告13秒可获得奖励`。

    旧退出链只认「放弃奖励 / 放弃领取 / 坚持退出」，这个弹窗一个都不匹配，
    于是只能点 X（实测无效，X 被卡片挡住）和发返回键（无效），
    45 秒后报「关闭广告后 45 秒仍未确认返回奖励页」。
    2026-11-08 两轮 coin 都死在这里。

    判据要求三要素同时成立，避免误点其它页面的同名字样：
      1. 「浏览N秒可获得奖励」类提示
      2. 「关闭广告」按钮
      3. 「继续浏览」主按钮（区别于「我要加速」「去体验」等真广告页）
    """
    labels = [text.strip() for text, _ in boxes]
    has_offer = any(
        re.search(r"浏览\s*\d+\s*秒可获得奖励", label) for label in labels
    )
    has_close = any(label == "关闭广告" for label in labels)
    has_continue = any(label == "继续浏览" for label in labels)
    if not (has_offer and has_close and has_continue):
        return None
    return next((box for text, box in boxes if text.strip() == "关闭广告"), None)


def webview_landing_close(boxes):
    """WebView 落地页的关闭按钮：优先页头 X，其次返回箭头（只需退出这一层）。"""
    glyphs = [
        box for text, box in boxes
        if text.strip().upper() in {"X", "×", "✕", "╳"}
        and 35 < box[1] < 110 and 10 <= box[0] <= 220
    ]
    if glyphs:
        # 同一排还有返回箭头 `く`；X 在它右侧，取最右的那个。
        return max(glyphs, key=lambda box: box[0])
    # 2026-11-15：微信小游戏落地页的返回控件被 OCR 成 '←'（U+2190），旧集合只有
    # ASCII '<' 与日文 'く'，于是 webview_landing_close 返回 None，整轮没有任何
    # 可点出口，只能空转到「等级广告单条等待超时」。箭头类字形统一收进来。
    backs = [
        box for text, box in boxes
        if text.strip() in {"<", "く", "〈", "‹", "←", "⟵", "＜", "«"}
        and 35 < box[1] < 110
    ]
    return backs[0] if backs else None


def experience_skip_button(boxes):
    """顶部合并成一条的「去体验N秒可立即领奖|跳过」，只点右端「跳过」两字。

    2026-11-07 实机：淘宝闪购加速落地页只有这条合并提示行（没有
    「我要加速」「免看此广告」），旧的 :func:`experience_exit_button` 因前置
    文案不齐而不认，于是只能盲点左上角 (48,70) 和返回键，双双无效，
    45 秒后判 ad_exit_unconfirmed。这里按合并框右端的跳过区点击。

    2026-11-08 实机：点「我要加速」领到奖励后，页头会变成
    「奖励已领取|跳过」（正文「恭喜提前获得奖励」）。旧的「去体验/可立即领奖」
    判据认不出这个新页头，于是停在奖励页出不去。这里一并接受。
    """
    for text, (x, y, width, height) in boxes:
        label = text.strip()
        if y >= 100 or "跳过" not in label:
            continue
        rewarded = "奖励已领取" in label or "已领取" in label
        if not rewarded and "去体验" not in label and "可立即领奖" not in label:
            continue
        # OCR 把提示行与跳过按钮合成一框；跳过在框右端，约占两个字宽。
        skip_width = min(width, height * 2)
        return (x + width - skip_width, y, skip_width, height)
    return None


def jd_accel_webview(boxes):
    """点「我要加速」后拉起的京东 WebView 体验页（2026-11-08 实机）。

    实机帧只剩 `反馈`、`<`、`X` 和正文「【特价】今天这价格?不抢一个说不过去了」，
    既没有「我要加速」也没有「去浏览15秒」，于是
    :func:`webview_browse_landing` 三个判据全不命中，状态停在 UNKNOWN，
    只能空转到 180 秒超时（与 11-08「45 秒未确认返回奖励页」同类死法）。

    判据：正文出现「特价…价格」这类商品文案，且已不是广告页本身
    （广告页一定有「我要加速」或「去浏览」）。此时停留几秒后点页头 X 即可。
    """
    labels = [text.strip() for text, _ in boxes]
    text = "".join(labels)
    if "我要加速" in text or "去浏览" in text:
        return None  # 还是广告页本体，交给加速分支处理
    if "反馈" not in text:
        return None
    return any("特价" in label and "价格" in label for label in labels)


LOGIN_WALL_MARKERS = ("请输入手机号", "获取验证码", "账号密码登录", "请重新登录")

# 「我要加速」之后出现的第三方落地页 OCR 特征。页头可能没有可识别的 X/返回
# （run 1270 天猫商品页、run 1271 淘宝 App 详情页都只有底部/右侧的「反馈」），
# 因此这些词只用来判定「这是第三方落地页」，绝不当作可点按钮。
LANDING_OCR_MARKERS = (
    "反馈",
    "打开淘宝",
    "下载淘宝",
    "天猫",
    "应用名：淘宝",
    "淘宝",
)

# 广告页本体（还没跳走的素材页、领奖后的「立即领取/跳过」页）特征：
# 只要命中其中之一就不算第三方落地页，避免把正在播放的广告提前退掉。
AD_BODY_MARKERS = (
    "我要加速",
    "去浏览",
    "免看此广告",
    "去体验",
    "跳过",
    "上滑或点击",
    "点击允许打开微信",
    "查看内容，获取奖励",
    "请勿中断浏览",
    # QQ阅读自己的领奖页：第三方落地页不会出现这些文案
    "恭喜获得",
    "奖励已领取",
)

# 广告方要求的浏览时长，以及给「积分计入」留的余量（从点「我要加速」算起）。
LOGIN_WALL_BROWSE_SECONDS = 15
LOGIN_WALL_MARGIN_SECONDS = 4


def _flatten(boxes):
    """把 OCR 文本拼成一串并去掉空白：允许词条被换行或分框截断。"""
    return re.sub(r"\s+", "", "".join(label for label, _ in boxes))


def foreign_foreground_app(current_app, package):
    """前台包名已知且不是 QQ阅读（含其 ``:push`` 之类子进程）时，判为第三方 App。

    包名来自项目已有的探测（:class:`qqreader.maa.probes.ForegroundAppProbe`
    解析 ``dumpsys window``），由 ``PageObservation.current_app`` 带进来；
    这里不新增任何 adb/dumpsys 调用，也不点任何坐标。探测不到（None）时
    返回 False，交给 OCR 特征回退。
    """
    if not current_app or not package:
        return False
    current = str(current_app).strip()
    if not current:
        return False
    return not (current == package or current.startswith(package + ":"))


def thirdparty_exit_ready(accelerate_at, first_seen, now):
    """所有第三方落地页共用的退出门槛：从点「我要加速」起满 15s + 4s 余量。

    早退（一看到第三方页就退）会让广告方判定浏览未完成、积分不计，因此未满时
    只观察、不与页面交互。没有「我要加速」记录时退化为「第一次看见该页」起算。
    """
    base = accelerate_at if accelerate_at is not None else first_seen
    return now - base >= LOGIN_WALL_BROWSE_SECONDS + LOGIN_WALL_MARGIN_SECONDS


def login_wall_exit_ready(accelerate_at, first_seen, now):
    """登录页退出门槛：与未知第三方落地页共用同一套计时，不另搞一套。"""
    return thirdparty_exit_ready(accelerate_at, first_seen, now)


def unknown_thirdparty_landing(boxes, *, current_app=None, package=None):
    """点过「我要加速」之后的未知第三方落地页（2026-11-10 run 1270 / 1271）。

    两轮复测都没打到登录墙，而是落到**没有页头 X/返回**的第三方页：

      * run 1270：天猫商品落地页。observe 只 OCR 到「天猫 / 旗舰店 / 商品名」，
        超时帧更完整，有底部「反馈」+「打开淘宝App」+「天猫」。
      * run 1271：淘宝 App 详情页。OCR 有「应用名：淘宝」「打开淘宝」「下载淘宝」
        「反馈」，还有一个被 OCR 成 `BüY` 的块（不可点）。

    :func:`generic_thirdparty_landing` 仍要求「顶栏 X/返回 + 反馈」，这两页都
    没有可识别的页头退出，于是既不点返回也不 start_app，空转到 180 秒超时。

    判定顺序（包名优先，识别不了再 OCR 回退）：
      1. 前台包名已知且不是 QQ阅读 → 直接判为第三方落地页，不看 OCR；
      2. 否则要求 OCR 含「反馈 / 打开淘宝 / 下载淘宝 / 天猫 / 应用名：淘宝 / 淘宝」；
         并排除等级页本身与广告页本体（「我要加速 / 去浏览 / 跳过 / 上滑或点击」…）。

    本函数只返回布尔，不产生任何点击坐标——「打开淘宝」「下载淘宝」永远不是
    可点按钮。
    """
    if foreign_foreground_app(current_app, package):
        return True
    text = _flatten(boxes)
    if not text or is_level_page(text):
        return False
    # Run 1531: the shopping overlay uses "恭喜获得" for flash-sale eligibility.
    if (all(marker in text for marker in ("多多抽奖", "拼多多", "应用版本", "隐私政策", "秒杀资格"))
            and "奖励已领取" not in text and "跳过" not in text):
        return True
    if any(marker in text for marker in AD_BODY_MARKERS):
        return False
    return any(marker in text for marker in LANDING_OCR_MARKERS)


def thirdparty_login_wall(boxes):
    """第三方登录页（2026-11-10 run 1269 淘宝登录页）。

    点「我要加速」后 observe 立刻停在淘宝登录页，OCR 全程是：

        +86请输入手机号
        *已阅读并同意以下协议《淘宝平台服务协议》《隐私权
        营商协议》，未注册手机号将自动为您创建账号。
        政策》《法律声明》《支付宝及客户端服务协议》《运
        账号密码登录
        获取验证码
        淘
        请重新登录

    顶栏既没有「反馈」也没有 X/`く`，`jd_accel_webview`（要「特价…价格」+反馈）、
    `webview_browse_landing`（要微信/浏览奖励文案）和旧的
    `generic_thirdparty_landing`（要「反馈」+顶栏 X）一个都不命中，页面停在
    UNKNOWN 空转到被取消，「看小视频 +5 积分」自然没完成。

    这里只做**识别**，不产生任何点击坐标：这些词条（输入框、获取验证码、
    账号密码登录）永远不是可点按钮，只用来判断「这是登录页落地页」。
    OCR 可能截断（`+86请输入手机号` 只留前半）或把一行拆成两框，因此：
      * 先拼接并去掉空白；
      * 词条命中本身或其少一个字的前缀。
    等级页自身可能带「请重新登录」类提示，必须先排除，避免把等级页当登录页。
    """
    text = _flatten(boxes)
    if not text or is_level_page(text):
        return False
    return any(marker in text or marker[:-1] in text for marker in LOGIN_WALL_MARKERS)


def generic_thirdparty_landing(boxes):
    """通用第三方落地页：顶栏有 X/返回且带「反馈」，正文是稀疏白页或「打开/下载」引导。

    2026-11-10 实机两轮 points 都停在**不同平台**的落地页，旧判据全部漏网：
      * run 1258（京东）：顶栏 `X` + `反馈` + 标题「上次看到没买到，这次真」，
        正文近乎全白（正文无 OCR）。:func:`jd_accel_webview` 只认「特价…价格」，
        认不出这一页。
      * run 1259（淘宝）：顶栏 `X` + `反馈`，正文是大按钮「打开淘宝」「下载淘宝」。
        :func:`webview_browse_landing` 只认微信/浏览奖励文案，也认不出。

    因此这里不写死平台名，只认「顶栏 X/< + 反馈」这个通用骨架，再区分两种形态：
      * 带「打开/下载」引导（打开淘宝、下载淘宝……）；
      * 稀疏白页（顶栏之下没有 OCR 正文，如京东「上次看到没买到」）。
    两类都先排除广告页本体（有「我要加速/去浏览」），否则会把正在播放的广告
    误当落地页提前退出。

    2026-11-10 run 1269 又出现第三种形态：点「我要加速」后直接被拉进**第三方
    登录页**（`+86请输入手机号` / `获取验证码` / `账号密码登录` / `请重新登录`），
    这一页连「反馈」和顶栏 X 都没有。登录页同样只是落地页，也必须能识别出来
    才不会空转到超时，因此先交给 :func:`thirdparty_login_wall` 判定。

    返回 True 只表示「只点顶栏 X/返回退出」即可；关闭坐标仍由
    :func:`webview_landing_close` 提供，绝不点「打开淘宝/下载淘宝」这类按钮，
    也绝不点登录页的输入框、「获取验证码」或登录按钮。
    """
    labels = [text.strip() for text, _ in boxes]
    text = "".join(labels)
    if "我要加速" in text or "去浏览" in text:
        return False  # 广告页本体，交给加速分支处理
    if thirdparty_login_wall(boxes):
        return True  # 第三方登录页：按落地页处理，只允许 X/返回键退出
    if not any("反馈" in label for label in labels):
        return False
    if webview_landing_close(boxes) is None:
        return False  # 顶栏必须有可点的 X 或返回 <
    if any(re.search(r"打开|下载", label) for label in labels):
        return True  # 打开淘宝/下载淘宝…… 直接命中
    body = [label for label, box in boxes if label.strip() and box[1] >= 120]
    return not body  # 稀疏白页：顶栏之下无正文


def experience_skip_button_legacy(boxes):
    """仅保留 2026-11-07 原始判据（去体验/可立即领奖），供回归对照。"""
    for text, (x, y, width, height) in boxes:
        label = text.strip()
        if y >= 100 or "跳过" not in label:
            continue
        if "去体验" not in label and "可立即领奖" not in label:
            continue
        skip_width = min(width, height * 2)
        return (x + width - skip_width, y, skip_width, height)
    return None


def ad_login_landing_back(boxes):
    text = "".join(label for label, _ in boxes)
    if "您还未登录" in text and "请先登录" in text and "请输入您的手机号码" in text:
        # This is the observed ad webview header, not a login submission.
        return (20, 45, 45, 50)
    return None


# 2026-11-27 实机（gui_DailyLevelAdFlow_20261127_103335，10:33:35→10:37:46）：点
# 「立即领取」后 15 秒内等级页纹丝不动，外层连着换 12 条，全部停在同一页，最后判
# LEVEL_REWARD_NOT_CONFIRMED，空转约 4 分钟。证据
# configs\runtime\records\DailyLevelAdFlow_20261127_103746.json：coin 行下方印着
# 「看小视频领奖，请同意广告推荐隐私政策」。
#
# 这行提示在**正常帧里也一直印着**（tests/fixtures/level_20261110_log_ocr.json 的
# 等级页同样有，而那一轮广告是真播了的），所以单凭它判失败会误杀；它只在
# 「点过广告位、等满 15 秒仍未拉起」时用来归因：前置条件没满足，换多少条素材
# 都不可能被结算。同意隐私政策是平台合规动作，必须用户本人点，脚本绝不代点。
CONSENT_NOTICE = "请同意广告推荐隐私政策"
CONSENT_BLOCKED_REASON = "广告推荐隐私政策未同意，赠币行广告不会开播"


def consent_in_text(text) -> bool:
    return CONSENT_NOTICE in (text or "")


def consent_required(boxes) -> bool:
    """等级福利页是否印着「请同意广告推荐隐私政策」这行前置提示。"""
    return consent_in_text("".join((t or "") for t, _ in boxes))


def carrier_ad_landing(boxes):
    """Known ad authentication landing page; never submit personal information."""
    text = "".join(label for label, _ in boxes)
    return (any(marker in text for marker in (
        "输入手机号立即使用", "您还未认证", "请确认你的手机号码", "第1步：输入手机号"))
        and any(marker in text for marker in (
            "中国移动", "中国联通", "中国电信", "看文章", "立即使用")))


def coin_completion(boxes, *, reward_seen=False):
    # A receipt belongs only to the coin ad currently being watched. Missing
    # OCR on an unknown/scrolled page alone must never count as completion.
    return (level_row_done(boxes, "coin") or coin_card_removed(boxes)
            or (reward_seen and is_level_page("".join(t for t, _ in boxes))))


# ------------------------------------------------------------ 第三方商品/直播落地页
# 2026-12-04 实机（DailyLevelAdFlow 09:31:49，points 行 exit=2 LEVEL_AD_INCOMPLETE）：
# 广告创意把等级页直接顶到拼多多秒杀落地页，失败记录 DailyLevelAdFlow_20261204_093149.json
# 的实机 OCR 是
#   拼多多 | 应用版本：8.34.0 | 恭喜获得|元秒杀资格 | 确认奖品信息
#   iPhone 17 Pro Max | ¥1395 | 立即购买 | 仅剩00:08:21.6
#   左上 X(113,50) | 反馈(651,52) | 收藏 / 客服 / 店铺
# 这一页没有广告倒计时、没有任何结算，旧判据一个都不认：
#   * jd_accel_webview 要「特价…价格」+ 反馈；
#   * generic_thirdparty_landing 要「反馈 + 页头 X + 稀疏白页或打开/下载」，这一页正文
#     满是商品文案；
#   * unknown_thirdparty_landing 只在 experience_browsed（点过「我要加速」）的分支里生效，
#     而这次广告是适配器直接播放的。
# 于是 watch() 不点、不返回，空转到 SINGLE_AD_WATCH_TIMEOUT_SECONDS 的「等级广告单条
# 等待超时」。2026-12-02 的黄天鹅直播页（DailyLevelAdFlow_20261202_094143.json：
# 「需要下滑浏览更多才能领取奖励哦」+ 左上 X(37,98)）是同一根因的另一种页型。
#
# 这些判据只做「识别」，不产生任何点击坐标。「立即购买 / 加入购物车 / 单独购买 /
# 进入直播间」永远不是可点按钮，出口只有页头 X 与返回键。
AD_INTENT_MARKERS = (
    "我要加速",
    "去浏览",
    "免看此广告",
    "请勿中断浏览",
    "上滑或点击",
    "点击允许打开微信",
    "查看内容，获取奖励",
    "去体验",
    "跳过",
    "恭喜获得奖励",
    "奖励已领取",
)

SHOP_OVERLAY_MARKERS = (
    "拼多多",
    "上海寻梦",
    "多多买菜",
    "淘宝",
    "天猫",
    "京东",
    "抖音",
    "快手",
    "美团",
    "唯品会",
)

PRODUCT_PAGE_MARKERS = (
    "确认奖品信息",
    "立即购买",
    "单独购买",
    "加入购物车",
    "领券购买",
    "先用后付",
    "秒杀资格",
    "秒杀价",
    "仅剩",
    "商品详情",
    "旗舰店",
    "专卖店",
    "包邮",
    "直播中",
    "进入直播间",
    "直播间",
    "恭喜获得优惠券",
    "优惠券",
    "限时领取",
    "热销产品",
    "¥",
    "￥",
)

# 「需要下滑浏览更多才能领取奖励哦」这类浏览要求：只用来决定「补几次下滑」，
# 不当作任何按钮，也不当作领奖凭据。
LANDING_BROWSE_HINTS = (
    "下滑浏览更多",
    "下划浏览更多",
    "滑动浏览更多",
    "上滑浏览更多",
    "向上滑动浏览",
    "需要下滑浏览",
)

# 广告本体自己的计时（「浏览15秒可获得奖励」「5秒后自动关闭」）。命中它就不当作
# 死页面：正在播的广告交给 browse_wait_seconds / 适配器，绝不提前退。
LIVE_COUNTDOWN_PATTERN = re.compile(
    r"(?:浏览|观看|播放|广告)\s*\d+\s*秒|\d+\s*秒后(?:可|自动)?(?:关闭|领取|获得)|倒计时"
)

# 每条广告允许的第三方落地页出口次数上限（点 X / 补下滑 / 返回键合计）。
MAX_LANDING_EXIT_ATTEMPTS = 3
# 首次看见落地页后先观察这么久再动手，避开广告关闭动画与页面切换的中间帧。
LANDING_DWELL_SECONDS = 8
# 补下滑之后的观察时间：等广告方的计时/结算出现。
LANDING_SWIPE_SETTLE_SECONDS = 4


def live_ad_countdown(text) -> bool:
    """页面是否显示广告自身的浏览计时（在播广告，不许提前退）。"""
    return bool(LIVE_COUNTDOWN_PATTERN.search(text or ""))


def browse_more_hint(boxes) -> bool:
    """落地页要求「下滑浏览更多才能领取奖励」（2026-12-02 黄天鹅直播页）。"""
    text = _flatten(boxes)
    if not text or is_level_page(text):
        return False
    return any(hint in text for hint in LANDING_BROWSE_HINTS)


def thirdparty_product_landing(boxes, *, current_app=None, package=None):
    """第三方商品/直播落地页：没有倒计时、没有结算，只能退出（2026-12-04 实机）。

    判定顺序（任一成立，且页面既不是等级页、也不是广告页本体/领奖页）：
      1. 前台包名已知且不是 QQ阅读（``:push`` 等子进程算 QQ阅读）；
      2. 页面要求「下滑浏览更多 / 向上滑动」——先补下滑再看有没有计时；
      3. 店铺特征（拼多多/淘宝/天猫…）+ 至少两个商品页词条 + 页头可点的 X/返回，
         且页面上没有广告自己的计时。

    只返回布尔，不产生点击坐标。
    """
    text = _flatten(boxes)
    if not text or is_level_page(text):
        return False
    if any(marker in text for marker in AD_INTENT_MARKERS):
        return False
    if foreign_foreground_app(current_app, package):
        return True
    if any(hint in text for hint in LANDING_BROWSE_HINTS):
        return True
    if live_ad_countdown(text):
        return False
    shop = any(marker in text for marker in SHOP_OVERLAY_MARKERS)
    hits = sum(1 for marker in PRODUCT_PAGE_MARKERS if marker in text)
    close = webview_landing_close(boxes)
    if hits >= 3 and (shop or close is not None):
        return True
    return shop and hits >= 2 and close is not None


def _tap(client, box, *, dy=0):
    x, y, width, height = box
    client.click(x + width // 2, y + height // 2 + dy)
    time.sleep(2)


def read_level_boxes(client, guard, context):
    """只在守卫确认验证码消失后返回可操作的等级页。"""
    try:
        return checked_reward_boxes(client)
    except RewardCaptchaBlocked:
        outcome = guard.handle(context)
        print("[level-captcha] " + outcome.detail, flush=True)
        if not outcome.solved:
            raise RewardCaptchaBlocked(outcome.detail)
        return checked_reward_boxes(client)


DEFAULT_LEVEL_AD_TIMEOUT_SECONDS = 15 * 60
SINGLE_AD_WATCH_TIMEOUT_SECONDS = 120
MAX_LEVEL_AD_ATTEMPTS = 6


def run_level_ads(client, observer, device, recognizer, *, package, screenshot_dir: Path,
                  timeout_seconds=DEFAULT_LEVEL_AD_TIMEOUT_SECONDS, captcha_guard=ManualCaptchaGuard(), record_dir=None,
                  failure=None):
    deadline = time.monotonic() + timeout_seconds
    screenshot_dir = Path(screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    definition = build_ad_definition(DEFAULT_FEATURE_KEYS, observer, device, EscalationPolicy(),
                                    recognizer, navigation_client=client,
                                    captcha_guard=captcha_guard)
    # 加速入口可能跳到提现/下载落地页；等级广告等待正常倒计时与关闭。
    definition.adapter._accelerate_texts = ()
    clock, token = RealClock(), CancellationToken()
    page_context = TaskContext(definition.contract, clock, token, clock.now())

    def read():
        return read_level_boxes(client, definition.captcha_guard, page_context)

    def fail(code, reason, *, kind=None):
        details = {"code": code, "kind": kind}
        target = screenshot_dir / f"level_{stamp}_{kind or 'entry'}_{code}.png"
        try:
            shot = client.screencap()
            shot.save(target)
            details["screenshot"] = str(target)
            details["ocr"] = client.recognize("OCR", {}, shot).text_boxes()
        except Exception as exc:
            details["evidence_error"] = str(exc)
        if failure is not None:
            failure.update(details)
        print(f"[level-ad] {code}: {reason}; 证据 {details}", flush=True)
        return False, reason

    initial = read()
    completed_close = blank_shop_ad_close(initial, client.screencap())
    if completed_close is not None:
        clock.sleep(10, token)
        initial = read()
        completed_close = blank_shop_ad_close(initial, client.screencap())
        if completed_close is not None:
            _tap(client, completed_close)
            initial = read()
    login_back = ad_login_landing_back(initial)
    if login_back is not None:
        _tap(client, login_back)
        initial = read()
    cancel = cash_exit_button(initial)
    if cancel is not None:
        _tap(client, cancel)
        read()  # 点击后重新观察，后续交接仍须确认书架。
    handoff = check_handoff(client, package=package)
    if handoff.verdict is HandoffVerdict.CAPTCHA:
        raise RewardCaptchaBlocked(handoff.reason)
    if handoff.verdict is not HandoffVerdict.READY:
        return fail("SHELF_NOT_CONFIRMED", f"等级广告启动前无法确认书架：{handoff.reason}")
    entered = False
    level_tap_attempts = 0
    for _ in range(6):
        boxes = read()
        if is_level_page("".join(text for text, _ in boxes)):
            entered = True
            break
        icon = next((box for text, box in boxes if text.strip() == "等级"), None)
        if icon is not None:
            level_tap_attempts += 1
            # 交替点「等级」文字与上方图标，点击后确认离开「我的」页，避免单次丢帧直接报 LEVEL_PAGE_NOT_CONFIRMED。
            _tap(client, icon, dy=-40 if level_tap_attempts % 2 == 0 else 0)
            clock.sleep(1.5, token)
            after_boxes = read()
            after_text = "".join(text for text, _ in after_boxes)
            still_mine = (
                any(text.strip() == "我的账户" for text, _ in after_boxes)
                and any(text.strip() == "等级" for text, _ in after_boxes)
            )
            if is_level_page(after_text) or not still_mine:
                entered = True
                break
            if level_tap_attempts >= 3:
                entered = True
                break
            continue
        tab = next((box for text, box in boxes if text.strip() == "我的" and box[1] > 1100), None)
        if tab is None:
            break
        _tap(client, tab, dy=-35)
    if not entered:
        return fail("LEVEL_ENTRY_NOT_FOUND", "点击我的后未确认等级入口")

    def watch():
        context = TaskContext(definition.contract, clock, token, clock.now())
        started = time.monotonic()
        seen_ad = False
        experience_browsed = False
        login_returns = 0
        completed_close_attempts = 0
        webview_returns = 0
        skip_attempts = 0
        load_failed_attempts = 0
        jd_accel_returns = 0
        reward_seen = False
        carrier_entered = None
        landing_entered = None
        landing_wait = 0
        retention_returns = 0
        experience_clicked_at = None
        login_wall_seen_at = None
        login_wall_attempts = 0
        landing_exit_seen = None
        landing_back_attempts = 0
        landing_start_app_done = False
        # 2026-12-04：第三方商品/直播落地页的出口计数（每条广告最多 3 次）。
        product_landing_seen_at = None
        product_landing_attempts = 0
        # 2026-11-15：微信小游戏落地页的退出计数（最多 2 次退出 + 1 次 StartApp）。
        minigame_seen_at = None
        minigame_returns = 0
        minigame_start_app_done = False
        while time.monotonic() < min(deadline, started + SINGLE_AD_WATCH_TIMEOUT_SECONDS):
            observation = observer.observe(None)
            texts = "".join(observation.ocr_texts)
            current_app = getattr(observation, "current_app", None)
            if any(marker in texts for marker in ("安全验证", "拖动滑块", "拖动下方滑块", "完成拼图")):
                context.update_observation(observation, recognizer.evaluate(observation))
                outcome = definition.captcha_guard.handle(context)
                print("[level-captcha] " + outcome.detail, flush=True)
                if not outcome.solved:
                    raise RewardCaptchaBlocked(outcome.detail)
                continue
            if kind == "coin" and "恭喜获得奖励" in texts and not reward_seen:
                # Confirm the return to the level page before writing a daily receipt.
                reward_seen = True
            if is_level_page(texts):
                if seen_ad:
                    return True, "coin_reward_received" if reward_seen else "已返回等级页，核对任务行"
                if time.monotonic() - started >= 15:
                    if kind == "coin" and consent_in_text(texts):
                        # 点过「立即领取」+ 等满 15 秒仍未拉起 + 页面印着隐私政策提示 → 前置未满足，
                        # 换下一条也一样，交外层判独立失败码，不再空转。
                        return False, CONSENT_BLOCKED_REASON
                    return False, "等级广告未拉起"
                clock.sleep(2, token)
                continue
            fresh = read()
            retention = retention_exit_button(fresh)
            if retention is not None:
                if retention_returns >= 3:
                    return False, "挽留弹窗坚持退出三次后仍未离开, 保留现场"
                retention_returns += 1
                seen_ad = True
                _tap(client, retention)
                print("[level-ad] 已识别广告挽留弹窗, 点击坚持退出并重新核对任务行", flush=True)
                continue
            if carrier_ad_landing(fresh):
                carrier_entered = carrier_entered or time.monotonic()
                seen_ad = True
                if time.monotonic() - carrier_entered < 35:
                    clock.sleep(2, token)
                    continue
                if login_returns >= 3:
                    return False, "运营商广告落地页退出失败, 未填写手机号"
                login_returns += 1
                close = webview_landing_close(fresh)
                if close is not None:
                    _tap(client, close)
                else:
                    client.click_key(4)
                    clock.sleep(2, token)
                print("[level-ad] 运营商认证广告已浏览35秒, 仅关闭/返回, 不填写手机号", flush=True)
                continue
            completed_close = (blank_shop_ad_close(fresh, client.screencap())
                               if time.monotonic() - started >= 35 else None)
            if completed_close is not None:
                if completed_close_attempts >= 2:
                    return False, "白屏购物落地页关闭两次后仍未返回等级页, 保留现场"
                completed_close_attempts += 1
                seen_ad = True
                _tap(client, completed_close)
                print("[level-ad] 已确认白屏购物落地页持续35秒, 点击识别出的页头X并核对任务行", flush=True)
                continue
            # 广告加载失败弹窗（灰底 + 「继续浏览」「关闭广告」）：点关闭广告退出，
            # 让外层换下一条广告重试。早于「空白观察」，否则 45 秒后必判失败。
            load_failed = ad_load_failed_close(fresh)
            if load_failed is not None:
                if load_failed_attempts >= 3:
                    return False, "广告加载失败弹窗关闭三次后仍未返回等级页, 保留现场"
                load_failed_attempts += 1
                seen_ad = True
                _tap(client, load_failed)
                print("[level-ad] 已确认广告加载失败弹窗, 点击「关闭广告」退出并换下一条", flush=True)
                continue
            # 2026-11-08 手动实测的正常领奖链（等级 points 行全程走通）：
            #   点「我要加速」→ 京东WebView体验页停8秒 → 点页头X →
            #   广告页页头变「奖励已领取|跳过」→ 点右端跳过 → 回等级页。
            # 原地干等22秒页面纹丝不动；「跳过」绝不能先于「加速」点，
            # 否则弹「确定要退出吗」放弃奖励（实测确认）。
            browse = experience_browse_button(fresh)
            if browse is not None and not experience_browsed:
                experience_browsed = True
                seen_ad = True
                _tap(client, browse)
                experience_clicked_at = time.monotonic()
                print("[level-ad] 已识别15秒浏览广告, 点击「我要加速」拉起体验页", flush=True)
                clock.sleep(browse_wait_seconds(fresh), token)
                context.update_data(ad_browse_finished=True, ad_initial_wait_done=True)
                continue
            # 第三方登录页（2026-11-10 run 1269）：点「我要加速」后立刻被拉进
            # 「+86请输入手机号 / 获取验证码 / 账号密码登录 / 请重新登录」。
            # 这一页同样是落地页，但两条约束比别的落地页更严：
            #   1) 必须从点「我要加速」算起满 15s + 余量才退，早退积分不计；
            #   2) 只允许返回键或页头 X 退出，绝不点输入框、「获取验证码」、
            #      「账号密码登录」或登录按钮，也不输入任何内容。
            # 退两次还在登录页才用 StartApp（等价 am start）把 QQ阅读切回前台。
            if thirdparty_login_wall(fresh):
                if login_wall_seen_at is None:
                    login_wall_seen_at = time.monotonic()
                seen_ad = True
                if not login_wall_exit_ready(experience_clicked_at, login_wall_seen_at,
                                             time.monotonic()):
                    print("[level-ad] 已识别第三方登录页, 浏览时间未满, 只观察不交互", flush=True)
                    clock.sleep(2, token)
                    continue
                if login_wall_attempts >= 4:
                    return False, "第三方登录页退出四次后仍未返回等级页, 未输入任何登录信息"
                login_wall_attempts += 1
                if login_wall_attempts >= 3:
                    client.start_app(package)
                    clock.sleep(3, token)
                    print("[level-ad] 第三方登录页两次退出未回 QQ阅读, 用 StartApp 切回前台", flush=True)
                    continue
                close = webview_landing_close(fresh)
                if close is not None:
                    _tap(client, close)
                    print("[level-ad] 已识别第三方登录页, 点击页头 X 退出", flush=True)
                else:
                    client.click_key(4)
                    clock.sleep(2, token)
                    print("[level-ad] 已识别第三方登录页, 仅发送返回键退出", flush=True)
                continue
            # 「我要加速」拉起的京东 WebView 体验页，或任何「顶栏 X/< + 反馈」的
            # 第三方落地页（京东稀疏白页、淘宝「打开/下载」页）：只点页头 X/返回，
            # 绝不点「打开淘宝/下载淘宝」。点完回广告页领奖；没领到由外层换下一条重试。
            if jd_accel_webview(fresh) or generic_thirdparty_landing(fresh):
                if jd_accel_returns >= 3:
                    return False, "第三方落地页退出三次后仍未返回广告页, 保留现场"
                jd_accel_returns += 1
                seen_ad = True
                close = webview_landing_close(fresh)
                if close is not None:
                    _tap(client, close)
                    print("[level-ad] 已识别第三方落地页, 点击页头X/返回退出", flush=True)
                else:
                    client.click_key(4)
                    clock.sleep(2, token)
                    print("[level-ad] 第三方落地页无页头X, 发送一次返回键", flush=True)
                continue
            # 页头合并行的右端「跳过」：加速领奖后（奖励已领取|跳过）或
            # 11-07 淘宝闪购页（无加速按钮）用它退出。经验证不会再命中
            # 未加速的广告页本体（那里有「我要加速」，skip 判据主动回避）。
            skip = experience_skip_button(fresh)
            if skip is not None:
                if not skip_ready(fresh, time.monotonic() - started):
                    clock.sleep(2, token)
                    continue
                if skip_attempts >= 3:
                    return False, "跳过按钮点击三次后仍未离开第三方体验页, 保留现场"
                skip_attempts += 1
                seen_ad = True
                _tap(client, skip)
                print("[level-ad] 已识别顶部「跳过」入口, 点击右端跳过区退出", flush=True)
                continue
            # 第三方 WebView 浏览奖励落地页：只点页头 X/返回，退出这一层。
            if webview_browse_landing(fresh):
                if landing_entered is None:
                    landing_entered = time.monotonic()
                    landing_wait = browse_wait_seconds(fresh)
                if time.monotonic() - landing_entered < landing_wait:
                    clock.sleep(2, token)
                    continue
                if webview_returns >= 3:
                    return False, "第三方浏览落地页退出三次后仍未返回等级页, 保留现场"
                close = webview_landing_close(fresh)
                if close is not None:
                    webview_returns += 1
                    seen_ad = True
                    _tap(client, close)
                    print("[level-ad] 已识别第三方浏览奖励落地页, 点击页头关闭/返回退出", flush=True)
                    continue
                # 没有可点的关闭控件时，只发一次返回键，不原地空转。
                if webview_returns == 0:
                    webview_returns += 1
                    seen_ad = True
                    client.click_key(4)
                    clock.sleep(2, token)
                    print("[level-ad] 第三方浏览奖励落地页无关闭控件, 发送一次返回键", flush=True)
                    continue
                return False, "第三方浏览奖励落地页无可用退出控件, 保留现场"
            login_back = ad_login_landing_back(fresh)
            if login_back is not None:
                if login_returns >= 2:
                    return False, "广告登录落地页无法退出, 未输入或提交登录信息"
                login_returns += 1
                seen_ad = True
                _tap(client, login_back)
                print("[level-ad] 已确认广告登录落地页, 仅点击页头返回", flush=True)
                continue
            # 微信小游戏落地页（2026-11-15 实机）：coin/points 广告直接拉起微信
            # 小游戏中心，页头只有 '←'，正文是「首页/微信小游戏/榜单/分类/应用/
            # 福利/我的/搜索/活动中/斗破苍穹：异火降世」。旧判据不认 '←'，也没有
            # 任何分支认这页，于是不点、不返回，空转到「等级广告单条等待超时」。
            # 退出只允许页头返回/返回键，绝不点游戏图标、活动位或游戏内按钮。
            if wechat_minigame_landing(fresh):
                if minigame_seen_at is None:
                    minigame_seen_at = time.monotonic()
                seen_ad = True
                if not thirdparty_exit_ready(experience_clicked_at, minigame_seen_at,
                                             time.monotonic()):
                    print("[level-ad] 已识别微信小游戏落地页, 浏览时间未满, 只观察不交互",
                          flush=True)
                    clock.sleep(2, token)
                    continue
                close = webview_landing_close(fresh)
                if close is not None and minigame_returns < 2:
                    minigame_returns += 1
                    _tap(client, close)
                    print("[level-ad] 已识别微信小游戏落地页, 点击页头返回退出", flush=True)
                    continue
                if minigame_returns < 2:
                    minigame_returns += 1
                    client.click_key(4)
                    clock.sleep(1.5, token)
                    print("[level-ad] 微信小游戏落地页无页头返回, 发送返回键", flush=True)
                    continue
                if not minigame_start_app_done:
                    minigame_start_app_done = True
                    client.start_app(package)
                    clock.sleep(3, token)
                    print("[level-ad] 两次退出仍在微信小游戏页, 用 StartApp 切回 QQ阅读",
                          flush=True)
                    continue
                return False, "微信小游戏落地页两次退出并切前台后仍未回到等级页, 保留现场"
            # 「我要加速」之后的未知第三方页（2026-11-10 run 1270 天猫商品页 /
            # run 1271 淘宝 App 详情页）。这两页有「反馈」，但页头没有可识别的
            # X/返回，generic_thirdparty_landing 因此不认，既不点返回也不
            # start_app，空转到「等级广告单条等待超时」。
            # 规则：已经点过「我要加速」→ 前台包名不是 QQ阅读（优先判据），或
            # OCR 带「反馈 / 打开淘宝 / 下载淘宝 / 天猫 / 应用名：淘宝」这类第三方
            # 特征（回退判据），一律按落地页处理。浏览时间与登录页共用同一门槛。
            # 退出顺序：优先已确认的页头关闭，仍在落地页用返回键，再切回 QQ阅读；
            # 绝不点「打开淘宝 / 下载淘宝 / 输入框 / 获取验证码 / 登录按钮」。
            if experience_browsed and unknown_thirdparty_landing(
                    fresh, current_app=current_app, package=package):
                if landing_exit_seen is None:
                    landing_exit_seen = time.monotonic()
                seen_ad = True
                if not thirdparty_exit_ready(experience_clicked_at, landing_exit_seen,
                                             time.monotonic()):
                    print("[level-ad] 已识别未知第三方落地页, 浏览时间未满, 只观察不交互", flush=True)
                    clock.sleep(2, token)
                    continue
                if landing_back_attempts < 2:
                    landing_back_attempts += 1
                    close = webview_landing_close(fresh) if landing_back_attempts == 1 else None
                    if close is not None:
                        _tap(client, close)
                        print("[level-ad] 第三方落地页浏览时间已满, 点击已确认的页头关闭", flush=True)
                    else:
                        client.click_key(4)
                        clock.sleep(1.5, token)
                        print(f"[level-ad] 第三方落地页第 {landing_back_attempts} 次尝试用返回键退出", flush=True)
                    continue
                if not landing_start_app_done:
                    landing_start_app_done = True
                    client.start_app(package)
                    clock.sleep(3, token)
                    print("[level-ad] 两次返回仍在第三方页, 用 StartApp 切回 QQ阅读", flush=True)
                    continue
                return False, "未知第三方落地页两次返回并切前台后仍未回到等级页, 保留现场"
            cancel = experience_exit_button(fresh)
            if cancel is not None:
                seen_ad = True
                _tap(client, cancel)
                print("[level-ad] 退出已确认的第三方体验广告, 返回后重新核对积分行", flush=True)
                continue
            cancel = cash_exit_button(fresh)
            if cancel is not None:
                _tap(client, cancel)
                print("[level-ad] 已识别现金挽留弹窗并放弃，重新观察", flush=True)
                continue
            # 第三方商品/直播落地页（2026-12-04 points 实机）：广告创意把等级页顶到
            # 拼多多秒杀商品页，页头只有 X(113,50)、正文是 确认奖品信息/立即购买/
            # 仅剩00:08:21.6，没有倒计时也没有结算。旧判据全部不认，只能空转到
            # 「等级广告单条等待超时」。出口链每条广告最多 MAX_LANDING_EXIT_ATTEMPTS 次：
            #   1) 页面要求「下滑浏览更多」→ 补 3 次下滑，等 4 秒看是否出现计时/结算，
            #      出现就交给上面的计时/结算分支；否则点页头 X（点击前重新取帧定位，
            #      不复用上一帧坐标）；
            #   2) 仍在落地页 → 再试一次（下滑或 X）；
            #   3) 第三次 → 发一次返回键回等级页，由外层重读该行真实状态。
            # 出口动作本身不计完成：完成仍只认 level_row_done / daily_components 落盘。
            if (thirdparty_product_landing(fresh, current_app=current_app, package=package)
                    or browse_more_hint(fresh)):
                if product_landing_seen_at is None:
                    product_landing_seen_at = time.monotonic()
                seen_ad = True
                if time.monotonic() - product_landing_seen_at < LANDING_DWELL_SECONDS:
                    print("[level-ad] 已识别第三方商品/直播落地页, 先观察不交互", flush=True)
                    clock.sleep(2, token)
                    continue
                product_landing_attempts += 1
                if product_landing_attempts > MAX_LANDING_EXIT_ATTEMPTS:
                    return False, "第三方商品/直播落地页三次出口后仍未回到等级页, 保留现场"
                # 2026-12-10 实机（DailyLevelAdFlow 10:20:24，points 行 LEVEL_AD_INCOMPLETE）：
                # 直播落地页点页头 X 后弹出挽留层「继续观看 / 再看24秒可得奖励 / 坚持退出」，
                # 背后仍透出「立即领取」「进入直播间」。旧出口每次都撞在挽留层上，3 次出口
                # 用完仍在原地，最后判 exit=2。这里先认挽留层、只点「坚持退出」（点击前重新
                # 取一帧定位），与上面共用同一个 MAX_LANDING_EXIT_ATTEMPTS 计数，不额外放开
                # 重试次数；「继续观看」「立即领取」「进入直播间」永远不是可点目标。
                retention = retention_exit_button(fresh, live_landing=True)
                if retention is not None:
                    reloc = retention_exit_button(read(), live_landing=True) or retention
                    _tap(client, reloc)
                    print(f"[level-ad] 第三方落地页第 {product_landing_attempts} 次出口命中直播挽留层, "
                          "点击「坚持退出」并重新核对任务行", flush=True)
                    continue
                if product_landing_attempts <= 2:
                    if browse_more_hint(fresh):
                        for _ in range(3):
                            client.swipe(360, 1150, 360, 430, 400)
                            clock.sleep(0.6, token)
                        clock.sleep(LANDING_SWIPE_SETTLE_SECONDS, token)
                        print("[level-ad] 第三方落地页要求下滑浏览, 补 3 次下滑后等待计时/结算",
                              flush=True)
                        continue
                    reloc = webview_landing_close(read())  # 点击前重新定位
                    if reloc is not None:
                        _tap(client, reloc)
                        print(f"[level-ad] 第三方商品落地页第 {product_landing_attempts} 次出口, "
                              "重新定位页头X并点击", flush=True)
                        continue
                client.click_key(4)
                clock.sleep(2, token)
                print(f"[level-ad] 第三方商品/直播落地页第 {product_landing_attempts} 次出口, "
                      "发送返回键回等级页并重读任务行", flush=True)
                continue
            decision = recognizer.evaluate(observation)
            context.update_observation(observation, decision)
            if decision.is_confirmed and decision.state in (PageState.AD_PLAYING, PageState.AD_RESULT):
                seen_ad = True
                step = definition.adapter.advance(context)
                print("[level-ad] " + step.description, flush=True)
                for key in ("ad_browse_error", "ad_exit_error"):
                    if context.get(key):
                        return False, context.get(key)
            else:
                # 页面不明时仅观察；不点、不返回。
                clock.sleep(1, token)
        return False, "等级广告单条等待超时"

    for kind in ("coin", "points"):
        if record_dir is not None:
            from ..daily_plan import level_completed_today
            if kind in level_completed_today(record_dir):
                print(f"[level-ad] {kind} 今日已有成功凭据, 跳过", flush=True)
                continue
        done = False
        for attempt in range(MAX_LEVEL_AD_ATTEMPTS):
            for scroll in range(9):
                if time.monotonic() >= deadline:
                    return fail("LEVEL_TIMEOUT", "等级广告达到独立超时", kind=kind)
                boxes = read()
                for _ in range(4):
                    if (level_row(boxes, kind) is not None
                            or is_level_page("".join(text for text, _ in boxes))
                            or time.monotonic() >= deadline):
                        break
                    clock.sleep(min(1.0, max(0.0, deadline - time.monotonic())), token)
                    boxes = read()
                if level_row(boxes, kind) is not None:
                    break
                if kind == "coin" and coin_card_removed(boxes):
                    break
                if not is_level_page("".join(text for text, _ in boxes)):
                    return fail("LEVEL_PAGE_NOT_CONFIRMED",
                                f"{kind} 等级页等待后仍无法确认，保留现场", kind=kind)
                client.swipe(360, 1050 if scroll < 5 else 400,
                             360, 500 if scroll < 5 else 1100, 500)
                time.sleep(1)
            if kind == "coin" and coin_card_removed(boxes):
                # 只看见下方积分区不能作证；连续三帧完整等级页均无赠币卡才成立。
                stable = True
                for _ in range(2):
                    time.sleep(1)
                    boxes = read()
                    if not coin_card_removed(boxes):
                        stable = False
                        break
                if stable:
                    done = True
                    print("[level-ad] coin 完整等级页连续3帧确认赠币卡已移除", flush=True)
                    client.screencap().save(screenshot_dir / f"level_{stamp}_{kind}_done.png")
                    break
            if level_row_done(boxes, kind):
                done = True
                print(f"[level-ad] {kind} 任务行已确认完成", flush=True)
                client.screencap().save(screenshot_dir / f"level_{stamp}_{kind}_done.png")
                break
            button = level_row_button(boxes, kind)
            if button is None:
                return fail("LEVEL_ROW_UNVERIFIED", f"{kind} 行没有可领取按钮或完成标记", kind=kind)
            _tap(client, button)
            ok, reason = watch()
            if not ok:
                client.screencap().save(screenshot_dir / f"level_{stamp}_{kind}_failed.png")
                failed_boxes = read()
                print("[level-ad] 未完成页面: " + str(failed_boxes), flush=True)
                if is_level_page("".join(text for text, _ in failed_boxes)) and time.monotonic() < deadline:
                    if reason == CONSENT_BLOCKED_REASON:
                        return fail("LEVEL_CONSENT_REQUIRED",
                                    f"{kind} 前置未满足：页面要求先同意广告推荐隐私政策，"
                                    "未同意前广告不会开播（不代点同意、不再换下一条）",
                                    kind=kind)
                    print(f"[level-ad] {kind} 本条广告失败但已回等级页, 换下一条重试", flush=True)
                    continue
                return fail("LEVEL_AD_INCOMPLETE", reason, kind=kind)
            # 返回之后另取新帧核对完成；未领到时在独立超时内换下一条广告。
            boxes = read()
            if (coin_completion(boxes, reward_seen=reason == "coin_reward_received")
                    if kind == "coin" else level_row_done(boxes, kind)):
                done = True
                client.screencap().save(screenshot_dir / f"level_{stamp}_{kind}_done.png")
                print(f"[level-ad] {kind} 任务行已确认完成", flush=True)
                break
        if not done:
            return fail("LEVEL_REWARD_NOT_CONFIRMED", f"{kind} 多次广告后仍未确认任务行完成", kind=kind)
        if record_dir is not None:
            from ..daily_plan import write_level_success
            write_level_success(record_dir, kind, {"screenshot": str(screenshot_dir / f"level_{stamp}_{kind}_done.png")})
    return True, "等级页赠币、积分两行均已确认完成"
