"""默认任务装配。

把「广告 / 游戏」两个任务注册到同一个 :class:`TaskRegistry`；调度核心按
配置键取用，不需要认识任何任务名。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from ..captcha.guard import CaptchaGuard, ManualCaptchaGuard
from ..captcha.factory import build_default_captcha_guard
from ..config import AppConfig
from ..page.feature_keys import DEFAULT_FEATURE_KEYS, FeatureKeys
from ..page.profiles import build_default_state_definitions
from ..page.recognizer import PageStateRecognizer
from ..recovery.policy import EscalationPolicy
from ..runner.registry import TaskRegistry
from ..runtime.device import DeviceController
from ..runtime.observer import PageObserver
from .ad import (
    AD_TASK_NAME,
    DEFAULT_AD_TIMEOUT_SECONDS,
    build_ad_contract,
    build_ad_definition,
)
from .game import (
    DEFAULT_GAME_DURATION_SECONDS,
    DEFAULT_GAME_TIMEOUT_SECONDS,
    GAME_TASK_NAME,
    build_game_definition,
)

if TYPE_CHECKING:  # pragma: no cover
    from ..maa.client import MaaClient


def build_default_registry(
    observer: PageObserver,
    device: DeviceController,
    *,
    keys: FeatureKeys = DEFAULT_FEATURE_KEYS,
    captcha_guard: Optional[CaptchaGuard] = None,
    ad_timeout_seconds: float = DEFAULT_AD_TIMEOUT_SECONDS,
    game_timeout_seconds: float = DEFAULT_GAME_TIMEOUT_SECONDS,
    game_duration_seconds: float = DEFAULT_GAME_DURATION_SECONDS,
    config: Optional[AppConfig] = None,
    navigation_client: Optional["MaaClient"] = None,
) -> TaskRegistry:
    """装配默认任务集合（广告 + 游戏）。

    传入 :class:`AppConfig` 时，用配置里的 ``enabled`` / ``timeout_seconds``
    覆盖默认值；未配置的任务沿用调用参数。非 manual 配置接入现有滑块
    求解与复核守卫；显式注入的守卫优先。
    """
    ad_enabled, ad_timeout = True, ad_timeout_seconds
    game_enabled, game_timeout = True, game_timeout_seconds
    recognizer = PageStateRecognizer(build_default_state_definitions(keys))
    recovery = EscalationPolicy()
    if config is not None:
        ad_task = config.tasks.get(AD_TASK_NAME)
        if ad_task is not None:
            ad_enabled = ad_task.enabled
            if ad_task.timeout_seconds is not None:
                ad_timeout = ad_task.timeout_seconds
        game_task = config.tasks.get(GAME_TASK_NAME)
        if game_task is not None:
            game_enabled = game_task.enabled
            if game_task.timeout_seconds is not None:
                game_timeout = game_task.timeout_seconds
        if config.captcha.solver != "manual" and captcha_guard is None:
            captcha_guard = build_default_captcha_guard(
                observer=observer,
                device=device,
                recognizer=recognizer,
                captcha_condition=build_ad_contract(keys, timeout_seconds=ad_timeout).captcha_condition,
                max_attempts=config.captcha.max_attempts,
            )
        if config.captcha.solver == "manual" and captcha_guard is None:
            # 把配置语义落实到任务定义；否则 ad/game 的独立构造器会采用
            # 默认滑块求解器，导致 manual 配置仍自动点击验证码。
            captcha_guard = ManualCaptchaGuard()

    registry = TaskRegistry()
    if ad_enabled:
        registry.register(
            build_ad_definition(
                keys,
                observer,
                device,
                recovery,
                recognizer,
                timeout_seconds=ad_timeout,
                captcha_guard=captcha_guard,
                navigation_client=navigation_client,
            )
        )
    if game_enabled:
        registry.register(
            build_game_definition(
                keys,
                observer,
                device,
                recovery,
                recognizer,
                timeout_seconds=game_timeout,
                game_duration_seconds=game_duration_seconds,
                captcha_guard=captcha_guard,
            )
        )
    return registry


__all__ = [
    "AD_TASK_NAME",
    "GAME_TASK_NAME",
    "build_default_registry",
]
