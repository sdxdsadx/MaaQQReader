# 🤖 QQReader 快速上手提示词库（AI Prompts）

> 适用工具：**Claude Code / OpenAI Codex / Cursor / Antigravity / Trae / Windsurf** 等任意支持命令行或文件读写的 AI 编程助手。
>
> 如果你是第一次接触本项目，不必手改配置文件——直接复制下面对应场景的提示词发给你的 AI 助手，它会按项目规范一步步帮你完成环境检测、模拟器配置、首次试跑与排障。
>
> 如果你的 AI 工具支持 **Agent Skill**，本项目已内置 [`.claude/skills/qqreader-quickstart/SKILL.md`](.claude/skills/qqreader-quickstart/SKILL.md)，进入本仓库即可自动加载。

## 场景导航

| 场景 | 适用时机 | 独立提示词文件 |
| --- | --- | --- |
| **1. 一键环境体检与自动配置** | 刚克隆仓库或解压 Windows 整合包 | [`prompts/01-install-and-configure.md`](prompts/01-install-and-configure.md) |
| **2. 配置书架书目 + 首次 1 分钟试跑** | 环境就绪后，准备绑定自己的小说/听书并首跑 | [`prompts/02-first-run-and-books.md`](prompts/02-first-run-and-books.md) |
| **3. 每日无人值守 / 定时运行** | 试跑通过后，配置每天自动执行与关机清理 | [`prompts/03-daily-schedule.md`](prompts/03-daily-schedule.md) |
| **4. 故障一键诊断与修复** | 遇到 ADB 断连、分辨率报错、滑块/广告 0/12 等异常 | [`prompts/04-troubleshoot.md`](prompts/04-troubleshoot.md) |
| **5. 二次开发与新页面适配** | 适配新版 QQ 阅读弹窗、新广告落地页或补回归测试 | [`prompts/05-extend-and-debug.md`](prompts/05-extend-and-debug.md) |

---

## 1. 一键环境体检与自动配置（最常用 · 复制即用）

```text
请帮我在当前目录配置好 MaaQQReader（QQ 阅读每日任务自动化）并完成联机体检。

请严格按以下步骤执行，不要跳步：
1. 先运行 `python scripts/setup_env.py --json` 检查当前 Python、tkinter、numpy/opencv、dev/ 运行时和已安装的模拟器。
2. 如果缺少 `dev/MaaFramework.dll` 或 OCR 模型，请直接告诉我需要从 GitHub Releases 下载完整 Windows 整合包并解压覆盖 `dev/`，不要自己乱造文件。
3. 如果缺少 `numpy` 或 `opencv-python-headless`（用于滑块验证码自动求解和封面缩放），请运行：
   `python scripts/setup_env.py --create-venv --install-deps --mirror`
4. 运行 `python scripts/setup_env.py --init-config`（如果我用的是多开模拟器第 N 个实例，请加上 `--vm-index N`），自动生成 `configs/qqreader.local.json`。
5. 确认我的模拟器已启动且分辨率为竖屏 `720x1280 / 240 DPI`（或等比 9:16 如 1080x1920 / 360 DPI），然后运行：
   `python scripts/setup_env.py --doctor`
6. 汇总输出体检结果（Python 路径、模拟器与 ADB 地址、分辨率/DPI 判定、OCR 是否正常、剩余需我手动完成的步骤如登录 QQ 阅读）。

安全边界：严禁修改全局 Python 环境，严禁在 App 内替我登录、勾选隐私协议、充值或分享。
```

---

## 2. 配置书架书目 + 首次 1 分钟试跑验收

```text
我已经在模拟器里的 QQ 阅读登录了账号，并把想挂机的书加入了书架：
- 自动阅读书名关键词：【在这里填你的书名关键词，例如：诡秘之主】
- 每日听书书名：【在这里填你的听书书名，例如：全职法师】

请帮我完成首次 1 分钟试跑验收：
1. 检查 `configs/qqreader.local.json` 是否有效，并用 `python scripts/run_task.py --config configs/qqreader.local.json --task SmokeTest` 验证页面识别与 OCR。
2. 先试跑 1 分钟自动阅读（指定我的书名）：
   `python scripts/run_task.py --config configs/qqreader.local.json --task DailyReadingFlow --minutes 1 --book-title "【你的阅读书名】"`
3. 再试跑 1 分钟听书（指定我的听书书名，加 `--no-first-book-fallback` 防止听错书）：
   `python scripts/run_task.py --config configs/qqreader.local.json --task DailyAudiobookFlow --minutes 1 --book-title "【你的听书书名】"`
4. 试跑游戏链路（1 分钟快速验证入口与退出）：
   `python scripts/run_task.py --config configs/qqreader.local.json --task DailyGameFlow --duration-minutes 1 --timeout-minutes 8`
5. 检查 `runtime/logs/` 和 `runtime/records/` 里的真实日志与结果记录，如实汇报每项的退出码、OCR 关键证据和是否需要调整书名/封面。

验收铁律：不要把未报错当成功，必须核对真实退出码与日志/记录里的业务证据。
```

---

## 3. 配置每日无人值守与 Windows 定时运行

```text
我的 1 分钟试跑已经全部通过，现在请帮我配置 MaaQQReader 每日自动运行（希望每天早上 【例如 07:30】 自动执行）：

1. 先运行 `python scripts/daily_all.py --plan-only`（只读预览，不操作设备），确认今日待执行任务与 04:00 换日去重逻辑正常。
2. 说明并帮我配置每日无人值守启动命令（二选一，优先推荐 GUI 无人值守模式，可视化且带完整交接与收尾关机）：
   - 方式 A（GUI 无人值守，推荐）：设置环境变量 `QQREADER_AUTOMATED=1`，调用 `启动QQReaderGUI.cmd --config configs\qqreader.local.json --run-daily --exit-after-run`
   - 方式 B（纯命令行）：`python scripts/daily_all.py`
3. 如果需要注册 Windows 计划任务，请给出完整命令或帮我注册（保持无黑框弹窗，不要使用会阻塞的 `pause`），并说明退出码语义（0 成功 / 10 或 21 验证码阻塞需人工 / 11 超时 / 12 设备错误）。
4. 确认每日运行结束后会自动关闭配置中的模拟器实例，且遇到验证码阻塞时会保留现场不强杀。
```

---

## 4. 故障一键诊断与修复

```text
我运行 MaaQQReader 时遇到了问题，现象如下：
【把报错信息、退出码或异常现象贴在这里】

请按以下顺序帮我只读取证定位根因，再给出/执行最小修复：
1. 读取 `runtime/logs/` 下最新的任务日志、`runtime/records/daily_flows/` 下的最新串行记录，以及 `runtime/screenshots/` 下的最新失败截图/OCR。
2. 先对照已知常见根因逐项排查（不要靠猜）：
   - **ADB 离线 / 端口漂移（exit 12）**：运行 `python -m qqreader.maa.emulator detect --config configs/qqreader.local.json` 检查真实端口是否变化。
   - **分辨率 / DPI 被拒**：运行 `python scripts/setup_env.py --doctor` 确认是否为 `720x1280 / 240 DPI`（雷电 9 默认 320 DPI 会被拒）。
   - **滑块验证码阻塞（exit 10 / 21）**：确认 `configs/qqreader.local.json` 中 `captcha.solver` 是否为 `"slide"`，且配置指定的 Python 已安装 `cv2` 和 `numpy`。
   - **主广告 0/12 或等级页报 `LEVEL_CONSENT_REQUIRED`**：检查日志是否出现「看小视频领奖，请同意广告推荐隐私政策」或 `AD_INVENTORY_UNAVAILABLE`（连续出现无计时邀请推广页）。隐私政策需人工在 App 内自行决定，不要代点。
   - **书架找不到书（exit 3）**：核对书架页 OCR 识别到的真实书名，更新 GUI 里的书名关键词或截取听书封面。
   - **Windows `PermissionError` 写入 `runtime/records` 失败**：检查目标目录权限与 Windows 完整性标签（Low vs Medium）。
3. 告诉我明确根因（附日志原始证据行）与最小修复方案，不要通过放宽成功判据来制造假绿。
```

---

## 5. 二次开发与新页面适配（给开发者 / AI 编码助手）

```text
请先阅读仓库根目录的 `AGENTS.md` 和 `CHANGELOG.md` 最上方 3 条，再帮我完成本次开发/修复任务：
【描述你要适配的新弹窗、新广告落地页或新功能】

开发约束（必须遵守）：
1. 在独立任务分支开发，不要直接在 `master` 上提交。
2. 页面为 `UNKNOWN` 时不盲点、不判失败；遇到验证码走专用守卫，绝不走普通返回/重启恢复。
3. 严禁写死盘符、用户名或绝对路径，严禁把 `runtime/` 或 `configs/*.local.json` 纳入 Git。
4. 识别类修复必须基于真实截图/真实 OCR 夹具补回归测试，运行 `pytest` 确认无新增失败。
5. 改动完成后在 `CHANGELOG.md` 最上方按模板追加记录，并在交付时列出改动文件、测试结果与未覆盖项。
```
