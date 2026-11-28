<div align="center">

# QQReader (MaaQQReader)

**QQ 阅读每日任务自动化 · Windows 本地运行**

自动完成每日阅读、听书、游戏挂机、奖励页 12/12 广告（含滑块自动求解）、等级页赠币/积分广告与外部应用任务——内置桌面 GUI、多模拟器自动发现与 AI 一键上手提示词。

![Platform](https://img.shields.io/badge/platform-Windows-0078D6)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![Framework](https://img.shields.io/badge/based%20on-MaaFramework-orange)
![AI Prompts](https://img.shields.io/badge/AI%20Quickstart-PROMPTS.md-7C3AED)

[快速开始](#快速开始) · [🤖 AI 快速上手提示词](PROMPTS.md) · [可移植性说明](docs/portability.md) · [使用指南](docs/usage.md) · [任务说明](docs/tasks.md) · [更新日志](CHANGELOG.md)

</div>

---

## 🤖 AI 一键快速上手（推荐）

如果你正在使用 **Claude Code / Codex / Cursor / Antigravity / Trae** 等 AI 助手，克隆仓库或解压 [GitHub Releases](https://github.com/sdxdsadx/MaaQQReader/releases) 中的 Windows 整合包后，**直接复制下面这段提示词发给 AI**，即可自动完成环境体检、依赖安装、模拟器发现、分辨率核验与本机配置：

```text
请帮我在当前目录配置好 MaaQQReader（QQ 阅读每日任务自动化）并完成联机体检：
1. 运行 `python scripts/setup_env.py --json` 检查 Python、tkinter、numpy/cv2、dev/ 运行时与模拟器。
2. 如缺 numpy/opencv，运行 `python scripts/setup_env.py --create-venv --install-deps --mirror`。
3. 运行 `python scripts/setup_env.py --init-config` 自动探测本机模拟器并生成 configs/qqreader.local.json。
4. 确认模拟器分辨率为竖屏 720x1280 / 240 DPI 后，运行 `python scripts/setup_env.py --doctor` 验证连接与 OCR。
5. 汇报结果及剩余需要我手动完成的步骤（例如在模拟器内登录 QQ 阅读）。
```

更多场景提示词（书目配置与 1 分钟试跑、每日定时无人值守、故障一键诊断、二次开发适配）见 **[`PROMPTS.md`](PROMPTS.md)** 与 [`prompts/`](prompts/)；支持 Skill 的 AI 工具会自动加载 [`.claude/skills/qqreader-quickstart/SKILL.md`](.claude/skills/qqreader-quickstart/SKILL.md)。

---

## 它能做什么

| 任务 | 内容与现状 |
| --- | --- |
| 📖 每日阅读 (`DailyReadingFlow`) | 自动翻页/自动阅读看护（默认 2 × 35 分钟），白名单书目保护防读错书，结束后定向领取阅读奖励 |
| 🎧 每日听书 (`DailyAudiobookFlow`) | 挂机听书 35 分钟（支持按书名与书架封面模板选书），自动关闭悬浮框并领取赠币 |
| 🎮 每日游戏 (`DailyGameFlow`) | 奖励页 → 游戏大厅 → 在线玩 → 登录/协议 → 挂机计时（支持静止画面安全挂机）→ 退出确认 |
| 📺 奖励页广告 (`DailyAdFlow`) | 目标 12/12 礼物与赠币真实增长验收；集成 OpenCV 滑块求解（`sendevent` + `input swipe` 兜底）、关页阶梯、受控重启额度与无计时邀请页收敛 |
| ⭐ 等级页广告 (`DailyLevelAdFlow`) | 我的 → 等级：赠币 + 积分分项凭据、第三方落地页/登录墙/白屏退出、隐私政策前置识别 |
| 🧩 外部应用 (`DailyExternalAppFlow`) | 可选任务（大众点评跳转并返回） |

核心工程特性：

- **内置零依赖桌面 GUI + 多模拟器自动发现**：支持 MuMu 12（含 4.x `nx_main`）、雷电 9、BlueStacks 5、夜神、逍遥；首次双击 `启动QQReaderGUI.cmd` 自动探测安装路径与真实 ADB 端口并生成本机配置。
- **分辨率兼容检查**：连接设备时自动校验 `720×1280 / 240 DPI`（及等比 9:16 分辨率），提前拦截错位风险（详见 [`docs/portability.md`](docs/portability.md)）。
- **业务日去重与串行交接**：按北京时间 `04:00` 换日读取当日成功凭据，自动跳过已完成任务；两项之间先确认回到书架，遇到无法自动求解的验证码立即停机并保留现场。
- **防假绿与留证**：所有成功均以真实业务条件（如 12/12、赠币上涨、页面已领取标记）为准，关键日志、JSON 记录和失败截图统一写入 `runtime/`。

---

## 快速开始

### 方式 A：下载 Windows 整合包（推荐，开箱即用）

1. 前往 [GitHub Releases](https://github.com/sdxdsadx/MaaQQReader/releases) 下载最新的 `QQReader-YYYY.MM.DD-windows.zip` 并解压（支持中文和空格路径；**已内置 `dev/` MaaFramework 运行时与 OCR 模型**）。
2. 确保本机已安装 **Python 3.10+**（安装时勾选 `tcl/tk`）和安卓模拟器（推荐 **MuMu 模拟器 12**），并将模拟器分辨率设为 **竖屏 `720×1280`、`240 DPI`**，在其中安装并登录 **QQ 阅读**。
3. （推荐）安装滑块验证码与封面缩放依赖并自动生成本机配置：
   ```powershell
   python scripts/setup_env.py --create-venv --install-deps --mirror --init-config
   python scripts/setup_env.py --doctor
   ```
4. 在 QQ 阅读里把要自动阅读和听书的书**加入书架**。
5. 双击根目录的 **`启动QQReaderGUI.cmd`** 打开控制台，首次使用先点侧栏 **「选择1分钟试跑」→「直接运行已选」**；三项均成功后，日常点 **「一键执行今日任务」** 即可。

### 方式 B：Git 源码克隆

```powershell
git clone https://github.com/sdxdsadx/MaaQQReader.git
cd MaaQQReader
```

> [!NOTE]
> Git 仓库不含大体积二进制运行时 `dev/`（MaaFramework DLL 与 OCR 模型）。源码克隆后，请从最新的 [GitHub Release](https://github.com/sdxdsadx/MaaQQReader/releases) 整合包中复制 `dev/` 目录放到仓库根目录，再执行上面的 `setup_env.py` 与 `启动QQReaderGUI.cmd`。

### 命令行与无人值守

```powershell
# 环境体检（只读 / 联机）
python scripts/setup_env.py
python scripts/setup_env.py --doctor

# 单个任务
python scripts/run_task.py --config configs/qqreader.local.json --task SmokeTest
python scripts/run_task.py --config configs/qqreader.local.json --task DailyReadingFlow --minutes 35 --book-title "你的书名"

# 完整每日流水线（自动按北京时间 04:00 跳过今日已完成项）
python scripts/daily_all.py --plan-only   # 仅预览今日剩余计划
python scripts/daily_all.py               # 执行剩余任务并在结束后清理模拟器

# GUI 无人值守（适合计划任务 / 外层编排器）
$env:QQREADER_AUTOMATED = "1"
.\启动QQReaderGUI.cmd --config configs\qqreader.local.json --run-daily --exit-after-run
```

遇到 ADB 离线、端口漂移、模拟器卡死等问题，双击 **`调试QQReader.cmd`**（支持环境体检、冷启动、识别检查、单任务运行、单元测试与冷停止）。

---

## 书目选择

> [!IMPORTANT]
> 「每日自动阅读」和「每日听书」**各自只认指定的书**，书必须已在 QQ 阅读书架上。可在 GUI 选中对应任务后于右侧「任务详情」修改。

| 任务 | GUI 参数 | 说明 |
| --- | --- | --- |
| 📖 每日自动阅读 | 「小说书名」（可用 `/` 分隔多个关键词） | 回到书架用 OCR 定位书名后才打开；找不到时以退出码 `3` 失败，绝不读错书 |
| 🎧 每日听书 | 「听书书名」+ 可选「听书封面」+「找不到时换书」 | 支持按书名 OCR 与书架封面模板双定位；不勾选「找不到时换书」时找不到直接失败 |

书目参数保存在 `runtime/gui_tasks.json`（不入库）；命令行对应 `--book-title`、`--cover-image`、`--no-first-book-fallback`。

---

## 项目结构与文档

```text
MaaQQReader/
├── 启动QQReaderGUI.cmd        # 日常启动入口（自动发现模拟器 + 内置 GUI；加参数 mfa 启动 MFAAvalonia）
├── 调试QQReader.cmd           # 排障与体检菜单（GBK 编码）
├── PROMPTS.md                 # AI 快速上手提示词总览
├── prompts/                   # 分场景独立提示词（安装配置 / 首跑 / 定时 / 排障 / 开发）
├── .claude/skills/            # 内置 Agent Skill（支持 Claude Code / Codex / Antigravity 等）
├── qqreader/                  # 核心包（页面状态机、任务契约、恢复阶梯、验证码守卫、GUI、多模拟器适配）
├── scripts/                   # CLI 入口（setup_env / run_task / daily_all / mvp_ad_flow / package_release 等）
├── configs/                   # 配置模板（qqreader.example.json / .yaml；本机配置 *.local.json 不入库）
├── docs/                      # 使用、配置、可移植性、架构与开发文档
└── tests/                     # 单元测试与真实 OCR 回归夹具
```

| 文档 | 内容 |
| --- | --- |
| [🤖 AI 快速上手提示词](PROMPTS.md) | 5 大场景即拷即用提示词，让 AI 帮你在 5 分钟内跑通 |
| [可移植性说明](docs/portability.md) | 多模拟器支持表、720×1280/240 DPI 规则、换机迁移步骤 |
| [使用指南](docs/usage.md) | 启动/调试脚本、GUI 界面与按钮、执行语义、快捷键、命令行参数 |
| [配置说明](docs/configuration.md) | `configs/qqreader.local.json` 字段与环境变量覆盖说明 |
| [任务与运行机制](docs/tasks.md) | 全部任务及默认参数、ADB 预检、广告与滑块验证码机制 |
| [架构与设计约束](docs/architecture.md) | 目录结构、页面状态机、任务契约、恢复阶梯 |
| [开发、测试与构建](docs/development.md) | pytest、打包 Release / exe、参与开发规则 |
| [更新日志](CHANGELOG.md) | 每次改动的原因、修改与验证记录 |

---

## 参与开发与打包发布

- 开工前请先阅读 [`AGENTS.md`](AGENTS.md) 与 [`CHANGELOG.md`](CHANGELOG.md) 最上方 3 条。
- 打包完整 Windows Release 整合包（含 `dev/` 运行时、源码、提示词与 SHA-256 校验，自动拦截个人配置与运行日志）：
  ```powershell
  python scripts/package_release.py --version 2026.11.28
  ```

## 免责声明

本项目仅供个人学习与研究自动化技术，与腾讯 / QQ 阅读官方无关。自动化操作可能违反应用的用户协议，使用风险（包括账号风险）由使用者自行承担。本工具**不会**执行充值、购买、分享、邀请、代点隐私协议或第三方授权登录等操作。

## 致谢

- [MaaFramework](https://github.com/MaaXYZ/MaaFramework) —— 图像识别与设备控制框架
