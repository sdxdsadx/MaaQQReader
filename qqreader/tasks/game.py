"""游戏任务契约与适配器（AGENTS.md §3.5）。

流程：``进入游戏 → 确认游戏真正启动 → 确认横竖屏 → 挂机（默认 25 分钟）→
周期性检查状态 → 退出 → 返回奖励页确认完成``。
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING, Optional, Tuple

from ..captcha.factory import build_default_captcha_guard
from ..captcha.guard import CaptchaGuard, ManualCaptchaGuard
from ..contract.conditions import (
    StateIs,
    all_of,
    game_flow_completed,
    state_in,
)
from ..contract.contract import TaskContract, TimeoutSpec
from ..page.blocking_popup import may_have_blocking_popup
from ..page.feature_keys import DEFAULT_FEATURE_KEYS, FeatureKeys
from ..page.recognizer import PageStateRecognizer
from ..page.states import PageState
from ..recovery.policy import RecoveryStrategy
from ..runner.definition import TaskDefinition
from ..runtime.context import StepResult, TaskContext
from ..runtime.device import DeviceController
from ..runtime.observer import PageObserver
from .common import (
    captcha_condition,
    feature_key,
    health_fatal_errors,
    popup_recoverable,
    wrong_page_recoverable,
)
from .plan import Action, ActionKind, PlannedTaskAdapter, StateActionPlan

if TYPE_CHECKING:  # pragma: no cover
    from ..maa.client import MaaClient

GAME_TASK_NAME = "DailyGameFlow"
DEFAULT_GAME_TIMEOUT_SECONDS = 36 * 60
DEFAULT_GAME_DURATION_SECONDS = 22 * 60


def build_game_contract(
    keys: FeatureKeys = DEFAULT_FEATURE_KEYS,
    *,
    timeout_seconds: float = DEFAULT_GAME_TIMEOUT_SECONDS,
    timeout_label: str = "游戏任务独立超时",
) -> TaskContract:
    """构造游戏任务的 8 字段契约。"""
    return TaskContract(
        name=GAME_TASK_NAME,
        description="游戏挂机：进入游戏 → 确认运行 → 挂机 → 退出 → 奖励页确认",
        start_condition=state_in(
            PageState.HOME,
            PageState.REWARD_HOME,
            PageState.GAME_ENTRY,
            PageState.GAME_HALL,
            PageState.GAME_CENTER,
            PageState.GAME_LOADING,
            PageState.GAME_RUNNING,
            PageState.GAME_ANNOUNCEMENT,
        ),
        ready_condition=state_in(
            PageState.GAME_ENTRY,
            PageState.GAME_HALL,
            PageState.GAME_LOADING,
            PageState.GAME_RUNNING,
            PageState.GAME_ANNOUNCEMENT,
        ),
        progress_condition=state_in(
            PageState.GAME_ENTRY,
            PageState.GAME_HALL,
            PageState.GAME_LOADING,
            PageState.GAME_RUNNING,
            PageState.GAME_ANNOUNCEMENT,
            PageState.GAME_MENU,
            PageState.GAME_EXIT_CONFIRM,
            PageState.GAME_RESULT,
            PageState.REWARD_HOME,
        ),
        captcha_condition=captcha_condition(keys),
        # issue #11 修订：实测「在线玩」游戏流程不发放 QQ阅读赠币（r36/r37
        # 两轮全链路证据：计数器恒为 100，+70 卡是「充值领赠币」任务）。
        # 成功语义回归任务本质：进游戏→挂机计时→自动退出→回到奖励页，
        # 流程闭环即 success。赠币计数（game_coin_baseline/after）仍由
        # adapter 捕获，但只作遥测证据，不作门禁条件。
        # 2026-09-29：退出游戏后的奖励页常因「游戏任意充值领赠币 / 去玩游戏」
        # 行被识别成 GAME_ENTRY；它就是同一个奖励页，同样算回到奖励页。
        success_condition=all_of(
            state_in(PageState.REWARD_HOME, PageState.GAME_ENTRY),
            game_flow_completed(),
        ),
        recoverable_error=(
            popup_recoverable(keys),
            wrong_page_recoverable(
                "wrong_page_game",
                (PageState.AD_PLAYING, PageState.AD_RESULT),
                "误入广告页面，返回奖励页",
            ),
        ),
        fatal_error=health_fatal_errors(keys),
        timeout=TimeoutSpec(timeout_seconds, timeout_label),
    )


def build_game_action_plan(keys: FeatureKeys = DEFAULT_FEATURE_KEYS) -> StateActionPlan:
    """游戏任务的状态 → 动作计划。"""
    return StateActionPlan(
        actions={
            # 公共起点：主页先进入奖励页，再在奖励页找游戏入口。
            PageState.HOME: Action.tap_feature(
                feature_key(keys, keys.home_ocr_reward_entry)
            ),
            # 奖励页直接点击「去玩游戏」按钮；若页面先出现「玩游戏领赠币」
            # 中间态，GameTaskAdapter 会先点游戏卡，再点按钮。
            PageState.REWARD_HOME: Action.tap_feature(
                feature_key(keys, keys.game_ocr_go_play)
            ),
            # 游戏卡点击后出现的「去玩游戏」按钮。
            PageState.GAME_ENTRY: Action.tap_feature(
                feature_key(keys, keys.game_ocr_go_play)
            ),
            # 游戏大厅：GameTaskAdapter 会先下划一次再点「在线玩」。
            PageState.GAME_HALL: Action.tap_point(360, 360),
            # 游戏中心：点击第一张游戏卡的「在线玩」按钮（坐标 fallback）。
            PageState.GAME_CENTER: Action.tap_point(100, 982),
            # 公告弹窗：优先尝试点「跳过」，OCR 未命中时由 advance 分支按返回键兜底。
            PageState.GAME_ANNOUNCEMENT: Action.tap_feature(
                feature_key(keys, keys.game_ocr_announcement_skip)
            ),
            # 登录/协议页：GameTaskAdapter 会先勾选协议再点「进入游戏」。
            PageState.GAME_LOADING: Action.tap_feature(
                feature_key(keys, keys.game_ocr_enter)
            ),
            PageState.GAME_RUNNING: Action.wait(10.0),
            PageState.GAME_MENU: Action.tap_feature(
                feature_key(keys, keys.game_ocr_exit)
            ),
            PageState.GAME_EXIT_CONFIRM: Action.tap_feature(
                feature_key(keys, keys.game_ocr_close_game)
            ),
            PageState.GAME_RESULT: Action.tap_feature(
                feature_key(keys, keys.game_ocr_exit)
            ),
            # 误入广告页面时先返回；真正的恢复由 recoverable_error 驱动。
            PageState.AD_PLAYING: Action.press_back(),
            PageState.AD_RESULT: Action.press_back(),
        },
        unknown_action=Action.reobserve(),
        bootstrap_action=Action.launch_app(keys.qq_reader_package),
    )


class GameTaskAdapter(PlannedTaskAdapter):
    """带挂机计时的游戏适配器。

    只有确认进入 ``GAME_RUNNING`` 后才开始计时；达到 ``game_duration_seconds``
    后主动执行退出动作。计时状态放在 ``TaskContext.data``，不污染契约。
    """

    #: 这些文案出现时，即使页面带「领币」也不算真正进入游戏运行态。
    _RUNNING_BLOCK_TEXTS = (
        "正在连接服务器",
        "正在进入游戏",
        "进入游戏",
        "我已详细阅读并同意",
        "用户协议",
        "同意",
        "拒绝",
        "点击选服",
        "踏入仙途",
        "开始游戏",
        "精选大作",
        "今日必玩推荐",
        "新游",
        "活动",
        "排行",
        "分类",
        "去玩游戏",
    )

    #: 计时开始后，只有这些「确实回到了加载/登录/协议页」的强信号才会暂停
    #: 计时并处理加载页。「活动」「新游」「同意」等泛词在游戏 HUD 按钮和
    #: 聊天滚动里随处可见，2026-09-23 实测它们间歇命中导致计时器被反复清零，
    #: 挂机 35 分钟仍未满 25 分钟而超时。
    _RUNNING_STRONG_LOADING_TEXTS = (
        "正在连接服务器",
        "正在进入游戏",
        "我已详细阅读并同意",
        "点击选服",
        "踏入仙途",
        "开始游戏",
    )

    def __init__(
        self,
        *,
        game_duration_seconds: float,
        exit_action: Action,
        device: DeviceController,
        plan: StateActionPlan,
        expected_package: str,
        popup_feature: str,
        reward_entry_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_reward_entry
        ),
        go_play_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_go_play
        ),
        reward_entry_text: str = DEFAULT_FEATURE_KEYS.game_ocr_reward_entry,
        go_play_text: str = DEFAULT_FEATURE_KEYS.game_ocr_go_play,
        enter_game_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_enter
        ),
        enter_game_alt_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_enter_alt
        ),
        exit_menu_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_exit
        ),
        close_game_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_close_game
        ),
        claim_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_claim
        ),
        online_play_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_online_play
        ),
        agree_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_agree
        ),
        login_game_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_login_game
        ),
        agreement_text: str = DEFAULT_FEATURE_KEYS.game_ocr_agreement,
        claim_text: str = DEFAULT_FEATURE_KEYS.game_ocr_claim,
        agree_text: str = DEFAULT_FEATURE_KEYS.game_ocr_agree,
        reject_text: str = DEFAULT_FEATURE_KEYS.game_ocr_reject,
        online_play_text: str = DEFAULT_FEATURE_KEYS.game_ocr_online_play,
        login_game_text: str = DEFAULT_FEATURE_KEYS.game_ocr_login_game,
        carousel_action: Optional[Action] = None,
        hall_swipe_action: Optional[Action] = None,
        game_center_online_play_action: Optional[Action] = None,
        game_center_online_play_points: Optional[Tuple[Action, ...]] = None,
        agreement_action: Optional[Action] = None,
        agreement_action_alt: Optional[Action] = None,
        privacy_agree_action: Optional[Action] = None,
        reward_game_button_action: Optional[Action] = None,
        entry_scroll_action: Optional[Action] = None,
        max_entry_scrolls: int = 6,
        max_claim_scrolls: int = 3,
        confirm_key: str = DEFAULT_FEATURE_KEYS.logical_name(
            DEFAULT_FEATURE_KEYS.game_ocr_confirm
        ),
        modal_text: str = DEFAULT_FEATURE_KEYS.game_ocr_agreement_modal,
        max_confirm_clicks: int = 3,
        #: issue #12：游戏中心列表页救援开关与「在线玩」tab 下首卡坐标。
        list_page_rescue_enabled: bool = True,
        list_page_card_points: Optional[Tuple[Action, ...]] = None,
        #: 用于关闭每日弹窗的 Maa 客户端（重新截图取 OCR 坐标）；为 None 时不处理。
        navigation_client: Optional["MaaClient"] = None,
        max_popup_taps: int = 3,
    ) -> None:
        super().__init__(
            device=device,
            plan=plan,
            expected_package=expected_package,
            popup_feature=popup_feature,
        )
        if game_duration_seconds <= 0:
            raise ValueError("game_duration_seconds 必须 > 0")
        if max_entry_scrolls < 0:
            raise ValueError("max_entry_scrolls 必须 >= 0")
        self._game_duration = game_duration_seconds
        self._exit_action = exit_action
        self._navigation_client = navigation_client
        self._max_popup_taps = max_popup_taps
        self._reward_entry_key = reward_entry_key
        self._go_play_key = go_play_key
        self._reward_entry_text = reward_entry_text
        self._go_play_text = go_play_text
        self._enter_game_key = enter_game_key
        self._enter_game_alt_key = enter_game_alt_key
        self._exit_menu_key = exit_menu_key
        self._close_game_key = close_game_key
        self._claim_key = claim_key
        self._online_play_key = online_play_key
        self._agree_key = agree_key
        self._login_game_key = login_game_key
        self._agreement_text = agreement_text
        self._claim_text = claim_text
        self._agree_text = agree_text
        self._reject_text = reject_text
        self._online_play_text = online_play_text
        self._login_game_text = login_game_text
        self._carousel_action = carousel_action or Action.tap_point(360, 360)
        # QQR-20：游戏大厅先下划一次，再识别「在线玩」。
        self._hall_swipe_action = (
            hall_swipe_action or Action.swipe(360, 420, 360, 980, 500)
        )
        default_game_center_points = (
            # issue #12：「在线玩」tab 下游戏卡行右侧「玩」按钮坐标
            # （真机 2026-09-13：行 y≈274/430/590）。旧横排
            # (98/254/408/564, 981) 点击落在页面底部无效区，已废弃。
            Action.tap_point(650, 274),
            Action.tap_point(650, 430),
            Action.tap_point(650, 590),
        )
        if game_center_online_play_points:
            self._game_center_online_play_points = tuple(
                game_center_online_play_points
            )
        elif game_center_online_play_action is not None:
            self._game_center_online_play_points = (game_center_online_play_action,)
        else:
            self._game_center_online_play_points = default_game_center_points
        # 协议勾选框在不同游戏里高度略有差异，准备两个坐标依次尝试。
        self._agreement_actions = tuple(
            action
            for action in (
                agreement_action or Action.tap_point(157, 1032),
                agreement_action_alt or Action.tap_point(152, 1066),
            )
            if action is not None
        )
        # 720x1280 real-device calibration. Generic OCR “同意” also matches the
        # dialog body and “不同意”, so this modal needs its own button target.
        self._privacy_agree_action = privacy_agree_action or Action.tap_point(494, 761)
        # 奖励页「去玩游戏」按钮的坐标 fallback（OCR 定位失败时使用）。
        self._reward_game_button_action = (
            reward_game_button_action or Action.tap_point(592, 606)
        )
        # 奖励页游戏入口可能在屏幕下方；未显式配置时使用旧 pipeline
        # GameScrollToPlay 的坐标作为查找 fallback。
        self._entry_scroll_action = (
            entry_scroll_action or Action.swipe(360, 980, 360, 420, 500)
        )
        self._max_entry_scrolls = max_entry_scrolls
        # QQR-36：退出游戏后「立即领取」可能在屏幕下方（视口外），
        # 与进游戏入口一样需要滚动查找兜底，不能只盯当前屏幕死等。
        self._claim_scroll_action = self._entry_scroll_action
        self._max_claim_scrolls = max_claim_scrolls
        # issue #13：协议模态框「确定」按钮（OCR 定位点击）与勾选闭环参数。
        self._confirm_key = confirm_key
        self._modal_text = modal_text
        self._max_confirm_clicks = max_confirm_clicks
        # issue #12：游戏中心列表页救援——OCR「在线玩」+「阅游戏」同屏时，
        # 依次尝试「在线玩」tab 下首个游戏卡行的「玩」按钮坐标（2026-09-13
        # 真机布局：行1 幻灵召唤 y≈274，行2 深入地府 y≈430，行3 王座守护者
        # y≈590；右侧 x≈650）。旧 (98/254/408/564, 981) 是「玩」字被 OCR
        # 压字前测的图标横排，点击落在页面底部无效区，已废弃。
        self._list_page_rescue_enabled = list_page_rescue_enabled
        self._list_page_card_points = tuple(
            list_page_card_points
            or (
                Action.tap_point(650, 274),
                Action.tap_point(650, 430),
                Action.tap_point(650, 590),
            )
        )

    def _announcement_dismiss_action(self, context: TaskContext) -> Action:
        """公告弹窗关闭动作：有「跳过」点跳过，否则按返回键。"""
        keys = DEFAULT_FEATURE_KEYS
        skip_text = keys.game_ocr_announcement_skip
        if self._has_text(context, skip_text):
            return Action.tap_feature(feature_key(keys, skip_text))
        return Action.press_back()

    def _declare_hold(self, step: StepResult, started: float) -> StepResult:
        """挂机计时中的一步：声明挂机截止时刻，截止前画面不变不算卡死（QQR-7）。"""
        return replace(step, hold_until=started + self._game_duration)

    def advance(self, context: TaskContext) -> StepResult:
        keys = DEFAULT_FEATURE_KEYS
        state = context.decision.state if context.decision is not None else None

        # MuMu 桌面有「游戏中心」图标，不能因此把它当成 QQ 阅读游戏列表。
        # 包名由当前设备 HOME Activity 核对；只恢复这个明确的桌面包，
        # 不打断其他外部游戏。保留已经完成的挂机/退出/待领奖标记。
        if context.observation.current_app == "com.mumu.launcher":
            launches = int(context.get("game_launcher_reentries", 0))
            if launches < 3:
                context.update_data(game_launcher_reentries=launches + 1)
                return self._execute(Action.launch_app(self._expected_package), context)
            return StepResult("QQ 阅读反复退出到桌面，等待恢复或独立超时", progress=False)

        popup_step = self._dismiss_blocking_popup(context, state)
        if popup_step is not None:
            return popup_step

        if state is PageState.HOME and self._navigation_client is not None:
            # 共用奖励页导航，根据实时 OCR 点击书架入口并验证页面变化。
            from ..reward.nav import goto_reward_page

            if goto_reward_page(
                self._navigation_client,
                sleep=lambda seconds: context.clock.sleep(seconds, context.token),
            ):
                return StepResult(
                    "已从书架进入奖励页",
                    actions=(ActionKind.TAP_POINT.value,),
                    progress=True,
                )
            return StepResult(
                "未能确认进入奖励页，等待重新观察",
                actions=(ActionKind.REOBSERVE.value,),
                progress=False,
            )

        # issue #12：真机日志中列表页被误判成 GAME_RUNNING（空转 40 分钟），
        # 但其 OCR 指纹是列表页。无论识别器给出什么状态，只要「在线玩」+
        # 「阅游戏」同屏且尚未退出游戏，一律走列表页救援。
        if (
            self._list_page_rescue_enabled
            and not context.get("game_exit_done")
            and self._has_text(context, self._online_play_text)
            and self._has_text(context, keys.game_ocr_browse_games)
        ):
            return self._advance_game_center(context)

        # 用户验收口径：进入在线游戏的公告/登录落地页后即可开始挂机。
        # 某些游戏没有可用的“跳过”，反复返回只会重新打开公告并导致永不计时。
        # A long announcement body can contain the phrase “无法进入游戏” and the
        # floating “领币” label.  The generic OCR matcher may therefore rank it as
        # GAME_LOADING before GAME_ANNOUNCEMENT.  The announcement title is a
        # stronger signal and must win before any “进入游戏” click is attempted.
        announcement_visible = self._has_any_text(
            context,
            (
                keys.game_ocr_announcement,
                keys.game_ocr_announcement_open_server,
                keys.game_ocr_announcement_players,
            ),
        )
        if state is PageState.GAME_ANNOUNCEMENT or announcement_visible:
            if context.get("game_exit_done"):
                return self._execute(Action.press_back(), context)
            started = context.get("game_started_at")
            if started is None:
                started = context.now
                context.update_data(game_started_at=started)
                return StepResult(
                    "确认游戏公告/登录落地页，开始挂机计时",
                    actions=("GAME_TIMER_START",),
                    progress=True,
                    hold_until=started + self._game_duration,
                )
            if context.now - float(started) >= self._game_duration:
                context.update_data(
                    game_exit_started=True, game_exit_done=True,
                    game_claim_pending=self._navigation_client is not None,
                )
                return self._execute(Action.press_back(), context)
            return self._declare_hold(
                self._execute(Action.wait(10.0), context), float(started)
            )

        def _claim_or_scroll(ctx: TaskContext, missing_hint: str) -> StepResult:
            """issue #11：退出游戏后先读「今日已获赠币」计数器——数值较进游戏前
            增长即视为领取成功（不再依赖页面按钮文案）；「立即领取」出现仍直接点；
            都没有时才滚动查找。绝不点「去玩游戏」，绝不做下拉刷新手势。"""
            if ctx.get("game_claim_pending"):
                return self._claim_game_row(ctx)
            baseline = ctx.get("game_coin_baseline")
            current = self._read_granted_coin(ctx)
            if baseline is not None and current is not None:
                ctx.update_data(game_coin_after=current)
                if current > int(baseline):
                    return StepResult(
                        f"今日已获赠币 {baseline} → {current}，领取成功",
                        actions=(),
                        progress=True,
                    )
            if self._has_text(ctx, self._claim_text):
                ctx.update_data(claim_scrolls=0)
                return self._execute(Action.tap_feature(self._claim_key), ctx)
            attempts = int(ctx.get("claim_scrolls", 0))
            if attempts < self._max_claim_scrolls:
                ctx.update_data(claim_scrolls=attempts + 1)
                return self._execute(self._claim_scroll_action, ctx)
            return StepResult(missing_hint, actions=(), progress=False)

        # QQR-18/20：退出流程一旦启动，后续只允许「退出/关闭/返回奖励页」，
        # 绝不能再被游戏大厅/游戏中心/登录页/运行页重新拉进游戏。
        if context.get("game_exit_done"):
            if state is PageState.GAME_MENU:
                return self._execute(Action.tap_feature(self._exit_menu_key), context)
            if state is PageState.GAME_EXIT_CONFIRM:
                return self._execute(Action.tap_feature(self._close_game_key), context)
            if state in (PageState.REWARD_HOME, PageState.GAME_ENTRY):
                return _claim_or_scroll(
                    context, "游戏已退出，奖励页暂未出现可领取按钮"
                )
            if state in (
                PageState.GAME_HALL,
                PageState.GAME_CENTER,
                PageState.GAME_LOADING,
                PageState.GAME_RUNNING,
                PageState.GAME_RESULT,
            ):
                return self._execute(Action.press_back(), context)

        # 游戏大厅：QQR-20 进入游戏后先下划一次，再识别「在线玩」点击进入游戏；
        # 退出游戏后按返回键回奖励页，不再下划/点击。
        if state is PageState.GAME_HALL:
            if context.get("game_exit_done"):
                return self._execute(Action.press_back(), context)
            if not context.get("game_hall_swiped"):
                context.update_data(game_hall_swiped=True)
                return self._execute(self._hall_swipe_action, context)
            if self._has_text(context, self._online_play_text):
                return self._tap_feature_or_point(
                    context, self._online_play_key, self._carousel_action
                )
            # 在线玩 OCR 未命中时退到旧轮播图入口（仍在游戏大厅内）。
            return self._execute(self._carousel_action, context)

        # 游戏中心：OCR 识别到「在线玩」后，按顺序点击游戏卡按钮坐标。
        # 部分卡片是「下载游戏」详情页，点进去后恢复流程会返回 GAME_CENTER，
        # 下一次自动换下一张卡片，直到进入可玩的登录/运行页。
        # issue #12：改为「OCR 定位优先 + 坐标兜底」——旧固定横排坐标落在
        # 页面底部无效区（真机 2026-09-13 空转 40 分钟的直接推手）。
        if state is PageState.GAME_CENTER:
            return self._advance_game_center(context)

        # 登录/协议页：先勾选协议，再点「登录游戏 / 进入游戏」。
        if state is PageState.GAME_LOADING:
            return self._handle_loading_like(context)

        if state is PageState.GAME_MENU:
            return self._execute(Action.tap_feature(self._exit_menu_key), context)

        if state is PageState.GAME_EXIT_CONFIRM:
            return self._execute(Action.tap_feature(self._close_game_key), context)

        # QQR-17：奖励页可能出现两种布局：
        # 1. 直接看到「去玩游戏」按钮 → 点按钮；
        # 2. 只看到「玩游戏领赠币」游戏卡 → 先点游戏卡，进入 GAME_ENTRY 后再点按钮。
        # 两者都不在屏幕内时，先按旧 pipeline 的坐标滚动查找。
        # QQR-18：游戏退出后回到奖励页，则尝试领取游戏赠币。
        if state is PageState.REWARD_HOME:
            if context.get("game_coin_baseline") is None:
                baseline = self._read_granted_coin(context)
                if baseline is not None:
                    context.update_data(game_coin_baseline=baseline)
            if context.get("game_exit_done"):
                return _claim_or_scroll(
                    context, "游戏已退出，奖励页暂未出现可领取按钮"
                )
            if self._navigation_client is not None:
                return self._open_game_row(context)
            if self._has_text(context, self._go_play_text):
                context.update_data(game_entry_scrolls=0)
                return self._tap_feature_or_point(
                    context, self._go_play_key, self._reward_game_button_action
                )
            if self._has_text(context, self._reward_entry_text):
                # 只识别到游戏卡标题时，OCR 可能没读到右侧按钮文字；
                # 直接点击旧 pipeline 标定的按钮坐标 fallback。
                context.update_data(game_entry_scrolls=0)
                return self._execute(self._reward_game_button_action, context)
            if self._entry_scroll_action is not None:
                attempts = int(context.get("game_entry_scrolls", 0))
                if attempts < self._max_entry_scrolls:
                    context.update_data(game_entry_scrolls=attempts + 1)
                    return self._execute(self._entry_scroll_action, context)
        elif state is PageState.GAME_ENTRY:
            # 奖励页游戏卡也可能被识别成 GAME_ENTRY；游戏退出后这里必须
            # 走「领取赠币」而不是再次进入游戏。
            if context.get("game_coin_baseline") is None:
                baseline = self._read_granted_coin(context)
                if baseline is not None:
                    context.update_data(game_coin_baseline=baseline)
            if context.get("game_exit_done"):
                return _claim_or_scroll(
                    context, "游戏已退出，奖励页暂未出现可领取按钮"
                )
            if self._navigation_client is not None:
                return self._open_game_row(context)
            return self._tap_feature_or_point(
                context, self._go_play_key, self._reward_game_button_action
            )

        if state is PageState.GAME_RUNNING:
            # QQR-20：游戏加载/协议页也可能出现「领币」，必须先等真正进入
            # 游戏运行态后再开始计时，否则会提前退出。
            started = context.get("game_started_at")
            blocked = self._has_any_text(context, self._RUNNING_BLOCK_TEXTS)
            if blocked and started is not None:
                # 已确认进入游戏并开始计时：泛词（HUD「活动」按钮、聊天
                # 滚动文字）不代表回到加载页，绝不清零已累计的挂机时间。
                blocked = self._has_any_text(
                    context, self._RUNNING_STRONG_LOADING_TEXTS
                )
            if blocked:
                # issue #12：兜底——列表页指纹出现时，即使仍在阻塞词名单
                # （旧的兜底分支只空转），也必须推进列表页救援。
                if (
                    self._list_page_rescue_enabled
                    and not context.get("game_exit_done")
                    and self._has_text(context, keys.game_ocr_browse_games)
                ):
                    return self._advance_game_center(context)
                if started is None:
                    return self._handle_loading_like(
                        context, note="游戏仍在加载/协议页，暂不计时"
                    )
                # 计时已开始后确实出现加载/协议页：处理页面但保留计时起点。
                return self._handle_loading_like(
                    context, note="游戏重新出现加载/协议页，保留已累计挂机时间"
                )
            if started is None:
                started = context.now
                context.update_data(game_started_at=started)
                return StepResult(
                    "确认游戏运行，开始挂机计时",
                    actions=("GAME_TIMER_START",),
                    progress=True,
                    hold_until=started + self._game_duration,
                )
            if context.now - float(started) >= self._game_duration:
                if not context.get("game_exit_started"):
                    # QQR-18：点击右侧「领币」悬浮窗（OCR 定位后取右下角热点）。
                    context.update_data(
                        game_exit_started=True,
                        game_exit_done=True,
                        game_claim_pending=self._navigation_client is not None,
                    )
                    return self._execute(self._exit_action, context)
                return StepResult(
                    "已点击领币，等待延伸菜单出现",
                    actions=(),
                    progress=False,
                )
            # 挂机中：按计划等待一轮（GAME_RUNNING → WAIT）。
            return self._declare_hold(super().advance(context), float(started))
        # 2026-09-24 实测：App 停在「我的」等其他 tab 时没有奖励入口，原计划只会
        # 反复“未定位到特征 home_ocr_reward_entry”空转到超时。先切回「书架」。
        if state is PageState.HOME and not context.get("game_exit_done"):
            has_entry = any(
                re.search(keys.home_ocr_reward_entry, text)
                for text in context.observation.ocr_texts
            )
            taps = int(context.get("game_shelf_tab_taps", 0))
            if not has_entry and taps < 3:
                context.update_data(game_shelf_tab_taps=taps + 1)
                return self._execute(Action.tap_point(89, 1263), context)
        return super().advance(context)

    def _open_game_row(self, context: TaskContext) -> StepResult:
        """只点在线时长任务的按钮；充值行有同名按钮，不能用全屏最佳匹配。"""
        from ..page.blocking_popup import find_blocking_popup
        from ..reward.nav import _CAPTCHA_MARKERS, find_row_button

        client = self._navigation_client
        assert client is not None
        shot = client.screencap()
        boxes = list(client.recognize("OCR", {}, shot).text_boxes())
        if any(marker in text for text, _ in boxes for marker in _CAPTCHA_MARKERS):
            return StepResult("入口复查发现验证码，重新观测交给验证码守卫", progress=False)
        if not boxes or find_blocking_popup(boxes) is not None:
            return StepResult("入口被遮挡或尚未加载，重新确认页面", progress=False)
        claim_button = find_row_button(
            client, (self._reward_entry_text,), (self._claim_text,), boxes=boxes
        )
        if claim_button is not None:
            _, (x, y, w, h) = claim_button
            ok = client.click(x + w // 2, y + h // 2)
            context.update_data(
                game_exit_done=True,
                game_claim_pending=True,
                game_claim_taps=int(context.get("game_claim_taps", 0)) + 1,
                game_entry_scrolls=0,
                game_entry_missing_checks=0,
            )
            return StepResult(
                f"玩游戏领赠币行已可领取，直接点击「{self._claim_text}」({x + w // 2}, {y + h // 2})",
                actions=(ActionKind.TAP_POINT.value,), progress=ok,
            )
        button = find_row_button(
            client, (self._reward_entry_text,), (self._go_play_text,), boxes=boxes
        )
        if button is not None:
            _, (x, y, w, h) = button
            ok = client.click(x + w // 2, y + h // 2)
            context.update_data(game_entry_scrolls=0, game_entry_missing_checks=0)
            return StepResult(
                "点击玩游戏领赠币任务行，等待下一帧确认游戏入口",
                actions=(ActionKind.TAP_POINT.value,), progress=ok,
            )
        has_target_row = any(self._reward_entry_text in text for text, _ in boxes)
        if has_target_row:
            context.update_data(game_entry_missing_checks=0)
        # 只有确认仍在奖励页时才滚动；没有目标行就不点任何同名按钮。
        reward_visible = any(
            marker in text for text, _ in boxes
            for marker in ("今日已获赠币", "玩游戏领赠币", "获奖记录", "看小视频领好礼")
        )
        attempts = int(context.get("game_entry_scrolls", 0))
        if reward_visible and attempts < self._max_entry_scrolls:
            context.update_data(game_entry_scrolls=attempts + 1)
            return self._execute(self._entry_scroll_action, context)
        if attempts >= self._max_entry_scrolls and not has_target_row:
            at_bottom = any(
                marker in text for text, _ in boxes
                for marker in ("抽奖回馈", "回到顶部", "游戏任意充值")
            )
            if at_bottom:
                missing_checks = int(context.get("game_entry_missing_checks", 0)) + 1
                if missing_checks >= 2:
                    context.update_data(
                        game_entry_missing_checks=missing_checks,
                        game_entry_missing=True,
                    )
                    return StepResult(
                        "奖励页已滑到底部仍未找到「玩游戏领赠币」在线时长任务行，停止空转",
                        actions=(),
                        progress=False,
                    )
                context.update_data(game_entry_missing_checks=missing_checks)
                return StepResult(
                    "奖励页底部未见「玩游戏领赠币」，复查确认是否缺失",
                    actions=(),
                    progress=False,
                )
        return StepResult("未确认在线时长任务的按钮，重新识别或恢复", progress=False)

    def _claim_game_row(self, context: TaskContext) -> StepResult:
        """点「玩游戏领赠币」那一行的「立即领取」，直到该行不再显示它。

        2026-09-29 实机 run daily_20260929_111500_9cb3bb10：退出游戏后游戏行显示
        「立即领取 / 每日在线游戏20分钟即可领取」，旧逻辑看到「今日已获赠币」
        50 → 70（其他任务的币）就判领取成功，没点按钮。每次只点一下，下一步
        重新截图确认；最多点 ``max_popup_taps`` 次，之后不再阻塞成功判定。

        2026-12-28 实机 run daily_20261228_131538_b84454bb：退出游戏回到福利页顶部
        时，页面滚动位置重置到顶部（视口内无「玩游戏领赠币」），旧逻辑直接用当前
        首屏调 find_row_button 返回 None 就把 game_claim_pending 置 False 假绿收场，
        漏领 20 赠币。必须先确认「玩游戏领赠币」在视口内；不在视口内时先向下滑动
        查找，滑到底部或达上限仍不见该行才结束领取。
        """
        from ..reward.nav import _CAPTCHA_MARKERS, _ocr, find_row_button

        assert self._navigation_client is not None
        boxes = _ocr(self._navigation_client)
        if any(marker in text for text, _ in boxes for marker in _CAPTCHA_MARKERS):
            return StepResult("领奖复查发现验证码，重新观测交给验证码守卫", progress=False)
        row_visible = any(self._reward_entry_text in text for text, _ in boxes)
        button = (
            find_row_button(
                self._navigation_client,
                (self._reward_entry_text,),
                (self._claim_text,),
                boxes=boxes,
            )
            if row_visible
            else None
        )
        taps = int(context.get("game_claim_taps", 0))
        if button is not None and taps < self._max_popup_taps:
            _, (x, y, width, height) = button
            self._navigation_client.click(x + width // 2, y + height // 2)
            context.update_data(game_claim_taps=taps + 1, game_claim_scrolls=0)
            return StepResult(
                f"点击游戏行「{self._claim_text}」({x + width // 2}, {y + height // 2})",
                actions=(ActionKind.TAP_POINT.value,),
                progress=True,
            )
        if not row_visible:
            joined = " ".join(text for text, _ in boxes)
            at_bottom = any(
                marker in joined for marker in ("抽奖回馈", "回到顶部", "游戏任意充值")
            )
            attempts = int(context.get("game_claim_scrolls", 0))
            max_scrolls = max(self._max_entry_scrolls, 6)
            if not at_bottom and attempts < max_scrolls:
                context.update_data(game_claim_scrolls=attempts + 1)
                return self._execute(self._claim_scroll_action, context)
            context.update_data(game_claim_pending=False)
            return StepResult(
                "奖励页已滑到底部仍未见「玩游戏领赠币」行，结束领取等待",
                progress=True,
            )
        context.update_data(game_claim_pending=False)
        if button is None:
            return StepResult("游戏行已无「立即领取」，游戏奖励已领取或无需领取", progress=True)
        return StepResult(
            f"游戏行「立即领取」点击 {taps} 次仍在，停止重复点击", progress=True
        )

    def _dismiss_blocking_popup(
        self, context: TaskContext, state: Optional[PageState]
    ) -> Optional[StepResult]:
        """书架运营海报 / 奖励页签到弹窗：先关掉，不在遮罩下点入口。

        2026-09-28 书架弹窗遮住入口，游戏在 HOME 反复点「再读7分钟领20赠币」
        空转 35 分钟超时。每次只点一下，下一步重新观测确认；同一弹窗最多点
        ``max_popup_taps`` 次，之后交回原有流程与恢复阶梯。
        """
        if self._navigation_client is None or state not in (
            PageState.HOME, PageState.REWARD_HOME, PageState.GAME_ENTRY,
        ):
            return None
        if not may_have_blocking_popup(context.observation.ocr_texts):
            context.data.pop("game_popup_taps", None)
            return None
        taps = int(context.get("game_popup_taps", 0))
        if taps >= self._max_popup_taps:
            return StepResult(
                f"遮挡入口的每日弹窗连续点击 {taps} 次仍未关闭，停止重复点击并等待恢复",
                actions=(),
                progress=False,
            )
        from ..reward.nav import dismiss_blocking_popup

        popup = dismiss_blocking_popup(self._navigation_client)
        if popup is None:
            return None
        context.update_data(game_popup_taps=taps + 1)
        label, (x, y) = popup
        return StepResult(
            f"关闭遮挡入口的每日弹窗：点「{label}」({x}, {y})",
            actions=(ActionKind.TAP_POINT.value,),
            progress=True,
        )

    def _advance_game_center(self, context: TaskContext) -> StepResult:
        """游戏中心列表页推进（issue #12：OCR 定位优先 + 坐标兜底）。

        * OCR 命中「在线玩」文案（roi (0,800,720,1280) 下半屏，避开顶部
          不可点击的分类 tab）→ 直接按 OCR 框中心点击；
        * OCR 未命中时，按顺序点击「在线玩」tab 下首个游戏卡行的「玩」
          按钮坐标（行 y≈274/430/590，右侧按钮 x≈650）；
        * 全部失败退回旧轮播图入口；``game_center_attempts`` 计数驱动
          协议模态框换卡轮换（issue #13 依赖该计数）。
        """
        attempts = int(context.get("game_center_attempts", 0))
        if self._has_text(context, self._online_play_text):
            step = self._execute(
                Action.tap_feature(self._online_play_key), context
            )
            if step.progress:
                context.update_data(game_center_attempts=attempts + 1)
                return step
        points = self._list_page_card_points or self._game_center_online_play_points
        action = points[attempts % len(points)]
        context.update_data(game_center_attempts=attempts + 1)
        return self._execute(action, context)

    def _handle_loading_like(
        self, context: TaskContext, *, note: str = "等待游戏加载/协议页"
    ) -> StepResult:
        """处理登录/协议/加载页（即使被误判成 GAME_RUNNING 也走这里）。"""
        modal_step = self._handle_agreement_modal(context)
        if modal_step is not None:
            return modal_step
        # Some games show a first-launch privacy dialog with two standalone
        # buttons, “不同意” and “同意”.  Its body also contains “进入游戏”, so
        # substring matching that phrase first clicks the paragraph forever.
        # The exact button pair is a stronger, unambiguous modal signal.
        reject_visible = self._has_exact_text(
            context, self._reject_text
        ) or self._has_exact_text(context, "不同意")
        if reject_visible and self._has_exact_text(context, self._agree_text):
            return self._execute(self._privacy_agree_action, context)
        if self._has_text(context, self._agreement_text):
            clicks = int(context.get("game_agreement_clicks", 0))
            if clicks < len(self._agreement_actions):
                context.update_data(game_agreement_clicks=clicks + 1)
                return self._execute(self._agreement_actions[clicks], context)
        if self._has_text(context, self._login_game_text):
            return self._execute(Action.tap_feature(self._login_game_key), context)
        if self._has_text(context, DEFAULT_FEATURE_KEYS.game_ocr_enter_alt):
            return self._execute(Action.tap_feature(self._enter_game_alt_key), context)
        if self._has_text(context, DEFAULT_FEATURE_KEYS.game_ocr_enter):
            return self._execute(Action.tap_feature(self._enter_game_key), context)
        if (
            self._has_text(context, self._agree_text)
            and not context.get("game_agree_clicked")
        ):
            context.update_data(game_agree_clicked=True)
            return self._execute(Action.tap_feature(self._agree_key), context)
        return StepResult(note, actions=(), progress=False)

    def _handle_agreement_modal(
        self, context: TaskContext
    ) -> Optional[StepResult]:
        """issue #13：游戏自带协议模态框（「请先同意…」+「确定」）处理闭环。

        触发信号（二选一）：
        1. OCR 读到模态框正文「请先同意」；
        2. 「确定」与「进入游戏」同屏——正常进入游戏页没有「确定」按钮，
           该组合即模态框存在的稳定信号。r40 实测正文可能被 OCR 压字
           （读成「-42」），组合信号作为正文识别失败时的兜底。

        OCR 命中后按逻辑特征点「确定」（OCR 框中心点击）；每次 advance 都
        基于最新观测复核弹窗是否消失，未消失则重试，达 ``max_confirm_clicks``
        上限后停止一切点击（绝不点「进入游戏」），防止 693 步死循环。
        无模态框证据时返回 ``None``，调用链继续原有分支（勾选行 → 进入游戏）。
        """
        modal_text_visible = self._has_text(context, self._modal_text)
        confirm_enter_combo = self._has_text(
            context, DEFAULT_FEATURE_KEYS.game_ocr_confirm
        ) and self._has_text(context, DEFAULT_FEATURE_KEYS.game_ocr_enter)
        if not (modal_text_visible or confirm_enter_combo):
            return None
        clicks = int(context.get("game_confirm_clicks", 0))
        if clicks >= self._max_confirm_clicks:
            # issue #13 修订：r41 实测「确定」点满 3 次弹窗仍复现——那是游戏
            # 侧错误框（r40/41 正文 OCR 读成「-42」，实为错误码），当前卡无法
            # 进入。先 back 回游戏中心换下一张卡（GAME_CENTER 分支按序轮换，
            # 游戏区会轮换，单卡故障不应阻塞整个日任务）；全部卡试尽仍被
            # 阻断才置 fatal 标志快速收场。
            attempts = int(context.get("game_center_attempts", 0))
            if attempts < len(self._game_center_online_play_points):
                context.update_data(game_confirm_clicks=0)
                return self._execute(Action.press_back(), context)
            context.update_data(game_enter_blocked=True)
            return StepResult(
                "全部游戏卡均被协议/错误模态框阻断——等待 fatal 收场",
                actions=(),
                progress=False,
            )
        context.update_data(game_confirm_clicks=clicks + 1)
        return self._execute(Action.tap_feature(self._confirm_key), context)

    def _tap_feature_or_point(
        self,
        context: TaskContext,
        feature_key: str,
        fallback: Optional[Action],
    ) -> StepResult:
        """先按 OCR/模板定位点击；定位失败时退到固定坐标 fallback。"""
        step = self._execute(Action.tap_feature(feature_key), context)
        if not step.progress and fallback is not None:
            return self._execute(fallback, context)
        return step

    @staticmethod
    def _has_text(context: TaskContext, needle: str) -> bool:
        return any(needle in text for text in context.observation.ocr_texts)

    @staticmethod
    def _has_exact_text(context: TaskContext, needle: str) -> bool:
        return any(text.strip() == needle for text in context.observation.ocr_texts)

    _COIN_PATTERN = re.compile(DEFAULT_FEATURE_KEYS.reward_ocr_granted_regex)

    @classmethod
    def _read_granted_coin(cls, context: TaskContext) -> Optional[int]:
        """从 OCR 文本提取「今日已获赠币N」的 N；未读到返回 None。"""
        for text in context.observation.ocr_texts:
            match = cls._COIN_PATTERN.search(text)
            if match:
                return int(match.group(1))
        return None

    def _has_any_text(self, context: TaskContext, needles: tuple) -> bool:
        return any(
            any(needle in text for text in context.observation.ocr_texts)
            for needle in needles
        )


def build_game_definition(
    keys: FeatureKeys,
    observer: PageObserver,
    device: DeviceController,
    recovery: RecoveryStrategy,
    recognizer: PageStateRecognizer,
    *,
    timeout_seconds: float = DEFAULT_GAME_TIMEOUT_SECONDS,
    game_duration_seconds: float = DEFAULT_GAME_DURATION_SECONDS,
    captcha_guard: Optional[CaptchaGuard] = None,
    entry_scroll_action: Optional[Action] = None,
    navigation_client: Optional["MaaClient"] = None,
) -> TaskDefinition:
    """装配游戏任务。"""
    contract = build_game_contract(keys, timeout_seconds=timeout_seconds)
    if entry_scroll_action is None:
        # 旧 pipeline GameScrollToPlay 的坐标，作为配置化之前的滚动兜底；
        # 仅用于奖励页游戏入口不在当前屏时查找，不做任何点击。
        entry_scroll_action = Action.swipe(360, 980, 360, 420, 500)
    adapter = GameTaskAdapter(
        game_duration_seconds=game_duration_seconds,
        # QQR-18：计时到点后点击右侧「领币」悬浮窗右下角热点。
        exit_action=Action.tap_point(695, 302),
        device=device,
        plan=build_game_action_plan(keys),
        expected_package=keys.qq_reader_package,
        popup_feature=feature_key(keys, keys.popup_close),
        reward_entry_key=feature_key(keys, keys.game_ocr_reward_entry),
        go_play_key=feature_key(keys, keys.game_ocr_go_play),
        reward_entry_text=keys.game_ocr_reward_entry,
        go_play_text=keys.game_ocr_go_play,
        enter_game_key=feature_key(keys, keys.game_ocr_enter),
        enter_game_alt_key=feature_key(keys, keys.game_ocr_enter_alt),
        exit_menu_key=feature_key(keys, keys.game_ocr_exit),
        close_game_key=feature_key(keys, keys.game_ocr_close_game),
        claim_key=feature_key(keys, keys.game_ocr_claim),
        online_play_key=feature_key(keys, keys.game_ocr_online_play),
        agree_key=feature_key(keys, keys.game_ocr_agree),
        login_game_key=feature_key(keys, keys.game_ocr_login_game),
        confirm_key=feature_key(keys, keys.game_ocr_confirm),
        agreement_text=keys.game_ocr_agreement,
        claim_text=keys.game_ocr_claim,
        agree_text=keys.game_ocr_agree,
        online_play_text=keys.game_ocr_online_play,
        login_game_text=keys.game_ocr_login_game,
        carousel_action=Action.tap_point(360, 360),
        hall_swipe_action=Action.swipe(360, 420, 360, 980, 500),
        game_center_online_play_points=(
            # issue #12：「在线玩」tab 下游戏卡行右侧「玩」按钮坐标
            # （真机 2026-09-13：行 y≈274/430/590）。
            Action.tap_point(650, 274),
            Action.tap_point(650, 430),
            Action.tap_point(650, 590),
        ),
        agreement_action=Action.tap_point(157, 1032),
        agreement_action_alt=Action.tap_point(152, 1066),
        entry_scroll_action=entry_scroll_action,
        navigation_client=navigation_client,
    )
    if captcha_guard is None:
        captcha_guard = build_default_captcha_guard(
            observer=observer,
            device=device,
            recognizer=recognizer,
            captcha_condition=contract.captcha_condition,
        )
    return TaskDefinition(
        contract=contract,
        observer=observer,
        adapter=adapter,
        recovery=recovery,
        captcha_guard=captcha_guard,
        state_recognizer=recognizer,
    )
