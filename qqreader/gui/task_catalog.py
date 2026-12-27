"""任务目录、分级设置与串行计划（纯逻辑，不依赖 Tkinter）。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


@dataclass(frozen=True)
class TaskSettingField:
    """一个任务参数的 UI 描述。"""

    key: str
    label: str
    kind: str = "float"  # float / int / bool / text / file
    default: Any = 0
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    step: float = 1
    unit: str = ""
    help: str = ""

    def normalize(self, raw: Any) -> Any:
        if self.kind == "bool":
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str):
                return raw.strip().lower() in {"1", "true", "yes", "on"}
            return bool(raw)
        if self.kind in ("text", "file"):
            return "" if raw is None else str(raw).strip()
        if self.kind == "int":
            value = int(float(raw))
        else:
            value = float(raw)
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"{self.label} 不能小于 {self.minimum:g}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"{self.label} 不能大于 {self.maximum:g}")
        return value


@dataclass(frozen=True)
class TaskSpec:
    """一个可执行任务的分级描述。"""

    key: str
    name: str
    group: str
    description: str
    legacy_name: str = ""
    entry: str = ""
    implemented: bool = True
    default_enabled: bool = False
    fields: Tuple[TaskSettingField, ...] = ()

    @property
    def display_name(self) -> str:
        base = self.legacy_name or self.name
        if not self.implemented:
            return f"{base}（旧流程）"
        return base

    def field(self, key: str) -> TaskSettingField:
        for item in self.fields:
            if item.key == key:
                return item
        raise KeyError(key)


@dataclass
class TaskSettings:
    """单个任务的启用状态与参数值。"""

    enabled: bool
    values: Dict[str, Any] = field(default_factory=dict)

    def value(self, spec: TaskSpec, key: str, default: Any = None) -> Any:
        if key in self.values:
            return self.values[key]
        try:
            return spec.field(key).default
        except KeyError:
            return default

    def normalized(self, spec: TaskSpec) -> "TaskSettings":
        values: Dict[str, Any] = {}
        for item in spec.fields:
            values[item.key] = item.normalize(
                self.values.get(item.key, item.default)
            )
        return TaskSettings(enabled=bool(self.enabled), values=values)

    def to_dict(self) -> Dict[str, Any]:
        return {"enabled": bool(self.enabled), "values": dict(self.values)}

    @classmethod
    def from_dict(
        cls, spec: TaskSpec, raw: Optional[Mapping[str, Any]]
    ) -> "TaskSettings":
        data = dict(raw or {})
        values = dict(data.get("values") or {})
        return cls(
            enabled=bool(data.get("enabled", spec.default_enabled)),
            values=values,
        )


@dataclass(frozen=True)
class TaskRunPlan:
    spec: TaskSpec
    settings: TaskSettings
    repeat_index: int = 1
    repeat_total: int = 1


def _count_field(default: int = 1, maximum: int = 99) -> TaskSettingField:
    return TaskSettingField(
        key="count",
        label="重复次数",
        kind="int",
        default=default,
        minimum=1,
        maximum=maximum,
        step=1,
    )


def _minutes_field(default: float = 1) -> TaskSettingField:
    return TaskSettingField(
        key="minutes",
        label="每次分钟",
        kind="float",
        default=default,
        minimum=0.1,
        maximum=240.0,
        step=1.0,
        unit="分钟",
    )


def _timeout_field(default: float = 30) -> TaskSettingField:
    return TaskSettingField(
        key="timeout_minutes",
        label="任务超时",
        kind="float",
        default=default,
        minimum=0.1,
        maximum=240.0,
        step=1.0,
        unit="分钟",
    )


def _book_title_field(default: str, label: str, help_text: str) -> TaskSettingField:
    return TaskSettingField(
        key="book_title",
        label=label,
        kind="text",
        default=default,
        help=help_text,
    )


#: 书目选择参数：动态规划重建任务设置时要保留用户选好的书（见 carry_over_selection）。
SELECTION_FIELD_KEYS = ("book_title", "cover_image", "first_book_fallback")


def _max_steps_field(default: int = 2000) -> TaskSettingField:
    return TaskSettingField(
        key="max_steps",
        label="最大步数",
        kind="int",
        default=default,
        minimum=1,
        maximum=20000,
        step=100,
    )


DEFAULT_TASK_CATALOG: Tuple[TaskSpec, ...] = (
    TaskSpec(
        key="LaunchQQReader",
        name="启动 QQ 阅读",
        group="启动与检查",
        legacy_name="00 启动 QQ 阅读并关闭开屏弹窗",
        entry="LaunchQQReader",
        description="启动 QQ 阅读并处理已知开屏弹窗。",
        default_enabled=False,
        fields=(),
    ),
    TaskSpec(
        key="SmokeTest",
        name="页面识别检查",
        group="启动与检查",
        legacy_name="00 页面识别检查",
        entry="SmokeTest",
        description="连接 MAA、截图并输出当前页面状态/OCR，用于检查识别链路。",
        default_enabled=False,
        fields=(),
    ),
    TaskSpec(
        key="DailyReadingFlow",
        name="每日自动阅读",
        group="阅读任务",
        legacy_name="01 每日自动阅读（默认2次×35分钟）",
        entry="DailyReadingFlow",
        default_enabled=True,
        description="在书架上按「小说书名」找书并自动阅读；每次结束后自动检查并领取阅读奖励。",
        fields=(
            _count_field(2),
            _minutes_field(35),
            _timeout_field(43),
            _book_title_field(
                "宇智波",
                "小说书名",
                "书架上可见的书名关键词，多个用 / 分隔；书必须已在书架上，找不到时不读别的书",
            ),
        ),
    ),
    TaskSpec(
        key="DailyAudiobookFlow",
        name="每日听书",
        group="听书任务",
        legacy_name="02 每日听书（默认35分钟，结束后暂停）",
        entry="DailyAudiobookFlow",
        default_enabled=True,
        description="按「听书书名」或「听书封面」在书架上找书并播放；结束后关闭听书悬浮框并领取20赠币。",
        fields=(
            _count_field(1),
            _minutes_field(35),
            _timeout_field(42),
            _book_title_field(
                "全职法师",
                "听书书名",
                "书架上可见的书名；书必须已在书架上",
            ),
            TaskSettingField(
                key="cover_image",
                label="听书封面",
                kind="file",
                default="",
                help="可选：书名识别不到时按封面找；封面须是书架画面里的原尺寸截图，建议用「截取…」框选",
            ),
            TaskSettingField(
                key="first_book_fallback",
                label="找不到时换书",
                kind="bool",
                default=True,
                help="勾选：找不到指定书就打开书架第一本（旧行为）；不勾选：找不到就失败，不会听错书",
            ),
        ),
    ),
    TaskSpec(
        key="DailyGameFlow",
        name="每日游戏",
        group="游戏任务",
        legacy_name="03 每日游戏（默认25分钟）",
        entry="DailyGameFlow",
        default_enabled=True,
        description=(
            "奖励页 → 去玩游戏 → 游戏大厅下划 → 在线玩 → 游戏中心 → "
            "登录/协议 → 领币计时 → 退出 → 返回奖励页"
        ),
        fields=(
            _count_field(1),
            TaskSettingField(
                key="duration_minutes",
                label="挂机分钟",
                kind="float",
                default=25.0,
                minimum=0.02,
                maximum=180.0,
                step=1.0,
                unit="分钟",
            ),
            _timeout_field(36),
        ),
    ),
    TaskSpec(
        key="DailyAdFlow",
        name="每日广告完整流程",
        group="奖励任务",
        legacy_name="04 每日广告完整流程（自动至12/12）",
        entry="DailyAdFlow",
        default_enabled=True,
        description="奖励页视频广告：主页 → 奖励页 → 观看广告 → 返回奖励页 → 判断次数/验证码。",
        fields=(_count_field(1, maximum=1), _timeout_field(30)),
    ),
    TaskSpec(
        key="DailyExternalAppFlow",
        name="外部应用每日流程",
        group="外部应用",
        legacy_name="05 外部应用每日流程（大众点评+百度地图）",
        entry="DailyExternalAppFlow",
        default_enabled=True,
        description="仅打开大众点评（2026-11-08起不再打开百度地图），逐行核对任务完成状态。",
        fields=(_count_field(1, maximum=1), _timeout_field(5)),
    ),
    TaskSpec(
        key="DailyLevelAdFlow",
        name="等级页广告每日流程",
        group="等级广告",
        legacy_name="06 等级页广告每日流程（赠币+积分）",
        entry="DailyLevelAdFlow",
        default_enabled=True,
        description="我的→等级：各完成一次赠币广告和+5积分广告。",
        fields=(_count_field(1, maximum=1), _timeout_field(15)),
    ),
    TaskSpec(
        key="SundayLotteryFlow",
        name="周日固定转盘抽奖",
        group="每周任务",
        legacy_name="07 周日固定转盘抽奖（签满7天×2+听书满5天×1）",
        entry="SundayLotteryFlow",
        default_enabled=True,
        description="仅在周日业务日运行：底部抽奖回馈区完成每周5天听书（×1）与本周签满7天（×2），严禁触碰本月签满10天与连续签到180天。",
        fields=(
            _count_field(1, maximum=1),
            _timeout_field(5),
            TaskSettingField(
                key="force_any_day",
                label="非周日也执行",
                kind="bool",
                default=False,
                help="默认关闭（周一至周六自动跳过）；勾选后用于探测或手动核验。",
            ),
        ),
    ),
    TaskSpec(
        key="WeeklyReadingFlow",
        name="每周阅读600分钟",
        group="每周任务",
        legacy_name="08 每周阅读600分钟（智能补读+领100赠币）",
        entry="WeeklyReadingFlow",
        default_enabled=True,
        description="读取福利页每周阅读600分钟剩余时长，按本周剩余天数智能分摊补读并复核进展或领取+100赠币。",
        fields=(
            _count_field(1, maximum=1),
            TaskSettingField(
                key="max_daily_minutes",
                label="单日补读上限",
                kind="float",
                default=75.0,
                minimum=1.0,
                maximum=240.0,
                step=5.0,
                unit="分钟",
                help="避免单日耗时过长撞到外层硬超时。",
            ),
            _timeout_field(90),
            _book_title_field(
                "宇智波",
                "小说书名",
                "书架上可见的书名关键词，多个用 / 分隔；默认与每日阅读一致。",
            ),
        ),
    ),
    TaskSpec(
        key="ClaimOneReward",
        name="重新检查阅读奖励",
        group="奖励领取",
        legacy_name="07 重新检查阅读奖励",
        entry="ClaimOneReward",
        default_enabled=False,
        description="通常无需勾选；阅读任务已自动领取，仅用于失败后重试。",
        fields=(_count_field(1, maximum=1), _timeout_field(4)),
    ),
    TaskSpec(
        key="ClaimAudiobookReward",
        name="领取听书奖励",
        group="奖励领取",
        entry="ClaimAudiobookReward",
        description="关闭听书悬浮框，只领取已达标的听书奖励。",
        fields=(_count_field(1, maximum=1), _timeout_field(4)),
    ),
)

FORMAL_PRESET_KEYS = frozenset(
    {
        "DailyReadingFlow",
        "DailyAudiobookFlow",
        "DailyGameFlow",
        "DailyAdFlow",
        "DailyLevelAdFlow",
        "DailyExternalAppFlow",
        "SundayLotteryFlow",
        "WeeklyReadingFlow",
    }
)
TRIAL_PRESET_KEYS = frozenset(
    {"DailyReadingFlow", "DailyAudiobookFlow", "DailyGameFlow"}
)
#: 1 分钟冒烟试跑的单任务超时（分钟），避免试跑失败时沿用正式任务 30–43 分钟超时空跑。
TRIAL_TIMEOUT_MINUTES = 6


def default_timeout_minutes(
    task_key: str,
    default: float = 30.0,
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> float:
    """按任务目录返回该任务的默认超时（分钟）。"""
    for spec in catalog:
        if spec.key == task_key:
            try:
                return float(spec.field("timeout_minutes").default)
            except KeyError:
                return float(default)
    return float(default)


def apply_daily_preset(
    settings: Dict[str, TaskSettings],
    *,
    formal: bool,
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> None:
    """选择一套可直接运行的任务，并同步恢复对应默认时长。"""
    enabled_keys = FORMAL_PRESET_KEYS if formal else TRIAL_PRESET_KEYS
    for spec in catalog:
        task_settings = settings[spec.key]
        task_settings.enabled = spec.key in enabled_keys
        for item in spec.fields:
            if item.key == "count":
                task_settings.values[item.key] = item.default if formal else 1
            elif item.key in {"minutes", "duration_minutes"}:
                task_settings.values[item.key] = item.default if formal else 1
            elif item.key == "timeout_minutes":
                task_settings.values[item.key] = (
                    item.default if formal else TRIAL_TIMEOUT_MINUTES
                )


def apply_weekly_reading_preset(
    settings: Dict[str, TaskSettings],
    *,
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> None:
    """只启用自动阅读，并设置为 10 次、每次 35 分钟。"""
    for spec in catalog:
        task_settings = settings[spec.key]
        task_settings.enabled = spec.key == "DailyReadingFlow"
    reading = settings["DailyReadingFlow"]
    reading.values["count"] = 10
    reading.values["minutes"] = 35


def carry_over_selection(
    target: Dict[str, TaskSettings],
    previous: Mapping[str, TaskSettings],
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> None:
    """把 ``previous`` 里的书目选择（书名、封面等）拷到 ``target``。"""
    for spec in catalog:
        old = previous.get(spec.key)
        new = target.get(spec.key)
        if old is None or new is None:
            continue
        for item in spec.fields:
            if item.key in SELECTION_FIELD_KEYS and item.key in old.values:
                new.values[item.key] = old.values[item.key]


def default_settings(
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> Dict[str, TaskSettings]:
    return {
        spec.key: TaskSettings(
            enabled=spec.default_enabled,
            values={item.key: item.default for item in spec.fields},
        )
        for spec in catalog
    }


def ordered_catalog(
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
    order: Optional[Sequence[str]] = None,
) -> List[TaskSpec]:
    """按保存的顺序返回任务；未保存的任务追加在目录顺序后面。"""
    if not order:
        return list(catalog)
    by_key = {spec.key: spec for spec in catalog}
    result: List[TaskSpec] = []
    seen = set()
    for key in order:
        spec = by_key.get(key)
        if spec is not None and key not in seen:
            result.append(spec)
            seen.add(key)
    for spec in catalog:
        if spec.key not in seen:
            result.append(spec)
    return result


def load_task_settings(
    path: Path,
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> Dict[str, TaskSettings]:
    defaults = default_settings(catalog)
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaults
    tasks = raw.get("tasks") if isinstance(raw, dict) else None
    if not isinstance(tasks, dict):
        return defaults
    for spec in catalog:
        data = tasks.get(spec.key)
        if isinstance(data, dict):
            defaults[spec.key] = TaskSettings.from_dict(spec, data)
    return defaults


def load_task_order(
    path: Path,
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> List[TaskSpec]:
    if not path.is_file():
        return list(catalog)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return list(catalog)
    order = raw.get("order") if isinstance(raw, dict) else None
    if not isinstance(order, list):
        return list(catalog)
    return ordered_catalog(catalog, [str(item) for item in order])


def save_task_settings(
    path: Path,
    settings: Mapping[str, TaskSettings],
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
    *,
    order: Optional[Sequence[str]] = None,
) -> None:
    payload: Dict[str, Any] = {
        "tasks": {
            spec.key: settings.get(
                spec.key, TaskSettings(enabled=spec.default_enabled)
            ).to_dict()
            for spec in catalog
        }
    }
    if order is not None:
        payload["order"] = [str(item) for item in order]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_serial_plan(
    settings: Mapping[str, TaskSettings],
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
    *,
    order: Optional[Sequence[str]] = None,
) -> List[TaskRunPlan]:
    """按顺序展开已启用任务；`count` 次任务展开为多个串行步骤。"""
    plan: List[TaskRunPlan] = []
    for spec in ordered_catalog(catalog, order):
        item = settings.get(spec.key)
        if item is None or not item.enabled:
            continue
        normalized = item.normalized(spec)
        count = int(normalized.value(spec, "count", 1) or 1)
        count = max(1, count)
        for index in range(count):
            plan.append(
                TaskRunPlan(
                    spec=spec,
                    settings=normalized,
                    repeat_index=index + 1,
                    repeat_total=count,
                )
            )
    return plan


def describe_catalog(
    catalog: Sequence[TaskSpec] = DEFAULT_TASK_CATALOG,
) -> str:
    lines: List[str] = []
    groups: Dict[str, List[TaskSpec]] = {}
    for spec in catalog:
        groups.setdefault(spec.group, []).append(spec)
    for group, specs in groups.items():
        lines.append(f"[{group}]")
        for spec in specs:
            suffix = "" if spec.implemented else "（旧流程）"
            lines.append(f"  - {spec.display_name}{suffix} ({spec.key})")
    return "\n".join(lines)
