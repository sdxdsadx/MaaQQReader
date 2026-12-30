# QQReader 更新日志（CHANGELOG）

每次修改代码、pipeline 覆盖规则、启动脚本或 GUI 行为，都在本文件**最上方**追加一条记录。维护规则见 `AGENTS.md` 的「CHANGELOG」一节。

条目模板：

```markdown
## YYYY-MM-DD · 一句话标题

**触发**：发现问题的来源（哪天哪次运行、哪个任务、日志/记录路径）

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |

**改动文件**：…
**验证**：单元测试结果；实机验证方式（GUI / 命令行）、运行 ID、各任务结果
**未覆盖 / 遗留**：实机没触发到的分支、已知但本次不修的问题
**分支**：任务分支名（例如 `codex/qqr-33-ad-fix-20260927`）
**回滚**：备份位置或 commit
```

---

## 2026-12-30 · 已读完整本书目自动回跳第一章（书架长按→详情→目录→第1章，失败兜底回翻）

**触发**：用户要求在「已读完整本」回翻兜底基础上，继续支持将阅读完成的图书直接重置回开头/第一章（MuMu 实例 4 实机原型验证路径）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/tasks/book_rewind.py`、`scripts/auto_read_30min.py` | 阅读页工具栏（Path B）受 `FLAG_SECURE` 限制（`cap=False`），无法在无 Pillow 环境下经 ADB+OCR 点「目录」回跳开头 | 需要一条全程可截图且零 destructive 误触风险的重置路径；同时避免后续章节标题中出现「第一章」时误中 | 新增纯 OCR 判定模块 `qqreader/tasks/book_rewind.py`（Path A：书架长按封面/行 → 编辑态左下安全区 `x<240, y>1050` 点「查看详情」 → 校验详情页白名单书名并点「目录」 → 若右上角为「正序」则翻转为升序 → 优先点行首锚定 `^第\s*[1一]\s*章` 其次「序章/楔子/引子/扉页」；任意帧命中验证码立即返回 `CAPTCHA_BLOCKED` 且零 `press_back`；非验证码阻断统一退回 `FALLBACK_REVERSE`）；`scripts/auto_read_30min.py` 新增 `long_press()` 并在 `click_target_book()` 中于 `finished=True` 时接入，成功后返回 `False` 切回正常正向翻页，失败则回书架重定位并保留 `reverse_swipe=True` 兜底 |

**改动文件**：`qqreader/tasks/book_rewind.py`（新增）、`tests/test_book_rewind_20261230.py`（新增，内联 4 份实机 OCR 夹具）、`scripts/auto_read_30min.py`、`tests/test_finished_book_reading_20261230.py`、`CHANGELOG.md`
**验证**：
- 锁区守卫：`scripts/qqreader_guard.py --lock-manifest E:\MaaQQReader_backup_20261229_2250\locked_captcha_sha256.json` → `QQREADER_GUARD=PASS`（8/8 滑块验证码文件零改动）；
- 双种子全量 `pytest`（`PYTHONHASHSEED=42` 与 `1337`，`-W error::pytest.PytestUnraisableExceptionWarning -p no:cacheprovider`）：两轮均 `EXIT=0`，共采集 1,371 项，**1,364 passed, 7 skipped**（缺 `yaml` + 6 份 gitignored 验证码样本）, 0 failed, 0 errors, 0 warnings, 0 canary leaks；
- `shift_left_guard.py --checks SL-WEEKLY-BURST-LOG` → `PASS`；
- MuMu 实例 4 实机验证（隔离配置 `configs/qqreader.proto_rewind.json`，证据留存于对话 scratch `evidence_rewind_20261230/`）：
  - **Live Test 1（`task-823` 直接回跳）**：`rewind_finished_book_to_start()` 实机执行 `long_press(351,404)` → `tap(查看详情)` → `tap(目录)` → `tap(第1章作为宇智波，可是体内有个千手扉间)` 返回 `status=rewinded`；返书架截图 `verify_after_rewind_shelf.png` 肉眼确认进度由 **`371章/372章` 重置为 `1章/372章`**；
  - **Live Test 2（`task-830` / `task-845` 重置后正向阅读 5m）**：`task-830` 读取 `剩余=164分钟` 并于 `1章/372章` 正常执行 `主动翻页` 至第 4/5 分钟（`16:07:48`–`16:10:54`），`16:11:13` 遇宿主机滞后/ADB 掉线（`exit=11`）；`task-845` 遇 `16:18:36` ADB 掉线（`exit=3`，`app.log` 显示 AUTO-MAS 于 `16:14:03` 重启并启动任务）。为避免与 AUTO-MAS 并发争抢模拟器，未继续重启 MuMu 4。
- 零污染还原：已移除 `configs/qqreader.proto_rewind.json`、`runtime/proto_rewind/` 与 2 份调试 `gui_*.log`，还原 `auto_read.log`、`gui_tasks.json`、`qqreader.local.json`（SHA256 `hash_mismatches=0`，生产 `nav_diag` 零新增，`dawarich_stopped=False`）。
**未覆盖 / 遗留**：
- `1章/372章` 下的完整 5 分钟正向阅读终局结算因 `16:14` AUTO-MAS 重启干扰未跑完第 5 分钟；`已读完整本` 自动触发 `click_target_book()` 回跳分支及倒序 `正序` 按钮翻转由实机 OCR 夹具单测覆盖。
- 宿主机 `DEGRADED_2MB_FRAGMENTED` 此前通过 Tier 1 提权回收内存（未停 `dawarich-host`）恢复；16:17 复查已自然回到 `WHV_OK`（`setup_4_ms=1.87ms`）。
**分支**：`antigravity/qqr-finished-book-credit-20261230`（自 `b8cccdb` 堆叠提交；未推送、未合并 `master`）
**回滚**：`git revert <commit-2>` / `git revert <commit-1>`。

---

## 2026-12-30 · 修复已读完整本书目每段仅计 3 分钟（识别「已读完整本」并切换向后回翻）

**触发**：2026-12-30 凌晨集中补读日志 `runtime/logs/weekly_burst_20261230.log` 与 `runtime/logs/auto_read.log`（另记录 09:40 AUTO-MAS 外部 `MuMu 4` 启动超时，不在本仓修改范围）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `scripts/auto_read_30min.py` | 2026-12-30 凌晨 5 波共 16 段（210m 计划）每段仅结算 3 分钟（总计 `48m/210m`，较 12-29 完本前 `217m/210m` 断崖下跌） | `宇智波：从扉间人柱力开始` 在 2026-12-29 11:20 成为「已读完整本」（`handoff_20261229_112036_239598_READY.png`）；在末页继续执行前翻 `swipe(360,1050,360,350,500)` 会触发服务端每段 3 分钟上限。2026-12-30 15:21–15:26 实机 5 分钟回翻对照探针确认 `183 → 178`（5/5 全额），且书架状态退回 `371章/372章`（`maafw.log:2472`） | 新增 `FINISHED_BOOK_MARKERS`、`is_book_finished_on_shelf()`、`_same_column_below()`、`_has_shelf_badge_below()` 与 `locate_allowed_book_entry()`（多关键词优先选未读完；全已读完仍严守白名单返回首位已读完条目并置 `finished=True`；同关键词优先带状态行的书名框）；`locate_allowed_book_ui()` 委托单一事实源；`click_target_book()` 返回 `bool` 并打印提示；`dwell(..., reverse_swipe=False)` 在 `reverse_swipe=True` 时改为向后回翻 `swipe(360,350,360,1050,500)` 并记日志 `主动回翻` |

**改动文件**：`scripts/auto_read_30min.py`、`tests/test_finished_book_reading_20261230.py`、`CHANGELOG.md`
**验证**：
- TDD 先红后绿：`tests/test_finished_book_reading_20261230.py` 改前 `8 failed, 1 passed`，改后关联 5 份阅读测试共 `74 passed`；
- 锁区守卫：`scripts/qqreader_guard.py --lock-manifest E:\MaaQQReader_backup_20261229_2250\locked_captcha_sha256.json` → `QQREADER_GUARD=PASS`（8/8 滑块验证码文件零变动）；
- 双种子全量 `pytest`（`PYTHONHASHSEED=42` 与 `1337`，`-W error::pytest.PytestUnraisableExceptionWarning -p no:cacheprovider`）：两轮均 `EXIT=0`，1,350 passed / 7 skipped（缺 `yaml` + 6 份 gitignored 验证码样本）/ 0 failed / 0 warnings / 0 canary leaks；
- `shift_left_guard.py --checks SL-WEEKLY-BURST-LOG` → `PASS`；
- MuMu 实例 4 同面实机复测（隔离配置 `configs/qqreader.debug_poteto.json`，证据已留存于对话 scratch `evidence_20261230/`）：
  - 探针 `task-650`（`已读完整本` 回翻 5m）：`183 → 178`（5/5 全额），书架退回 `371章/372章`；
  - `task-674`（`371章/372章` 下经 `run_task.py --task WeeklyReadingFlow --minutes 5 --force`）：自动走 `主动翻页`，`178 → 173`（5/5 全额）并回到 `已读完整本`；
  - `task-702`（`已读完整本` 下经 `run_task.py --task WeeklyReadingFlow --minutes 5 --force`）：日志实证 `书源校验通过：书架书名 OCR '宇智波：从扉间人'（已读完整本）` → `检测到「已读完整本」，本段改用向后回翻维持阅读时长结算` → 连续 5 分钟 `主动回翻` → `173 → 168`（`exit=0`，`nav_diag` 零新增）。
- 零污染收尾：关停 MuMu 实例 4 并清理孤儿 `MuMuVMMHeadless.exe (45476)`，`adb devices` 为空；已还原 `auto_read.log`、`gui_tasks.json`、`qqreader.local.json`（SHA256 `hash_mismatches=0`），删除 4 份调试 `gui_*.log` 与 `debug_poteto`。
**未覆盖 / 遗留**：
- `2026-12-30 09:40` AUTO-MAS 调度失败（`D:\AUTO-MAS-runtime-v5.8.0\portable\debug\app.log:68234-70610`）根因是宿主机启动 MuMu 4 超时（状态码 `2`），`native-qqreader.exe` 未启动，属外部调度/环境问题，本次未修改 AUTO-MAS。
- 本次 `宇智波` 实机测试仅覆盖单关键词回翻分支；多关键词优先未读完分支由单元测试覆盖。若 `371章/372章` 在 15 分钟段中途读完，下一段会自动识别 `已读完整本` 并回翻。
**分支**：`antigravity/qqr-finished-book-credit-20261230`（自 `f43902a` 切出；未推送、未合并 `master`）
**回滚**：`git revert <fix-commit>` / `git revert <test-commit>`。

---

## 2026-12-29 · 全链路排障整改、运行时归并、8层测试补齐与实机联调

**触发**：2026-12-29 全链路架构/脚本/日志/外部联动审计及实机完整调试（全量 6 域备份点 `E:\MaaQQReader_backup_20261229_2250\`；前序杂物清理与 20 份有效未跟踪文件入库已提交于 `31eb841`）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 测试隔离与历史 6 项红测 / Tk 线程泄漏 | 全量 `pytest` 存在 6 项旧失败、写污染 `runtime/`，以及 `CoverCaptureDialog` 退出触发 `Tcl_AsyncDelete` 与 `Variable.__del__` 警告 | 测试直写生产路径；后台守护线程在窗口销毁后回调 `after()`；4 份旧测试与文档未对齐 35s 常量与回退周期 | 新增 `tests/conftest.py`（自动重定向运行时写路径 + `runtime/` 与 `configs/runtime/` 写保护金丝雀）；`qqreader/gui/app.py` 增加 `cancel_timers()` 与 `CoverCaptureDialog.close()` 线程回收；更新 `tests/test_gui_user_click_flow.py`、`tests/test_book_device_selection.py`、`tests/test_daily_popups.py`（原始字符串）及 `tests/test_ad_round_regressions.py`、`tests/test_qqr27_ad_flow.py`、`tests/test_issue2_offerwall.py`、`tests/test_issue15_reward_nav.py`、`docs/tasks.md` |
| P0 运行态缺陷修复 | 状态栏通知图标误点、`BOOKSTORE_MARKERS` 漂移、周脉冲拉起模拟器静默失败、设备扫描漏实例 4、游戏 ROI 高越界、全局 `adb kill-server` 误伤并行模拟器、`mvp_daily.py` 与 `run_task.py` 硬编码落盘路径 | 720×1280 顶部 `y <= 35` 未过滤；`run_weekly_burst.py` 传入 `kind="mumu"` 而非 `KIND_MUMU="mumu12"` 导致 `launch_instance` 返回 `False`；ROI 误写 `(0,800,720,1280)`（应为高度 `480`）；`adb_guard.py` 调用全局 `kill-server` | 补齐 `y > 35` 下界（`scripts/mvp_ad_flow.py`、`scripts/auto_read_30min.py`、`qqreader/tasks/ad.py`）；同步 `BOOKSTORE_MARKERS`（`scripts/auto_read_30min.py`）；`scripts/run_weekly_burst.py` 改用非阻塞 `launch_instance(kind=KIND_MUMU)` 并校验返回值 + `FALLBACK_RECORD_DIR`；`qqreader/gui/device.py` 扫描扩至 8 实例并加 `only_open=True`；修正 ROI `(0,800,720,480)`（`qqreader/maa/factory.py`、`scripts/run_game_flow.py`、`scripts/run_task.py`、`qqreader/tasks/game.py`）；`scripts/adb_guard.py` 改定向 `disconnect` + `reconnect offline`；`scripts/mvp_daily.py` 动态 `LOG_DIR / "mvp_daily.txt"`、`scripts/run_task.py` 新增 `_fallback_record_dir()` |
| 实机新检出缺陷（`用户等级页` 与诊断泄漏） | `DailyLevelAdFlow` 结束后停留在「用户等级 / 等级福利 / 提升等级」子页，导致后续 `DailyExternalAppFlow`、`SundayLotteryFlow` 连续 `unknown_page` 失败，且 `external_app.py` 泄漏 3 个 `nav_diag` 目录至生产目录 | `qqreader/reward/nav.py` 无用户等级子页分类与返回分支；`qqreader/tasks/external_app.py:163,338` 调用 `goto_reward_page()` 未传 `diag_dir` | `qqreader/reward/nav.py` 新增 `_LEVEL_MARKERS`、`"用户等级页"` 分类与 `click_key(4)` 返回分支并补 `tests/test_golden_replay_202612.py` 回归；`qqreader/tasks/external_app.py:163,338` 显式传入 `diag_dir=Path(machine.screenshot_dir) / "nav_diag"` |
| 双运行时无损归并、跨仓同步与死代码/文档整理 | `configs/runtime/` 与 `runtime/` 双轨分裂、外部脚本与 skill 仍含旧路径/PySide6 描述、存在零调用死代码、打包脚本漏 `run_weekly_burst.py` | 历史路径迁移不彻底 | 无损合并 `configs/runtime/`（5,901）+ `runtime/`（2,888）→ `runtime/`（8,789 文件，旧 `maafw.log` 保留为 `maafw.legacy_20261204_1218.log`）；`configs/qqreader.local.json` 改指向 `../runtime/*`；同步外部 4 脚本 + 1 skill；删除零调用死代码（`qqreader/tasks/reading_reward.py` 2 私有函数、`scripts/daily_all.py` 4 死 helper、`tests/test_daily_all_claim.py`）；更新 `scripts/package_release.py`、`调试QQReader.cmd`（保持 GBK）、`AGENTS.md`；新增 `scripts/qqreader_guard.py` 与 L3–L5 测试套件 |

**改动文件**：
- 仓内修改：`AGENTS.md`、`CHANGELOG.md`、`docs/tasks.md`、`qqreader/gui/app.py`、`qqreader/gui/device.py`、`qqreader/maa/factory.py`、`qqreader/reward/nav.py`、`qqreader/tasks/ad.py`、`qqreader/tasks/external_app.py`、`qqreader/tasks/game.py`、`qqreader/tasks/reading_reward.py`、`scripts/adb_guard.py`、`scripts/auto_read_30min.py`、`scripts/daily_all.py`、`scripts/mvp_ad_flow.py`、`scripts/mvp_daily.py`、`scripts/package_release.py`、`scripts/run_game_flow.py`、`scripts/run_task.py`、`scripts/run_weekly_burst.py`、`tests/test_ad_round_regressions.py`、`tests/test_book_device_selection.py`、`tests/test_daily_popups.py`、`tests/test_gui_user_click_flow.py`、`tests/test_issue15_reward_nav.py`、`tests/test_issue2_offerwall.py`、`tests/test_qqr27_ad_flow.py`、`调试QQReader.cmd`
- 仓内新增：`scripts/qqreader_guard.py`、`tests/conftest.py`、`tests/test_contracts_boundaries_20261229.py`、`tests/test_fault_injection_20261229.py`、`tests/test_golden_replay_202612.py`
- 仓内删除：`tests/test_daily_all_claim.py`
- 仓外联动（已备份于 `E:\MaaQQReader_backup_20261229_2250\external\`）：`D:\AUTO-MAS-runtime-v5.8.0\custom_scripts\push_daily_summary_maibot.py`、`D:\GameFlow\scripts\completion_screenshots.py`、`D:\GameFlow\scripts\open_qq_env.py`、`H:\astrbot_maibot\scripts\shift_left_guard.py`、`C:\Users\ws\.gemini\config\plugins\ws-local-workflow\skills\qqreader-frontend-runbook\SKILL.md`（及本机未入库配置 `configs/qqreader.local.json`）

**验证**：
- 锁区守卫：`E:\MaaQQReader\.venv\Scripts\python.exe -B scripts\qqreader_guard.py --lock-manifest E:\MaaQQReader_backup_20261229_2250\locked_captcha_sha256.json` → `QQREADER_GUARD=PASS`（8/8 锁定滑块验证码文件 SHA256 零变化）。
- 双种子全量 `pytest`（`PYTHONHASHSEED=42` 与 `1337`，`-W error::pytest.PytestUnraisableExceptionWarning -p no:cacheprovider`）：两轮均 `EXIT=0`，共采集 **1,348** 项（**1,341 passed, 7 skipped**〔缺 `yaml` + 6 份 gitignored 验证码样本〕，0 failed, 0 errors, 0 warnings, 0 canary leaks）。
- `shift_left_guard.py`：`0 FAIL`（`SL-WEEKLY-BURST-LOG: PASS`，全量 `10 PASS / 2 既有无关 WARN`）。
- 跨仓契约 `L6_CROSS_REPO_CONTRACT=PASS`；隔离临时目录变异测试 `L7_MUTATION_SCORE=6/6 KILLED`（`status_bar_nav_y35`、`level_subpage_back`、`factory_roi_480`、`weekly_burst_kind_mumu`、`adb_guard_no_kill_server`、`coins_strict_gt`）。
- 实机联调（MuMu 实例 4，隔离配置 `configs/qqreader.debug_a1.json` + 双前端 `QQReader 每日任务控制台` 与 `qq阅读` 可见同跑留证）：
  - `LaunchQQReader`：`exit=0`；`SmokeTest`：`exit=0`；`HandoffCheck` 首尾均 `exit=0`（`READY/SHELF`）；
  - `DailyCoinsCheck`：`exit=0`，实证 `174 > 150`（大众点评完成后升至 `184`）；
  - `DailyLevelAdFlow`：`exit=0`（赠币与积分行均完成）；
  - `DailyExternalAppFlow`：修复 `nav.py` 与 `external_app.py` 后首轮成功退等级页进入大众点评报错页并完成第 1 次返回（直接到账 `+10` 赠币至 `184`、卡片显示 `明日再来`；因首返直达 QQ 阅读开屏无 `<` 报 `HOME_UNCONFIRMED`，复跑 `exit=0` `ALREADY_DONE`）；
  - `SundayLotteryFlow --force`：`exit=0`（`NOT_ELIGIBLE` 0/1、0/2）；
  - `DailyReadingFlow --minutes 1`：`exit=0`（Activity 看护 1 分钟 + 确认已领取）；
  - `DailyAudiobookFlow --minutes 1`：`exit=0`（`status=3000` + 暂停确认 + 已领取）；
  - `DailyGameFlow --duration-minutes 1`：`exit=2`（51s 快败 `game_entry_missing`；截图实证底部仅余付费「游戏任意充值领赠币 +70赠币」与抽奖区，无在线时长行）；
  - `WeeklyReadingFlow --minutes 1`：`exit=0`（实证 `232 → 231` 分钟，显式 `--minutes` 未写当日去重凭据）。
- 零污染收尾：MuMu 实例 4 确认关停且零孤儿进程、`adb devices` 为空；已清理 `configs/qqreader.debug_a1.json`、`runtime/debug_a1/`、3 个泄漏 `nav_diag` 目录与 16 份调试 `gui_*.log`；`runtime/gui_tasks.json`、`runtime/logs/auto_read.log`、`configs/qqreader.local.json` 已还原，**1,985/1,985** 受保护运行时文件 SHA256 100% 匹配。

**未覆盖 / 遗留**：
- `DailyAdFlow` 当日福利页已显示 `12/12 明日再来`，为保护配额未重跑 12 轮完整广告流程（建议次日 05:55 AUTO-MAS 自然全量跑验证）。
- `DailyExternalAppFlow` 大众点评报错页若第 1 次返回即跳回 QQ 阅读开屏页，第 2 次返回因无 `<` 会报 `HOME_UNCONFIRMED`（实际奖励已到账，留作后续规则优化）。
- `scripts/run_task.py:242-920`（679 行）被 7 份历史测试直接引用，暂留作 P2 技术债。
- `.venv` 继续基于 `E:\maibot\.pythons` 且不安装 `Pillow`（`E:\Python312` 缺 `tkinter`/`tcl`）。

**分支**：`antigravity/qqr-cleanup-verify-20261229`（未推送、未合并 `master`）
**回滚**：`git revert <commit>` / 保护分支 `backup/20261229-pre-cleanup` (`56d8222`) / 全量 6 域备份 `E:\MaaQQReader_backup_20261229_2250\`（`git bundle`、`untracked_21.zip`、`WeeklyBurst0030.xml`、三份 manifest 均已非破坏校验通过）。

---

## 2026-12-28 · 排除 Android 状态栏图标误识为 X/返回箭头（导航 & 等级页广告 WebView 出口）

**触发**：2026-12-28 AUTO-MAS 12:00 巡检与补跑 `daily_20261228_131538_b84454bb.json`（`01-DailyReadingFlow-1` 诊断 `nav_20261228_135321_600190_unknown_page`、`06-DailyLevelAdFlow-1` 失败记录 `DailyLevelAdFlow_20261228_155914.json`）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/reward/nav.py` | `DailyReadingFlow` 第 1 次读满 35 分钟后无法进入奖励页（连续 12 步停在 `书架`，exit=2） | `goto_reward_page_result()` / `back_to_reward()` 过滤顶部 `X` 仅判断 `y < 400`，未排除 Android 状态栏（720×1280 下 `y <= 35`），把通知栏图标 `("X", (55, 6, 28, 22))` 连续误点 12 次，未走到 `签到领赠币>` 入口与 `BACK` 键 | `goto_reward_page_result()` 与 `back_to_reward()` 收紧顶部关闭字符纵坐标为 `35 < item[1][1] < 400` |
| `qqreader/tasks/level_ad.py` | `DailyLevelAdFlow` 运营商落地页退出失败（`LEVEL_AD_INCOMPLETE: 未填写手机号`，12-27 与 12-28 连续两天复现） | `webview_landing_close()` 仅判断 `box[1] < 110`，把状态栏红底通知图标 `("X", (100, 5, 29, 23))` / `("X", (90, 6, 30, 20))` 当作页头关闭钮连续点击 3 次，跳过 `BACK` 兜底 | `webview_landing_close()` 的 `X` 与返回箭头匹配均对齐 `blank_shop_ad_close()` 收紧为 `35 < box[1] < 110` |
| `scripts/mvp_ad_flow.py`、`AGENTS.md` | 同类左上角返回箭头识别无状态栏下界；需内化同类报错规则 | `find_back_button()` 仅判断 `cy <= 220`，未排除 `y <= 35` 状态栏图标 | `find_back_button()` 补齐 `y > 35` 过滤；将「720×1280 状态栏 `y <= 35` 排除与同类报错直接修正」写入 `AGENTS.md` |
| `qqreader/tasks/game.py` | `DailyGameFlow` 玩满 25 分钟返回福利页顶部后未领 +20 赠币即假绿收尾（当日赠币停在 `164` 而非 `184`） | 退出游戏回到福利页时页面滚动回顶部，「玩游戏领赠币」在下方第 4 屏；`_claim_game_row()` 未确认该行可见就直接对顶屏调 `find_row_button()` 返回 `None`，立刻把 `game_claim_pending` 置 `False` | `_claim_game_row()` 先校验当前视口是否包含「玩游戏领赠币」，不可见且未到底部锚点（`抽奖回馈/回到顶部/游戏任意充值`）时先向下滑动（上限 `max(max_entry_scrolls, 6)`）；同时将默认 `max_entry_scrolls` 由 `4` 提升至 `6` |

**改动文件**：`qqreader/reward/nav.py`、`qqreader/tasks/level_ad.py`、`qqreader/tasks/game.py`、`scripts/mvp_ad_flow.py`、`tests/test_status_bar_x_guard_20261228.py`、`tests/test_game_claim_scroll_20261228.py`、`AGENTS.md`、`CHANGELOG.md`
**验证**：关联测试（`test_status_bar_x_guard_20261228.py`、`test_game_claim_scroll_20261228.py`、`test_daily_popups.py`、`test_daily_entry_20261004.py`、`test_qqr18_game_flow.py`、`test_code_optimizations_20261222.py`、`test_v9_upgrade_popup_20261226.py`、`test_reward_nav_diag_20261211.py`、`test_ad_quota_ladder_20261125.py`、`test_ad_single_page_ladder_20261124b.py` 等）全部通过；实机验证（MuMu 4）：`DailyGameFlow_20261228_193801_167904.json` 成功下滑 4 屏点「立即领取」补领 `+20`（`164 → 184`，界面弹出 `已成功领取10+10赠币`），`DailyLevelAdFlow_20261228_193927.json` 赠币与积分两行均确认完成，`DailyCoinsCheck` 实证 `184 > 150`（`daily_coins_20261228_194005_719752_PASS_184.png`）。
**未覆盖 / 遗留**：当日本次 `DailyReadingFlow-2` 实机已恢复并终局 `DailyCoinsCheck` 达 `164 > 150` 判绿；`DailyLevelAdFlow` 在改后未二次实机重跑；另有历史未跟踪文件留存工作区未纳入本提交。
**分支**：`antigravity/qqr-statusbar-x-guard-20261228`
**回滚**：`git revert <commit>` 或 `git checkout antigravity/tune-timeouts-20261129`

---

## 2026-12-23 · 日常巡检实机修复（福利页/等级页「完成小视频任务·去完成」文案·阅读页自动恢复退避·16周年书城子页导航）

**触发**：2026-12-23 AUTO-MAS 12:00 日常巡检及补跑实机流水（`daily_20261223_080115_092f327d.json`、`daily_20261223_124644_fe92000c.json`、`daily_20261223_144004_e6198916.json`、`nav_20261223_171145_388603_unknown_page`、`auto_read.log`）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `scripts/mvp_ad_flow.py` | `DailyAdFlow` 失败，提示找不到「立即观看」 | QQ 阅读福利页将视频卡片文案改版为「完成小视频任务领好礼 / 去完成」，顶部限时任务行也有同名「去完成」按钮 | `WELFARE_KEYS` 新增 `完成小视频任务领好礼`；新增 `WATCH_ROW_ANCHORS` 与行锚定 `find_watch_button(rows)`，仅在视频行上下界内识别「立即观看 / 去完成」并忽略顶部限时任务行 |
| `qqreader/tasks/level_ad.py` | `DailyLevelAdFlow` 失败（`LEVEL_ROW_UNVERIFIED`） | 等级页积分行文案改为「完成小视频任务，+5积分 / 去完成」 | `level_row()` 匹配 `(?:看小视频\|完成小视频任务).*[+＋]\s*5\s*积分`，`level_row_button()` 同时接受「看小视频 / 去完成」 |
| `scripts/auto_read_30min.py` | `WeeklyReadingFlow` 进入正文后两次跳入 `BookRewardFlutterActivity`，随后 31 分钟反复 `Maa 状态码 4000` 超时失败 | 缺 Pillow 时 `enable_auto_read()` 仍盲点底部区域误触浮层；`recover_reader_page()` 与 `record_page_evidence()` 在 `BookRewardFlutterActivity` 阻塞截屏时仍直接调 Maa `screencap` | `_win_capture()` 不可用时 `enable_auto_read()` 直接跳过盲点回退主动翻页；`recover_reader_page()` 遇 `BookRewardFlutterActivity` 且不可截屏时先按 `BACK` / `return_to_capturable()` 退避；`record_page_evidence()` 在 `_adb_path` 存在且 `not capture_available()` 时跳过二次截图 |
| `qqreader/maa/adb.py` | 重跑 `WeeklyReadingFlow` 在 `ensure_reward_page()` 阶段冷启后仍卡 `Maa 状态码 4000` | 上轮在 `ReaderPageActivity`（`FLAG_SECURE`）中断后，`ensure_capture_ready()` 直接 `force-stop + monkey`，QQ 阅读冷启后仍自动恢复阅读页形成死循环 | `current_focus()` 同时收集 `mCurrentFocus` / `mFocusedApp`；`ensure_capture_ready()` 若确认前台为 `ReaderPageActivity` 或 `BookRewardFlutterActivity`，先按 `keyevent 4` 最多 3 次退出到可截图书架再视情况重启 App |
| `qqreader/reward/nav.py` | `WeeklyReadingFlow` 连续 12 步停在 `未知页`（`nav_20261223_171145_388603_unknown_page`） | QQ 阅读默认进入书城「16周年 山海奇缘」活动子页（顶栏「同人 / 女生 / 出版 / 听书 / 免费」），`_BOOKSTORE_MARKERS` 仅命中「女生」（1<2） | `_BOOKSTORE_MARKERS` 新增 `同人`、`出版`、`听书`、`免费`，并与底栏 `书架/书城/发现/我的` 组合统一点击底部「书架」tab 返回 |

**改动文件**：`scripts/mvp_ad_flow.py`、`qqreader/tasks/level_ad.py`、`scripts/auto_read_30min.py`、`qqreader/maa/adb.py`、`qqreader/reward/nav.py`、`tests/test_qqr_ad_ui_copy_20261223.py`、`CHANGELOG.md`（另 AUTO-MAS 调度配置 `D:\AUTO-MAS-runtime-v5.8.0\portable\config\scripts.yaml` 将 QQ 阅读 `Run.RunTimeLimit` 由 60 调为 120，已备份 `scripts.yaml.bak_20261223`）。
**验证**：
- 5 个待改源码均已先备份至对话 scratch `backup_20261223/` 目录；
- 定向回归 `pytest tests/test_qqr_ad_ui_copy_20261223.py tests/test_reward_nav_diag_20261211.py tests/test_maa_adb.py tests/test_reading_interruptions.py tests/test_code_optimizations_20261222.py`：`53 passed`（新增 7 项回归全部通过）；
- 全量实机补跑（经 AUTO-MAS `c9f34e4d` -> `qqreader.gui --run-daily --exit-after-run`）：
  - `DailyAdFlow`：`12:46:44`–`13:09:57` 成功（12/12，`DailyAdFlow_20261223_130957_530458.json`）；
  - `DailyLevelAdFlow`：`14:40:04`–`14:41:59` 成功（赠币+积分两行均确认，`DailyLevelAdFlow_20261223_144159_215239.json`）；
  - `WeeklyReadingFlow`（`taskId: e57babf2-ae08-480c-a402-839f3345189c`，`daily_20261223_181029_b313b310.json`）：`18:10:29`–`18:58:13` 成功（`本周阅读推进已实证：357 → 310 分钟，减少 47 分钟`，`MuMu 实例 4 已确认关闭`，`AUTOMAS_NATIVE_OK qqreader`）。
**未覆盖 / 遗留**：本次未触摸任何锁定滑块验证码文件；`DailyLevelAdFlow` 在 `13:10` 曾遇第三方直播/商品落地页 3 次退出未回页失败，属广告素材随机性；全量 `pytest` 历史基线仍余 Batch 3 记录的 6 项无关旧失败（本轮后已复跑确认无新增失败）。
**分支**：`antigravity/tune-timeouts-20261129`（未提交、未推送、未合并）
**回滚**：对照 `C:\Users\ws\.gemini\antigravity\brain\2418a823-8ba7-4a39-b4a5-1d88a44de0db\scratch\backup_20261223\` 逐文件恢复（新增文件 `tests/test_qqr_ad_ui_copy_20261223.py` 可直接移除）。

---

## 2026-12-23 · 第 3 批备份后修复（截图重连 311s 挂死·缺失游戏行快败·OCR 失败去重截屏·基线单测 7→6）

**触发**：复盘 2026-12-23 早间真实批次（`daily_20261223_124644_fe92000c.json`、`daily_20261223_144004_e6198916.json`、`auto_read.log`）与昨日 5 分钟实机轮（`DailyGameFlow` 底部缺失任务行后空转超时）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/maa/ctypes_client.py` | 单次 `screencap()` 遇 `FLAG_SECURE` / 4000 挂死约 311 秒（5 分 11 秒），`auto_read.log` 连续 6 次拖满 31 分钟 | `CtypesMaaClient.screencap()` 在 3 次重试里每次都调用 `ensure_capture_ready(..., timeout=30.0)` 反复执行 `force-stop` + `monkey` + 30s 探测 | 仅在 `attempt == 0` 调用 `ensure_capture_ready()`；后续重试仅等待（`1.0s` / `2.0s`），保留原错误信息与 3 次重试次数 |
| `qqreader/tasks/common.py`、`qqreader/tasks/game.py` | 奖励页已无「玩游戏领赠币」在线时长行（仅剩「游戏任意充值领赠币 +70赠币」与底部标记）时，安全拒点后空转 12–30 分钟直至超时 | `_open_game_row()` 滑至 `_max_entry_scrolls` 后无缺失快败判据，`health_fatal_errors()` 也无对应致命条件 | `common.py::health_fatal_errors()` 新增 `game_entry_missing`；`game.py::_open_game_row()` 在滑到底部、未见目标行且连续 2 帧命中底部标记（`抽奖回馈` / `回到顶部` / `游戏任意充值`）时置 `game_entry_missing=True` 快败，见到目标行或按钮时清零计数 |
| `scripts/auto_read_30min.py` | `recover_reader_page()` 在 `ocr_boxes()` 刚因截图失败返回空列表后，紧接调用 `record_page_evidence()` 再触发第二次耗时 `screencap()` | `record_page_evidence()` 无跳过截图参数，且未复用 `ocr_boxes()` 刚捕获的截图失败状态（保留外部 16:04:00 合入的无 PIL 跳过盲点、`BookRewardFlutterActivity` 返回与 `capture_available()` 守卫） | 新增 `_LAST_OCR_CAPTURE_FAILED` 标记、`record_page_evidence(..., save_screenshot=True)` 参数，并在 `recover_reader_page()` 中传 `save_screenshot=not _LAST_OCR_CAPTURE_FAILED` |
| `tests/test_daily_20261110.py`、`tests/test_code_optimizations_20261222.py` | `test_today_optional_external_failure_is_a_warning_not_the_missing_task` 因读取已删除的 `daily_20261110_074956_4d84e893.json` 报 `FileNotFoundError` | 单元测试硬依赖已被清理的 gitignored 运行记录 | 改为在临时目录构造真实 `DailyFlowRun` / `FlowStepSnapshot` 调用 `reconcile_run()` 验证相同断言；在 `test_code_optimizations_20261222.py` 新增 4 项 Batch 3 回归（17→21 项） |

**改动文件**：`qqreader/maa/ctypes_client.py`、`qqreader/tasks/common.py`、`qqreader/tasks/game.py`、`scripts/auto_read_30min.py`、`tests/test_daily_20261110.py`、`tests/test_code_optimizations_20261222.py`、`CHANGELOG.md`。
**验证**：
- 改前 7 个待改文件已备份至 `C:\Users\ws\.gemini\antigravity\brain\6fb2ae4c-ff8c-4a36-bd5b-2f5882d940cf\scratch\backup_20261223_opt3\`（附 `MANIFEST.sha256.json`，仓库内零新增 `*.bak`）；
- `py_compile` 全部 6 个修改 `.py` 文件退出码 `0`；
- 定向回归 `pytest tests/test_code_optimizations_20261222.py tests/test_qqr_ad_ui_copy_20261223.py tests/test_reading_interruptions.py tests/test_daily_popups.py tests/test_qqr39_agreement_modal.py tests/test_daily_20261110.py tests/test_weekly_reading_and_sunday_lottery_20261222.py -v`：**`109 passed`**（1.80s）；
- 全量 `pytest tests -q --tb=line`：**`1298 passed, 6 failed, 6 skipped`**（`1310` 项，耗时 61s，失败数由 **`7` 降至 `6`**，新增失败 `0`）；
- 实机状态：未另启实机验证，因 MuMu 实例 4 当时正运行并行真实日常 `qqreader.gui --run-daily` → `WeeklyReadingFlow --max-daily-minutes 75`（PID `101392` / `99388`，日志 `gui_WeeklyReadingFlow_20261223_160508.log`），严格只读未干扰；
- `git status --short` / `git diff --name-only` 确认未触碰任何锁定滑块文件（`scripts/live_captcha_auto.py` 与 `scripts/run_task.py` 为此前既有未提交变更）。
**未覆盖 / 遗留**：剩余 6 项历史基线失败未改（2 项锁定滑块相关 `test_issue15_reward_nav.py`、3 项旧 40s/直播退出序列断言、1 项 `test_issue2_offerwall.py`）；本次未在实机上新触发 `game_entry_missing`、`screencap()` 单次 `ensure_capture_ready` 重试及 `_LAST_OCR_CAPTURE_FAILED` 分支（均由单元测试覆盖）。
**分支**：`antigravity/tune-timeouts-20261129`（基线 HEAD `62436ba`，未提交、未推送、未合并）
**回滚**：对照 `C:\Users\ws\.gemini\antigravity\brain\6fb2ae4c-ff8c-4a36-bd5b-2f5882d940cf\scratch\backup_20261223_opt3\` 及 `MANIFEST.sha256.json` 逐文件覆盖恢复。

---

## 2026-12-22 · 第 2 批备份后修复（弹窗重试上限·MuMu 非阻塞启动·共享福利页辅助·基线单测 13→7）与最短实机验证

**触发**：用户要求「请继续修复，请实际跑一轮最短验证」，并结合上一轮实机观察到的 `MuMuManager launch -Wait` 子进程继承句柄挂死现象与剩余 13 项基线失败单测。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/tasks/game.py` | 每日弹窗连点 3 次仍不关时，`test_game_stops_retapping_popup_that_does_not_close` 实测被重复点击 27 次并写入 `nav_diag/` | `_dismiss_blocking_popup()` 在 `taps >= self._max_popup_taps` 时返回 `None`，落入后续 `goto_reward_page()` 继续关同一弹窗 | 达到上限后改为直接返回 `StepResult(..., progress=False)` 阻止重复点击与无关导航诊断 |
| `qqreader/maa/emulator.py`、`qqreader/gui/app.py` | `MuMuManager.exe control -v 4 launch` 等待退出时因 `MuMuNxDevice.exe` 继承句柄而挂死（实测 >120s） | `subprocess.run` / `Popen(stdout=PIPE)` 持续等待子进程释放管道句柄 | `launch_instance()` 在默认 `runner is subprocess.run` 时改用 `Popen(stdin/stdout/stderr=DEVNULL, close_fds=True)` + `wait(timeout=15)`（保留自定义 `runner` 测试桩路径）；GUI `_start_process()` 新增 `capture_output` 参数并在 `_launch_environment()` 对 MuMu 启动命令传 `capture_output=False` |
| `scripts/win_capture.py`、`scripts/auto_read_30min.py` | 缺少 Pillow 的 `.venv` 导入 `win_capture` 即报 `ModuleNotFoundError: No module named 'PIL'`，连带导致 `WindowHandleTests` 失败；后续 5m 实机轮发现 `auto_read_30min.py` 进书后因 `grab_emulator()` 内抛 `ModuleNotFoundError` 秒退 `exit=1` | `win_capture.py` 顶层无条件导入 `PIL`；改为函数内惰性导入后，`auto_read_30min._win_capture()` 原本依赖 `import win_capture` 抛 `ImportError` 降级的假设失效 | `win_capture.py` 顶层改为 `TYPE_CHECKING` 注解并将 `ImageGrab`/`ImageChops` 下沉至函数内；`auto_read_30min.py::_win_capture()` 在返回前显式校验 `from PIL import ImageChops, ImageGrab` 并加单次告警标志 `_WIN_CAPTURE_WARNED`（缺 Pillow 时优雅返回 `None` 回退主动翻页） |
| `qqreader/reward/nav.py`、`weekly_reading.py`、`sunday_lottery.py`、`audiobook_reward.py`、`scripts/run_maa_ad.py` | 福利页冷启重试、非致命截图存证与 `QQ_MEDIA_STATE_RE` 在多模块重复定义 | 缺少共享辅助函数与导出常量 | `nav.py` 新增 `ensure_reward_page()` 与 `save_screenshot_safe()` 并由 `weekly_reading.py`/`sunday_lottery.py` 复用；`audiobook_reward.py` 导出 `QQ_MEDIA_STATE_RE` 并由 `run_maa_ad.py` 优先导入（保留独立运行兜底） |
| 3 个过期/跨日单测 | `test_ad_creative_skip_1124e.py` 因硬编码日期 `20261124` 读空；`test_gui_user_click_flow.py` 仍写死旧 5 任务集合且未注入 `_config`；`test_level_entry_cleanup_20261121.py` 缺少 1 帧点后确认读帧 | 历史测试未随日期固定、预设扩容与 `level_ad.py` 确认读帧同步（未删减断言） | 分别固定 `strftime("20261124")`、改为断言 `set(FORMAL_PRESET_KEYS)` 与注入 `default_config()`、补齐 1 帧 `[]` 确认读帧；并在 `test_code_optimizations_20261222.py` 新增 5 项回归 |

**改动文件**：`qqreader/tasks/game.py`、`qqreader/maa/emulator.py`、`qqreader/gui/app.py`、`scripts/win_capture.py`、`scripts/auto_read_30min.py`、`qqreader/reward/nav.py`、`qqreader/tasks/weekly_reading.py`、`qqreader/tasks/sunday_lottery.py`、`qqreader/tasks/audiobook_reward.py`、`scripts/run_maa_ad.py`、`tests/test_ad_creative_skip_1124e.py`、`tests/test_gui_user_click_flow.py`、`tests/test_level_entry_cleanup_20261121.py`、`tests/test_code_optimizations_20261222.py`（12→17 项）、`CHANGELOG.md`。
**验证**：
- 改前 14 个待改文件已备份至 `C:\Users\ws\.gemini\antigravity\brain\6fb2ae4c-ff8c-4a36-bd5b-2f5882d940cf\scratch\backup_20261222_opt2\`（附 `MANIFEST.sha256.json`，仓库内零新增 `*.bak`）；
- `py_compile` 全部改动/新增 `.py` 文件返回 `0`；
- 全量 `pytest tests -q --tb=line`（补 `auto_read_30min.py` 前）：共收集 `1294` 项，**失败数由 `13` 降至 `7`**（`1281 passed, 7 failed, 6 skipped`，新增失败 `0`，两批累计修复 `9` 项既有红灯）；补 `auto_read_30min.py` 守卫后定向回归 `39 passed, 0 failed`（1.44s）；
- 最短实机验证 + 全 8 项 5 分钟实机验证轮（MuMu 12 实例 4 `qq阅读`，无验证码、零配置/凭据污染）：
  1. `emulator.launch_instance()` 实机 **`0.22–0.34s` 立即返回**（此前 `-Wait` 挂死 >120s），`15.2–18.9s` 就绪；
  2. 首轮全 8 项（`23m01s`）：`DailyAudiobookFlow --minutes 5` `exit=0`（`341.4s`，`status=3000` 暂停+已领取确认）、`DailyExternalAppFlow` `exit=0`（`68.3s`，`大众点评:OPENED_ERROR_RETURNED`）、`DailyLevelAdFlow` `exit=0`（`16.7s`，coin/points 跳过）、`DailyAdFlow` `exit=0`（`0.7s`，当日凭据跳过）、`SundayLotteryFlow --force` `exit=0`（`17.5s`，两项白名单 `NOT_ELIGIBLE` 零误点）、7 次 `HandoffCheck` 全 `exit=0`（`READY/SHELF`）；`DailyGameFlow --duration-minutes 5` `exit=11`（`725.5s` 超时，截图实证今日「玩游戏领赠币」卡已完成移除，仅剩禁止点击的「游戏任意充值领赠币 +70赠币」，安全拒点）；
  3. 修复 `auto_read_30min.py::_win_capture()` 后重跑 5m 阅读轮（`13m13s`）：`DailyReadingFlow --minutes 5` `exit=0`（`352.3s`，阅读奖励显示已领取）、`HandoffCheck` `exit=0`（`6.8s`）、`WeeklyReadingFlow --minutes 5` `exit=0`（`358.1s`，**`516 → 510 分钟`**，短时试跑未写去重凭据）；
  4. 前后 `DailyCoinsCheck` 均 `174`（`PASSED`），`SHUTDOWN_OK=True`（残留 `MuMuNxDevice` PID `94288` 已清），`config_sha256`、`completed_today`、`weekly_completed` 与 `daily_success`（92/6）/`weekly_success`（0/0）完全一致。
**未覆盖 / 遗留**：剩余 7 项历史基线失败未改（2 项锁定滑块相关 `test_issue15_reward_nav.py`、3 项旧 40s/退出序列断言、1 项 `test_issue2_offerwall.py`、1 项硬读取缺失历史文件 `daily_20261110_074956_4d84e893.json`）；本次 MuMu 实例 4 启动时 ADB 端口动态漂移至 `16513`，`configs/qqreader.local.json` 未改（仍为 `16512`）。
**分支**：`antigravity/tune-timeouts-20261129`（未提交、未推送、未合并）
**回滚**：对照 `C:\Users\ws\.gemini\antigravity\brain\6fb2ae4c-ff8c-4a36-bd5b-2f5882d940cf\scratch\backup_20261222_opt2\` 及 `MANIFEST.sha256.json` 逐文件覆盖恢复。

---

## 2026-12-22 · 备份后完成源码审查安全优化批次（验证码词表统一·CLI 现场保护·周任务接入·连接与 I/O 优化·GUI 健壮性）

**触发**：用户审查当前源码并要求「先备份对应的模块之后再去修复」。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/page/captcha_markers.py`（新增）及 5 处引用 | 验证码关键词散落在 7 处且发生漂移（`handoff.py`、`blocking_popup.py`、`reading_reward.py`、`sunday_lottery.py` 缺少「请在下图依次点击」） | 缺少只读共享常量模块 | 新增 `CAPTCHA_MARKERS`、`has_captcha_text()`、`has_captcha_boxes()`，并由 `nav.py`、`handoff.py`、`blocking_popup.py`、`reading_reward.py`、`sunday_lottery.py` 统一复用（未触碰任何锁定滑块文件） |
| `scripts/daily_all.py` | CLI 遇验证码阻塞仍无条件关停模拟器；默认 `plan` 漏接 `WeeklyReadingFlow` 与 `SundayLotteryFlow`；存在重复 `import os` | `main()` 的 `finally` 未判断 `EXIT_BLOCKED_BY_CAPTCHA`；周任务仅写入了超时表未加入 `plan` | 遇验证码返回 `EXIT_BLOCKED_BY_CAPTCHA` 且跳过 `shutdown_emulator` 保留现场；新增 `--skip-sunday-lottery` / `--skip-weekly-reading` 并接入 `plan`（周日门禁控制抽奖）；删除重复 `import os`（保留被 `test_daily_all_claim.py` 引用的辅助函数） |
| `qqreader/tasks/sunday_lottery.py` | 「查看奖品」未跳转时会重复点击耗尽循环；中奖轮询未计入 OCR 耗时；导航后重复截屏 OCR | 缺少单次点击标志、真实时钟超时约束与首帧复用 | `_navigate_to_lottery_card` 增加 `view_prizes_clicked` 守卫（最多点 1 次后降级下滑）；`_execute_target_spins` 增加 `slept` + `time.monotonic()` 双超时约束并新增 `initial_boxes` 复用首帧 |
| `qqreader/tasks/weekly_reading.py`、`scripts/run_task.py` | `WeeklyReadingFlow` 预检建连后立刻 `close()`，紧接着又重建第二个 `MaaClient` 冷连接 | 预检客户端未透传给 `run_weekly_reading()` | `run_weekly_reading()` 新增 `initial_client` 参数（复用已连接客户端，跳过重复 `connect()`）；`run_task.py` 预检通过后透传 `probe_client` 并在 `finally` 兜底 `close()` |
| `qqreader/gui/app.py` | `_finish_serial()` 直接访问 `self._config` 导致 `test_qqr53_handoff.py` 3 项报错；封面截图后台线程退出主循环时抛未捕获 `RuntimeError` | 缺少 `getattr(self, "_config", None)` 保护；`after()` 仅捕获 `tk.TclError` | `_finish_serial()` 改用 `getattr(self, "_config", None)`；`_CoverCropDialog._capture.worker()` 改为捕获 `(tk.TclError, RuntimeError)` |
| `qqreader/maa/ctypes_client.py`、`qqreader/maa/adb.py` | `CtypesMaaClient.close()` 未清理模块级 `_STATES` 且 `connect()` 中途失败未回收句柄；`adb.py` 使用 `time.time()` 算超时 | 缺少 `_state_key` 追踪与异常回滚；使用墙钟计时 | `close()` 移除 `_STATES` 对应条目并重置状态；`connect()` 异常时自动调 `close()`；`wait_for_boot()` 与 `ensure_capture_ready()` 改用 `time.monotonic()` |
| `qqreader/daily_plan.py`、`scripts/mvp_daily.py`、`scripts/run_maa_ad.py`、`.gitignore` | 4 处重复原子写 JSON；`completed_today()` 全量读历史 JSON；`step_ads()` 每轮重写整份 `ads_daily.log`；听书看门狗静默吞异常；`.gitignore` 未忽略 `_agentcheck_*/`、`_verify_*/` | 历史增量演进堆积样板与 I/O 放大 | `daily_plan.py` 抽出 `_atomic_write_json()` 并增加文件名日期预过滤（保留 `biz_date ±1` 天、当日墙钟日期与无日期文件）；`step_ads()` 改单次清空后逐轮追加写入；`_audiobook_watchdog()` 改为节流 `WARN` 日志；`.gitignore` 补充 `_agentcheck_*/` 与 `_verify_*/` |

**改动文件**：`qqreader/page/captcha_markers.py`（新增）、`qqreader/reward/nav.py`、`qqreader/runner/handoff.py`、`qqreader/page/blocking_popup.py`、`qqreader/tasks/reading_reward.py`、`qqreader/tasks/sunday_lottery.py`、`qqreader/tasks/weekly_reading.py`、`qqreader/gui/app.py`、`qqreader/maa/ctypes_client.py`、`qqreader/maa/adb.py`、`qqreader/daily_plan.py`、`scripts/daily_all.py`、`scripts/run_task.py`、`scripts/run_maa_ad.py`、`scripts/mvp_daily.py`、`.gitignore`、`tests/test_code_optimizations_20261222.py`（新增 12 项回归）、`CHANGELOG.md`。
**验证**：
- 改前 17 个待改文件已完整备份至 `C:\Users\ws\.gemini\antigravity\brain\6fb2ae4c-ff8c-4a36-bd5b-2f5882d940cf\scratch\backup_20261222_opt\`（附 `MANIFEST.sha256.json`，仓库内未新增任何 `*.bak`）；
- `py_compile` 全部 16 个新增/修改 Python 文件返回 0；
- 定向回归（9 个测试文件）：118 passed, 0 failed（含原红灯 `test_qqr53_handoff.py` 23/23 全绿）；
- 全量 `pytest tests -q --tb=line`：失败数由 16 降至 13（新增失败 0；原 `app.py` 后台线程异常警告已消除）；
- 实机：未实机验证（未启动模拟器）。
**未覆盖 / 遗留**：其余 13 项历史遗留基线失败（`PIL` 缺失、旧 40s 广告断言、硬引用非入库本机文件等）与大文件拆分（`mvp_ad_flow.py` / `level_ad.py`）未在本次改动；未触碰任何锁定滑块验证码文件（`scripts/live_captcha_auto.py` 既有改动未动）。
**分支**：`antigravity/tune-timeouts-20261129`（未提交、未推送、未合并）
**回滚**：对照 `C:\Users\ws\.gemini\antigravity\brain\6fb2ae4c-ff8c-4a36-bd5b-2f5882d940cf\scratch\backup_20261222_opt\` 及 `MANIFEST.sha256.json` 逐文件覆盖恢复，并删除 `qqreader/page/captcha_markers.py` 与 `tests/test_code_optimizations_20261222.py`。

---

## 2026-12-22 · 新增每周阅读 600 分钟智能补读与周日固定轮盘抽奖（签满 7 天×2 + 听书满 5 天×1）

**触发**：用户要求等待 2026-12-22 AUTO-MAS 日常 10/10 结束后，为 QQ 阅读脚本接入「每周阅读 600 分钟 +100 赠币」额度推进与「每周日固定转盘抽奖（签满 7 天 ×2、听书满 5 天 ×1）」。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/tasks/weekly_reading.py`（新增） | 现行 `DailyReadingFlow` 第 1 次 35 分钟领完日常奖即写入 `daily_success` 跳过第 2 次，每周仅累计约 256 分钟（周日仍缺 344 分钟），拿不到「每周阅读600分钟 +100赠币」 | 缺少周阅读进度解析、跨日配额分摊、集中追赶拆分、读后剩余分钟复核与周凭据落盘 | 新增 `parse_weekly_reading_row()`（仅限同行带解析，防串入上下卡）、`plan_weekly_reading_minutes()`（按业务日剩余天数动态分摊补读，默认单日上限 `75` 分钟、周日缓冲 `3` 分钟，支持显式 `--minutes` 试跑截断不写去重凭据）、`plan_weekly_burst_minutes()`、`split_burst_waves()`（按自然日 00:00 换日/换周计算剩余日常次数并把集中补读均匀拆分为 `<=75m` 多波）与 `run_weekly_reading()`（冷启动桌面自动 `start_app`、遇验证码立即抛 `RewardCaptchaBlocked`、读后同步刷新 3 次复核 `after_remaining < before_remaining` 或领满 `+100赠币` 反假绿） |
| `scripts/run_weekly_burst.py`（新增）与计划任务 `QQReader-WeeklyBurst0030` | 用户希望利用凌晨集中时间段在 1~2 晚内追完除每日 35m 外的剩余周阅读额度，避免白天 AUTO-MAS 额外拉长 | 缺少独立于白天日常批次的凌晨多波追赶入口与周覆盖凭据 | 新增 `scripts/run_weekly_burst.py`（避开 `04:45~13:00` AUTO-MAS 窗口与运行中的 MuMu 0~3 游戏实例、每波读后复核 `after_remaining < before_remaining`、写 `WeeklyReadingBurstCovered_<YYYY-Www>.json` 免除 Mon–Sat 重复补读但不抑制周日领奖、并按当日 `06:00` 锚点写 `daily_success/WeeklyReadingFlow` 使白天跳过补读；遇验证码返回 `23` 且保留模拟器现场）；注册每日 `00:30` Windows 计划任务 `QQReader-WeeklyBurst0030`（`PT4H30M`、`IgnoreNew`、`StartWhenAvailable=False`，下次运行 `2026/12/23 0:30:30`） |
| `qqreader/tasks/sunday_lottery.py`（新增） | 福利页底部 `抽奖回馈礼献不停` 含 4 行抽奖任务，未实现自动化；其中 `本月签满10天` 与 `连续签到180天` 禁止误点 | 2026-12-22 实机探测（`probe_20261222/`）确认两项白名单目标同处福利页底部 `抽奖回馈礼献不停` 8 宫格奖品卡内（无独立 H5 转盘页、无右下悬浮图标遮挡），且听书满 5 天未达标按钮文案为 `今日已听` / 上卡 `查看奖品` | 新增 `is_sunday_business_day()`（北京时间 04:00 业务日周日门禁）、`parse_audiobook_5d_row()`、`parse_checkin_7d_row()`（严格排除 `本月签满10天`/`连续签到180天`/`本周签满5天`，并按相邻抽奖行标题动态裁切垂直带且 `_right_button` 按距 `row_y` 最近排序防跨行借按钮）与 `run_sunday_lottery()`（仅执行 `audiobook_5d` ×1 与 `checkin_7d` ×2；`_navigate_to_lottery_card` 要求两行同时入视口且 `y<=1160` 或见 `回到顶部` 才停滑防周日只露出签满 7 天即提前停滑；冷启动自动 `start_app`、点击后见次数递减时额外等待跑马灯中奖弹窗收敛再复核防假绿；非周日跳过不连设备） |
| `qqreader/daily_plan.py`、`task_catalog.py`、`commands.py`、`app.py`、`scripts/run_task.py`、`daily_all.py`、配置与 MFA | 任务目录、每日去重凭据、GUI/CLI/MFA 均未注册上述两项每周任务；且 16:22 复核发现若当天 `DailyCoinsThreshold > 150`（如实机已 `174`），`reconcile_run` 与 `gui._run_serial()` 会直接豁免/跳过未完成的周任务 | 缺少按 ISO 周去重的 `weekly_success/` 凭据通道、非周日串行跳过逻辑、对应 CLI 参数，以及 `DailyCoinsCheck` 豁免边界 | `DAILY_TASKS` 与 `FORMAL_PRESET_KEYS` 新增 `SundayLotteryFlow`（默认超时 `5m`）与 `WeeklyReadingFlow`（默认单日上限 `75m`、超时 `90m`）；`daily_plan.py` 新增 `WEEKLY_TASKS`、`iso_week_key()`、`weekly_completed()`、`write_weekly_success()` 及对应核验函数，并修正 `reconcile_run()` 禁止用日常赠币豁免未完成的 `WEEKLY_TASKS`；`gui/app.py::_run_serial()` 非周日自动跳过 `SundayLotteryFlow` 不报错，且在命中 `DailyCoinsThreshold > 150` 时仅跳过常规日常任务、继续执行未完成的 `WEEKLY_TASKS`（`_should_run_final_coins_check()` 同步忽略 `WEEKLY_TASKS`）；`commands.py`/`run_task.py` 支持 `--max-daily-minutes` 与 `--force`；重建 `mfa/interface.json` 与 `mfa/resource/pipeline/qqreader.json`（`--check` 通过）；同步更新 `configs/qqreader.example.{json,yaml}`、`configs/qqreader.local.json`（不动 `captcha` 段）、`runtime/gui_tasks.json` 与 `docs/tasks.md` |
| AUTO-MAS `scripts.yaml` | `原生 · QQ阅读(General)`（`c9f34e4d-423e-42bc-bc41-6b2ba27ecddd`）原 `HardTimeLimit: 180` 分钟，叠加周阅读补读（~53–61m/日）极易撞 180m 硬杀线 | 未给周阅读补读预留外层硬超时余量 | 通过 AUTO-MAS 本地 HTTP API (`127.0.0.1:36163/api/scripts/update`) 将 `HardTimeLimit` 从 `180` 调至 `240` 并确认回读与 `scripts.yaml` 落盘一致（`RunTimeLimit: 60` 不变） |

**改动文件**：`qqreader/tasks/weekly_reading.py`（新增）、`qqreader/tasks/sunday_lottery.py`（新增）、`scripts/run_weekly_burst.py`（新增）、`qqreader/daily_plan.py`、`qqreader/gui/task_catalog.py`、`qqreader/gui/commands.py`、`qqreader/gui/app.py`、`scripts/run_task.py`、`scripts/daily_all.py`、`configs/qqreader.example.json`、`configs/qqreader.example.yaml`、`mfa/interface.json`、`mfa/resource/pipeline/qqreader.json`、`docs/tasks.md`、`tests/test_gui_task_catalog.py`、`tests/test_daily_coins_success_20261205.py`、`tests/test_weekly_reading_and_sunday_lottery_20261222.py`（新增 21 项回归）、`CHANGELOG.md`；本机未入库文件同步更新 `configs/qqreader.local.json`（`captcha` 段未动）、`runtime/gui_tasks.json`、`D:\AUTO-MAS-runtime-v5.8.0\portable\config\scripts.yaml` 并注册 Windows 计划任务 `QQReader-WeeklyBurst0030`。
**验证**：
- `py_compile` 改动文件通过；`scripts/build_mfa_interface.py --check` 返回 0；
- `scripts/run_weekly_burst.py --dry-run --force` 返回 0（`calendar_iso_week=2026-W52`、`today_daily_done=true`、`session_cap_minutes=210`、`running_game_vms=[]`）；
- `QQReader-WeeklyBurst0030` 计划任务回读确认 `State=Ready`、`TriggerStart=2026-12-22T00:30:00+08:00`、`NextRunTime=2026/12/23 0:30:30`、`ExecLimit=PT4H30M`；
- 定向回归（`test_weekly_reading_and_sunday_lottery_20261222.py` 21 项 + `test_daily_coins_success_20261205.py` 11 项 + `test_gui_task_catalog.py` 11 项 + `test_mfa_interface.py` 16 项 + `test_daily_plan_history.py` 8 项）：67 passed, 0 failed；
- 全量 `pytest tests -q --tb=short` 与改动前基线逐项比对：`BASE_FAILS=16`, `CUR_FAILS=12`, **`NEW_FAILURES=0`**（1276 passed, 12 failed, 7 skipped，共 1295 项；注：首轮跑全量时 `test_forced_wrapper_stop_leaves_source_pipeline_byte_identical` 偶发抖动失败，随后单跑、配对跑及重跑全量均通过）；
- 实机端到端（MuMu 12 实例 4，`127.0.0.1:16512`，AUTO-MAS 12:21:37 10/10 结束后执行）：
  1. `SundayLotteryFlow` 默认周二门禁：`exit=0`（`0.4s`，`[outcome] SKIPPED` 非周日业务日跳过）；
  2. `SundayLotteryFlow --force` 冷启动桌面实机识别：`exit=0`（`45.8s`，自动拉起 QQ 阅读进入底部 `抽奖回馈礼献不停`，精准识别 `每周5天听书30分钟:NOT_ELIGIBLE(0/1)` 与 `本周签满7天:NOT_ELIGIBLE(0/2)`，零误点 `本月签满10天`/`连续签到180天`，存证 `configs/runtime/screenshots/sunday_lottery_20261222_124634_*.png`）；
  3. `WeeklyReadingFlow --minutes 3` 实机闭环：`exit=0`（`233.0s`，读取周阅读剩余 `527` 分钟 → 阅读《宇智波》3 分钟 → 福利页实证 `527 → 524` 分钟，存证 `weekly_reading_20261222_124719_before/after.png`，短时试跑未写 `daily_success`/`weekly_success`）；
  4. 收尾已确认关闭 MuMu 实例 4（`shutdown_ok=true`，零残留进程），`configs/qqreader.local.json` 的 `captcha` 段与备份一致（`slider=slide` 未改动）。
**未覆盖 / 遗留**：周日真实消耗 3 次抽奖（跑马灯中奖弹窗关闭与 `抽奖(0/2)→(1/2)→已抽奖`、`每周5天听书` 达标按钮文字）与每周阅读跨过 600 分钟真实领 `+100赠币` 分支当前仅由单元测试覆盖，待本周日（2026-12-27）自然批次实跑确认；工作区含 2026-12-01~18 既有未提交修改，按仓库规范未提交、未推送、未合并。
**分支**：`antigravity/tune-timeouts-20261129`（未新开/切换分支，未提交、未推送）
**回滚**：对照备份快照 `C:\Users\ws\.gemini\antigravity\brain\a244fac1-0031-462e-8032-5c3cb28ba624\scratch\backup_20261222\` 逐文件恢复（含 `scripts.yaml` 的 `HardTimeLimit: 180`），并删除两个新任务模块与新测试文件。

---

## 2026-12-18 · 根治每日听书 ADB 端口分裂、书架跨屏选书误入福利页、35 分钟断流与领奖滚动假阴性

**触发**：用户反馈 QQ 阅读自动听书持续失败；核查 2026-12-11 / 12-17 / 12-18 批次日志与 `configs/runtime/logs/maafw.log`，以及 21:24 / 21:38 / 22:24 三轮 MuMu 12 实例 4（`127.0.0.1:16512`）实机复现现场。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `scripts/run_maa_ad.py`（ADB / 看门狗） | 12-17 与 12-18 连续两次在启动 2s 内报 `MAA controller connection failed: 4000`；播放页期间若中途暂停无感知；MuMu 12 浮层 `app.lawnchair/...AddItemActivity` 会遮挡 `mCurrentFocus` | `_ensure_adb_online()` 硬设 `ANDROID_ADB_SERVER_PORT=5038` 与外层 5037 daemon 分裂抢占 `127.0.0.1:16512`，且连接无重试与 `sys.boot_completed` 等待；看门狗未穿透 `Window #` 浮层检测 `QRAudioFlutterActivity` | 移除 5038 环境变量覆盖，统一复用 5037 daemon，增加 `disconnect/connect` + `sys.boot_completed=1` 轮询与 `_connect_controller_with_retry(retries=3)`；新增 20s ADB 保活 + MediaSession（包边界正则 `_QQ_MEDIA_STATE_RE`）看门狗与 `_is_audiobook_playing_foreground()`，确认在 `ReaderPageActivity`/`QRAudioFlutterActivity` 且 `state in (1,2)` 时发送幂等 `KEYCODE_MEDIA_PLAY(126)` 恢复 |
| `scripts/run_task.py`（书架滚动与运行时覆盖） | 新加两本书把《全职法师》挤到第 3 行被底栏裁切时，`AudiobookFindBook` 未命中直接跳到 `AudiobookOpenFirstShelfBook`，实机点 `[290, 180]` 误入本周阅读福利页并超时 `status=4000`；结尾盲点 `[360, 1080]` 易误触发重播 | 无跨屏向下滚动节点；`AudiobookOpenFirstShelfBook` 沿用失效固定坐标 `[290, 180]`（当前 UI 对应顶部福利横幅） | 不改仓库外受测锁定的 `qq_reader_trial.json` 原件，而在 `_apply_audiobook_runtime_overrides()` 临时运行资源包注入有界节点 `AudiobookScrollShelf`（`max_hit=3`），限定 `AudiobookFindBook` ROI `[0, 120, 720, 1070]`，并将 `AudiobookOpenFirstShelfBook` 改为 OCR 匹配真实书籍进度 `\d+章/\d+章|未读`（`roi=[0, 420, 720, 770]`，`target_offset=[0, -150, 0, 0]`）；`AudiobookPauseAfterTrial` 改为幂等 `ClickKey 127`；开播前调 `_prepare_audiobook_shelf()` 做 `READY`/验证码预检；≥25 分钟非超时子流程失败时仍尝试兜底停播领奖 |
| `qqreader/reward/nav.py` / `qqreader/tasks/audiobook_reward.py` | 1）下滑找书后退回书架时顶部领币卡滚出视野，导航误判 `未知页` 耗时 30s；2）福利页顶部的「本周签满5天+优惠券x2」误命中 `_BOTTOM_REWARD_MARKERS("本周签满")`，导致 `claim_audiobook_rewards` 在顶部连向上滑 12 次停在 164 币；3）`_QQ_MEDIA_STATE_RE` 跨包匹配其他播放器，暂停未重试；4）贴底裁切听书行未轻推 | `nav.py` 未识别无顶部入口卡的已滚动书架；`audiobook_reward.py` 底部关键词过宽且未排除 `at_top` | `nav.py` 新增 `_is_scrolled_shelf()`（识别左上角「书架」+ `\d+章/\d+章`/底栏）并在 `goto_reward_page_result` 最多上滑 3 次回顶（实机实现零 `nav_diag` 一次直达）；`audiobook_reward.py` 收紧 `_BOTTOM_REWARD_MARKERS` 为精确尾部标记并强制 `not at_top`，补全 `_QQ_MEDIA_STATE_RE` 边界、3 次幂等暂停重试、12 步双向滚动与贴底行轻推、`audiobook_reward_*_before/after.png` 非致命存证 |
| `qqreader/daily_plan.py` / `scripts/run_task.py` | 独立运行 `DailyAudiobookFlow` 或 `ClaimAudiobookReward` 领奖确认后不落盘完成凭据，导致同日复跑不会幂等跳过 | 缺少 `verified_audiobook_receipt()` 校验，且两入口未调用 `write_success()` | `daily_plan.py` 新增 `verified_audiobook_receipt()` 接入 `completed_today()`；`run_task.py` 新增 `_record_audiobook_success()`，在 `DailyAudiobookFlow`（`>=30m`）及 `ClaimAudiobookReward` 确认已领后落盘 `records/daily_success/DailyAudiobookFlow_*.json` |

**改动文件**：`scripts/run_maa_ad.py`、`scripts/run_task.py`、`qqreader/tasks/audiobook_reward.py`、`qqreader/reward/nav.py`、`qqreader/daily_plan.py`、`tests/test_audiobook_stability_20261218.py`（新增 14 项单元测试）、`CHANGELOG.md`。
**验证**：
- `py_compile` 检查 6 个文件通过；`pytest tests/test_audiobook_stability_20261218.py -v`：14 passed；
- 定向 12 个听书与任务主链测试文件：110 passed, 0 failed；
- 全量 `pytest tests -q --tb=no`：与 `_agentcheck_20261211/compare.log` 历史基线对比 `new_failures = 0`（16 项均为既有基线失败）；
- 实机端到端（MuMu 12 实例 4，`127.0.0.1:16512`）：
  1. 完整 35 分钟连续播放验证（21:38:27–22:16:45）：`AudiobookScrollShelf` 下滑书架选中《全职法师》，`QRAudioFlutterActivity` 连续播放 35 分钟（`21:39:44 -> 22:14:48`，`status=3000`），`pause_audiobook` 确认停止播放；
  2. 修复福利页滚动后全流程验收（22:23:49–22:26:39，`elevated_exit=0`）：`DailyAudiobookFlow --minutes 1`（`exit=0`，零 `nav_diag`）成功领取「每日听书30分钟 +20赠币」（截图 `audiobook_reward_20261218_222614_before/after.png` 实证 `今日已获赠币 164 → 184`、听书行变为 `已领20赠币 / 明日再来`）；`ClaimAudiobookReward`（`exit=0`）落盘 `configs/runtime/records/daily_success/DailyAudiobookFlow_20261218_222631_236797.json`；复跑 `DailyAudiobookFlow --minutes 35` 在 `0.69s` 内幂等跳过（`exit=0`）；MuMu 实例 4 彻底关停（`shutdown_ok=true`，零残留进程与 5038 端口）。
**未覆盖 / 遗留**：MuMu 12 上真实中途外部音频抢占 pauses 由看门狗自动 `keyevent 126` 恢复分支由单元测试覆盖；工作区含 2026-12-01~18 既有未提交修改，按仓库规范暂不提交或推送。
**分支**：`antigravity/tune-timeouts-20261129`（未新开/切换分支，未提交、未推送）
**回滚**：对照 `git diff` 与会话草稿备份快照 `scratch/backup_20261218/` 逐文件恢复（未改动任何滑块验证码文件）。

---

## 2026-11-29 · 调优全链路任务超时、补齐子进程强控并增加广告无结算空转熔断

**触发**：用户反馈 QQ 阅读自动化脚本在任务失败时往往空跑远超正常完成耗时；复核近期 150+ 次真实 `daily_*.json` 运行记录与 `runtime/logs/daily/ads_daily.log` 发现多项明显失配：外部应用正常仅 0.75–0.95 分钟却配 30–40 分钟超时；阅读正常 37.1–39.1 分钟却在失败时无超时强控跑至 73.7 分钟（且配置为 90 分钟）；游戏正常 23.0–26.6 分钟而失败超时空等 35.2–40.1 分钟；主广告正常中位 13.3 分钟（最大 26.6 分钟），但在 11-27/28/29 连续命中无二次计时邀请页 `AD_INVENTORY_UNAVAILABLE` 时外层空转 36 轮耗尽 31–45 分钟。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 任务目录 / MFA / 配置文件 | 多项任务默认超时远超实机正常耗时，1 分钟试跑预设不缩减超时，动态规划缓冲偏大 | `task_catalog.py` / `configs/qqreader.example.*` / `loader.py` 沿用早期保守值（阅读 50–90m、听书 50m、游戏 35m、广告 45m、等级广告 30m、外部应用 30m、领奖 10m）；`apply_daily_preset(formal=False)` 与 MFA `1 分钟试跑` 未覆盖 `timeout_minutes` | 依据实机分布加合理余量统一收紧默认值：阅读 `43m`（2580s）、听书 `42m`（2520s）、游戏 `30m`（1800s）、主广告 `30m`（1800s）、等级广告 `15m`（900s，单条上限 `180s→120s`、每项最多 `12→6` 次）、外部应用 `5m`（300s）、领奖 `4m`（240s）；新增 `TRIAL_TIMEOUT_MINUTES = 6` 同步覆盖 GUI 与 MFA 1 分钟试跑并重建 `mfa/interface.json` / `mfa/resource/pipeline/qqreader.json`；动态计划超时缓冲收紧为听书/游戏 `missing+12`、阅读 `seg+8`；同步更新本机 `runtime/gui_tasks.json` 与 `configs/qqreader.local.json`（不入库，不动 `captcha` 段） |
| `scripts/run_task.py` 超时强控与缺失导入 | 阅读/听书失败卡死可无限空跑（实机最高 73.7m）；广告超时分支触发时会因缺少 `os` / `EXIT_TIMEOUT` 抛 `NameError`；外部应用与等级广告超时退出码未统一映射为 `11` | `_run_reading_task` 与 `_run_legacy_task_in_resource` 未消费 `--timeout-minutes`；顶部遗漏导入 `os`、`EXIT_TIMEOUT`、`RewardCaptchaBlocked`；命令行缺省 `--timeout-minutes` 固定 30m 未读取配置或目录默认值 | 补齐缺失导入；新增 `_resolve_timeout_minutes`（CLI > `config.tasks` > 任务目录）与 `_kill_process_tree` / `_task_timeout_scope`；为 `_run_reading_task` 增加 `Popen + wait(timeout)` 整树强杀、为 `_run_legacy_task_in_resource` 增加定时看门狗（保持无超时直调时 `test_issue13_legacy_timeout.py` 契约不变）；将 `DailyExternalAppFlow` 的 `TimeoutError` 与 `DailyLevelAdFlow` 的 `LEVEL_TIMEOUT` 统一映射为 `EXIT_TIMEOUT (11)` 并记录 `outcome=TIMEOUT`；给 `DailyAdFlow` 透传 `--ad-timeout-minutes` |
| `scripts/mvp_daily.py` 广告空转熔断 | 广告库只下发无二次计时邀请页时，外层仍逐轮拉起 36 次子进程空跑 31–45 分钟；单轮子进程超时长达 480s（8 分钟） | `step_ads` 仅对 `rc in (2, 3, 5, 23)` 短路，未对连续 `AD_INVENTORY_UNAVAILABLE` 或连续单轮超时设熔断；`_decode_console` 对测试桩 `str` 输出不兼容 | 新增 `AD_ROUND_TIMEOUT_SECONDS = 270`（4.5m）、`AD_INVENTORY_CONSECUTIVE_LIMIT = 3`（连续 3 轮无增长且返回 `AD_INVENTORY_UNAVAILABLE` 即提前结束并返回 `ok=False, rc=4`，普通干广告仍正常重试）、`AD_ROUND_TIMEOUT_CONSECUTIVE_LIMIT = 2` 与整段总超时 `--ad-timeout-minutes`（默认 `30.0`）；兼容 `bytes`/`str` 控制台输出（顺带修复 4 项 `test_daily_20261109.py` 旧失败） |
| `scripts/daily_all.py` / `scripts/auto_read_30min.py` | `daily_all.py` 对所有任务硬编码 `--timeout-minutes 40`，连 50 秒完成的外部应用也给 40 分钟；`auto_read_30min.py` 内置领奖超时 10–12 分钟 | 缺少按任务映射超时的函数 | `daily_all.py` 新增 `task_timeout_minutes()` 按任务及 `--game-minutes`/`--minutes` 动态给超时；`auto_read_30min.py` 领奖子调用收紧至 `4m / 5m` |

**改动文件**：`qqreader/gui/task_catalog.py`、`qqreader/mfa/interface.py`、`qqreader/gui/dynamic_plan.py`、`qqreader/config/loader.py`、`qqreader/tasks/ad.py`、`qqreader/tasks/level_ad.py`、`qqreader/tasks/external_app.py`、`scripts/run_task.py`、`scripts/mvp_daily.py`、`scripts/daily_all.py`、`scripts/auto_read_30min.py`、`configs/qqreader.example.json`、`configs/qqreader.example.yaml`、`mfa/interface.json`、`mfa/resource/pipeline/qqreader.json`、`docs/tasks.md`、`tests/test_timeout_tuning_20261129.py`（新增 14 项回归）、`tests/test_gui_task_catalog.py`、`tests/test_config.py`、`CHANGELOG.md`；本机未入库文件同步更新 `runtime/gui_tasks.json`、`configs/qqreader.local.json`。
**验证**：
- 定向 15 个测试文件（含新增 `tests/test_timeout_tuning_20261129.py` 14 项及 `test_mfa_interface.py`、`test_issue13_legacy_timeout.py`、`test_daily_20261109.py`、`test_extra_tasks_20261029.py` 等）：183 passed, 1 skipped, 0 failed；
- `scripts/build_mfa_interface.py --check` 返回 0；本机 `configs/qqreader.local.json` 与 `runtime/gui_tasks.json` 回读校验通过；
- 全量 `pytest tests -q`：1147 passed, 14 failed, 6 skipped（基线 20 失败 → 降至 14 失败，新增失败 0，修复 6 项既有失败；剩余 14 项均为既有历史用例）；
- 实机：未实机验证（未启动模拟器或跑每日批次）。
**未覆盖 / 遗留**：未在 MuMu 实机验证超时触发与 1 分钟试跑；`D:\GameFlow\config\workflow.json` 外层步骤 `run_qq_reader_daily` 仍为 `18000s`（5h），按仓库规则未改动 GameFlow 调度配置；14 项既有历史测试失败待后续专项清理。
**分支**：`antigravity/tune-timeouts-20261129`
**回滚**：`git revert <commit>`（本机 `runtime/gui_tasks.json` 与 `configs/qqreader.local.json` 按上表原值恢复）。

---

## 2026-11-28 · 仓库整理、双线合并、AI 快速上手提示词与 Windows 整合包发布

**触发**：用户要求整理本地 QQ 阅读自动化脚本、打包并上传到 GitHub 仓库 `sdxdsadx/MaaQQReader`，并配置快速上手提示词降低新用户部署门槛。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 仓库卫生与双线整合 | 本地 `E:\MaaQQReader`（含 2026-10-27 至 2026-11-28 实战修复）长期滞留在 `dcac7bf` 脏工作区，散落 22 个 `.bak*`、`_agent/` 与探测脚本；远端 `master`（`a55b089`）含 2026-10-28 可移植适配但也混入 476 个临时调试脚本及 `runtime/screenshots/ad_watch/captcha_now.png` | 原远端 URL 残留已失效的 `ghfast.top` 前缀，导致本地与远端分叉且未及时整理入库 | 修复远端为直连 `https://github.com/sdxdsadx/MaaQQReader.git`；基于 `master` 开分支合并本地全量实战修复（`daily_plan.py`、`emulator_cleanup.py`、`level_ad.py`、`external_app.py`、`audiobook_reward.py`、`mvp_ad_flow.py`、`mvp_daily.py`、`adb_guard.py`、`live_captcha_auto.py`、2026-11-28 `CREATE_NO_WINDOW` 防黑框）与远端可移植能力（多模拟器自动发现、分辨率/DPI 检查、静止画面安全挂机、QQR-55 阅读中断防误点、legacy 资源隔离）；清理 476 个冗余调试脚本、`.bak*`、`_agent/` 并取消跟踪 `runtime/screenshots/ad_watch/captcha_now.png` |
| 可移植与一键环境配置 | `mvp_ad_flow.py`、`mvp_daily.py` 写死 `E:\MaaQQReader`；听书依赖被忽略的 `_backup_old_project_*`；示例配置相对路径落入 `configs/runtime/` | 历史本机路径未动态解析；缺少新用户初始化入口 | 改为 `Path(__file__).resolve().parents[1]`；新增便携听书运行器 `scripts/run_maa_ad.py`（`run_task.py` 优先发现并兼容旧目录）；新增 `scripts/setup_env.py`（只读体检、`--create-venv`、`--install-deps --mirror`、`--init-config`、`--doctor`）；`configs/qqreader.example.json/.yaml` 改用 `../dev` 与 `../runtime/...` 相对路径；`启动QQReaderGUI.cmd` 保留内置 Tkinter GUI 默认入口与 `QQREADER_AUTOMATED=1` 兼容，同时集成多模拟器自动发现与 `mfa`/`classic` 参数 |
| 快速上手提示词与 Skill | 新用户或 AI 助手缺少结构化上手指引 | 仅有人工文档，缺少面向 AI 编程助手的即拷即用提示词与 Skill | 新增 `PROMPTS.md`、`prompts/01~05-*.md`（安装体检 / 书目与 1 分钟试跑 / 每日定时 / 故障诊断 / 二次开发）与 `.claude/skills/qqreader-quickstart/SKILL.md`，更新 `README.md` 顶部一键上手入口 |
| Windows 发布打包 | 旧 `package_release.py` 硬编码 09-23 版本与固定盘符，且不含新核心脚本与提示词 | 未随最新架构升级 | 重写 `scripts/package_release.py`（参数化 `--version`、显式脚本白名单、自动附带 `dev/` 运行时与提示词、`MANIFEST.sha256.json` 与个人文件拦截门禁，修正路径前缀过滤避免误排 `qqreader/runtime/`） |

**改动文件**：`README.md`、`PROMPTS.md`、`prompts/01~05-*.md`、`.claude/skills/qqreader-quickstart/SKILL.md`、`AGENTS.md`、`CHANGELOG.md`、`.gitignore`、`requirements.txt`、`启动QQReaderGUI.cmd`、`configs/qqreader.example.json`、`configs/qqreader.example.yaml`、`mfa/interface.json`、`qqreader/`（`daily_plan.py`、`emulator_cleanup.py`、`page/feature_keys.py`、`reward/nav.py`、`runner/runner.py`、`tasks/{ad,ad_corner,audiobook_reward,defaults,external_app,game,level_ad,reading_reward}.py`、`gui/{app,dynamic_plan,task_catalog}.py`、`config/{loader,model}.py`、`maa/adb.py`、`runner/handoff.py`、`workflow.py`）、`scripts/`（`setup_env.py`、`run_maa_ad.py`、`package_release.py`、`run_task.py`、`daily_all.py`、`auto_read_30min.py`、`dynamic_plan.py`、`adb_guard.py`、`live_captcha_auto.py`、`live_sendevent.py`、`mvp_ad_flow.py`、`mvp_daily.py`、`win_capture.py`；删除 476 个临时调试脚本）、`tests/`（新增 `test_release_and_quickstart_20261128.py` 与 10–11 月全量回归测试/夹具；更新 3 处 `.bak` 文件存在性旧断言为源码符号断言）。
**验证**：
- 定向回归 22 个测试文件（含新 `test_release_and_quickstart_20261128.py`、多模拟器/分辨率/冻结安全网/MFA/阅读中断/广告与等级页全量回归）全部通过；
- 全量 `pytest`：20 failed, 1127 passed, 6 skipped in 48.12s（合并前基线 22 失败 → 合并后降至 20 失败，新增失败 0，且修复 2 项既有失败；剩余 20 项均为既有历史/缺少 PIL 断言）；
- 发布包 `dist/QQReader-2026.11.28-windows.zip` 解压至含中文与空格路径实测：`py_compile` 全过、`setup_env.py --json` 返回 0（`ok=true`、`maa_runtime_ready=true`）、包内 `test_release_and_quickstart_20261128.py` 7/7 通过；
- 实机：未重新启动模拟器跑每日流程（本机现有 `configs/qqreader.local.json`、`runtime/`、`.venv/`、`dev/` 保持完好且校验可正常加载）。
**未覆盖 / 遗留**：本次未实机重跑 1 分钟试跑；20 项历史遗留单元测试失败（如 40/35 秒广告断言、缺少 `PIL`、`mvp_daily` 测试桩 bytes/str 类型差异）留待后续专项清理。
**分支**：`antigravity/organize-package-prompts-20261128`（合并至 `master` 并发布 Tag `v2026.11.28-quickstart`）。
**回滚**：`git revert -m 1 <merge-commit>`；本地另留保护分支 `backup/20261128-pre-organize`。

---

## 2026-11-27 · 等级 coin「隐私政策未同意」独立失败码 + 无二次计时邀请落地页提前收敛

**触发 / 现象**：批次 `daily_20261127_080804_287a2c36`（08:08–10:38）5 成功 / 2 失败。①每日等级广告 `gui_DailyLevelAdFlow_20261127_103335`（10:33:35→10:37:46，exit=2）判 `LEVEL_REWARD_NOT_CONFIRMED`；记录 `configs/runtime/records/DailyLevelAdFlow_20261127_103746.json` 与截图 `screenshots/level_20261127_103337_coin_LEVEL_REWARD_NOT_CONFIRMED.png` 都停在「等级福利」页，coin 行下方印着「看小视频领奖，请同意广告推荐隐私政策」，赠币/听书券/漫画券各行仍是「领取」。②每日广告 `gui_DailyAdFlow_20261127_094757`（09:47:57→10:32:58，exit=11 独立超时，跑满 45 分钟被包装器停进程）：`runtime/logs/daily/ads_daily.log` 29 次调用逐轮相同——点「立即观看」后焦点是 `com.qq.reader.activity.WebBrowserForFullScreenContents`（不是 `com.qq.e.tg.ADActivity`），点「立即参与」落到「得10天 再得10天 / 第1位 / 300天会员 / 邀朋友,最高得 / 好友需为QQ阅读新用户」这页，二次计时从未启动，等 40 秒回容器，礼物 (0,12)→(0,12)、赠币 90→90。
**根因**：① 等级页对「点完广告位、等满 15 秒仍未拉起」只会回一句 `等级广告未拉起`，外层按「已回等级页 → 换下一条」处理，12 次尝试全撞同一前置条件；同意隐私政策属平台合规动作、脚本不能代点，所以这类轮次本质不可能完成。② 邀请类落地页既没有计时行也没有单页浏览标记，旧记账链拿不到创意签名（每轮 `素材记账：none（no_creative_signature）strikes=0 skip=False`），既不记 strike 也不进当日跳过名单，于是同一条素材无限空转。
**修改**：`qqreader/tasks/level_ad.py`（备份 `level_ad.py.bak_20261127`）新增 `CONSENT_NOTICE` / `CONSENT_BLOCKED_REASON` / `consent_in_text()` / `consent_required()`；`watch()` 在既有「`time.monotonic() - started >= 15` 仍未拉起」分支内、仅 `kind == "coin"` 且本帧 OCR 含该提示时返回专用原因；外层失败处理在「换下一条」之前命中该原因即 `return fail("LEVEL_CONSENT_REQUIRED", …)`，不重试、不代点同意。**该提示不能单凭存在判失败**：`tests/fixtures/level_20261110_log_ocr.json` 的正常帧同样印着它而广告真播过，所以判定必须挂在等满 15 秒之后。`scripts/mvp_ad_flow.py`（备份 `mvp_ad_flow.py.bak_20261127`）新增 `NO_TIMED_INVITE_MARKERS` / `NO_TIMED_INVITE_MIN_MARKERS=2` / `VERDICT_NO_TIMED_CREATIVE="AD_INVENTORY_UNAVAILABLE"` / `invite_landing_page()`（先排除带福利页特征的帧，因为福利容器页自己也写着「邀好友助力」，再要求同屏 ≥2 条邀请类文案）；`--mode browse` 的「计时未启动」分支在等 40 秒之前：命中就按与单页浏览型**同一套** `creative_signature` + 同一份当日跳过名单记签名（签名取补点前那一帧 `rows_landing`，补点会弹隐私政策弹窗），签名已在名单里则 `shot` + `close_skipped_creative` + `break` 当场收敛；finalize 之后新增 `VERDICT: FAIL AD_INVENTORY_UNAVAILABLE`，返回码仍为 4。PASS 判据（`settlement_verdict`、`gift_up/coin_up`）一字未改，这类落地页不计入礼物。
**测试**：新增 `tests/test_level_consent_1127.py`（6 项）与 `tests/test_ad_no_timed_creative_1127.py`（9 项），夹具 `tests/fixtures/level_consent_20261127.json`（今天失败记录的 44 个真机 OCR 框，逐字照抄）。覆盖：真机失败帧认出提示、去掉该行不认、11-10 正常帧也有该行（故不能单凭它判）、点一次「立即领取」后即判 `LEVEL_CONSENT_REQUIRED`（点击序列精确为 (125,232) 进等级页 + (619,735) 广告位，无第三次）、源码顺序守卫（识别必须在 15 秒等待之后、必须早于「换下一条」）、邀请落地页识别与福利容器页/普通视频广告负例、签名对天数名次抖动稳定、两次干净 strike 后进名单且第三次收敛、账户增长仍能洗白、关页链路不干净时不记 strike、收敛判定早于 40 秒等待、该分支不置 `granted` 且 verdict 分支在 PASS 之后返回 4。`py_compile` 两个改动文件 exit=0；全量 `pytest tests -q`：改动前 23 失败、改动后 23 失败，失败集合逐条相同、**新增失败 0**（`runtime/logs/omb_1127/reports/compare.txt`）。
**实机 probe**（独立目录 `runtime/logs/adflow_probe_1127`，未点任何广告、未启动批次、未重启模拟器）：① 只读实机帧未取到——Maa 控制器连接失败 4000（重试 3 次），按限制不动模拟器，如实记未取；② 用今天 29 轮「二次计时未启动」的实机 OCR 原文重放新逻辑：29/29 认成邀请类落地页，签名在 9–29 轮连续 21 轮完全一致（全程 3 个签名，其中两个重复出现），第 3 轮起即进跳过名单 → 当场收敛并输出 `AD_INVENTORY_UNAVAILABLE`；③ 真实额度目录 `runtime/logs/adflow` 618 个文件（含 close_ladder / deadpage 令牌与两份台账）probe 前后 sha1 逐字节一致，probe 记账全部落在 `adflow_probe_1127/creative_skip_probe/`。
**未覆盖 / 遗留**：等级 coin 的「前置未满足」只在单元测试里跑到（实机要真点广告位，本轮明确禁止刷广告）；11-26 那条 `LEVEL_PAGE_NOT_CONFIRMED` 是「等级页本身没认出来」的另一种根因，本次未改；邀请类落地页的收敛在实机只做了 OCR 原文重放，待下一次真实批次的 `ads_daily.log` 确认「素材记账 strike/skip + AD_INVENTORY_UNAVAILABLE」真的出现。
**分支 / 提交**：沿用 `codex/daily-ad-retention-20261120` 现有脏工作区，未提交、未推送、未合并（工作区含他人未提交改动）。
**回滚**：用 `qqreader/tasks/level_ad.py.bak_20261127` 与 `scripts/mvp_ad_flow.py.bak_20261127` 覆盖回去，删除 `tests/test_level_consent_1127.py`、`tests/test_ad_no_timed_creative_1127.py`、`tests/fixtures/level_consent_20261127.json`；`runtime/logs/omb_1127/`、`runtime/logs/adflow_probe_1127/` 可整体删除，不影响真实令牌。

---

## 2026-11-25 · 广告关页 X 只探 2 次 + 左上 < 同级重试 + 额度改为每次运行独立＋每日上限

**触发 / 现象**：11-23/11-24/11-25 连续 3 天同一根因。11-25 09:47 那次 DailyAdFlow 跑了 6 次关页阶梯 3 成 3 败，10:02 前就把 close_ladder 6/6、deadpage 3/3（按「日期+设备」整批记账）烧光；10:32/10:48/10:59/11:10 重跑全部 denied、attempts=0，一次没试就 FAIL（close_ladder_ledger.jsonl / bounded_restart_ledger.jsonl 原文）。每轮还先白点 8 次右上 X（素材自画假按钮，11-24 实测），约 32 秒。
**根因**：① 额度口径整天共享，一次运行烧光后当天全废；② 左上 `<` 第一次点击会被页面吃掉、第二次才关（11:29/11:31 实机两轮：uiautomator 定位的同一控件 [27,45][75,93] 第 1 次点后 Activity 不变，第 2 次点即回 WebBrowserForFullScreenContents）。旧阶梯①只在 OCR 读成「<」时才有第二个点位，读成「く」时只点 (30,53) 一次 → 正好约五成成功。
**修改**（scripts/mvp_ad_flow.py，备份 mvp_ad_flow.py.bak_20261125_111057）：新增 MAX_X_CLICKS=2，close_ad 点满 2 次 X 即进阶梯，日志/台账写 X轮数；close_ladder 重写阶梯①②：每次点击前重新定位（新增 uia_left_close_nodes/parse_uia_left_close_nodes 用 uiautomator dump 的 clickable bounds 优先，OCR 补充，固定点兜底，find_back_button 补认「く」），新增 _ladder_try 点后 0.6s 读 Activity 再 OCR 复核，同级 2 次都失败才降级 BACK（同样 2 次）再 HOME+am start，台账 steps 逐次记 activity 前后对照与失败原因；新增 RunDailyBudget：close_ladder 每次运行 3 次＋每日 12 次、deadpage 每次运行 2 次＋每日 6 次，O_CREAT|O_EXCL 令牌，11-25 之前的旧批键令牌计入当日上限；被拒时台账写 budget_scope=run/daily、attempted=false、status「当天额度已耗尽，需人工重置」，exit=23 保留；residue 不动；_main 新增 --ledger-dir（默认 LOG_DIR）与 --run-id。PASS 判据未改。
**测试**：新增 tests/test_ad_quota_ladder_20261125.py（19 项，pytest/unittest 两头可跑）。按新契约改 2 处既有断言（备份 .bak_20261125）：test_ad_bounded_restart_20261123.py 的点击次数 9/2→5/3，test_ad_single_page_ladder_20261124b.py 的「OCR 点位不许点」→「先 OCR 点、同级换固定点」。全量 pytest 改前 783 项 22 失败、改后 802 项 22 失败，失败集合相同、新增失败 0（runtime/logs/adflow/fix_20261125/pytest_compare.txt）。
**实机**：MuMu 实例 4（原为关机，用 MuMuManager control -v 4 launch 拉起），--ledger-dir runtime/logs/adflow/probe_20261125，2 轮真广告即停：r1 礼物 3/12→4/12、赠币 120→130（关页后弹安全验证，求解 1 轮 SOLVED）；r2 礼物 4/12→5/12、赠币 130→130（该格奖品为卡牌券）。两轮都是阶梯①第 2 次点击关页，X 阶段 8 秒（原 32 秒）。真实令牌目录前后一致。
**未覆盖**：BACK / HOME 级、deadpage 重启、每日上限拒绝只由单元测试覆盖；GameFlow 06:00 批次未实跑新代码。
**分支 / 提交**：codex/daily-ad-retention-20261120 工作区，未提交（mvp_ad_flow.py 仍是未跟踪文件且含 11-20 起他人未提交改动，单独提交会混入无关内容），未推送、未合并。
**回滚**：用 scripts/mvp_ad_flow.py.bak_20261125_111057 覆盖回去，删除 tests/test_ad_quota_ladder_20261125.py，两份测试用 .bak_20261125 还原；probe_20261125 目录可整体删除，不影响真实令牌。

---

## 2026-11-22 · 工单C独立venv与专用CLI实跑取证

**触发 / 根因**：用户选择独立venv，禁止向uv共享基座装包；此前缺OpenCV/numpy导致专用CLI未实际滑动。今日旧单又引入重复inline求解路径，按C单恢复原专用CLI。
**环境 / 配置**：uv命令不存在，使用基座-m venv重建工程.venv，include-system-site-packages=false；仅在venv安装opencv-python-headless 5.1.0.95/numpy 2.5.5，import回读5.1.0 2.5.5。pip本地缓存临时文件卡住，使用本次--no-cache-dir完成安装，未换源/代理或升级pip。基座包清单前后不变。configs/qqreader.local.json仅machine.python_executable指向E:/MaaQQReader/.venv/Scripts/python.exe。
**代码**：mvp_ad_flow.py删除resolve_captcha与_round重复实现，步骤7/残留验证码只调用live_captcha_auto.py子进程（6轮/settle2.5），日志唯一CAPTCHA_PATH；CLI返回0仍需新帧非空OCR确认消失。live_captcha_auto.py仅补独立截图目录和OCR/轨迹坐标日志，不改检测算法。defaults.py的非manual守卫保留。新venv无权写旧D:/GameFlow/logs，两段mvp日志迁到工程runtime/logs，不改系统权限；实跑新退出弹窗“现在离开没有奖励哦/坚持退出”按真实OCR补识别，恢复上午browse/35秒入口，撤销今天临时video模式。非重试21/130与12/12要求不变。
**验证**：venv compileall=0，49项定向回归0失败，专用CLI6项及新真实弹窗先红后绿。首两次实跑分别PermissionError退出1、残留广告入口失败退出1，全部留档未改判。第三次19:31:07启动，19:32:38第一轮实测233px，从(168,819)到(401,821)，验证码消失，礼物0/12→1/12、赠币90→100；继续等待完整12/12，不能将中间结果当完成。完整证据/时间见D:/GameFlow/logs/codex_report_20261122.md。
**范围**：只启动MuMu4，启动前0—5及雷电全部关闭；未关其它实例或停其它任务。AUTO-MAS emulators.yaml及两个保护脚本哈希不变；没有改MaiBot/AstrBot配置/数据。
**分支 / 提交**：codex/daily-ad-retention-20261120，未提交/推送/合并，保留既有脏工作区。
**回滚**：按报告恢复QQ解释器字段和本次脚本差异；独立venv无使用进程时可移除重建，不能卸载或更改共享基座包。

---

## 2026-11-22 · 更正验证码约束并接回专用滑块求解

**触发 / 根因**：用户及 CODEX_TASK_20261122_CAPTCHA_FIX.md 明确作废当天旧单的禁止自动滑块约束。默认任务装配仍报“自动求解器尚未实现”，广告实际OCR咽喉则直接阻塞，现有专用求解器没有接上。
**修改**：configs/qqreader.local.json仅 captcha.solver manual→slide；qqreader/tasks/defaults.py提前构造recognizer/recovery，非manual且无注入guard时调用现有build_default_captcha_guard，使用广告契约captcha_condition及配置max_attempts，manual和注入guard保留。scripts/mvp_ad_flow.py所有验证码分支共用resolve_captcha，复用slide.detect_slide和live_sendevent拟人轨迹/现有device_scale；每轮新帧重检测，最多配置轮数，滑后2.5秒新帧OCR复查，空OCR不当通过；异常或耗尽存帧返回21。保留禁止36次快重试、非重试退出码21/130和12/12业务验收；求解失败后的人工兜底与现场保留继续有效。
**验证**：配置解释器compileall退出0，imports OK；新增10项接线回归与相关合计49项定向回归全通过。覆盖真实验证码OCR文本、求解后重新观测、两轮不同帧检测/坐标换算、异常exit21、manual、guard构造/注入、广告关闭/福利页共同入口。原“必须报未实现”断言改为构造VerifyingCaptchaGuard；该pytest模块因缺pytest未执行，同功能有新增unittest覆盖。实际解释器缺pytest、cv2、numpy，未安装依赖，不能宣称滑块在当前环境可运行成功。
**实机 / 未覆盖**：实机未跑：模拟器时段由 AUTO-MAS 排。本轮不启动、不关闭模拟器，不停其它任务，不触碰AUTO-MAS配置；未验证真实轨迹接受率、滑块消失、广告结算/12/12。
**分支 / 提交**：codex/daily-ad-retention-20261120，保留已有脏工作区；未提交、未推送、未合并。
**回滚**：仅撤销本条三处接线及对应回归/文档差异，保留其他既有修改；manual为可选配置，不再声称用户禁止自动滑块。

---

## 2026-11-22 · 广告验证码立即停机并阻止快速入口重试

> 历史记录：其中“禁止自动滑块、必须manual”的旧约束已被当日19:00更正派单作废，以顶部接线修复为准；仅保留解不掉时21及不快速重试的兜底。

**触发 / 根因**：GameFlow1547广告第一轮基线已解析(0,12)且启动视频; 创意落地网页失败, 返回后出现验证码。旧子流程硬编码调用自动滑块求解器, 验证码返回3又被每日编排连续重试36次, 均未再进入视频且无结束计数。
**修改**：scripts/mvp_ad_flow.py在每次OCR识别验证码后立即保存当帧并抛阻塞, 主入口返回21; 删除自动滑块调用, 同时拦住任何--allow-restart路径。scripts/mvp_daily.py原样传播验证码并停掉后续段, 入口/设备返回2或3时停止本轮而非快速重试; 日常广告使用既有video模式, 减少第三方创意页跳转, 保留35秒等待与当前福利页12/12验收。本机configs/qqreader.local.json验证码策略设为manual。
**GUI/清理**：qqreader/gui/app.py在BLOCKED_BY_CAPTCHA时保留模拟器现场, 禁止结束清理关机; 其他状态维持原清理。GameFlow外层关机仅成功后执行, 避免验证码时强制关机。
**验证**：真实0/12文本解析用例原码已通过, 三条阻塞/重试缺陷先失败后修复; 实际运行解释器32项定向回归通过, 包括验证码现场保留与正常清理回归。pytest未安装, 未安装依赖, 未宣称全量通过。今日实跑结果待报告追加。
**未覆盖**：视频广告、满额及人工验证码交接待今日实跑; 不把验证码背景数字或历史凭据当成功。
**分支 / 提交**：保留现有未提交改动; 本条未提交、未推送、未合并。
**回滚**：仅撤销本条两个广告脚本及新增回归/夹具; 本机manual策略为用户硬约束, 不能自动恢复slide。

---


## 2026-11-21 · 等级广告失败留证与每日退出清理

**触发与根因**　AUTO-MAS 调用 GameFlow 单项实机运行 1529、1530 时，等级页未确认就终止，任务记录也没有截图或 OCR。旧代码只用一次 OCR 判断等级页是否已加载。复测 1531 进入积分广告后，又发现拼多多抽奖页上的「恭喜获得」促销文案会挡住第三方落地页识别。

**修改**　`level_ad.py` 对未确认的等级页做短时复查，确认拼多多抽奖层后沿用已有的定时返回路径；失败记录包含具体阶段、分项、截图和 OCR。赠币在返回等级页核对后才写新凭据，积分继续要求对应任务行确认完成。`scripts/run_task.py` 把分项失败原因写入记录并回传 GUI 串行记录。

**清理**　`qqreader/gui/app.py` 关闭窗口时先等待本次任务退出，再核对配置的 MuMu 实例；清理未确认记为 `MUMU_SHUTDOWN_UNCONFIRMED` 并阻止成功退出。`emulator_cleanup.py` 先确认 Android 和虚拟机已停，再按 MuMu 安装路径、实例参数、启动时间核对本次遗留的设备进程。

**独立入口**　`启动QQReaderGUI.cmd` 为直接运行补上默认本机配置，移除 GameFlow 解释器回退。无人值守时由 GUI 接管模拟器启停，配置错误时记录 `CONFIG_NOT_LOADED` 并退出。本机配置改用已安装、支持 Tk 的独立 CPython。

**验证**　GameFlow 1531 复测保存了广告超时现场，1532 实机确认积分到账后成功。随后直接启动每日脚本退出码 0，六项均由当日凭据确认；直跑等级任务重新截图确认积分行完成，赠币使用当天凭据，退出码 0。配置缺失负例退出码 2，模拟器保持关闭。定向 78 项通过；独立解释器的全量简易执行器 336 通过、31 失败，部分测试依赖未安装的 pytest/PIL 或 pytest 夹具。拼多多新分支有真实 OCR 回放，1532 实机抽到的是天猫广告。先前提权运行留下的实例 4 旧辅助进程未能用普通权限停止。

**分支与回滚**　`codex/daily-ad-retention-20261120`。仅撤回本条涉及的入口复查、抽奖层识别、失败记录、清理退出、独立启动器和对应测试。需要回滚本机解释器时，恢复 `configs/qqreader.local.json` 的原 `machine.python_executable`。

## 2026-11-21 · 每日广告跨午夜按福利页满额验收

**触发与根因**　GameFlow 补跑中，福利页礼物计数从 7/12 在午夜归零。旧汇总把清零前后的「新增」相加，可能在当前计数低于上限时误报成功。

**修改**　`scripts/mvp_daily.py::step_ads` 的满额模式要求当前子流程返回可解析的福利页结束计数，且等于卡片上限。`scripts/mvp_ad_flow.py` 在实际识别到已满时直接退出，旧日志与本次不可读的计数均无法通过验收。指定新增数量的试跑模式沿用原判据。

**福利页前置恢复**　实机重开后出现可取消的版本安装提示及其下方的会员海报。`mvp_ad_flow.py::goto_welfare` 复用现有弹窗分类，安装提示只点「取消」。海报使用限定区域 OCR 找到居中的关闭按钮，然后重新截图确认。

**验证**　38 项定向测试通过，含实机计数序列的跨午夜回放、历史满额且当前不可读的负例，以及两个福利入口弹窗的真实 OCR 回放。GameFlow run 1501 实机取消安装提示并关闭会员海报，福利页从 1/12 到 12/12。GUI 记录 `daily_20261121_002406_0679e89a` 为 SUCCEEDED，GameFlow 正常结束并关闭 MuMu 4。

**分支与回滚**　`codex/daily-ad-retention-20261120`。撤销满额模式的读数要求、`--stop-at-quota`、新识别的福利入口弹窗与相应测试。

## 2026-11-20 · 每日广告识别淘宝挽留弹窗

**触发与根因**　GameFlow 第二轮广告到 4/12 后，淘宝广告停在「确定要退出吗／坚持退出」。原脚本未识别这组文案，反复返回后仍把弹窗当成福利页尝试读取。背景的「恭喜获得限时奖励」属于广告素材。

**修改**　`scripts/mvp_ad_flow.py` 在启用自动关闭时识别并点击「坚持退出」，优先处理可见弹窗再判断 Activity。回到福利页后才继续读取计数。限时奖励广告文案从奖励识别中排除。

**验证**　11 月 20 日现场截图离线 OCR 及 34 项定向回归通过。晚间实机从 4/12 继续涨数，退出确认后返回福利页。新版满额验收结果见 11 月 21 日条目。

**分支与回滚**　`codex/daily-ad-retention-20261120`。撤销本条、`mvp_ad_flow.py` 的退出与奖励识别增量，以及对应的截图 OCR 夹具和测试。

## 2026-11-10 · 等级 points 广告「没有页头 X/返回」的第三方落地页退出修复

**触发 / 现象**：登录墙修复后的复测两轮（run 1270 `runtime/logs/gui_output_124372.log`、run 1271 `runtime/logs/gui_output_122044.log`）都没打到登录页，points「看小视频 +5 积分」仍失败于「等级广告单条等待超时」。run 1270 点击「我要加速」后落到天猫商品落地页：observe 只 OCR 到「天猫/旗舰店/商品名」，超时帧含右上「反馈」(651,53) 与底部「打开淘宝App」(276,1132)，页头没有可识别的 X/返回。run 1271 落到淘宝 App 详情页：OCR 有「应用名：淘宝」「打开淘宝」(285,842)「下载淘宝」(289,965)「反馈」(651,53) 及被 OCR 成 `BüY` 的装饰块，同样没有页头退出，也无登录字段。两轮「我要加速」之后日志里没有任何返回键或 `start_app`。
**根因**：能退出的落地页判据都要求页头有可点退出控件——`generic_thirdparty_landing` 要「反馈」+`webview_landing_close` 找到 X/`く`，`jd_accel_webview` 要「特价…价格」+反馈，`webview_browse_landing` 要微信/浏览奖励文案，上一轮的 `thirdparty_login_wall` 只认登录字段；这两页只有「反馈」而无页头退出，四条判据全不命中，`unknown` 分支按「状态不明只观察」空转到 180 秒。缺的不是 X，而是「没有 X 也要退」的策略。
**修改**：`qqreader/tasks/level_ad.py` 新增 `LANDING_OCR_MARKERS`（反馈/打开淘宝/下载淘宝/天猫/应用名：淘宝/淘宝）与 `AD_BODY_MARKERS`（我要加速/去浏览/免看此广告/去体验/跳过/上滑或点击/点击允许打开微信/查看内容，获取奖励/请勿中断浏览/恭喜获得/奖励已领取）；新增 `foreign_foreground_app`（前台包名不是 `com.qq.reader`（含 `:xxx` 子进程）→ 第三方 App，包名取自既有 `PageObservation.current_app`/`ForegroundAppProbe`，不新增 adb 调用与坐标）、`thirdparty_exit_ready`（所有第三方页共用 15s+4s 门槛）、`unknown_thirdparty_landing`（包名优先、OCR 回退，先排除等级页与广告页/领奖页，只返回布尔、不产生点击坐标）；`login_wall_exit_ready` 改为委派 `thirdparty_exit_ready`，两份阈值合一；`watch()` 取 `observation.current_app`，在 `ad_login_landing_back` 之后新增分支：已点「我要加速」且判定为未知第三方页时，未满 19 秒只 `sleep(2)` 观察不交互，满后 `client.click_key(4)` 最多 2 次（间隔 1.5s）→ 仍不回来才 `client.start_app(package)` 切回 QQ阅读 → 仍不离开则报「未知第三方落地页两次返回并切前台后仍未回到等级页, 保留现场」由外层换下一条（`for attempt in range(12)` 与 `level_row_done` 成功门槛均未改）；挽留弹窗仍由既有 `retention_exit_button` 先点「坚持退出」。「打开淘宝/打开淘宝App/下载淘宝/输入框/获取验证码/账号密码登录/登录按钮/`BüY`」全程不作为点击目标。
**验证**：新增 `tests/test_qqr_level_ad_landing_20261110.py`（16 项）与夹具 `tests/fixtures/level_landing_20261110_runs.json`（两帧 77/15 个框，文本与坐标逐字取自两轮日志的「未完成页面」行即 `read()` 真实输出）；覆盖两轮落地页识别、包名优先、广告页/领奖页/等级页负例、未满 19 秒零交互、满后两次返回间隔 1.5s 再 `start_app`、放弃分支、全程不点打开/下载/登录控件、登录墙 16 项与有页头 X 的两份既有落地页回归、挽留弹窗仍走既有分支。全量 `D:\py\python.exe dev\run_tests_no_pytest.py tests/test_*.py`：48 文件 332 项，301 通过 / 31 失败，失败项与基线（47 文件 316 项 285 通过 / 31 失败）逐条一致，无新增失败；等级广告相关 11 文件 114 项中仅既有 4 项失败（`test_daily_20261110::WindowHandleTests` 缺 PIL + `test_extra_tasks_20261029` 3 项）。未启动模拟器/GUI，未重启 GameFlow 后台，未 POST `/api/run`，未实盘复测。
**未覆盖 / 遗留**：实盘两轮的 `current_app` 都是 `app=None`，包名优先分支仅由单测覆盖；返回 2 次是否足够退出天猫/淘宝详情页、回等级页后积分是否到账，待下一次真实批次确认；若第三方页在 QQ阅读自有 WebView 内渲染（包名仍为 `com.qq.reader`），只能靠 OCR 回退；两次返回 + 一次切前台仍不离开时保留现场判失败，不扩大动作集。
**分支 / 回滚**：沿用原工作区（`codex/qq-reader-failures-20261030`），未提交/推送；回滚仅撤销 `LANDING_OCR_MARKERS`、`AD_BODY_MARKERS`、`foreign_foreground_app`、`thirdparty_exit_ready`、`unknown_thirdparty_landing`、`login_wall_exit_ready` 的委派、`watch()` 的未知落地页分支及其三个状态变量，以及新测试文件与夹具。

---

## 2026-11-10 · 等级 points 广告第三方登录页按落地页退出修复

**触发 / 现象**：今日实盘 run 1269（已取消）DailyLevelAdFlow 中 coin 因今日已有成功凭据跳过；points「看小视频 +5 积分」识别到 15 秒浏览广告并点击「我要加速」后，observe 3 起立刻停在淘宝登录页，此后 observe 3..51 OCR 恒定：`+86请输入手机号` / `获取验证码` / `账号密码登录` / `请重新登录` 及协议文案「已阅读并同意以下协议《淘宝平台服务协议》…」。「我要加速」之后日志里没有任何点 X、返回、`click_key(4)`、`webview_landing_close` 或「坚持退出」，run 在登录页被取消，积分未完成。
**根因**：`qqreader/tasks/level_ad.py` 的落地页判据都要求特定文案——`jd_accel_webview` 要「特价…价格」+反馈、`webview_browse_landing` 要微信/浏览奖励文案、`generic_thirdparty_landing` 要「反馈」+顶栏 X/`く`；登录页三样都没有，页面停在 UNKNOWN 空转到超时。
**修改**：`qqreader/tasks/level_ad.py` 新增 `LOGIN_WALL_MARKERS`（请输入手机号/获取验证码/账号密码登录/请重新登录）、`_flatten`（拼接去空白，容忍截断与换行）、`thirdparty_login_wall`（只识别、不产生点击坐标，并先排除等级页自身）、`LOGIN_WALL_BROWSE_SECONDS=15` + `LOGIN_WALL_MARGIN_SECONDS=4` 与 `login_wall_exit_ready`（从点「我要加速」起算满 15s+4s 才准退出）；`generic_thirdparty_landing` 在广告页本体排除之后先接受登录页；`watch()` 在「跳过」与「jd/generic 落地页」分支之前新增登录页分支：未满浏览时间只 `clock.sleep(2)` 观察、不点击不输入，满时只点页头 X 或 `client.click_key(4)`（返回键），两次退不出才 `client.start_app(package)`（等价 `am start`）切回 QQ阅读，四次仍失败则报「未输入任何登录信息」返回失败。挽留弹窗仍由既有 `retention_exit_button` 先点「坚持退出」，不点「打开淘宝/下载淘宝」。积分成功门槛 `level_row_done`、coin 凭据与赠币逻辑未改。
**验证**：新增 `tests/test_qqr_level_ad_login_wall_20261110.py`（16 项，含 run 1269 逐字 OCR 夹具、截断/换行变体、`watch()` 隔离回放：未满 15s+余量零交互、回放「我要加速→登录页→返回键」、X 优先、StartApp 分支、禁止点登录控件断言、京东/淘宝通用落地页回归）与夹具 `tests/fixtures/level_login_wall_20261110.json`。全量命令 `D:\py\python.exe dev\run_tests_no_pytest.py tests/test_*.py`：47 文件 316 项，285 通过 / 31 失败，失败项与改动前基线完全一致（基线 46 文件 300 项 269 通过 / 31 失败），无新增失败；等级广告相关 10 文件 98 项中仅 `test_daily_20261110::WindowHandleTests`（D:\py 缺 PIL）与 `test_extra_tasks_20261029` 3 项为既有失败。未启动模拟器、GUI、GameFlow 后台，未 POST `/api/run`，未做实盘复测。
**未覆盖 / 遗留**：run 1269 在登录页被取消，watch() 未落盘失败帧，夹具坐标是 720×1280 代表性布局（文本为真实 OCR）；登录页实机「返回后是否立刻计分」待下一次真实批次确认；`am start` 切前台分支仅由桩测试覆盖。
**分支 / 回滚**：沿用原工作区（`codex/qq-reader-failures-20261030`），未提交/推送；回滚仅撤销上述 `LOGIN_WALL_*`、`_flatten`、`thirdparty_login_wall`、`login_wall_exit_ready`、`generic_thirdparty_landing` 与 `watch()` 的登录页分支、新测试文件与夹具。

---

## 2026-11-10 · 等级 points 第三方落地页通用退出修复

**触发 / 现象**：今日 GameFlow 两轮 points「看小视频 +5 积分」都停在第三方落地页空转到 180 秒超时：run 1258 京东稀疏白页（顶栏 X/反馈 + 标题「上次看到没买到，这次真」，正文近全白），run 1259 淘宝页（顶栏 X/反馈 + 正文大按钮「打开淘宝」「下载淘宝」）。
**根因**：`level_ad.py` 落地页识别写死京东/淘宝/微信具体文案——`jd_accel_webview` 只认「特价…价格」、`webview_browse_landing` 只认微信/浏览奖励文案，两页都不命中 → UNKNOWN 原地空转。
**修改**：`qqreader/tasks/level_ad.py` 新增 `generic_thirdparty_landing`（顶栏 X/< + 反馈 + 「打开/下载」引导或正文无 OCR 的稀疏白页，不写死平台名，先排除「我要加速/去浏览」的广告页本体），并在 `watch()` 里与 `jd_accel_webview(fresh)` 并列（`jd_accel_webview(fresh) or generic_thirdparty_landing(fresh)`）；退出动作沿用 `webview_landing_close`（只点页头 X/返回，退不出才 `client.click_key(4)`），绝不点打开/下载按钮。points 成功门槛、挽留弹窗「坚持退出」、阅读判定与赠币逻辑均未改。
**验证**：新增 `tests/test_qqr_level_ad_thirdparty_landing_20261110.py`（14 项，含两张失败截图真实 OCR 夹具与 watch() 隔离回放：两页均识别为真、close 返回顶栏 X、不返回打开/下载坐标、watch() 点 X 退出而非空转、points 未完成仍判失败）；等级广告相关回归 6 文件 53 项全过（retention 9 + thirdparty_20261107 9 + manual_chain_20261108 8 + load_failed_20261108 8 + runtime_overrides 5 + 新 14），`test_daily_20261110.py` 的 LevelAdReplay/Reading 11 项通过。未启动模拟器/QQ 客户端/真实广告。
**未覆盖 / 遗留**：两页的实机「点 X 后是否立即领到积分」待下次真实批次确认；本机无 pytest，用 `dev/run_tests_no_pytest.py`（D:\py\python.exe）执行；`test_daily_20261110.py::WindowHandleTests` 因 D:\py 缺 PIL 报 ModuleNotFoundError（与本次改动无关，属环境限制）。
**分支 / 回滚**：沿用原工作区，未提交/推送；回滚仅撤销 `generic_thirdparty_landing`、`watch()` 该分支接入、新测试文件与夹具，不影响其他改动。

---

## 2026-11-10 · 阅读完成误报与等级广告提前退出修复

**触发 / 现象**：定时两轮四次35分钟阅读都完成，但阅读卡已显示“今日任务已完成”仍exit=2；等级广告秒退微信浏览页、挽留弹窗被重复点跳过，coin/points未完成。
**根因 / 修改**：`reading_reward.py` 在阅读卡内接受完整完成文案，隔离其他任务卡；`run_task.py` 在正文计时成功且奖励确认后保存同日35分钟凭据，后续重复项直接复用；`daily_plan.py` 校验分钟数、奖励完成及截图证据，试跑/失败不能免跑。`win_capture.py` 为HWND相关API声明64位参数类型。`level_ad.py` 将坚持退出置于跳过之前、按浏览N秒等待后关闭、不在倒计时中抢跳过；赠币和积分各最多12条并保留原独立超时，积分仍必做，验证码未解不写coin成功。外部应用可选告警规则未改变。
**验证**：11-10真实截图Windows OCR、真实广告OCR序列和隔离设备测试；完整命令、最终测试数量见 `D:\GameFlow\docs\repair_20261110.md`。未启动GUI、模拟器或每日流程。
**未覆盖 / 遗留**：未知广告素材和实际奖励到账待下一次真实批次确认，未修改今日历史失败记录。
**分支 / 回滚**：保留原分支及全部既有工作区改动，未提交/推送；回退仅限本条增量，不撤销其他改动或删除凭据。

---

## 2026-11-09 · 当日完成证据合并与等级广告误报修复

**触发 / 根因**：GameFlow 定时两轮中, coin 已出现“恭喜获得奖励”并移除任务行, 但最后一次广告返回后仅检查行完成标志; points 进入运营商认证页无人退出; 12/12 广告因连续3次不涨过早停止。GUI 最终状态没有合并其他轮次的当日成功凭据。
**修改**：`tasks/level_ad.py` 增加 coin 奖励凭据、返回页确认、coin/points 分项凭据、运营商广告35秒后关闭/返回及积分最多8次尝试; 不提交手机号。`daily_plan.py` 合并当日证据并校验阅读重复次数, 外部应用按 `docs/tasks.md` 作为可选 warning, 等级 coin 和 points 仍均要求完成。`workflow.py` 保留原始失败步骤另写 assessment; GUI 与 CLI 最终裁决同步。`run_task.py` 跳过当天已有成功凭据的广告; `mvp_daily.py` 移除连续3次不涨的退出条件, 受36轮及原独立超时限制; `mvp_ad_flow.py` 不将认证页提交按钮当创意入口, 浏览后仅退出。
**验证**：7个指定测试文件55项通过, 包括11-09真实OCR、3次不涨后到12/12、持续不涨仍失败、阅读失败、跨业务日隔离、GUI最终退出码; GameFlow侧另验证0/1退出码对应success/failed。语法检查见 GameFlow 本次修复报告。
**未覆盖 / 遗留**：按用户要求未运行游戏/模拟器/每日任务; 新广告页与新完成判定待真实批次确认, 积分不因coin完成而伪装成功。
**分支**：沿用原工作区, 无提交/推送/切换分支; 所有既有改动保留。
**回滚**：仅撤销本条所列增量, 不撤销其他已有未提交改动, 不删除历史记录。

---

## 2026-11-08 · 等级广告正常领奖链修正与外部应用白名单收缩

**触发 / 现象**：今日GameFlow两轮qq_reader_trial均失败于DailyLevelAdFlow（「关闭广告后45秒仍未确认返回奖励页」）；用户同时要求外部应用只打开大众点评，不再打开百度地图。
**手动模拟实测（MuMu实例4, points行全程走通）**：等级页→点「看小视频」→京东广告页「去浏览15秒/我要加速」→（原地干等22秒页面纹丝不动，「浏览N秒」不是自动倒计时）→点「我要加速」→京东WebView体验页（只剩反馈/</X+商品文案，旧判据全不命中）→停8秒点页头X(130,69)→页头变「奖励已领取|跳过」→点右端跳过(682,27)→回等级页「今日已完成」。若先点跳过会弹「确定要退出吗」放弃奖励。
**根因**：watch()分支顺序把「跳过」排在「加速」前，第一步就放弃了奖励；「奖励已领取|跳过」页头与京东体验页两帧不在任何判据内，UNKNOWN空转至超时；广告SDK拉不到素材时的灰底白卡弹窗（继续浏览/关闭广告）无出口判据。
**修改**：`tasks/level_ad.py` — watch()重排为 加速→体验页退出(jd_accel_webview新判据,限3次)→跳过；`experience_skip_button`增认「奖励已领取」页头（旧判据保留为`experience_skip_button_legacy`供回归）；新增`ad_load_failed_close`三要素判据（浏览N秒可获得奖励+关闭广告+继续浏览）点(357,819)退出换下一条；旧browse分支（条件被新分支遮蔽）删除。`tasks/external_app.py` — EXTERNAL_APPS只剩大众点评，EXTERNAL_APP_SKIPS清空，百度专属开屏/加速分支整体删除，RETIRED_APP_NAMES保留旧标题仅用于中转页返回识别；`gui/task_catalog.py`描述同步。
**验证**：手动走链6帧固化为`tests/fixtures/level_ad_manual_chain_20261108.json`，新增`test_qqr_level_ad_manual_chain_20261108.py`（8项，含源码顺序守卫：加速必须先于跳过）+`test_qqr_level_ad_load_failed_20261108.py`（8项）；存量4个外部应用测试文件改写；10文件74项全过。实机当日两条广告已被手动走链消耗（coin卡移除+points今日已完成），完整流程验证留待明日06:00批次。
**回滚**：git revert 本提交即可；`runtime/probe_close_ad.py`、`runtime/eval_frame.py`、`runtime/ocr_now.py`为取证脚本，不删。

---

## 2026-11-07 · 等级广告两类第三方落地页退出与点击修正

**触发 / 现象**：今日GameFlow两轮qq_reader_trial均失败于DailyLevelAdFlow：coin轮停在第三方WebView浏览奖励页（「已浏览页面15秒，可获得奖励」「点击允许打开微信」，页头X在(90,53)、返回箭头く在(41,54)）；points轮停在淘宝闪购加速落地页（右上角「去体验15秒可立即领奖|跳过」）。旧逻辑的experience_exit_button要求「我要加速」「免看此广告」等组合词，两类页面均不匹配，UNKNOWN状态观察至超时。
**根因**：广告SDK落地页形态更新，旧退出判据词表未覆盖；且淘宝页OCR把提示行与「跳过」按钮合并成一框(432,18,276,23)，点框中心落在提示文字上无效，必须点右端(662,18,46,23)的跳过区域。
**修改**：tasks/level_ad.py新增三个识别helper并接入watch()：`webview_browse_landing`（识别浏览奖励页文字组合）、`webview_landing_close`（优先点页头X、无X才退回返回键，避免误点左侧箭头く）、`experience_skip_button`（从合并OCR框右端精确切出跳过点击区）。各分支带次数上限防死循环。
**验证**：用今日两轮失败截图的真实OCR框建fixtures（level_thirdparty_landing_20261107.json），新增test_qqr_level_ad_thirdparty_landing_20261107.py 9项通过；存量test_level_ad_runtime_overrides.py 5项通过。机器无pytest，用dev/run_tests_no_pytest.py在项目运行时执行（D:\GameFlow\.venv）。实机验证待跑。
**未覆盖 / 遗留**：不改变其他未知页面、验证码和成功条件；分支延续codex/qq-reader-failures-20261030，保留既有未提交修改，未提交、未推送、未合并。
**回滚**：仅撤销本条三个helper、watch()分支接入与对应测试文件/夹具。

---

## 2026-11-05 · 用户确认每日自动化验收成功并在失败后关闭模拟器

**触发 / 现象 / 根因**：用户确认今日运行正常结束且满意，要求原脚本与GameFlow验收成功；旧调度退出码仍为失败，两个入口缺少每日结束统一关机。
**修改**：`daily_plan.py`识别带证据的`user_confirmation`成功凭据，按业务日跳过已验收任务；`emulator_cleanup.py`定向关闭配置实例并核对退出；`scripts/daily_all.py::main`在finally清理；`gui/app.py`在每日结束和退出时清理。`docs/PROJECT_PLAN.md`记录正式人工验收。GameFlow增加MuMu 4的run_always关机步骤和人工验收成功记录。
**验证**：原项目24项相关unittest、GameFlow 11项回归通过；包括失败/取消后执行清理、实例隔离、人工验收仅当日生效；不重复运行已由用户验收的每日任务。
**未覆盖 / 遗留**：新增失败关机分支由单元测试覆盖，未重新制造每日实机失败；实机调用已确认MuMu 4关闭。GameFlow后台重载被系统策略拦截，新配置须后台重启后加载；原脚本下次启动加载新代码。历史失败和原始证据保留。
**分支**：codex/qq-reader-failures-20261030；保留既有未提交修改，未提交、未推送、未合并。
**回滚**：仅撤销本条新增清理模块/调用、人工验收读取逻辑、测试及GameFlow末尾QQ清理步骤；验收凭据属于用户确认历史。

---


## 2026-11-03 · 等级广告白屏购物落地页关闭并核对任务行

**触发 / 根因**：今日GameFlow 1123等级积分广告停在白屏购物落地页; 已识别页头X、购物标题与反馈, 但UNKNOWN状态持续观察至超时。复核原始PNG确认OCR的0来自状态栏, 不是广告倒计时。
**修改**：tasks/level_ad.py::blank_shop_ad_close同时要求已知标题、反馈、页头X、正文无OCR且新截图正文99.95%为白色; 单条至少等待35秒、最多关闭2次; 初始残留页另取10秒后的新帧确认。状态栏0不参与判断。关闭后仍以赠币、积分对应行验收。
**验证**：8项相关unittest通过, 含真实OCR、原始白屏截图（移除状态栏）、真实非白屏广告负例; 正式GUI run1125仅补等级广告, DailyLevelAdFlow_20261103_215818 SUCCESS, 赠币卡移除连续3帧且积分行完成。补跑先清除了旧广告, 新增白屏关闭分支仅由真实截图/OCR回归覆盖。
**未覆盖 / 遗留**：未再实机触发白屏关闭; 不改变其他未知页面、验证码和成功条件; 保留既有未提交修改。
**分支**：codex/qq-reader-failures-20261030; 未提交、未推送、未合并。
**回滚**：仅撤销本条白屏关闭识别函数、调用和对应测试夹具。

---


每次修改代码、pipeline 覆盖规则、启动脚本或 GUI 行为，都在本文件**最上方**追加一条记录。维护规则见 `AGENTS.md` 的「CHANGELOG」一节。

条目模板：

```markdown

## 2026-11-02 · GameFlow通过GUI执行今日任务并返回真实结果

**触发**：用户要求QQ阅读使用GUI启动，自动批次保持暂停。
**根因 / 修改**：原调度调用daily_all.py无窗口；GUI启动器的CMD端口解析未识别MuMu实例4当前16512，仍等旧16513。gui/app.py新增--run-daily与--exit-after-run，显示界面后调用现有一键今日任务；以流水线终态返回成功、错误、取消、验证码退出码，已完成任务仍跳过；启动QQReaderGUI.cmd通过PowerShell解析管理器JSON并保留GUI真实退出码。GameFlow调用正式GUI启动器，验证码和取消禁止自动重试。
**验证**：6项GUI调度回归通过；正式启动器实机连接16512、boot_completed=1并打开QQReader每日任务控制台。GameFlow相关9项回归通过。未跑完整pytest：现有运行环境无pytest，未安装依赖；未重跑全天六项任务，未实机触发验证码。
**分支**：codex/qq-reader-failures-20261030；未提交、未推送、未合并，保留既有未提交改动。
**回滚**：仅撤销本条GUI参数、结果返回、启动器JSON端口读取和对应测试；GameFlow恢复之前CLI入口。

---

---

## 2026-11-01 · 按用户要求暂时跳过外部应用百度地图

**触发**：用户明确要求明日方舟、不思议迷宫先跳过, QQ阅读外部应用百度地图先跳过, 优先修异环。
**修改**：`external_app.py`新增显式跳过表, 百度地图在识别入口或点击前记录SKIPPED及原因; 大众点评原验收保留, 不伪造百度完成或奖励证据。
**验证**：17项外部应用相关测试通过, 包括百度跳过且不点击、不打开的回归; 本轮不启动QQ阅读实机流程。
**分支**：`codex/qq-reader-failures-20261030`, 未提交、推送或合并。
**回滚**：移除EXTERNAL_APP_SKIPS中的百度地图条目即可恢复运行。

---

## 2026-11-01 · 外部应用识别百度开屏体验弹窗并保留导航失败现场

**触发**：今日GameFlow 1062/1063外部应用失败; 首轮百度地图开屏停在“去浏览15秒免看此广告 / 我要加速”, 重试无法确认奖励页。
**根因 / 修改**：`external_app.py::external_overlay_close` 仅在真实组合文案和右上角完整“去体验…跳过”同时确认时点击末端跳过, 不点加速或领取; `await_reward` 对无法确认页面最多重新观察导航3次, 每次保存截图和OCR, 验证码和登录页停止。
**改动文件**：`qqreader/tasks/external_app.py`, `tests/test_external_failures_20261101.py`, 两份11-01真实OCR夹具, 本日志。
**验证**：34项相关单元测试通过, 语法与diff检查通过; 使用今日失败截图离线OCR, 未重跑已完成五项。
**未覆盖 / 遗留**：用户安排后续单独重跑; 未实机验证, 未提交、推送或合并。书架截图OCR可定位按钮, 原运行导航未记录中间帧, 不能断言其具体失败原因。
**分支**：`codex/qq-reader-failures-20261030`。
**回滚**：仅撤销本条外部应用增量与新测试、夹具; 保留既有未提交改动。

---

## 2026-10-31 · 修复大众点评报错页第二次返回的图形箭头识别

**触发**：正式补跑1045的外部应用任务已从点评报错页返回一次, 随后在QQ客户端下载中心停留至超时。
**根因 / 修改**：用户已明确要求报错页左上角两次返回即可完成; 第二页的图形返回箭头被OCR遗漏。`external_app.py::external_return_point` 优先用真实识别的页头返回, 否则仅在标题、客户端官方下载中心和立即打开/下载同时确认的已知中转页复用安全页头返回位置。两次返回逐步截图, 不把其他未知页或下载按钮当作返回。
**验证**：含10-31真实OCR回归在内36项相关测试通过, 语法与diff检查通过; 正式入口仅补跑当日未成功的外部应用, 已完成五项不重跑。实际结果以新流水线为准。
**未覆盖 / 遗留**：本条写入时实机补跑待结束; 未运行完整pytest, 未提交或推送。
**分支**：codex/qq-reader-failures-20261030。
**回滚**：仅撤销external_return_point及其调用和新增测试, 不还原既有修改或改写旧记录。

**最终验收补充（14:11）**：38项相关回归通过。正式补跑1047成功, `DailyExternalAppFlow_20261031_141028`确认大众点评与百度地图同一任务行均为ALREADY_DONE; 当日动态计划六项全部跳过, 无待运行项。最终批次只核对已完成状态, 没有重复打开已完成应用。新增百度地图已知10秒浏览/减20秒广告弹窗页头返回仅由真实OCR回归覆盖, 最终批次未重新触发该广告。大众点评第二次图形返回分支同样以原失败截图回归验证, 不声称最终批次重新执行了两次返回。

---

## 2026-10-31 · 调度端口传递与设备校验失败时停止

**触发**：11:43补跑在设备端口变更后仍使用旧连接, 阅读尚未获得有效时长证据。
**根因 / 修改**：`scripts/daily_all.py` 接收调度器 `ANDROID_SERIAL` 并传递配置环境给全部子进程; 当前MuMu实例端口无法验证时返回设备错误12, 不再静默退回旧配置。GameFlow本机工作流显式传递独立ADB服务端口5038。保留已有实际端口发现、当日成功项跳过和全部其他修改。
**改动文件**：`scripts/daily_all.py`, `tests/test_scheduler_device.py`, 本日志; GameFlow本机`config/workflow.json`。
**验证**：设备绑定、调度传递、每日计划共13项回归通过; 语法检查通过。11:48实测实例4端口16512的boot_completed=1, 正式入口补跑进行中; 实机失败记录仍保留。
**未覆盖 / 遗留**：完整六项日常需要正式补跑验收; 未推送、未合并。
**分支**：`codex/qq-reader-failures-20261030`, 未提交。
**回滚**：仅撤销本条调度器环境继承、设备失败停止及新增测试。

---

## 2026-10-31 · 每日入口向全部子任务绑定 MuMu 实际端口

**触发**：GameFlow 1038/1039 的 MuMu 实例4实测16512就绪, 但 QQ 阅读配置仍为前一天16513; 阅读及全部交接检查均设备错误。
**根因 / 修改**：`scripts/daily_all.py::bind_mumu_device` 从该实例自身的 `vm_config.json` 读取当前端口, 实测 boot_completed=1 后通过 `QQREADER_ADB_ADDRESS` 传递给阅读、交接及全部后续子进程; 不再依赖上次静态端口。`--plan-only` 不连接设备。其他任务和旧失败凭据保持原状。
**验证**：`tests.test_daily_device_binding` 与 `tests.test_daily_plan_history` 共10项通过, 语法与diff检查通过。正式补跑已触发, 最终验收由今日流水线记录确认。
**未覆盖 / 遗留**：本条添加时正式补跑仍在进行; 未跑全量pytest, 未提交或推送。
**分支**：`codex/qq-reader-failures-20261030`。
**回滚**：仅移除本条设备绑定函数、调用及对应测试, 不覆盖前序改动和本机数据。

---

## 2026-10-29 · 完成等级广告和外部应用并接入六项每日动态计划

**触发**：用户要求实机完成等级页广告、外部应用, 完成后加入默认每日运行, 并减少当天已成功任务的重复执行。

| 模块 | 现象 / 根因 | 修改 |
| --- | --- | --- |
| 外部应用 | 大众点评已打开, 返回QQ后落在“客户端官方下载中心”中转页; 原识别要求同一OCR行同时出现应用名和打开文案, 且图形返回箭头未被OCR识别 | `external_app.py` 以完整标题与“立即打开/下载”共同确认已知中转页, 仅在该页使用页头返回位置; 返回后复查同一任务行 |
| 等级广告 | 积分广告出现15秒体验弹窗, 跳过后仍未完成; 浏览落地页显示登录表单, 通用返回未退出 | `level_ad.py` 识别已知体验弹窗、仅浏览后返回; 确认登录落地页时只操作页头返回, 不填写/提交登录、不接受安装; 失败即时留截图, 仍按赠币卡移除及积分同行完成标记验收 |
| 每日入口 | `daily_all.py` 只有四项, 失败后整轮重跑长任务, GUI正式预设缺外部应用 | CLI与GUI正式预设均包含阅读、听书、游戏、奖励页广告、等级广告、外部应用; `daily_plan.py` 合并两个记录根目录, 按北京时间04:00业务日跳过明确成功项, 失败/运行中/验证码/短试跑不抵扣正式任务; CLI提供`--plan-only`和`--force` |
| 广告入口与运行环境 | 定时入口曾使用缺图像依赖的嵌入式Python, GUI/CLI广告路径不一致 | `daily_all.py` 子任务使用本机配置Python; `run_task.py` 广告统一调用已验证MVP专用脚本并保留独立超时及本任务进程树清理; MVP与滑块脚本支持`--config`, 仅12/12完成写入规范成功凭据 |

**改动文件**：`qqreader/daily_plan.py`, `qqreader/tasks/{level_ad,external_app}.py`, `qqreader/gui/{app,task_catalog}.py`, `scripts/{daily_all,dynamic_plan,run_task,mvp_daily,mvp_ad_flow,live_captcha_auto}.py`, 本日志、README、相关测试与真实OCR夹具。本机`runtime/gui_tasks.json`保存正式六项默认选择, 不提交本机记录和截图。

**验证**：39项标准库回归通过, 语法检查与`git diff --check`通过。外部GUI批次`daily_20261029_141912_1e3a0b3c`确认大众点评ALREADY_DONE、百度地图SUCCEEDED; 首次点评打开与停留在此前失败批次中实际执行, 本批次没有重复已完成的点评。等级GUI批次`daily_20261029_144300_d00cf14d`为SUCCEEDED, 赠币卡完整等级页连续3帧移除、积分行“今日已完成”; 广告实际播放发生在此前批次, 此最终批次核对已完成状态, 未再次观看已完成的广告。CLI普通计划六项均跳过, `--force --plan-only`列出全部六项。GameFlow实际入口run1009于14:49:31至14:49:38成功, 日志确认六项当天已完成, 未重跑阅读/听书/游戏。

**未覆盖 / 遗留**：环境未安装pytest, 未运行全量pytest; 跨04:00边界、坏记录、短试跑和广告超时清理由单元测试覆盖, 尚未等到真实跨日运行; 未提交或推送, 保留其他既有修改。
**分支**：`codex/qq-reader-daily-20261027`。
**回滚**：仅撤销本条列出的新增规划器、默认任务接入和两项收尾增量, 不覆盖既有任务修复、真实成功记录或本机配置。

---

## 2026-10-29 · 广告专用脚本兼容新的退出确认文案

**触发**：用户要求只重跑广告, 专用滑块脚本解除验证后广告从1/12推进到4/12, 京东广告停在退出确认弹窗。
**现象 / 根因**：`mvp_ad_flow.py` 只匹配“现在退出就没有奖励哦”和“放弃奖励”, 实机变为“现在离开没有奖励哦”和“放弃领取”, 后续重跑在残留弹窗上找不到“立即观看”。
**修改**：退出弹窗识别兼容两组文案, `close_ad` 使用实际识别到的放弃按钮, 启动遇到该已知弹窗时先退出未完成广告并确认福利页后再读取基线。
**改动文件**：`scripts/mvp_ad_flow.py`, `tests/test_mvp_ad_exit_dialog.py`, `tests/fixtures/ad_exit_dialog_20261029.json`, 本日志。
**验证**：24项回归通过（含3项真实退出弹窗OCR回归）, 语法检查和git diff --check通过; `live_captcha_auto.py` 第5轮实机SOLVED。仅广告重跑13:35启动, 4/12处复现弹窗文案变化; 修复后13:46至13:56连续8次到账, 实机最终12/12且广告卡“明日再来”, 今日赠币174, 脚本退出码0。证据为`D:\GameFlow\logs\qq_ads_only_fixed_20261029.log`及`D:\GameFlow\logs\adflow\daily_8_end.png`。
**未覆盖 / 遗留**：未运行完整pytest; 未重跑阅读、听书和游戏, 未更改其已有完成记录; 其他已有未提交修改保留, 未自动提交issue。
**分支**：`codex/qq-reader-daily-20261027`, 未提交、未推送。
**回滚**：仅撤销本条涉及的广告弹窗兼容增量, 不覆盖已有任务和配置修改。

---

## 2026-10-28 · 外部应用流程仅保留大众点评和百度地图

**触发**：用户明确要求仅保留大众点评和百度地图。
**现象 / 根因**：此前四项白名单包含携程与虎牙，登录阻塞不符合最新任务范围。
**修改**：`qqreader/tasks/external_app.py` 白名单缩为两项；中转页识别同步限定两项；移除虎牙签到专用代码及结果字段。`qqreader/gui/task_catalog.py` 的任务名称和说明同步改为点评+地图；更新对应回归测试，加入被移除应用中转页不可识别的断言。
**验证**：21项回归通过，git diff --check无错误。此前实机已确认点评、地图各获得10赠币并显示明日再来；本次只缩减范围，未重复运行已完成任务，未启动脚本。
**未覆盖 / 遗留**：未运行完整pytest（未安装）；缩减范围后的流程未另做实机复跑。
**分支**：`codex/qq-reader-daily-20261027`，基线dcac7bf，未提交、未推送、未合并，保留既有其他修改。
**回滚**：仅还原本条涉及的白名单、界面文案和测试增量，不改已有运行记录、其他任务或GameFlow调度。

---

## 2026-10-28 · 实机识别四项外部应用任务并替换旧点击流程

**触发**：用户要求完整跑阅读、听书、游戏，并识别除京东金融外的外部应用。旧外部流程批次 `daily_20261028_162903_9c64f345` 失败，旧代码只支持大众点评、百度地图，点评按钮旧文案不匹配且以其他任务的明日再来或返回页作成功证据。

| 模块 | 根因 / 修改 |
| --- | --- |
| `tasks/external_app.py` | 用10-28真实奖励卡建立大众点评、百度地图、携程旅行、虎牙直播四项白名单；同一任务行完整按钮匹配；被悬浮抽奖遮挡先滚动；点击后以实际前台包名确认打开，停留后返回并按同一行完成标记验收；不点击京东金融、现金、登录、权限或分享入口 |
| `scripts/run_task.py`、`gui/task_catalog.py` | 外部任务改用原生流程与逐项证据记录，GUI展示四项应用 |
| 本机配置 | MuMu前端拉起后端口有变化，按当前管理器实测地址更新连接 |

**验证**：20项回归通过（含真实OCR白名单、遮挡按钮拒绝、跨任务完成标记排除、中转页返回、虎牙签到和登录保护识别）。GUI完整正式批次 `daily_20261028_143556_02ff9b1f` 三项全部成功：阅读35分钟并领取奖励；听书35分钟并确认暂停、已领取；游戏25分钟有成功记录。已调用MuMu实例4前端并激活，Windows截图接口超时，页面核对采用ADB截图。外部GUI批次 `daily_20261028_164743_21a4f73a` 实际打开大众点评并获得10赠币（184→194），返回加载过早判失败；`daily_20261028_164942_624fd798` 实际打开百度地图，返回停在应用中转页；修复后 `daily_20261028_165334_f5c840e3` 确认点评、地图均明日再来（累计204赠币），且携程、虎牙实际前台包名确认打开；携程登录页导致奖励未确认，虎牙仅打开也未完成。`daily_20261028_165839_a1bf027b` 实机点击虎牙新人立即签到，出现登录后才能继续操作，奖励未完成；同时暴露从下方无法向上查卡，已修复。最终 `daily_20261028_170232_03d685f4` 实机确认向上查找恢复，点评、地图均已完成；携程前台确认失败，当前MuMu停在短信验证码输入页，停止继续输入和复跑。所有失败记录保留，没有改成成功。
**未覆盖 / 遗留**：携程、虎牙需要人工登录，四项点击都曾实际打开，但只完成点评、地图奖励。最新登录保护提前停止分支仅由单测覆盖，为保留短信验证码现场未再运行。未运行完整pytest（未安装）；未自动接受外部应用权限、隐私或登录提示。GUI任务配置结束后恢复原值，脚本关闭，MuMu前端保留。
**分支**：`codex/qq-reader-daily-20261027`，未提交、未推送、未合并，保留其他已有修改。
**回滚**：仅还原本条代码与目录中的对应增量；不修改旧工程备份或GameFlow调度。

---

## 2026-10-28 · GitHub版本独立验证、补齐运行环境并完成广告等级验收

**触发**：用户要求下载GitHub新版本继续实机尝试；官方master为dcac7bf，与本地基线相同。独立下载保留原有本地修复，源码ZIP的147个Python文件逐字节校验一致。

| 模块 | 现象 / 根因 | 修改 |
| --- | --- | --- |
| 本机配置 | 精简Python缺少图像依赖，滑块求解失败 | 使用现有GameFlow虚拟环境，保存slide求解器配置；未安装新依赖 |
| `tasks/level_ad.py`、`scripts/run_task.py` | 赠币广告领取后整张卡消失，原验收仍找按钮；等级任务未接入配置求解器 | 连续3帧完整等级页确认赠币卡移除；积分仍按同一行今日已完成验收；使用配置守卫并复查验证码消失 |
| `tasks/level_ad.py` | 加速广告跳至提现推广挽留弹窗，观察超时 | 禁用等级广告加速入口；完整OCR同时确认退出文案、放弃现金和去领现金后，只点放弃现金，再重新观察 |

**改动文件**：上表文件、`tests/test_daily_failures_20261028.py`、真实OCR夹具、本机配置、本日志；其他前序修复见下条。上游副本仅调整本机配置、CMD换行和运行依赖链接，不覆盖维护目录。
**验证**：15项回归通过，git diff --check无错误；此前11项已有无参回归断言通过，完整pytest未运行（未安装）。上游原版GUI批次 `daily_20261028_135509_203053dd` 成功自动解除拼图验证码，但广告、等级、听书奖励仍失败。维护版GUI批次 `daily_20261028_140343_ceed71d7`：1分钟听书成功，暂停已验证；每日广告成功，记录 `DailyAdFlow_20261028_142021_472301` 有12/12截图；该批次等级失败，后续修复。等级复跑 `daily_20261028_142213_f8808e4f` 在提现挽留弹窗超时，保留失败记录。最终GUI复跑 `daily_20261028_142836_71fd141b` 成功，实机退出挽留弹窗、赠币卡连续三帧已移除、积分行今日已完成。
**未覆盖 / 遗留**：最终复跑积分已完成，禁用加速后的新广告播放分支尚未再次触发；真实赠币广告观看及积分广告拉起在前序批次发生，最终仅验证完成状态与弹窗恢复。本次未重跑已成功的阅读、游戏，也未另跑35分钟听书。上游最新版本本身未消除上述问题，日常使用保留修复版。
**分支**：`codex/qq-reader-daily-20261027`，未提交、未推送、未合并；保留开工前已有修改。
**回滚**：仅还原本条对应增量及本机Python/验证码配置，不覆盖已有改动。上游下载和证据在GameFlow downloads及各目录runtime中。

---

## 2026-10-28 · 修复每日领奖遮挡、听书收尾及广告浏览与等级页验收

**触发**：完整 GUI 批次 `daily_20261028_004257_664326e5` 中，首轮阅读领奖被签到弹窗遮挡；听书已听35分钟但后置领取找不到入口；等级广告点“我的”无页面变化；每日广告因浏览要求停止。

| 模块 | 现象 / 根因 | 修改 |
| --- | --- | --- |
| `tasks/reading_reward.py` | 能识别遮罩后的阅读卡，于是点击被签到弹窗截获 | 每次读取奖励页先检查验证码、关闭弹窗并重新确认，再定位阅读奖励；验证码透传退出码10 |
| `tasks/audiobook_reward.py`、`scripts/daily_all.py` | 听书结束仍在播放页，旧逻辑盲点书架坐标且只找顶部入口 | 幂等暂停并验证媒体状态；公共导航/交接确认起点；只点每日听书行按钮并核对同一行已领取证据 |
| `scripts/run_task.py` | 队列首项听书没有前项交接，残留广告页导致旧流程超时 | 播放前也确认公共书架起点 |
| `tasks/level_ad.py`、`scripts/run_task.py` | 底部标签贴近导航边缘；旧等级流程未核对赠币行且不支持浏览广告 | 点击已识别tab上方图标，确认等级入口；支持展开的等级福利页；两项广告复用广告适配器，分别检查赠币/积分行完成标记，最多3条重试 |
| `tasks/ad.py`、`tasks/ad_corner.py` | 浏览广告直接报错；精简Python缺OpenCV导致图形X始终无法识别 | 仅识别明确详情入口、确认跳转、浏览35秒后返回；购买/下载型广告关闭换条，连续无效有上限；标准库PNG解码+四向斜线和圆环检测，排除静音图标 |
| `reward/nav.py` | 书架动态领币按钮位置不固定 | 放宽纵向范围，仍限制右侧完整领币文案，排除悬浮图标 |

**改动文件**：上表文件，`tests/test_daily_failures_20261028.py`、真实OCR与广告顶角截图夹具、本日志。原有GUI F8正式预设快捷键一并记录。
**验证**：11项标准库回归通过；11项已有无参回归断言通过。完整pytest未运行，环境未安装pytest。GUI复跑 `daily_20261028_041617_2b7ca07c`：阅读奖励检查、听书领奖成功，设备确认停止播放。复跑 `daily_20261028_042708_52e9fd7b`：每日广告详情浏览后出现“恭喜获得奖励”、成功关闭并返回奖励页，随后安全验证触发，记录 `DailyAdFlow_20261028_043032_666242` 为BLOCKED_BY_CAPTCHA，未自动求解。
**未覆盖 / 遗留**：后续补入的听书首项起点检查、展开等级福利页分支尚待验证码解除后再次实机验证；广告12/12及等级两项完成未通过，不标成功；暂停播放中的音频尚待1分钟播放复测。阅读签到遮罩分支由本轮真实OCR回放覆盖，复跑时当日弹窗未再次出现。
**分支**：`codex/qq-reader-daily-20261027`，尚未提交、推送或合并，保留开工前已有未提交改动。
**回滚**：仅还原本条对应增量；不要覆盖开工前已有改动，不修改旧工程备份目录。

---

## 2026-10-28 · 修复 QQ 阅读模拟器选择与游戏、广告入口

**触发**：10 月 27 日 GUI 试跑 `daily_20261027_232244_69549b50`：阅读成功、听书后置奖励领取失败、游戏停留书架；后续广告查找失败。

| 模块 | 现象 / 根因 | 修改 |
| --- | --- | --- |
| `启动QQReaderGUI.cmd` | 启动器硬编码实例 0 且配置读取命令转义错误 | 读取本机配置中的管理器、ADB、实例和地址；设备已连接时跳过可能阻塞的管理器查询 |
| `qqreader/tasks/game.py` | 游戏任务只依赖旧入口特征, 新书架按钮文案不匹配 | HOME 下复用奖励页 OCR 导航并确认页面 |
| `qqreader/reward/nav.py` | 广告查找从游戏卡向下滚, 错过上方视频卡 | 看到游戏卡或底部标记时向上查找 |
| `qqreader/tasks/ad.py` | 要求跳转第三方浏览的广告反复退出且计数不增 | 识别实机“点击后看/浏览30秒获得奖励”并停止报告 |
| `qqreader/gui/app.py` | GUI 子进程输出仅显示在窗口, 关闭后无法诊断 | 输出另存 `runtime/logs/gui_output_<pid>.log`; F6 选择一分钟试跑预设 |

**改动文件**：上表文件、`tests/test_recovery_20261027.py`、本日志。
**验证**：GUI 一分钟阅读成功；听书 MAA 节点播放并计时成功, 一分钟不足以领取 30 分钟奖励, exit 2；游戏单项复跑 `DailyGameFlow_20261027_234314_104352` 成功；广告进入视频后遇外部浏览要求, 中止；两个真实 OCR 帧回归断言通过。pytest 未安装。
**未覆盖 / 遗留**：外部浏览广告停止规则未再次实机复验；广告 12/12 和完整 30 分钟听书未验证；管理器在设备未连接时仍可能查询阻塞。
**分支**：`codex/qq-reader-daily-20261027`。
**回滚**：还原本条涉及的本次修改, 保留原有未提交改动。

---

## 2026-10-27 · 修复书架领币入口尾随箭头识别

**触发**：10 月 27 日 DailyAdFlow 入口定位失败，DailyGameFlow 停留书架；历史真实 OCR 帧出现“领20赠币>”。

| 模块 | 现象 / 根因 | 修改 |
| --- | --- | --- |
| `qqreader/reward/nav.py::_shelf_reward_button` | 按钮文字带箭头时全匹配失败，导致无法从书架进入奖励页 | 允许按钮文案尾随箭头，仍限定书架顶部位置并等待奖励页确认 |
| `启动QQReaderGUI.cmd` | 精简版 Python 缺少 tkinter 且忽略 PYTHONPATH，GUI 无法启动 | 使用具备 tkinter 的本地解释器启动 GUI 文件，任务解释器配置不变 |

**改动文件**：`qqreader/reward/nav.py`、`tests/test_issue15_reward_nav.py`、`启动QQReaderGUI.cmd`、本日志。
**验证**：真实 OCR 帧断言通过；pytest 当前环境不可用；GUI 窗口已启动，但窗口截图超时，无法完成实机交互。
**未覆盖 / 遗留**：听书旧运行组件已从本机发行包恢复，尚未验证；游戏和广告完整运行未验证。
**分支**：`codex/qq-reader-daily-20261027`。
**回滚**：还原上述本次修改；旧组件可移回来源目录。

---

---

## 2026-10-30 · 游戏挂机：画面冻结安全网不再把静止挂机当卡死，冻结阈值改为可配置

**触发**：用户审阅代码指出（本会话）：`qqreader/runner/runner.py` 主循环末尾的「画面冻结」安全网（注释 QQR-FIX1，2026-09-12 随 `8267012` 入库）会打断 `DailyGameFlow` 的静止挂机。离线模拟复现：`build_game_definition`，观测器恒返回同一帧，FakeClock，默认 `RunnerConfig`，挂机 22 分钟、超时 30 分钟。没有实机记录；实机是否触发取决于挂机期间 OCR 是否完全不变（例如全屏游戏没有状态栏时钟）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 调度核心 `qqreader/runner/runner.py::TaskRunner._run`（画面冻结安全网） | 每 18 轮（约 3 分钟）触发一次 `safety.frozen_screen` → `_recover(…, "progress_stall")`，沿恢复阶梯升级：3.2 分钟 RESCREENSHOT、6.2 REEVALUATE_STATE、9.2 DISMISS_POPUP（点 `popup_close`）、12.2 PRESS_BACK、15.2 REENTER_TASK_ENTRY（`launch_app com.qq.reader`）、18.2 RESTART_APP（stop + launch，会杀掉游戏），都在 22 分钟（命令行默认）/ 25 分钟（GUI 默认）挂机结束之前。游戏运行帧和 QQR-36 公告帧结果相同 | 安全网只看「OCR 签名不变、没有 TAP/SWIPE/PRESS_BACK」，挂机的 WAIT 轮也被累计；`recovery_attempt` 只在页面状态变化时清零，画面不变就一级级升级；阈值 18 写死在循环里 | `StepResult` 新增 `hold_until`（有意静止的截止时刻，`clock.now()` 口径）。这一步开始时还没到截止时刻的声明轮次不累计冻结轮数；画面变化、触控照常清零；声明过期照常累计，适配器不能无限压住安全网。阈值改为 `RunnerConfig.frozen_screen_rounds`（默认 18，必须 ≥ 1），诊断写出轮数；`step.advance` 诊断在有声明时带上 `hold_until`。没有任务名判断 |
| 游戏任务 `qqreader/tasks/game.py::GameTaskAdapter.advance` | 同上 | GAME_RUNNING 的计划动作 `Action.wait(10.0)`、公告/登录落地页分支（QQR-36）每轮 WAIT 10 秒，都没有告诉调度核心这是计时挂机 | 新增 `_declare_hold`：两个分支的「开始挂机计时」步和挂机中的每轮 WAIT 声明 `hold_until = game_started_at + 挂机时长`。GAME_RUNNING 挂机中改为在分支内直接返回（等待动作仍取自计划，行为与原来落到 `super().advance` 相同）。加载/协议页、重连页（「游戏仍在加载/协议页，暂不计时」「游戏重新出现加载/协议页，保留已累计挂机时间」）不声明，冻结照常触发恢复 |

**改动文件**：`qqreader/runtime/context.py`、`qqreader/runner/runner.py`、`qqreader/tasks/game.py`、`tests/test_qqr7_frozen_screen.py`（新增 12 项）、本日志。
**验证**：
- 新测试先写：未改代码时 10 failed、2 passed（通过的 2 项是「真冻结仍恢复」对照，原安全网本来就会触发）；修改后 12 passed。这些是调度逻辑测试，不是识别测试：公告帧取自 QQR-36 的真机 OCR，运行帧、重连帧是 `tests/helpers.py` 的合成观测。覆盖内容：
  - 静止画面挂机满时长（运行帧 / 公告帧 × 命令行 22/30 分钟、GUI 25/35 分钟）：全程没有 `safety.frozen_screen`、没有恢复动作，不点 `popup_close`，不 launch / stop；第一次触控是到点后的退出动作，挂机中每轮都声明了同一个截止时刻。
  - 挂机后正常退出并回到奖励页，结果 SUCCESS。修改前这两项以 TIMEOUT 结束：12.2 分钟的恢复返回键提前离开了游戏。
  - 卡在「正在连接服务器」、被确认成 GAME_RUNNING 的加载页（原 QQR-FIX1 场景）：适配器不计时、不声明，默认 18 轮后照常 RESCREENSHOT → REEVALUATE_STATE → DISMISS_POPUP。计时开始后画面变成同样的重连冻结页，也在挂机期间照常触发。
  - 调度核心通用层：未声明的 WAIT 按 `frozen_screen_rounds=5` 触发；声明在 300 秒过期后 5 轮触发（350 秒）；截止前不触发；默认值 18 与参数校验。
- 变异检查（在临时副本里改代码，仓库未动）：调度核心忽略声明 → 8 项失败；适配器不声明 → 6 项失败；去掉截止时刻限制 → 1 项失败。
- 全量 pytest：在云端 Linux 容器里跑（临时虚拟环境，Python 3.10.20 + pytest 9.2.0，另装 numpy / opencv-python-headless / pyyaml / pillow 供现有测试导入，没装 MaaFw；没有本机 `dev/` 和 `_backup_old_project_20260909_200716`）。改动前 609 passed、110 failed、59 skipped；改动后 621 passed、110 failed、59 skipped，失败项逐项相同：100 项缺本机 pipeline `dev/resource/pipeline/qq_reader_trial.json`；6 项缺旧工程目录（`test_issue13_legacy_timeout` ×4、`test_legacy_resource_isolation` ×2）；1 项 Windows 路径（`test_emulator_detect`）；3 项是已知的 40 / 35 秒不一致（`test_ad_round_regressions` ×2、`test_qqr27_ad_flow` ×1）。`git diff --check` 通过。
- 实机：**未实机验证**（云端容器里没有模拟器和 ADB）。
**未覆盖 / 遗留**：
- 「静止画面挂机不触发恢复」「卡住的加载/重连页仍触发恢复」「声明过期照常累计」都只由单元测试覆盖。以往实机记录里是否出现过 `safety.frozen_screen` 未核查（可在本机 `runtime/records/` 里搜）。
- AGENTS.md 要求推送前在本机跑一次「1 分钟试跑」，本次没跑。1 分钟挂机不到 18 轮，碰不到这个安全网；要验证本修复，需要跑一次默认 22 / 25 分钟的 `DailyGameFlow`，并确认挂机期间的记录里没有 `safety.frozen_screen` / `recovery.action`。
- 阈值只是 `RunnerConfig` 参数：`scripts/run_task.py`、`scripts/run_game_flow.py`、MFA Agent 都用默认 18 轮，没有命令行参数或配置文件项。
- 只有游戏挂机声明了有意静止；广告等任务的 WAIT 仍按原规则累计。
- 本次未改：`recovery_attempt` 仍只在页面状态变化时清零；挂机到点后如果退出动作无效、画面不变，适配器每轮按返回键直到超时。
**分支**：`claude/keen-noether-9mt47n`（本会话指定的分支，基于 `master` `4047cc6`）；未推送、未合并。
**回滚**：`git log --oneline -S "画面冻结安全网不再把静止挂机当卡死" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-10-28 · 可移植适配：多模拟器自动发现、分辨率兼容检查，修复非 720 宽设备上阅读点错书

**触发**：用户要求做可移植适配，重点验证不同分辨率、不同模拟器的通用性，并上传 GitHub、发布新 release。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 启动器 `启动QQReaderGUI.cmd` | 写死 `D:\Program Files\Netease\MuMu Player 12\shell`、实例 0、默认端口 16384；别的盘符或别的模拟器找不到设备 | 第 2–5 步只认 MuMuManager | 新增 `qqreader/maa/emulator.py`：从配置、注册表和各盘符的默认安装目录找 MuMu 12（`shell\` / 4.x `nx_main\`）、雷电 9、BlueStacks 5、夜神、逍遥及 PATH 里的 adb；按「配置地址在线 → 管理工具（`MuMuManager info -v all` / `ldconsole list2` / `bluestacks.conf`）→ `adb devices` → 默认端口」找设备；没有偏好时按 MuMu → 雷电 → BlueStacks → 夜神 → 逍遥的顺序选；MuMu / 雷电 / 逍遥可自动拉起；只回写 `adb_path` / `adb_address` / `emulator_path`（路径只差斜杠时不改写）；没有本机配置时按示例生成。默认端口先做 0.3 秒 TCP 探测（无设备时探测从 43 秒降到 7 秒）。启动器第 2–5 步改为调用 `prepare --launch`，实例序号可用 `QQREADER_EMULATOR_INDEX` 指定 |
| `调试QQReader.cmd` | 同样写死 MuMu 目录 | 同上 | MuMu 目录优先取本机配置 `emulator_path`（MuMuManager.exe 所在目录），实例序号读 `QQREADER_EMULATOR_INDEX`；保持 GBK |
| 分辨率（新增 `qqreader/maa/display.py`） | 横屏、非 9:16、DPI 不匹配的设备上任务跑到一半才识别失败，看不出原因 | 坐标按 720×1280 / 240 DPI 标定（实测日常 MuMu：`wm size` 720x1280、`wm density` 240），之前没有任何检查 | 读 `wm size` / `wm density`（Override 优先）判定：一致 ok；9:16 且 DPI 等比 warn（提示滑块 sendevent 用设备像素）；横屏 / 非 9:16 / 逻辑宽度偏差 >5% fail。`CtypesMaaClient._create_controller` 连接 ADB 设备时调用 `enforce_display`：fail 拒绝连接并给出改法，`QQREADER_DISPLAY_CHECK=warn/off` 可降级。体检 `doctor` 新增「截图坐标系」「设备分辨率」两项 |
| 自动阅读 `scripts/auto_read_30min.py` | 1080×1920 / 360 DPI 实机：点书名后进了「我的笔记」，exit 3 | 书名 OCR 框是 Maa 的 720 坐标，脚本却用 `adb shell input tap` 直接点设备像素（720 坐标 (294,462) 落在上一行「我的笔记」） | 新增 `to_device` / `swipe`：启动时读设备分辨率，`tap` 与正文上滑都按 `设备短边/720` 换算 |
| 听书封面截取 `qqreader/gui/cover.py` | 1080 宽设备上截出的封面比 Maa 截图里的大 1.5 倍，模板匹配不到 | `capture_screen_png` 返回原始像素截图 | 新增 `normalize_short_side`，截图先缩放到短边 720 |
| 离线自定义控制器 `CtypesMaaClient` | 离线喂图做 OCR 报 `Tasker not inited` | 自定义控制器创建后没有 `PostConnection`，也没设短边 | 补设短边与连接 |
| MFA `interface.json` | 控制器名「MuMu安卓端」 | — | 改为「安卓模拟器（ADB）」，由 `qqreader/mfa/interface.py` 重新生成 |

**改动文件**：`qqreader/maa/emulator.py`（新增）、`qqreader/maa/display.py`（新增）、`qqreader/maa/ctypes_client.py`、`qqreader/maa/doctor.py`、`qqreader/gui/cover.py`、`qqreader/mfa/interface.py`、`mfa/interface.json`、`scripts/auto_read_30min.py`、`启动QQReaderGUI.cmd`、`调试QQReader.cmd`、`tests/test_emulator_detect.py`（新增）、`tests/test_display_compat.py`（新增）、`tests/test_resolution_scaling.py`（新增）、`tests/fixtures/images/reward_home_720x1280_20261019.png`（新增，10-19 实机奖励页截图，无账号信息）、`tests/test_maa_adapter.py`、`tests/test_mfa_interface.py`、`docs/portability.md`（新增）、`README.md`、本日志。
**验证**：
- 单元测试：新增 3 个文件。`test_resolution_scaling.py` 用真实截图放大到 1080×1920、1440×2560 后交给真实 MaaFramework（自定义控制器、短边 720）：三种分辨率截图都缩放回 720×1280，OCR 读到同样的 4 处关键文字、中心偏差 ≤6px，点击 (360,640) 分别映射到 (540,960)、(720,1280)；没有 Maa 运行时自动跳过。`test_display_compat.py` 含阅读脚本换算回归（复现 1080 实机误点的坐标）。`test_maa_adapter.py` 的体检检查项清单加上「截图坐标系」。
- 全量 `py -3.10 -m pytest`（worktree，`dev/` 与 `_backup_old_project_20260909_200716` 以目录联接接入）：773 passed、3 failed、2 skipped（18.0s）。3 项失败是已知的 40 / 35 秒不一致（`test_ad_round_regressions` ×2、`test_qqr27_ad_flow` ×1），与 10-19 条目的基线相同。
- 实机（命令行 `scripts/run_task.py`，worktree 代码，MuMu 12 实例 0）：
  - 720×1280 / 240：体检通过；`LaunchQQReader` exit 0；`DailyReadingFlow --minutes 1` 07:14–07:16 exit 0（正文停留 1 分钟，阅读奖励已领）。
  - `wm size 1080x1920` + `wm density 360`：体检通过（warn）；`DailyReadingFlow` 修复前 07:16–07:17 exit 3（误入「我的笔记」），修复后 07:19–07:20 exit 0（日志「按 ×1.5 换算」，正文停留 1 分钟）。
  - `DailyGameFlow --duration-minutes 1`：1080×1920 07:21–07:36 TIMEOUT，720×1280 基线 07:37–07:52 同样 TIMEOUT，两次都是滚到奖励页底仍找不到「玩游戏 / 在线时长」任务行（今天页面上没有这一行），与分辨率无关。
  - `wm density 320`：体检与 `LaunchQQReader` 都在连接时被拒绝（exit 12），提示改 DPI 240。
  - 测试后 `wm size reset`、`wm density reset`，已确认恢复 720x1280 / 240。
  - 启动器：用截断副本（在启动 GUI 前退出、`ROOT` 指向本 worktree）实跑第 1–5 步。首次实跑暴露两处问题：① 新写的一行中文 `rem` 注释在 936 / 65001 代码页下都被 cmd 拆成命令执行（报「不是内部或外部命令」），改成英文后两种代码页都干净；② 全新配置时注册表里只有雷电（本机 MuMu 12 没有卸载注册项），拉起了雷电实例 0（横屏 1920×1080，分辨率检查正确判 fail）。已加默认安装目录扫描和 MuMu 优先，复查 `discover_installations` 依次返回 MuMu、雷电、platform-tools。被拉起的雷电实例已关闭。
  - `调试QQReader.cmd`（GBK）：截取变量段实跑。没有配置时 `MUMU_DIR` 为默认目录；配置 `emulator_path` 为 `X:\Nowhere 测试\MuMu\shell\MuMuManager.exe` 时取到 `X:\Nowhere 测试\MuMu\shell`；`QQREADER_EMULATOR_INDEX=2` 时 `VMINDEX=2`。`status` 模式输出正常。
  - 雷电 9 实例 2（720×1280 / 320，新建实例默认值）：`prepare --launch` 28 秒拉起并选中 127.0.0.1:5559；体检严格模式拒绝，`QQREADER_DISPLAY_CHECK=warn` 下连接、截图、OCR（21 条）、点击通过；临时 `wm density 240` 后判定 ok，随后复原并关闭实例。没有本机配置、没有路径提示时，从注册表找到雷电并按示例生成配置。实例名起初显示乱码（`PYTHONUTF8=1` 下按 UTF-8 解 GBK），改为按 `GetACP()` 解码后正常，补了回归测试。
**未覆盖 / 遗留**：
- 滑块验证码 `qqreader/captcha/slide.py` 的 sendevent 拖动直接写 720 坐标系的数值，非 720 宽设备上大概率拖错位置；该模块按 AGENTS.md 禁止修改，只在分辨率检查的 warn 提示里写明。需要用户同意后另开任务。
- BlueStacks 5、夜神、逍遥、真机只由单元测试覆盖（本机未安装）。
- 雷电 9 实例里没有 QQ 阅读（登录需用户本人完成），未在雷电上跑任务。
- 广告、等级页广告、听书三类任务未在 1080×1920 下实机跑（都经 Maa 点击，由 OCR / 点击换算测试覆盖）。
- `scripts/package_release.py` 仍写死 MuMu 路径与旧版本号；本次 release 与上一版一样只发源码，未用它打包。
- 重新生成 interface.json 后控制器改名，MFAAvalonia 若记住了旧名称，首次打开可能需要重新选一次控制器。
**分支**：`claude/portability-adaptation-testing-5beafe`（基于本地 `master` `9b51fce`）。
**回滚**：`git log --oneline -S "可移植适配：多模拟器自动发现" -- CHANGELOG.md` 定位后 `git revert <hash>`（合并提交用 `git revert -m 1 <hash>`）。

---

## 2026-10-19 · 等级页广告：关闭「暂无可播视频」弹窗；「去浏览15秒」浏览弹层点「我要加速」领奖

**触发**：用户要求修正等级页广告遇到的问题。最近 4 次 `DailyLevelAdFlow` 失败（`runtime/records/daily_flows/`，均 exit 2）：`mfa_20261013_070802_e2cb29f0`、`mfa_20261014_104335_dd9a271c`、`mfa_20261016_144806_d665eacf`、`mfa_20261019_160110_39ab3243`；用 `runtime/logs/maafw.bak.2026.10.14-02.21.09.164.log`、`…10.14-06.02.36.744.log`、`…10.17-14.51.00.124.log`、`…10.19-11.20.12.811.log` 的 OCR 逐帧还原。这些运行用的是主目录当时检出的 `codex/restore-slide-captcha-20261018`（`0422420`），本分支以它为基线，不是 `master`。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 赠币广告（10-14 04:44、10-19 10:01） | 点「立即领取」后弹出「暂无可播视频，点击下方广告领取本次激励奖励」，里面是淘宝广告卡（「立即领取」(292,849)、底部 X (336,1009)）。10-19：`LevelCoinAdNotStarted` 空等，`LevelClickCoinAdAgain` 点中广告卡的「立即领取」，跳到淘宝「正在跳转 / 下载淘宝」页，`LevelAdUnknownWait` 空等 20 次失败；10-14：等待后落到 `AdReturnStable` 失败 | 弹窗背后仍能读到「用户等级」，被当成“广告没拉起”；入口节点 `^立即领取$` 没有 ROI，弹窗里的同名按钮也会命中 | `scripts/run_task.py::_apply_level_no_video_overrides`（新增）：`LevelAdNoVideoDialog`（OCR「暂无可播视频」，DoNothing）→ `LevelAdNoVideoClose`（OCR 整框 X，ROI `[260,940,200,140]`，Click）→ 按 `LevelAfterAd` 锚点回原广告的后续核对（赠币 → 继续积分广告；积分 → 核对「今日已完成」/ 换广告重试）。插在所有含 `Level*AdNotStarted` / `AdScrollDownRepeat` / `LevelAdUnknownWait` / `LevelAdAccelerateWait` 的 next 里、验证码和挽留弹窗之后。`LevelClick{Coin,Points}Ad[Again]` 加 ROI `[460,120,260,1100]`，只认等级页右侧按钮列。不点弹窗里的广告 |
| 积分广告（10-13 01:09、10-16 08:49） | 「看小视频」后是「去浏览15秒 / 我要加速 / 免看此广告 / 可提前13秒领奖」浏览弹层；`LevelAdAccelerateWait` 自我循环 120 次（约 5.5 分钟）画面不变，然后 `LevelAdUnknownWait` 失败 | 10-11 的「只等待」方案依据的是「去体验9秒 … 9s后自动放弃继续播放视频内」版式；「去浏览15秒」版式没有自动放弃，弹层期间视频暂停（10-08 实机已证实）。等待节点自己的 next 里也没有任何出口 | `_apply_level_browse_accelerate_overrides`（新增，移植未合并的 `617359d` 做法，用户 2026-10-08 同意）：`LevelBrowseAccelerate`（OCR 整框「我要加速」，ROI `[150,650,420,160]`，点击后停 20 秒，max_hit 3）→ `LevelBrowseLandingBack`（返回键，max_hit 4）→ 已有的 `LevelAdRewardGrantedSkip` 点顶部「奖励已领取｜跳过」。插在每个含 `LevelAdAccelerateWait` 的 next（包括它自己的）中它的前面；次数用完回到原来的跳过 / 放弃 + 换广告路径。不认「我要加速领奖」（10-12 弹窗仍点「继续播放视频内容」），「Ns后自动放弃」版式仍只等待。落地页内不点任何内容 |

**改动文件**：`scripts/run_task.py`；`tests/test_level_ad_no_video_browse.py`（新增 36 项）；`tests/fixtures/level_ad_no_video_20261019.json`（新增，5 帧真实 OCR：10-19 等级页、10-19 / 10-14 弹窗、淘宝跳转页、10-16 浏览弹层）；`tests/fixtures/level_browse_ad_20261008.json`（取自 `617359d`）；`tests/test_level_ad_runtime_overrides.py`、`tests/test_level_points_accelerate_wait.py`（见下）；本日志。
**验证**：
- 新测试先写：去掉两个新函数的调用时 27 项失败、9 项通过（9 项是“自动放弃版式仍等待”和幂等的对照）；加上后 36 项全部通过。
- 改了 3 处写死旧行为的断言：`test_level_ad_overrides_recover_from_bottom_and_static_download_ads` 的精确 next 列表首位加上 `LevelAdNoVideoDialog`；`test_level_icon_click_swallowed_retries_without_global_ocr_x_close` 的“Level 节点不认 X”豁免加上 `LevelAdNoVideoClose`（与 `LevelPromoClose` 一样先确认弹窗文字、只看窄 ROI），并补断言 ROI；`test_level_points_accelerate_wait.py` 的只等待帧去掉 `offer_browse_15s`（该版式就是 10-13 / 10-16 失败的现场，现在改由新测试断言点加速）。
- 全量 `py -3.10 -m pytest`（本 worktree，复制本机 `dev/resource` pipeline，并以目录联接接入 `_backup_old_project_20260909_200716`）：698 passed、9 failed、2 skipped。9 项失败在改动前的基线上完全相同：`test_ad_round_regressions` ×2、`test_qqr27_ad_flow` ×1（已知 40 / 35 秒不一致），`test_issue13_legacy_timeout` ×4、`test_legacy_resource_isolation` ×2（worktree 环境）。
- 实机（命令行 `scripts/run_task.py --task DailyLevelAdFlow --timeout-minutes 30`，worktree 代码，覆盖写在独立副本 `runtime/legacy_resources/legacy-*`；MFA 空闲时运行，未点 GUI）：17:11:29–17:12:29，exit 0，`success: true`。17:11:53 积分广告是「我要加速 / 可提前13秒领奖 / 请勿中断浏览」弹层 → 点「我要加速」(406,737) → 停 20 秒 → 17:12:14 在落地页按返回 → 「恭喜提前获得奖励｜奖励已领取｜跳过」→ 点跳过 → 等级页「任务已完成，积分奖励发放中」，积分行同一行「今日已完成」(570,609)。
**未覆盖 / 遗留**：
- 「暂无可播视频」弹窗的关闭只由真实帧回放测试覆盖，**未实机触发**：本次等级页上没有赠币行（「赢10-99赠币」不在页面上，`LevelClickCoinAd` 未命中，直接做了积分广告）；赠币奖励今天是否已经到账未核实（10:02 那次误点进了淘宝页）。
- 关闭弹窗后不再重试赠币广告，当天赠币那一项可能拿不到；整条流程的成功条件仍只认积分行「今日已完成」。
- 已经误入第三方跳转页（「正在跳转 / 下载淘宝」）时仍只会等待，没有加返回键处理。
- 主目录 `G:\project_X` 11:59 被切回 `master`（`dcac7bf`，reflog 可查），而 MFA 在用的代码在 `codex/restore-slide-captcha-20261018`；`mfa/agent/main.py` 在 master 上不存在，当前 MFA 的 Agent 进程是切换前启动的。重启 GUI 前需要用户决定主目录检出哪个分支。本次未改动主目录。
- `617359d`（`claude/qqreadergui-startup-ad-recognition-61f65e`）的其余内容（阅读奖励导航合并）未移植。
**分支**：`claude/level-ad-no-video-20261019`（基于 `0422420`）；未推送、未合并。
**回滚**：`git log --oneline -S "关闭「暂无可播视频」弹窗" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-10-18 · 恢复滑块自动验证：启动 GUI 时清除继承的 manual 覆盖

**触发**：用户要求恢复被切为人工验证的滑块模块；今天 `gui_DailyAdFlow_20261018_113522.log`、`gui_DailyAdFlow_20261018_121713.log` 均以「未配置自动求解器，等待人工处理验证码」结束。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| GUI 启动环境 / 广告验证码守卫 | 本机配置 `captcha.solver=slide`，运行却使用人工守卫 | 现场 MFAAvalonia PID 86252 及 Agent PID 19516 均继承 `QQREADER_CAPTCHA_SOLVER=manual`；配置加载器按约定用环境变量覆盖文件。用户和系统注册表均未设置该变量，属于进程链残留 | `启动QQReaderGUI.cmd` 初始化时清除该变量，GUI 与子进程按本机配置选用原有自动滑块求解与求解后复核；不改求解算法、CLI 的环境覆盖机制或人工兜底 |

**改动文件**：`启动QQReaderGUI.cmd`、`tests/test_mfa_agent_entry.py`、`CHANGELOG.md`。
**验证**：新增回归先执行真实启动初始化批处理，复现 `manual ManualCaptchaGuard`；修复后验证实际广告任务装配为 `slide VerifyingCaptchaGuard`。相关测试 47 passed、1 skipped；加强任务装配断言后入口测试 11 passed。全量 672 passed、4 failed、1 skipped（13.97s）：`test_ad_round_regressions` 两项及 `test_qqr27_ad_flow` 一项为已有 40 秒断言与 35 秒实现不一致；`test_issue15_reward_nav` 一项缺少开工时已删除的 `runtime/screenshots/ad_watch/captcha_now.png`。`git diff --check` 通过。空闲旧 GUI 正常关闭后经正式启动器重启；读取新 GUI PID 10496、Agent PID 47192 的实际环境，确认覆盖变量均不存在。
**未覆盖 / 遗留**：未运行广告或真实滑块求解；配置与入口已恢复不代表验证码通过。保留原截图删除与未跟踪快捷方式，不提交。未修改全局环境。
**分支**：`codex/restore-slide-captcha-20261018`；仅本地提交，不推送、不合并。
**回滚**：用 `git log --oneline -S "恢复滑块自动验证：启动 GUI 时清除继承的 manual 覆盖" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-10-12 · 广告「获得加速机会」弹窗：点「继续播放视频内容」，再多等 30 秒

**触发**：用户贴出新广告形式截图（「获得加速机会！去看9秒可直接拿奖励 / 我要加速领奖 / 继续播放视频内容」，顶部「还需观看28秒领奖｜跳过」），要求点下方文字继续看视频，并在原等待基础上延长 30 秒。对应今天三次 `DailyAdFlow` 失败：`mfa_20261012_234639_db3a34bc`、`mfa_20261012_235405_fefbb57d`、`mfa_20261012_235812_fc36744e`（`runtime/records/DailyAdFlow_20261012_175124_078016.json`、`…_175726_088040.json`、`…_180749_747125.json`，均为 `ad_exit_unconfirmed`）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `DailyAdFlow` / `qqreader/tasks/ad.py::AdTaskAdapter.advance` | 记录里三次都是：进广告 → `点击特征 ad_ocr_accelerate` → 等 35 秒 → 点「跳过」→ 点 (48,70) → 返回键 → 20 秒未回奖励页，`ad_exit_unconfirmed`。失败截图里弹窗仍在，倒计时停在 27 / 28 秒；17:57 那次停在第三方应用详情页（「去浏览9秒 / 立即下载」） | 弹窗按钮「我要加速领奖」包含旧文案「我要加速」（`ad_ocr_accelerate`），被当成加速按钮点掉，跳去第三方应用；弹窗挂着时倒计时不走，之后怎么退都看不满 | 新增 `_handle_accelerate_offer`，排在广告播放分支最前：同屏有「加速机会 / 加速领奖 / 可直接拿奖励」且有「继续播放视频内容」时点后者（新特征 `ad_ocr_continue_video`，「10s后自动放弃继续播放视频内容」同样命中）；重新截图确认弹窗消失后等 30 秒，本轮还没做过 35 秒初始等待时合并成 65 秒；弹窗还在就再点，不开始计时。有「我要加速领奖」但小字没被 OCR 读到时只等 2 秒重看，不点加速。同屏有「坚持退出 / 放弃奖励」时不介入，仍走原退出分支。回到奖励页时清掉未用的加长等待 |
| 同上 | 这类广告底部写着「上滑或点击 跳转至详情页或第三方应用」，命中直播间文案「上滑或点击」，会跳过 35 秒初始等待并每 5 秒下滑一次 | `live_texts` 里的「上滑或点击」对这类倒计时视频不成立 | 新增 `_has_reward_countdown`：顶部是「还需观看N秒领奖」时不按直播间处理（先等 35 秒，不下滑） |
| `DailyLevelAdFlow` / `scripts/run_task.py::_apply_level_accelerate_wait_overrides` | 用同一批真实帧离线回放等级广告 pipeline：弹窗帧和「还需观看28秒领奖｜跳过」帧的首个命中都是 `AdSkipBrowseOffer`（点顶部「跳过」，会弹退出确认） | `LevelAdAccelerateWait` 的正则不认「还需观看N秒领奖」；pipeline 里没有「继续播放视频内容」节点 | 等待正则加 `还需观看\d+秒领奖`；新增 `LevelAdAccelerateDecline`（OCR「继续播放视频内容」，ROI `[100,600,520,500]`，Click，post_delay 30000，max_hit 3），插在各 next 列表的 `LevelAdAccelerateWait` 之前；新增 `LevelAdRewardGrantedSkip`（`AdSkipBrowseOffer` 的副本，只认「奖励已领取/发放…跳过」）排在它前面，10-04「恭喜提前获得奖励」弹窗仍按原样点顶部跳过退出。只在等级广告的临时 pipeline 生效，不改 `dev/resource` |

**改动文件**：`qqreader/tasks/ad.py`、`qqreader/page/feature_keys.py`、`scripts/run_task.py`、`tests/test_ad_accelerate_offer.py`（新增，30 项）、`tests/fixtures/ad_accelerate_offer_ocr_frames.json`（新增，5 帧）、`CHANGELOG.md`。
**验证**：
- 样本：今天失败现场的 5 张真机截图（`runtime/screenshots/20261012/DailyAdFlow_20261012_*`），用本机 `dev/resource` 的 Maa OCR 离线识别（自定义控制器喂图）得到原始文字框，未手改。
- 新测试先写：修复前 `DailyAdFlow` 部分 11 项中 9 项失败（另 2 项是「行为不变」的对照）；修复后 `tests/test_ad_accelerate_offer.py` 30 项全部通过。等级广告部分的测试是实现后补的，修复前的走向见上表的离线回放。
- 全量 `py -3.10 -m pytest`：671 passed、3 failed、2 skipped。3 项失败在基线提交 `219d431` 上同样失败（`test_ad_round_regressions` ×2、`test_qqr27_ad_flow` ×1，期望 40 秒初始等待，代码是 35 秒）。
- **未实机验证**：没有跑任何任务。
**未覆盖 / 遗留**：
- 点「继续播放视频内容」后弹窗是否立即消失、30 秒后顶部变成什么文案（推测是 10-04 同款 SDK 的「奖励已领取｜跳过」，已有出口处理）都没有实机帧，只由单元测试覆盖。
- 等级广告今天的失败（`mfa_20261012_235125_daa0d570`，exit 2）没有证据是这个弹窗引起的，本次只按离线回放补了同款处理，未实机触发。
- 已经误点进第三方详情页的状态（17:57 那帧）没有单独处理：修复后不会再走到；等级广告在该帧上会等待。
- 交接检查把残留广告的「还需观看27秒领奖｜跳过」当开屏点「跳过」再「坚持退出」，能清场，未改。
- 本分支由 `dcac7bf`（与本地 `master` 相同）快进到主目录在用的 `codex/reading-game-log-fix-20261004`（`219d431`）后再改，不是基于 `master`。Linear 连接失败，未查到对应 Issue 编号。
**分支**：`claude/new-ad-format-extended-wait-bfc693`；未推送、未合并。
**回滚**：`git log --oneline -S "获得加速机会」弹窗：点「继续播放视频内容" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-10-12 · 启动 MFAAvalonia 前写入「新手教程已完成」，新 GUI 不再每次弹教程

**触发**：用户反馈每次打开新 GUI（MFAAvalonia）都会弹出新手教程，要求关闭并测试。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| GUI 启动器 / MFAAvalonia | 打开新的 MFAAvalonia 时，主界面蒙上遮罩并弹出「工具栏概览 … 下一步」新手教程 | MFAAvalonia 启动时读 `mfa/config/config.json` 的 `UI.HasCompletedFirstUseTutorial`，不是 `true` 就弹教程，只有把教程走完才自己写入（上游 `RootViewContent.axaml.cs` / `TeachingTipOverlay.axaml.cs`）。`mfa/config/` 被 `.gitignore` 忽略，每一份新的 MFA 目录（重新解压、新 worktree、从别处拷贝程序文件）都没有这个键：主目录 `mfa/config` 是 2026-10-12 09:19 才新建的（`mfa/logs/log-20261012.log`：「检测到仅包含临时启动数据的 default 实例文件，按首次启动处理」） | 新增 `qqreader/mfa/first_use.py::ensure_tutorial_completed`：配置不存在则新建只含该键的 `config.json`；已存在则只补这一个键、其余键原样保留；已是 `true` 不改写；读不懂的配置不覆盖。`启动QQReaderGUI.cmd` 6a 段在 `start … MFAAvalonia.exe` 之前调用 `%PYEXE% -m qqreader.mfa.first_use "%ROOT%mfa"`（任何情况返回 0，不拦启动） |

**改动文件**：`qqreader/mfa/first_use.py`（新增）、`启动QQReaderGUI.cmd`、`tests/test_mfa_first_use.py`（新增，9 项）、`CHANGELOG.md`。
**验证**：
- 单元测试：`tests/test_mfa_first_use.py` 9 项 + 其余 3 个 MFA 测试文件共 58 项全部通过。
- 全量 `py -3.10 -m pytest`（本 worktree）：605 项，549 passed、55 failed、1 skipped。失败与本次改动无关：46 项是 worktree 里没有未入库的 `dev/resource/pipeline/qq_reader_trial.json`（`FileNotFoundError`），其余 9 项是已知失败（`test_ad_round_regressions` ×2、`test_issue13_legacy_timeout` ×4、`test_legacy_resource_isolation` ×2、`test_qqr27_ad_flow` ×1）。
- GUI 实机（MFAAvalonia v2.16.2，把主目录 `mfa` 的程序文件拷到本 worktree 的 `mfa/`，不带 `config/`，按进程 ID 截取窗口）：
  - 对照（不经启动器直接运行 `MFAAvalonia.exe`）：弹出「工具栏概览」教程，`config.json` 里没有该键 —— 复现。
  - 修复后（删掉 `config/` 等运行时目录，运行 `启动QQReaderGUI.cmd`）：启动器输出「已关闭 MFAAvalonia 新手教程」，窗口无教程无遮罩，两个 preset 实例「正式每日」「1 分钟试跑」照常创建，实时视图连上模拟器；MFA 随后写回的 `config.json` 仍保留 `"UI.HasCompletedFirstUseTutorial": true`。
  - 测试用的 MFA 进程按进程 ID 结束，拷入的程序文件已删除；未动主目录正在运行的 MFAAvalonia。
**未覆盖 / 遗留**：未跑任何 QQ 阅读任务（本次不涉及任务流程）。绕过启动器直接双击 `mfa\MFAAvalonia.exe` 打开一份全新目录时仍会弹教程。主目录当前 `mfa/config/config.json` 已是 `true`（15:38 写入），本修复合入前它也不会再弹。MFAAvalonia 首次启动会自动执行一次「启动任务」（连接模拟器、拉起 Agent），这是它原有行为，未改。
**分支**：`claude/tutorial-popup-issue-81925d`（基于 `6b11044`）；未推送、未合并。主目录工作区对 `启动QQReaderGUI.cmd` 另有未提交改动（去掉 `chcp 65001`），与本次改动不在同一行。
**回滚**：`git log --oneline -S "新 GUI 不再每次弹教程" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-10-11 · MFAAvalonia GUI 入口统一

**触发**：用户要求 ProjectX 的 GUI 启动入口默认使用新 GUI。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| GUI 启动器 | 调试入口仍直接打开 Tkinter；主入口含长批处理不应使用的 `chcp 65001` | 两个入口未统一到 MFAAvalonia，且改码页可能使长 `.cmd` 标签定位错位 | 主入口默认 MFAAvalonia；调试 GUI 模式转调主入口并识别 MFAAvalonia 进程；移除 `chcp 65001`，保留 `classic` 旧 GUI 选项 |

**改动文件**：`启动QQReaderGUI.cmd`、`调试QQReader.cmd`、`tests/test_mfa_agent_entry.py`。
**验证**：相关 4 个测试文件通过；启动器 CRLF/编码/默认路由静态检查通过；配置 Python 3.10.11、MaaFw 5.12.3 可用。
**未覆盖 / 遗留**：未执行 `.cmd`、未启动模拟器、未做 QQReader 实机或 GUI 窗口验收；仅验证了启动路径与依赖。
**分支**：`codex/reading-game-log-fix-20261004`，已快进到 `6b11044`；本次启动器/测试改动未提交、未推送。
**回滚**：只回滚上述三个文件的本次差异；分支快进回退需先确认保护方案，`stash@{0}` 保留作原工作区备份。

---

## 2026-10-11 · AGENTS.md：写入 QQReader 项目约定，限定只在本目录修改

**触发**：用户要求把 QQReader 的记忆合并进项目文件夹并写入 AGENTS.md，同时规定每次修改只在 `G:\project_X` 内进行。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| AGENTS.md「Project overview」 | 没有写明「每次修改只在本目录进行」 | 约定只在对话和记忆里，没有写进仓库规则 | 新增一条：所有 agent 每次修改只在 `G:\project_X` 内进行；目录外的文件（包括 `Documents\Codex`、其他项目和全局配置）不改 |
| AGENTS.md「Project overview」Linear 一行 | 没有写明问题单不用 GitHub Issues | 同上 | 补充「问题单只用 Linear，不用 GitHub Issues」 |

**改动文件**：`AGENTS.md`；`CHANGELOG.md`
**验证**：未跑测试，原因：仅文档。AGENTS.md 的 diff 只有 1 行新增、1 行改动（已核对）；两个文件保持 CRLF。
**未覆盖 / 遗留**：无。实机：不适用。
**分支**：未提交。工作区仍在 `codex/reading-game-log-fix-20261004`（HEAD ade4c81），与等级广告修复一起等待用户决定提交。
**回滚**：删除 AGENTS.md 中新增的那一条，把 Linear 那一行改回原文，并删除本条 CHANGELOG。

---

## 2026-10-11 · 等级页积分广告：浏览加速只等待，不点顶部「跳过」

**触发**：每日完整运行 `daily_20261011_011921_3cef26ce`（6/6 成功；06 DailyLevelAdFlow 本轮成功，但没有遇到浏览加速页，见下方验证）。前两次失败的证据：`runtime/records/daily_flows/daily_20261010_213243_c06840c8.json` 的 05 DailyLevelAdFlow（FAILED，exit 2）；`daily_20261011_005954_9f1bf254.json` 的 01 DailyLevelAdFlow-1（FAILED，exit 2，2m12s）。maafw 日志 `runtime/logs/maafw.log` 中 2026-10-10 17:23–17:25（本机 UTC+2）为同一失败现场。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| DailyLevelAdFlow `LevelClickPointsAd` 及含 `AdSkipBrowseOffer` 的广告 next 列表 | 看小视频进入「去体验9秒可立即领奖｜跳过」，点顶部「跳过」→「确定要退出吗？」→ 挽留弹窗「继续观看」3 次后仍回到弹窗 → 「坚持退出」放弃奖励；`LevelVerifyPointsScroll` 5 次后 20.8 秒超时失败 | 顶部「跳过」在浏览加速页上会退出广告，而加速约 9–15 秒后会自动放弃并在视频内继续播放（「9s后自动放弃继续播放视频内」），「27s｜跳过」倒计时走完即发奖；原 next 中 `AdSkipBrowseOffer` 先于一切等待命中。离线用 10-10 实机 OCR 框（8 帧）重放：原 pipeline 有 7 帧先命中 `AdSkipBrowseOffer`（5 个浏览加速或跳过倒计时帧、1 个挽留弹窗帧、1 个退出确认帧）；新 pipeline 分别命中 `LevelAdAccelerateWait`（5 帧）、`LevelAdRetentionContinue`（1 帧）、`LevelAdRetentionGiveUp`（1 帧）；倒计时帧仍为 `AdCountdown` | `scripts/run_task.py` 新增 `_apply_level_accelerate_wait_overrides`，只在 `DailyLevelAdFlow` 的临时 pipeline 生效：新增 `LevelAdAccelerateWait`（OCR 命中 `去体验N秒｜去浏览N秒｜Ns后自动放弃｜可提前N秒领奖｜Ns｜跳过`，`DoNothing`，post_delay 1.5 秒，max_hit 120），插在含 `AdSkipBrowseOffer` 的 next 列表中该节点之前；验证码与挽留弹窗节点提到最前。不改 `dev/resource` 源文件，不改 `DailyAdFlow`。 |

**改动文件**：`scripts/run_task.py`；`tests/test_level_points_accelerate_wait.py`（新增）；`tests/fixtures/level_points_accelerate_ocr_frames.json`（新增，8 帧真实 OCR 框）；`CHANGELOG.md`
**验证**：
- 单元测试：`tests/test_level_points_accelerate_wait.py` 40 项（真实 pipeline + 实机 OCR 框）；`test_qqr54_level_ad_retention.py`、`test_level_ad_runtime_overrides.py`、`test_ad_failures_20261004.py` 等等级广告相关用例全部通过。
- 全量离线 pytest（Linux 容器，未装 tkinter）：507 passed，10 failed，4 个收集错误。失败集合与改动前相同（`test_ad_round_regressions`、`test_issue13_legacy_timeout`、`test_issue15_reward_nav`、`test_legacy_resource_isolation`、`test_qqr27_ad_flow`），4 个收集错误为 GUI 模块缺 tkinter。Windows 侧未跑 pytest（需要终端），请用 `调试QQReader.cmd test` 复核。
- 实机（修复前的原代码）：完整轮 `daily_20261011_011921_3cef26ce` 6/6 SUCCEEDED：01、02 DailyReadingFlow，03 DailyGameFlow，04 DailyAdFlow（12/12，19:02:07–19:13:11 UTC），05 DailyAudiobookFlow（35 分钟，19:13:22–19:49:05 UTC），06 DailyLevelAdFlow（19:49:16–19:50:59 UTC，1 分 42 秒，「奖励已发放」「今日已完成」）。06 本轮看的是「观看N秒，可获得奖励」视频（倒计时 28 → 2 秒），之后显示「暂无更多内容，奖励已发放」，没有出现「去体验N秒｜跳过」，所以浏览加速分支没有在实机触发。
- 修复后离线路由对比：同一轮 06 的 10 帧广告 OCR（`maafw.log` 21:49:16–21:51:00 UTC+2）上，原 pipeline 与新 pipeline 对 271 个含 next 列表的节点，首个命中节点 0 处差异（临时脚本，未入库）。
- 修复后的实机验证：待遇到浏览加速广告时确认（`LevelAdAccelerateWait` 命中、不点顶部「跳过」、奖励发放）。
**未覆盖 / 遗留**：
- 浏览加速页的「跳过」在倒计时结束后变为裸「跳过」，若与奖励弹窗同帧出现仍可能被点到；实机验证会观察这一点。
- 积分行「今日已完成」的 ROI（520,500,180,300）是否与放大后的页面位置一致，需要以实机结果确认。
- 退出确认框（只有「坚持退出」，背景残留「去体验N秒｜跳过」）原先先命中 `AdSkipBrowseOffer`，现在直接命中 `LevelAdRetentionGiveUp` 并点「坚持退出」放弃本条广告。正常流程不应再出现这个框，因为不再点跳过。
- 赠币广告 `LevelClickCoinAd` 的 next 列表不含 `AdSkipBrowseOffer`，本次不改其行为。
**分支**：未提交。改动在 `codex/reading-game-log-fix-20261004` 的工作区（HEAD ade4c81）；若提交，建议新建 `claude/level-points-accelerate-20261011`。
**回滚**：`git revert <提交 hash>`；或删除 `_apply_level_accelerate_wait_overrides` 的调用行
---

## 2026-10-06 · 接入 MFAAvalonia 作为日常 GUI

**触发**：用户要求按 MaaFramework 官方通用 GUI 第一个 MFAAvalonia 重构 GUI（设计见 `docs/superpowers/` 下 MFAAvalonia 接入设计与实施计划）。本条随后续任务继续补充。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/mfa/agent_action.py`（新增） | MFAAvalonia 只能通过 Agent 自定义动作调用 Python，旧 Tk GUI 的串行逻辑无法复用 | 交接检查、子进程管理、记录写在 Tk 界面类 `qqreader/gui/app.py` 里 | 新增纯逻辑模块（不导入 `maa`）：`ACTION_NAME = "QQReaderRunTask"`；`parse_param` 解析 JSON 参数并按任务目录 `TaskSettingField.normalize` 规整（未知任务 / 未知键 / 非法值抛中文 `ValueError`，`count` 忽略，交给 MFA 的 `repeat_count`）；`TaskRunner.run` 加载本机配置 → 单步 `DailyFlowRun`（run_id 前缀 `mfa_`）→ `HandoffCheck` 子进程 → `apply_handoff` → `scripts/run_task.py` 子进程 → `complete_current` → 写 `records/daily_flows/`；0.5 秒轮询，停止时只按本动作启动的 PID `taskkill /T /F`，返回 13；交接 / 任务退出 10 时 `exit_code=10`、消息含 `BLOCKED_BY_CAPTCHA`；子进程输出按 UTF-8（errors=replace）逐行转发 |
| `qqreader/mfa/interface.py`、`scripts/build_mfa_interface.py`（新增）；生成 `mfa/interface.json`、`mfa/resource/pipeline/qqreader.json` | MFAAvalonia 需要 PI V2 `interface.json` 和 pipeline 才能列出任务 | 任务与参数只定义在任务目录 `DEFAULT_TASK_CATALOG` | 由任务目录生成：每个任务一个节点 `QQR_<key>`（`Custom` 动作 `QQReaderRunTask`，`custom_action_param` = `task` + 各字段默认值，不含 `count`）；有 `count` 的任务 `repeatable: true`、`repeat_count` 取默认次数。**每个任务只生成一个 `input` 选项 `<key>.settings`**：PI V2 文档「资源覆盖」规定同名节点只按顶层键替换、内部不合并，MFAAvalonia v2.16.2 也是把各选项覆盖逐个交给 MaaFramework（`MaaToken.Merge` 只追加），多个选项写同一 `custom_action_param` 会互相覆盖，因此覆盖里写全 `task` 和全部字段。`pipeline_type` 只有 `string` / `int` / `bool`（文档与 `interface.schema.json` 均无 `double`）：小数字段用 `string`（Agent 侧 `normalize` 转浮点），布尔字段用 `bool` 输入并校验 `^(true|false)$`（不用 switch，原因同上）。保留 `preset`「正式每日」「1 分钟试跑」（PI v2.3.0，MFA v2.16.2 `MaaInterfacePreset` 支持）。`scripts/build_mfa_interface.py --check` 只比对，不一致退出码 1；版本号取 `pyproject.toml` |
| `mfa/agent/main.py`（新增） | MFAAvalonia 按 `interface.json` 的 `agent` 段启动 `python -X utf8 ./agent/main.py <socket_id>`，需要注册 `QQReaderRunTask` 的 Agent 入口 | — | 仓库根（`parents[2]`）插入 `sys.path`；`check_runtime()` 检查 `maa` 可导入且 `importlib.metadata.version("MaaFw") == "5.12.3"`，否则打印中文消息与 `python -m pip install "MaaFw==5.12.3"` 并 `exit 2`；通过后才 `import maa`（API 按 MaaFramework v5.12.3 `source/binding/Python/maa/` 核对）。动作 `run`：`parse_param` 失败返回 `success=False`；`TaskRunner(repo_root, configs/qqreader.local.json, is_stopping=context.tasker.stopping)`；退出码 10（BLOCKED_BY_CAPTCHA）时 `context.tasker.post_stop()` 停掉整个队列；`Toolkit.init_option(mfa/)` → `AgentServer.start_up(sys.argv[-1])` / `join` / `shut_down` |
| `qqreader/mfa/agent_action.py::parse_param` | MFA 输入框未被替换时会把占位符原样（如 `{cover_image}`）传进参数，按非法值报错或当成书名 | 未区分占位符与真实取值 | 整串匹配 `^\{[A-Za-z_][A-Za-z0-9_]*\}$` 的字符串按缺省处理，取字段默认值（例如听书 `minutes="{minutes}"` → 35.0，`cover_image="{cover_image}"` → `""`）；带其它字符的（如 `{宇智波}/火影`）原样保留 |
| `启动QQReaderGUI.cmd`（第 6 段） | 日常入口仍是旧 Tk GUI | — | 步骤 1–5 不变；默认打开 MFAAvalonia：`mfa\MFAAvalonia.exe` 不存在时提示从 Releases 下载 v2.16.2 win-x64 解压到 `mfa\`（或用 `classic`），`pause` 后 `exit /b 3`；`%PYEXE% -c "import maa"` 失败时提示 `%PYEXE% -m pip install "MaaFw==5.12.3"`，`exit /b 4`；否则把该 Python 所在目录前置到 `PATH`（MFA 以 `python` 启动 Agent），`PYTHONPATH=仓库根`，`start "" /D mfa MFAAvalonia.exe`。`启动QQReaderGUI.cmd classic` 走原 Tk 启动（有本机配置时带 `--config`）。注意：原来「带任意参数时原样转给 `qqreader.gui`」的用法取消，非 `classic` 参数一律打开 MFA |
| `.gitignore`、`pyproject.toml` | MFA 程序文件、`config/`、`debug/`、`logs/` 不应入库；MaaFw 依赖未声明 | — | `.gitignore` 增加 `mfa/*`、`!mfa/interface.json`、`!mfa/resource/`、`!mfa/agent/`；`pyproject.toml` 增加可选依赖 `mfa = ["MaaFw==5.12.3"]`，核心 `dependencies = []` 不变 |
| `qqreader/tasks/reading_reward.py::_open_reward_page`（原有缺陷） | 实机 `mfa_20261006_205809_33602f6e`（第 2 次 1 分钟阅读）exit 2：「[post-task] 阅读奖励领取异常：无法从当前页面进入阅读奖励页」。书架点「本周阅读时长/领赠币>」5 秒后，奖励网页仍在加载，OCR 只读到 `8:59`/`O`/`2`/`0` 四个框 | 点击入口后把加载中/空白帧当成“页面不对”直接按返回（keycode 4），取消了正在加载的奖励页，回书架再点、再按返回，7 轮耗尽；第 1 次运行只是碰巧在第 3 次点击约 6 秒内加载完 | 拆出 `_find_reward_entry`；新增 `_wait_for_reward_page`：点击入口后每 1.5 秒重新截图，最多 15 秒（`_open_reward_page(load_wait_seconds=15.0, poll_seconds=1.5)` 可注入）。看到奖励页 → 返回；点击 5 秒稳定期（`settle_seconds=5.0`，与旧代码点击后等 5 秒一致）之后仍看到入口才算点击没生效 → 回外层重点（计入 7 轮），稳定期内的书架帧只继续轮询，避免页面切换慢时重点打开两层奖励页（之后 `_refresh_reward_page` 按返回会落到旧奖励页）；加载中/空白/未知帧 → 继续等待，不按返回。等满仍无奖励页才按返回再判定；点击前的帧不是书架也不是奖励页时仍按返回（原逻辑）。最后一轮点击后等到奖励页时返回该页，不再误报失败；轮询间隔取非负值（≥0.01 秒），睡眠与次数计算用同一个值。最坏耗时（每轮都等满 15 秒）约 7×(15 秒 + 10 次截图 OCR + 1.2 秒) ≈ 2～3 分钟 |
| `qqreader/mfa/agent_action.py::TaskRunner._child_env` | 实机 `mfa_20261006_210156_c258e537`：DailyGameFlow 的输出全部在结束时（15:04:12.4）一次性出现在 MFA 日志，运行中看不到进度 | 子进程 stdout 是管道，Python 默认块缓冲；子进程环境只设了 `PYTHONUTF8` / `PYTHONIOENCODING` / `PYTHONPATH` | 交接检查与任务两个子进程的环境都加 `PYTHONUNBUFFERED=1` |
| `.gitignore`、`mfa/agent/main.py`（整支复审修正） | MFA 运行时写入 `mfa/resource/mfa_layout.json`（界面布局），因 `!mfa/resource/` 被反忽略而长期显示为未跟踪；验证码停队列分支没有任何测试；动作里除参数 `ValueError` 外的异常会直接抛给 MaaFw | `.gitignore` 只按目录反忽略；动作类在 `main()` 内注册，无法注入伪造 `maa` 测试；`run` 只捕获 `ValueError` | `.gitignore` 在 `!mfa/agent/` 之后加 `mfa/resource/mfa_layout.json`；`main.py` 把导入 `maa` 与注册动作抽成 `register_actions()`（返回动作类，`main()` 调用它，行为不变）；`QQReaderRunTask.run` 外层加 `except Exception`，用 `_log` 打印「[QQReader] 动作异常：」+ traceback 并返回 `success=False`（原逻辑移到 `_run`） |

**改动文件**：`qqreader/mfa/__init__.py`、`qqreader/mfa/agent_action.py`、`tests/test_mfa_agent_action.py`、`qqreader/mfa/interface.py`、`scripts/build_mfa_interface.py`、`mfa/interface.json`、`mfa/resource/pipeline/qqreader.json`、`tests/test_mfa_interface.py`（新增）、`mfa/agent/main.py`、`tests/test_mfa_agent_entry.py`（新增；复审后补伪造 `maa` 模块的动作测试与 `mfa_layout.json` 忽略断言）、`启动QQReaderGUI.cmd`、`.gitignore`、`pyproject.toml`、`qqreader/tasks/reading_reward.py`、`tests/test_reading_reward_claim.py`、`tests/fixtures/reading_reward_open_frames.json`（新增，实机 OCR 帧原样：书架 1 帧、加载中 3 帧、奖励页 1 帧）；复审修正再改 `.gitignore`、`mfa/agent/main.py`、`tests/test_mfa_agent_entry.py`、`README.md`（MFA 需 .NET 运行库的说明）；本日志。
**验证**：`py -3.10 -m pytest tests/test_mfa_agent_action.py`：21 passed（实现前收集即 `ModuleNotFoundError`）。全量 `py -3.10 -m pytest`：459 passed、21 failed、2 skipped；不含新文件时为 438 passed、21 failed，失败项完全相同（4 项为 master 已知失败；其余 17 项是本 worktree 缺少被 .gitignore 忽略的 `dev/resource/pipeline/*.json` 与 `_backup_old_project_*` 目录），无新增失败。生成器：`py -3.10 -m pytest tests/test_mfa_interface.py`：16 passed（实现前收集即 `ModuleNotFoundError`）；`py -3.10 scripts/build_mfa_interface.py --check` 退出码 0；全量 475 passed、21 failed、2 skipped，失败项与上面相同。Agent 入口 / 启动脚本 / 占位符：先写 `tests/test_mfa_agent_entry.py`（6 项）与 `test_unreplaced_placeholder_uses_default` 等 2 项，实现前 7 项失败（缺 `main.py`、启动脚本无 `classic`、`.gitignore` 未忽略 `mfa/MFAAvalonia.exe`、占位符报 `could not convert string to float`）；实现后 `tests/test_mfa_agent_entry.py tests/test_mfa_agent_action.py tests/test_mfa_interface.py` 45 passed；全量 483 passed、21 failed、2 skipped，失败项与上面相同。`git check-ignore --no-index`：`mfa/interface.json`、`mfa/agent/main.py`、`mfa/resource/pipeline/qqreader.json` 不忽略，`mfa/MFAAvalonia.exe`、`mfa/config/*`、`mfa/agent/__pycache__/*` 忽略。启动脚本第 6 段在临时目录单独试跑：缺 exe 时 exit 3、缺 MaaFw 时 exit 4（提示 `py -3.10 -m pip install "MaaFw==5.12.3"`）、`classic` 走 Tk 启动行、`PYDIR` 正确前置到 `PATH`；未实际启动 MFAAvalonia（本机未安装 MaaFw、`mfa/` 下无 MFAAvalonia 程序）。

阅读奖励页加载等待：先加 `tests/test_reading_reward_claim.py` 3 项（`test_open_reward_page_waits_while_page_loading`、`test_open_reward_page_reclicks_when_still_on_shelf`、`test_open_reward_page_backs_out_after_wait_expires`，数据为真实 OCR 帧），修复前 3 项全失败（前两项点击后按了返回，第三项不支持等待参数）；修复后该文件 9 passed；全量 504 passed、4 failed（master 已知 4 项广告相关失败）、1 skipped，无新增失败。复审后补“稳定期”：改 `test_open_reward_page_reclicks_when_still_on_shelf`（书架持续到 6 秒才重点），新增 `test_open_reward_page_shelf_seen_briefly_then_loads_clicks_once`、`test_open_reward_page_returns_reward_seen_on_last_attempt`、`test_open_reward_page_negative_poll_does_not_sleep_negative`，修改前 4 项失败（多点 3 次 / 多点 1 次 / 最后一轮误报 RuntimeError / 睡眠负数），修改后该文件 12 passed；全量 508 passed、4 failed（已知）、1 skipped。

MFAAvalonia 实机冒烟（2026-10-06）：`mfa_20261006_205538_7b15d865` 阅读#1 成功；`mfa_20261006_205809_33602f6e` 阅读#2 exit 2（即上表阅读奖励页缺陷，修复前代码）；`mfa_20261006_210010_77680a4a` 听书 成功；`mfa_20261006_210156_c258e537` 游戏 成功（但游戏子进程输出在结束时才一次性出现在 MFA 日志，见上表 `_child_env` 一行）。

子进程输出不缓冲：先加 `tests/test_mfa_agent_action.py::test_child_env_is_unbuffered`，修复前 `KeyError: 'PYTHONUNBUFFERED'`；修复后该文件 24 passed；全量 505 passed、4 failed（master 已知）、1 skipped（Tk 相关测试偶发因 `tk.tcl` 找不到而多跳过 1 项，与本改动无关）。

全量（本次最终）：`py -3.10 -m pytest -q` 508 passed、4 failed（master 已知失败，与本次改动无关：`test_each_ad_round_has_its_own_initial_wait`、`test_live_exit_attempt_does_not_restart_eight_swipe_cycle`、`test_live_snap_detects_saved_png_not_raw_screenshot_data`、`test_ad_play_waits_40_seconds_before_handling_buttons`）、1 skipped。

MFAAvalonia 实机冒烟 #1（用户在 MFA 里点击，worktree 代码，修复前）：`mfa_20261006_205538_7b15d865` 阅读#1 成功；`mfa_20261006_205809_33602f6e` 阅读#2 exit 2（`reading_reward` 奖励页加载中按返回缺陷，见上表）；`mfa_20261006_210010_77680a4a` 听书 成功；`mfa_20261006_210156_c258e537` 游戏 成功（输出有缓冲，日志结束时才一次性显示，见上表 `_child_env` 一行，当时未修）。

MFAAvalonia 实机冒烟 #2（修复 83c382c / 54715b2 / ff08660 之后重跑）：`mfa_20261006_221931_af0f2959` 阅读#1 成功；`mfa_20261006_222128_9bad8f41` 阅读#2 成功（两次均正常进入奖励页并确认「已领取」，验证了奖励页加载等待修复）；`mfa_20261006_222318_a6e42f2e` 游戏 成功，日志实时显示（验证了子进程不缓冲修复；结尾整段仍是 `run_task.py` 设计上固定输出的最近 60 条诊断摘要，非缓冲残留）；听书 #2 未重跑（#1 已成功，按规则不重复验证已通过任务）。

整支复审修正：先在 `tests/test_mfa_agent_entry.py` 加 `test_captcha_exit_stops_whole_queue`、`test_success_exit_does_not_stop_queue`、`test_unexpected_exception_returns_failure` 与 `mfa_layout.json` 忽略断言，修改前 4 项失败（无 `register_actions`、未忽略）；抽出 `register_actions()` 后前两项通过、异常项仍抛 `RuntimeError: boom`；加外层兜底与 `.gitignore` 行后该文件 9 passed，`git status --short` 不再列出 `mfa/resource/mfa_layout.json`；用本机真实 MaaFw 5.12.3 加载 `main.py` 调 `register_actions()`，动作类正常继承 `maa.custom_action.CustomAction`；`py -3.10 scripts/build_mfa_interface.py --check` 退出码 0；全量 511 passed、4 failed（同上 master 已知 4 项）、1 skipped。

旧 Tk GUI：`python -m qqreader.gui --config ...` 启动后 8 秒内无异常，按 PID 结束，确认未因本次改动（新增 `classic` 分支）破坏旧入口；`启动QQReaderGUI.cmd classic` 整个脚本未实机跑过，`classic` 分支目前只由抽出的脚本片段测试覆盖。
**未覆盖 / 遗留**：验证码阻塞 → `context.tasker.post_stop()` 整队列停止只由单元测试覆盖（`tests/test_mfa_agent_entry.py` 用伪造 `maa` 模块注册动作，退出码 10 时 `post_stop` 调用 1 次且判失败、退出码 0 时不调用），未实机触发验证码；直接关闭 MFA 窗口（而不是点「停止」）时，`run_task.py` 子进程可能继续运行，未验证，后续可用 Windows Job Object（kill-on-close）兜底；启动脚本的 `%PYEXE%` 路径含空格时不支持（沿用原有写法）；MFA 界面「停止」按钮未实机点过；预设「正式每日」（35 分钟级，耗时长）未实机跑；MFA 预设无法设定任务重复次数，「1 分钟试跑」里自动阅读默认仍是 2 次，需要手动改成 1（或接受 2 次耗时）；点击奖励入口后若页面加载慢，最坏要等 2～3 分钟才报错（`_wait_for_reward_page` 7 轮 × 15 秒等待的设计上限）；MFA 自身的告警（Mirror 酱资源更新检查失败、首次保存配置时的 IOException）确认不影响任务运行，未进一步处理。
**分支**：`claude/mfa-gui-20261006`
**回滚**：`git log --oneline -S "接入 MFAAvalonia 作为日常 GUI" -- CHANGELOG.md` 定位到合并提交后 `git revert -m 1 <hash>`。

---

## 2026-10-04 · 修复浏览广告误点领取及新版等级页返回漏识别

**触发**：最新完整串行 `runtime/records/daily_flows/daily_20261005_012306_a21ca029.json`：阅读2×33分钟、游戏25分钟、听书35分钟成功；每日广告97秒后报 `ad_exit_unconfirmed`，等级广告118秒失败。原始 Maa 日志已保存到 `runtime/records/ad_level_failure_20261004_214027.log`，真实 OCR 回放逐帧标注来源，省略无关昵称字段。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 每日广告 `AdTaskAdapter.advance` | 浏览广告退出后又回到加速弹窗，最终关闭未确认 | 21:01:11点击“去领取奖励”(358,776)，同帧也有“坚持退出”；前者返回第三方体验加速入口，并非关闭。后续左上固定点击和BACK无效 | 优先明确的“坚持退出”；浏览体验页不把“去领取奖励”当出口；新帧定位顶部“去体验5秒可立即领奖｜跳过”，复用退出后的页面确认 |
| 等级广告普通运行时覆盖 | 21:39:39已返回等级页，仍等待20次至失败 | 新版顶部只有“当前等级/等级福利”，返回规则漏识别；`AdConfirmSkipBrowse` 的返回候选还排在DirectHit等待之后 | 返回确认补新版文字，已知返回页先于无条件等待，再按原广告来源anchor进入赠币或积分核对 |
| 积分完成核对 | 回到顶部找不到下面的积分任务行 | 原核对滑动向顶部，而任务行在下方；跨帧核对缺验证码候选 | 向下寻找积分行，保留5次预算和任务行“今日已完成”判据；三个返回/核对节点前置现有验证码候选，不改守卫、求解器构造或启用逻辑 |

**改动文件**：`qqreader/tasks/ad.py`、`scripts/run_task.py` 普通等级覆盖、`tests/test_ad_level_latest_failures.py`、`tests/fixtures/ad_level_latest_20261004.json`、`tests/test_level_ad_runtime_overrides.py`、本日志。

**验证**：
- 原始OCR：浏览挽留弹窗20176行，加速弹窗21088行，新版等级顶部25871行。回归先复现“去领取奖励”误点、顶部跳过漏定位、返回页被等待截走、赠币来源顶部返回漏识别；独立复核又发现核对跨帧验证码缺口，3项真实顶部背景+验证码叠层回放先失败，再修复为阻塞。
- `py -3.10 -m pytest -q tests/test_ad_level_latest_failures.py tests/test_ad_failures_20261004.py tests/test_level_ad_runtime_overrides.py tests/test_level_ad_stage_route.py tests/test_qqr54_level_ad_retention.py tests/test_qqr31_live_ad.py`：58 passed。新增11项。独立只读复核最终无残留重要问题；覆盖幂等，来源anchor及业务完成候选保留。
- 全量 `py -3.10 -m pytest -q --junitxml=runtime/records/ad_level_latest_fix_20261004.xml`：542项，535 passed、4 failed、3 skipped。失败仍为既有 `test_each_ad_round_has_its_own_initial_wait`、`test_live_exit_attempt_does_not_restart_eight_swipe_cycle`、`test_detect_slide_accepts_real_captcha_fixture`、`test_ad_play_waits_40_seconds_before_handling_buttons`；Tk后台线程warning仍存在，GUI测试的skip随本机初始化状态变化。`git diff --check`通过。
- 正式 GUI 广告首轮 `daily_20261005_035355_f5e50c75`：应用全黑且OCR为空，随后出现“QQ阅读没有响应”，未进入广告。按短时观察停止，CANCELLED，61.496秒；这次不能证明广告修复有效。停止后应用自行恢复书架，未重启模拟器或改配置。
- 正式 GUI 等级广告 `daily_20261005_035540_a9448ad3`：自动进入等级→播放积分广告→奖励已发放→关闭返回→积分行“今日已完成”，SUCCEEDED（exit0，39.772秒）。完成OCR在 `runtime/records/latest_level_validation_20261004_215540.log:3346`，按钮框(569,578,102,24)；MuMu界面确认同一“看小视频，+5积分”行完成。该次返回为旧版任务区域，新增顶部返回分支由真实失败帧回放覆盖。
- 应用恢复后通过 MuMu 界面返回书架，再正式 GUI 复验广告 `daily_20261005_035751_d5df973f`：自动进入奖励页→播放广告→关闭→返回奖励页，广告卡计数为1/12；其间出现验证码，由既有流程处理，本轮未修改或人工操作验证码。按短测停止，CANCELLED，总73.061秒，实际超过一分钟要求，未继续跑满12次。Maa证据保存到 `runtime/records/latest_ad_validation_20261004_215751.log`。该次广告是上滑浏览类型，未实机触发本次浏览退出弹窗优先级修复，该分支有原失败OCR回放与既有handoff转场证据。
- GUI设置与 `runtime/records/gui_tasks_before_latest_ad_fix_20261004.json` 语义一致，未改任务顺序、原时长、超时或本地验证码设置。

**未覆盖 / 遗留**：每日广告12/12、三天无人值守未作本次短时验收；禁止购买、充值、登录授权等操作仍保持。浏览加速广告坚持退出会放弃该条奖励，正常流程需继续下一条；不能将返回页当作收益。无响应现场未自然复现到诱因，未改网络或持久配置。已成功的阅读、游戏、听书未重复运行。原有验证码截图删除和快捷方式保留。
**分支**：`codex/reading-game-log-fix-20261004`
**回滚**：上一提交 `c550e59`；单独revert本次提交，不覆盖运行记录及用户设置。

---

## 2026-10-04 · 修复等级广告返回路由并隔离旧任务运行资源

**触发**：用户要求继续根据错误修正。上一轮正式 GUI 日志 `runtime/records/level_verification_20261004_182333.log` 中，积分广告返回后在18:24:28进入 `LevelAfterCoinAd`，绕过积分广告有界重试；GUI强制停止子进程还会跳过旧任务包装器的 `finally`，将临时覆盖留在共享资源中。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 等级广告返回 | 积分广告误走赠币分支，重新进入原积分入口 | `AdReturnStable.next` 用固定候选代替已有 `LevelAfterAd` anchor；赠币与积分返回页特征相似，候选顺序无法区分来源 | 普通等级广告覆盖恢复框架支持的 anchor 引用；入口设置的来源决定返回分支，验证码候选仍优先；未绑定来源时不猜测阶段 |
| 旧任务运行资源 | GUI强制停止后共享 pipeline 留有运行时覆盖 | 覆盖与选书模板直接写入 `dev/resource`，恢复依赖会被强停跳过的 `finally` | 每次运行复制完整资源包到独立 `runtime/legacy_resources/legacy-*/resource`，覆盖、选书模板及子进程资源参数均使用独立副本；正常结束清理，强停残留副本不影响后续任务 |

**改动文件**：`scripts/run_task.py`、`tests/test_qqr54_level_ad_retention.py`、`tests/test_level_ad_stage_route.py`、`tests/test_legacy_resource_isolation.py`、`tests/fixtures/level_stage_return_20261004.json`、本日志。未修改验证码求解器、守卫构造或启用配置。

**验证**：
- 积分返回真实 OCR fixture 来源为上一轮日志6359行（18:24:27.555）；检查原积分入口、第二次入口、赠币来源、无来源和验证码优先分支。修复前4项失败、1项通过，修复后5项通过。现有本地 pipeline schema 的 NodeAttr 支持 `name` 与 `anchor: true` 引用。
- 资源隔离3项修复前均失败；修复后检查子进程启动时共享资源字节不变、选书模板不覆盖源文件，以及真实 Windows 父子进程经 `taskkill /T /F` 强停后源文件不变。强停测试仅终止测试自己创建的进程。
- `py -3.10 -m pytest -q tests/test_legacy_resource_isolation.py tests/test_issue13_legacy_timeout.py tests/test_book_device_selection.py`：43 passed。`py -3.10 -m pytest -q tests/test_level_ad_stage_route.py tests/test_ad_failures_20261004.py tests/test_level_ad_runtime_overrides.py tests/test_qqr54_level_ad_retention.py tests/test_legacy_resource_isolation.py`：47 passed。独立只读代码复核未发现新增重要问题。
- 全量 `py -3.10 -m pytest -q --junitxml=runtime/records/legacy_route_fix_20261004.xml`：531项，525 passed、4 failed、2 skipped；4项与本轮改动前一致：`test_ad_round_regressions::test_each_ad_round_has_its_own_initial_wait`、`test_ad_round_regressions::test_live_exit_attempt_does_not_restart_eight_swipe_cycle`、`test_issue15_reward_nav::test_detect_slide_accepts_real_captcha_fixture`、`test_qqr27_ad_flow::test_ad_play_waits_40_seconds_before_handling_buttons`。既有 Tk 后台线程 warning 仍存在。
- 正式 GUI 短测 `daily_20261005_011503_22432a7a`（业务日10-04）：实际使用 `runtime/legacy_resources/legacy-dvuu81xa/resource` 成功加载资源并执行。19:15:24进入积分广告；19:15:40返回 `LevelAfterPointsAd`，积分再次入口执行2次后在19:16:18转入 `LevelVerifyPointsScroll`，不再误走赠币阶段。节点证据保存在 `runtime/records/level_route_verification_20261004_191503.log`。
- 从 GUI 停止后记录为 CANCELLED，开始17:15:03.035487 UTC、结束17:16:30.348311 UTC，总87.313秒；实际超过用户要求的一分钟，按实际时长记录。共享 pipeline 运行前、运行中、停止后 SHA-256 均为 `D0092F69CA076AEF9954EB441902936F5FA93716FC0F06F57874F5DC20AD24F8`，无需人工恢复。GUI任务设置与本轮备份 `runtime/records/gui_tasks_before_route_fix_20261004.json` 语义一致，保留用户调整后的听书顺序。

**未覆盖 / 遗留**：此次实机积分广告为浏览类，现有策略仍走跳过/放弃，任务按钮未完成，没有积分到账或整体SUCCESS证据；浏览类广告完成策略与最终领奖尚需后续修正。未重跑已成功的阅读、游戏、听书，未验证三天无人值守。强制终止可能留下独立资源目录，占用磁盘但不污染共享资源；未新增自动清理策略。原有验证码截图删除及快捷方式保留，不纳入提交。
**分支**：`codex/reading-game-log-fix-20261004`
**回滚**：上一提交 `0e8c5bf`；单独 revert 本次提交，不覆盖运行记录或用户设置。

---

## 2026-10-04 · 修复广告已领取出口与等级广告盲滑、入口遮罩

**触发**：用户要求继续根据今日日志修正问题，并仅短时实机验证。最新完整串行记录 `runtime/records/daily_flows/daily_20261004_130234_ea52341f.json` 中阅读33分钟、游戏25分钟、听书35分钟均 SUCCEEDED；每日广告在 `DailyAdFlow_20261004_081823_717207.json` 报 `ad_exit_unconfirmed`，等级广告最终空滑240次失败。因此本次只复查剩余广告问题，不重跑已成功任务。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/tasks/ad.py` | 广告已显示奖励领取，关闭20秒仍不能返回 | 真实截图 `runtime/screenshots/20261004/DailyAdFlow_20261004_081233_424163_037_PAGE_AD_PLAYING.png` 没有 X，出口为右上“奖励已领取｜跳过”；旧识别没有该出口，回退点左上 | 新截图 OCR 确认右上已领取/已发放的跳过出口再点击；不把中部“返回继续体验”当退出按钮 |
| 等级广告运行时覆盖 | 仅状态栏的加载帧开始滑动，之后落在“我的”仍滑240次 | `AdScrollDownRepeat` 为无条件 DirectHit；没有未知页等待和“我的”重入 | 滑动前要求广告特征；未知页仅等待重拍，最多20次；确认“我的”后按实际等级文字重入并确认等级页，最多3次 |
| 等级入口 | 实机33秒后仍在书架；下一次进入“我的”却31秒后失败 | 升级提示挡住底部“我的”；双倍月票活动遮罩挡住等级图标；原候选链没有普通遮罩处理及我的入口重试 | 先确认升级文案，再找右下“取消”；我的入口未转场最多重试2次；先确认活动标题，再仅在中下方限定ROI找 X，排除基因图标 |

**改动文件**：`qqreader/tasks/ad.py`、`scripts/run_task.py` 的普通等级广告运行时覆盖、`tests/test_ad_failures_20261004.py`、`tests/fixtures/ad_failures_20261004.json`、`tests/test_level_ad_runtime_overrides.py`、本日志。未修改验证码求解器、守卫构造、启用参数或本地配置。

**验证**：
- 使用原始 Maa 日志 OCR 框逐帧回放；来源在 fixture 内逐帧标注。10-04早间原始日志 `runtime/logs/maafw.bak.2026.10.04-08.31.24.108.log`：已领取跳过21306行、等级入口22837行、空白加载22867行、落回我的24377行。新入口失败日志另保存在 `runtime/records/level_entry_failure_20261004_181534.log`；活动遮罩失败保存在 `runtime/records/level_promo_failure_20261004_181915.log`。
- 回归先失败再修复：已领取出口实际框中心(622,27)、未知页不滑、我的重入、20次等待边界、覆盖幂等性、升级/活动遮罩关闭与点击未转场重试。独立只读复核发现新增恢复入口的验证码优先级遗漏，补上现有 `LEVEL_CAPTCHA_NODES`，真实背景与验证码提示组合回放确认不点击背景或弹窗 X；最终审查无新增重要问题，原广告来源 anchor 保留。
- `py -3.10 -m pytest -q tests/test_ad_failures_20261004.py tests/test_level_ad_runtime_overrides.py tests/test_qqr54_level_ad_retention.py`：39 passed。
- 正式 GUI 每日广告 `daily_20261005_001320_ec572e08`（业务日仍为10-04）：超时临时设1分钟，自动进入并播放广告，点击本次实际左上关闭框(53,112)，返回奖励页出现验证码；现有流程处理并确认验证码消失，随后 TIMEOUT（exit11；任务62.343秒，GUI总耗时1分06秒）。任务记录 `runtime/records/DailyAdFlow_20261004_181425_901811.json`。未触发本次新增右上已领取跳过出口，未达到12/12。
- 等级广告首轮 `daily_20261005_001534_a3c82e25`：33秒 FAILED（exit2），复现升级遮罩；补修后第二轮 `daily_20261005_001915_d55e4b77`：31秒 FAILED（exit2），复现月票遮罩。现场通过 MuMu GUI 关闭已确认的普通活动弹窗，截图确认等级图标可见；自动关闭分支由原始OCR回放验证。
- 最终正式 GUI `daily_20261005_002333_b231c770`：自动确认我的页→点击等级→确认等级页→找到并点击赠币广告→实际播放广告。按短时观察要求从 GUI 停止，终态 CANCELLED（总1分13秒，含停止响应）；未声称奖励到账。运行节点与输入证据保留在 `runtime/records/level_verification_20261004_182333.log`。
- 强制停止旧任务后 `finally` 未恢复临时资源；先备份到 `runtime/records/level_runtime_before_restore_20261004.json`，只逆转本次运行覆盖字段，保留阅读/听书等已有本机资源差异；重新应用覆盖后与停止时快照完全一致，恢复清单在 `runtime/records/level_runtime_restore_20261004.json`。未提交生成资源。曾在旧任务运行中并行全量测试，3项原始pipeline检查受到临时覆盖影响；该次结果不作最终验收。
- 停止、恢复后重新执行 `py -3.10 -m pytest -q --junitxml=runtime/records/ad_fixes_20261004.xml`：523项，518 passed、4 failed、1 skipped。4项与改动前一致：`test_ad_round_regressions::test_each_ad_round_has_its_own_initial_wait`、`test_ad_round_regressions::test_live_exit_attempt_does_not_restart_eight_swipe_cycle`、`test_issue15_reward_nav::test_detect_slide_accepts_real_captcha_fixture`、`test_qqr27_ad_flow::test_ad_play_waits_40_seconds_before_handling_buttons`。原 GUI Tk 后台线程 warning 仍存在。`git diff --check` 通过。

**未覆盖 / 遗留**：每日广告12/12、等级赠币/积分“今日已完成”及到账未完成本次短时验收；新增右上出口、升级及活动自动关闭、未知页20次恢复预算均未在最终实机复验触发。强制终止旧包装器后临时资源不会自动恢复，已在本次现场恢复，未扩大到停止机制重构。GUI参数与 `runtime/records/gui_tasks_before_ad_fixes_20261004.json` 语义一致，广告45分钟、等级30分钟已保留。既有验证码fixture删除和快捷方式均保留，不纳入提交。
**分支**：`codex/reading-game-log-fix-20261004`
**回滚**：上一提交 `10186de`；本条代码修改单独 revert 本次提交即可，不恢复或覆盖运行记录。

---

## 2026-10-04 · 一分钟实机复验：避免阅读返回后在受保护正文调用 OCR

**触发**：用户要求修复后仅用一分钟实机验证。正式 GUI `daily_20261004_121807_797ddd8f` 在 06:19:28 完成一分钟正文计时，但第一次 BACK 只取消选中文字，正文仍禁止截图；随后检查退出弹窗立即调用 Maa OCR，陷入截屏重连。06:21:25 从 GUI 停止后子进程已结束，GUI 仍显示“正在停止”，该记录未正常写回终态，随后关闭并从正式启动脚本重开 GUI，保留原记录。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `scripts/auto_read_30min.py::return_to_capturable` | 计满一分钟后无法返回，持续截屏重连 | BACK 不一定退出正文，可能只取消选文或停止自动滚动；原逻辑每次 BACK 后立刻 Maa OCR | 若 ADB 截图不可用且前台仍明确是正文，跳过 OCR，继续原有有界返回；非正文保留 Maa 检查及验证码阻塞，不能只凭 ADB 截图失败跳过验证码 |

**改动文件**：`scripts/auto_read_30min.py`、`tests/test_reading_interruptions.py`、本日志。
**验证**：
- 回归先复现受保护正文进入 OCR 的失败，再验证两次 BACK 后才 OCR；另覆盖 ADB 截图失败但前台非正文、Maa 能识别验证码时立即阻塞，不额外发送 BACK。独立只读审查发现并复核了后一个边界，最终无新增问题。
- `py -3.10 -m pytest -q tests/test_reading_interruptions.py`：11 passed。全量 `py -3.10 -m pytest -q --junitxml=runtime/records/one_minute_fix_20261004.xml`：498 项，492 passed、4 failed、2 skipped。4 项仍为上一条记录列出的基线失败，未新增失败；原 GUI Tk 后台线程 warning 仍存在。
- 正式 GUI 第二次阅读尝试 `daily_20261004_122657_a1cdc8ba`：书架未恢复就绪，23 秒后 FAILED（exit 2），现场已在 MuMu 桌面，未开始阅读。通过 GUI“启动QQ阅读” `daily_20261004_122742_7c800ba4` 重新打开后，实机确认完整书架，未伪造前一次成功。
- 最终阅读复验 `daily_20261004_122842_f736970b`：06:28:53 自动打开指定书、06:29:59 计满 1/1 分钟、06:30:04 自动返回两次到可截图页面，正文运行及返回阶段通过。随后领奖页显示今日14分钟、10分钟档已领取、30分钟档未到；领奖检查 exit 2，因此整项仍 FAILED（总耗时1分42秒）。未追加阅读时长或声称新奖励到账。
- 正式 GUI 游戏一分钟 `daily_20261004_123116_a62e9841`：自动进入在线时长任务、打开游戏、开始计时、自动退出并返回 GAME_ENTRY；SUCCEEDED（exit 0，总耗时2分11秒，含加载及返回）。任务记录 `runtime/records/DailyGameFlow_20261004_063322_949686.json` 与关键截图均保留。只验证短时运行闭环，未验证20分钟奖励到账。

**未覆盖 / 遗留**：未跑满阅读33分钟、游戏25分钟或三天无人值守；未实机触发验证码。第一次停止后 GUI 终态未写回及非就绪书架现场未在本次小修中全面处理。验证后通过 GUI 恢复阅读33分钟、游戏25分钟，其他设置与 `runtime/records/gui_tasks_before_one_minute_20261004.json` 保持一致。
**分支**：`codex/reading-game-log-fix-20261004`
**回滚**：上一轮修复提交 `bade9e4`；本次提交可用 `git log --oneline -S "一分钟实机复验：避免阅读返回后在受保护正文调用 OCR" -- CHANGELOG.md` 定位后单独 revert。

---

## 2026-10-04 · 修复阅读中断、领奖导航及游戏误点入口

**触发**：用户要求依据今日日志修正自动阅读失败、每日游戏无法打开。正式 GUI 记录 `runtime/records/daily_flows/daily_20261004_110610_70bbe0cb.json`：阅读 33 分钟在 85 秒后 FAILED（exit 2），随后游戏被用户停止；`runtime/logs/auto_read.log` 05:07:35 报“第 1/3 段第 1 分钟时已离开正文页”。`runtime/logs/maafw.bak.2026.10.04-05.16.23.464.log` 05:09:49、05:10:21 实际点击充值行“去玩游戏”，进入空白 H5。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `scripts/auto_read_30min.py` 正文确认与计时 | 正文中断后直接退出；每分钟确认前还会继续翻页 | 在完整窗口列表中查 `ReaderPageActivity`，后台窗口也能被误放行；三次翻页后才确认焦点，没有确认安全页面后重新进入的分支 | 只看前台焦点，自动阅读按钮操作及每次翻页前后确认；中断时保存焦点、OCR、截图；确认书架/书城/奖励页/弹窗后最多两次重新进入白名单书，UNKNOWN 重拍不点击；被中断的分钟重新计满 |
| 同上恢复/选书与失败清理 | 复查中新出现验证码可能被普通导航失败捕获，继续按返回 | `ReadingBlockedByCaptcha` 是 `RuntimeError` 子类，原普通 catch 会吞掉阻塞异常 | 每次 OCR 新帧先检测验证码；选书、回书架显式传播验证码异常；失败清理遇验证码也返回 exit 10，保留现场。未修改滑块求解器或启用逻辑 |
| `qqreader/tasks/reading_reward.py::_open_reward_page` / `qqreader/reward/nav.py::goto_reward_page` | 阅读十分钟后领奖无法进入奖励页，返回后困在退出框；正确点击后加载帧仍被判失败 | 独立领奖导航先点“再读9分钟领20赠币”说明文字 (165,205)，没有点真正按钮 (597,180)；盲 BACK 不处理退出确认框；统一导航见 H5 过渡帧立刻返回 False | 领奖复用统一导航、优先时长卡按钮；“确定退出QQ阅读”先点取消再重拍；未知/加载帧在原12步预算内等待重拍，期间无输入，仍未确认才退出 |
| `qqreader/tasks/game.py::_open_game_row` | 在线时长任务和充值任务都有“去玩游戏”，实际点了充值入口 | 全屏 OCR 最佳匹配选中下方同名按钮，没有绑定任务标题 | 新截图内只点“玩游戏领赠币”标题同一行按钮；缺失目标只在确认奖励页时受控滚动，不用同名按钮或固定点击兜底；点击后等待下一帧确认，不提前开始计时 |
| `scripts/run_task.py::_build_runtime` 与游戏恢复 | 第一轮复验遇网页断连、QQ 阅读无响应，恢复到 MuMu 桌面后反复按返回 | 运行观察未接已有 `DeviceProbe`，前台包名一直为 None；桌面“游戏中心”图标被当游戏列表 | 注入现有 ADB 只读前台探测；明确 `com.mumu.launcher` 时最多三次重新打开 QQ 阅读，保留游戏计时、已退出及待领奖状态 |

**改动文件**：上表五个代码文件、`tests/test_daily_entry_20261004.py`、`tests/test_reading_interruptions.py`、`tests/fixtures/daily_entry_20261004.json`、本日志。

**验证**：
- 新增真实 OCR 回放：两种奖励页布局都点击在线时长任务，充值行单独存在时不点；新帧有验证码不点；桌面恢复保留游戏退出状态；实际运行组合注入前台包名。阅读回放覆盖后台正文窗口、书架中断重新进入、UNKNOWN 不盲点、恢复/选书中新验证码不返回，另检查三类失败清理保留验证码 exit 10。关键失败先在修复前复现（选书验证码回放实际记录一次错误 BACK）。
- 相关检查 `py -3.10 -m pytest -q tests/test_reading_interruptions.py tests/test_daily_entry_20261004.py tests/test_daily_popups.py tests/test_qqr55_reading_shelf.py tests/test_autoread_book_guard.py tests/test_book_device_selection.py tests/test_reading_reward_claim.py`：108 passed。
- 全量 `py -3.10 -m pytest -q --junitxml=runtime/records/final_fix_20261004.xml`：496 项，490 passed、4 failed、2 skipped；基线 478 项：472 passed、4 failed、2 skipped。新增18项均通过。4 项原有失败是 `test_each_ad_round_has_its_own_initial_wait`、`test_live_exit_attempt_does_not_restart_eight_swipe_cycle`、`test_detect_slide_accepts_real_captcha_fixture`、`test_ad_play_waits_40_seconds_before_handling_buttons`；前两类涉及广告等待/退出，fixture 涉及本次开始前已删除的截图，均未纳入修复。跳过项为本机 Tk 初始化不稳定的一项 GUI 测试及缺真实截图的验证码测试，GUI 测试后台线程 Tk warning 仍存在。
- 正式 GUI 游戏 1 分钟首轮 `daily_20261004_113523_ea2230ea`：正确进入游戏并计时；返回时网页 `ERR_CONNECTION_CLOSED`、QQ 阅读无响应，退到桌面空转，随后从 GUI 停止，CANCELLED（不能记成功）。补前台探测后复验 `daily_20261004_114447_b7c38036`：进入正确游戏入口、启动并计时、退出返回奖励页，SUCCEEDED（exit 0，2 分 42 秒），任务证据 `runtime/records/DailyGameFlow_20261004_054724_305415.json`。奖励页显示“再玩18分钟即可领取”，因此这里只验证短时游戏闭环，**没有宣称20分钟档奖励到账**。
- 正式 GUI 阅读 10 分钟 `daily_20261004_114942_62515434`：05:50 主动通过模拟器界面返回书架进行受控中断；05:50:56 留书架现场，05:50:59 确认原书、05:51:00 重新进入正文；06:01:22 计满10分钟、06:01:24 返回书架。该次整项仍 FAILED（exit 2），因暴露原有领奖入口问题。修复入口优先级后 `daily_20261004_120406_5f0f3a23` 从退出确认框重试仍失败（exit 3）；取消退出框修复后 `daily_20261004_120704_ce371ab9` 遇持续黑屏，exit 3；正式界面关闭 QQ 标签、再用 GUI 启动 QQ 阅读恢复后，书架显示时长735→745分钟，确认本轮阅读被应用记录。`daily_20261004_121006_3c857576` 再暴露 H5 过渡帧立即失败（exit 3），已加入等待重拍。
- 最终 GUI 领奖补跑 `daily_20261004_121145_14a100b6`：SUCCEEDED（exit 0，17秒）；结果“赠币10→30”，10分钟档变为“已领取”，30分钟档仍未达到。证据 `runtime/screenshots/reading_reward_claim_before_20261004_061153.png`、`reading_reward_claim_after_20261004_061202.png`。此次十分钟阅读、中断恢复与20赠币到账分别有实机证据，**没有把前面失败记录改写成整项成功**。

**未覆盖 / 遗留**：
- 原始 05:07 阅读为何离开正文未自然重现，原日志缺少当时焦点与现场截图；此次修复的是可确认的前台判据和缺失恢复分支，实机中断为主动注入，不能写成重现原始诱因。
- 未实机跑满阅读 33 分钟、游戏 25 分钟，未覆盖阅读跨段返回和三天无人值守；UNKNOWN/验证码及桌面重入分支主要由真实帧回放和单元测试覆盖。原有选书等待正文失败后的固定“查看原文”备用点击没有全面改造。
- 第一轮实机网络断连与 QQ 阅读无响应属于现场故障，未修改代理或网络持久配置。原有广告测试差异、截图删除及快捷方式保留。
- 领奖整段尚未实机遇验证码；统一入口会停止点击，但领奖上层仍可能记普通导航失败，验证码专用 outcome 尚非此次完整覆盖。最后领奖补跑前有通过正式界面的人工应用重开，未验证黑屏无人干预恢复。
- 验证结束后通过 GUI 恢复阅读 33 分钟、游戏 25 分钟；`runtime/gui_tasks.json` 与测试前备份的 JSON 内容完全一致，勾选项和其他设置均已恢复。

**分支**：`codex/reading-game-log-fix-20261004`
**回滚**：`git log --oneline -S "修复阅读中断、领奖导航及游戏误点入口" -- CHANGELOG.md` 定位本次提交后 `git revert <hash>`。GUI 测试前配置备份：`runtime/records/gui_tasks_before_20261004_fix.json`。

---

## 2026-10-02 · 修复滑块验证码求解器写死配置路径导致的崩溃，恢复自动求解后继续任务

**触发**：用户反馈「遇到滑动验证码无法正常运行」，要求调用 GUI 模拟人工点击实机复现。`runtime/records/DailyAdFlow_20261001_173332_121299.json` 在 `captcha.detected` 之后立刻 `未预期异常: ConfigError: 配置文件不存在: configs\qqreader.local.json`，任务被判 FAILED（exit 2），滑块一次都没滑出去；`DailyAdFlow_20261001_192252_745520.json`、`DailyAdFlow_20261002_050425_790460.json` 则记为「未配置自动求解器，等待人工处理验证码」（那两次跑的是 `agent/T-008` worktree 的代码，其 `--captcha-mode manual` 默认值强制人工守卫，不在本次改动范围）。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/captcha/slide.py::_sendevent_track` | 识别到验证码后任务以「未预期异常 ConfigError」失败，验证码一次都没滑 | 函数第一行 `load_config("configs/qqreader.local.json")` 写死**相对当前工作目录**的路径；cwd 不是仓库根目录（worktree / 快捷方式 / 打包 exe / 在别的目录跑 CLI）时抛 ConfigError，异常一路冒到 runner 的通用异常分支 | 新增 `_resolve_adb_endpoint()`：显式注入 → 运行时 Maa 客户端 `config.adb_path/adb_address` → `_REPO_ROOT/configs/qqreader.local.json`（按文件位置解析）；sendevent 注入拆到 `_inject_sendevent_track()` |
| 同上 | 取不到 adb 端点 / adb 可执行文件不存在 / sendevent 写入失败时整个任务崩成 FAILED | 没有降级路径：`getevent` 探测与 `send()` 失败都直接抛异常 | 先降级为 `device.swipe()`；再失败只抛 `SlideInputUnavailable`，由 `solve()` 转成 `solved=False`（→ `BLOCKED_BY_CAPTCHA` 等待人工），并把降级原因写进失败详情 |

**改动文件**：`qqreader/captcha/slide.py`、`tests/test_qqr34_slide_captcha_runtime_adb.py`、本日志。
**验证**：
- 修复前确认失败：把 cwd 切到 `runtime/_cwd_probe` 后，HEAD 版 `_sendevent_track` 抛 `ConfigError: 配置文件不存在: configs\qqreader.local.json`（与 10-01 17:33 实机同一报错）；同一脚本里修复后的版本按仓库根目录解析出 `adb.exe` + `127.0.0.1:16384`，不再依赖 cwd。
- 新增 8 项回归测试 `tests/test_qqr34_slide_captcha_runtime_adb.py`：运行时端点解析、cwd 不在仓库根目录时不读相对路径、无端点 / 无 adb / 设备 swipe 也失败三种降级路径，以及用 10-01、10-02 真实验证码截图跑完整求解循环（`solved=True`）。
- GUI 实机（`启动QQReaderGUI.cmd` 启动；用 Win32 子窗口矩形匹配定位控件后模拟点击「全不选」→ 只勾「每日广告完整流程」→「直接运行已选」）：串行记录 `daily_20261002_141758_d366cb4e`，单步 `01-DailyAdFlow-1` → `SUCCEEDED`，exit 0，10 分 45 秒；任务记录 `DailyAdFlow_20261002_082834_335033.json` 命中 `success_condition`（`OCR 包含 "12/12"`）。
- 验证码分支实测：08:19:32 `CAPTCHA_DETECTED`（`runtime/screenshots/20261002/DailyAdFlow_20261002_081932_349657_009_CAPTCHA_DETECTED.png`，检测到轨道 (75,806,567,26)、滑块中心 (168,818)、缺口 x=472、距离 304px）→ 求解器滑了 4 轮（304px 连续三次被拒后重新随机化，第 4 轮 409px 通过）→ 08:20:15 `CAPTCHA_CLEARED`（同目录 `..._010_CAPTCHA_CLEARED.png`，该帧已无滑块轨道）→ 记录 `captcha.handled resolution=SOLVED attempts=1` 与 `captcha.verified_gone 已确认验证码消失，恢复原任务` → 广告流程继续跑到 12/12。对照 10-01 19:21 与 10-02 05:02 的同一位置，前两次都以 `BLOCKED_BY_CAPTCHA` 结束。
- 全量 `py -3.10 -m pytest -q`：478 项，472 passed、4 failed、2 skipped；4 项失败与改动前完全一致（广告 40/35 秒等待差异两项、直播退出一项、被删除的 `runtime/screenshots/ad_watch/captcha_now.png` fixture 一项），不是本次引入。`pytest -q` 末尾的汇总行本机被截断，数量取自同一次运行的 `--junitxml` 结果（tests=478 / failures=4 / skipped=2）。

**未覆盖 / 遗留**：
- 实机 GUI 运行的 cwd 就是仓库根目录，这条路径原本也能读到配置。被修的是「cwd 不是仓库根目录」的启动方式（worktree / 打包 exe / 快捷方式 / 在别的目录跑 CLI）；该分支只由单元测试和修复前复现脚本覆盖，**没有实机复现**。
- `agent/T-008` worktree 里 `scripts/run_task.py` 的 `--captcha-mode manual` 默认值，以及 GUI `build_run_task_command` 强制追加该参数的问题原样保留，未纳入本次改动（用户要求只修当前检出）。那次改动正是 10-01 19:21 / 10-02 05:02 两次「未配置自动求解器」的来源。
- 实机未触发「取不到 adb 端点」与「sendevent 写入失败」两条降级分支，只由单元测试覆盖。
- 为复现验证码，实机跑掉了当天广告 12/12（成功）；GUI 勾选状态已恢复为操作前的 5 项，验证用的 GUI 实例已关闭。

**分支**：`dsh/qqr-34-slide-captcha-cwd-20261002`
**回滚**：`git log --oneline -S "修复滑块验证码求解器写死配置路径导致的崩溃" -- CHANGELOG.md` 定位本次提交，随后 `git revert <hash>`。

---

## 2026-09-30 · 等待书架列表加载后确认自动阅读书目，避免启动即白名单拒绝

**触发**：用户要求修正无法自动阅读。GUI 每日运行 `daily_20260930_103417_205adb77` 的阅读任务在 28 秒后 exit 3；`runtime/logs/auto_read.log` 04:34:44 报“书架上没有白名单书目”，但现场截图已出现《宇智波：从扉间人柱力开始》。Maa 日志 04:34:41.645 仅识别到书架导航和时长卡，04:34:56.076 才识别到完整书籍列表。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 自动阅读选书确认 | 页面已是书架，列表尚未加载时直接拒绝目标书 | 首帧没有书名就抛出 `BookNotAllowed`，未等待列表加载 | 最多 6 次重新截图确认；在书架未找到指定书名时等待 3 秒再重拍，预算耗尽才拒绝，不点击其他书 |
| 选书复查中的验证码 | 延迟复查可能遇到验证码 | 普通页面恢复不能在验证码上执行 | 检查验证码文案，保存证据并返回 `BLOCKED_BY_CAPTCHA`（exit 10），不执行失败返回清理 |

**改动文件**：`scripts/auto_read_30min.py`、`tests/test_qqr55_reading_shelf.py`、`tests/fixtures/autoread_loading_frames.json`、本日志。
**验证**：
- 新增 5 项回归测试均先在修复前确认失败；使用 09-30 真实 Maa OCR 加载帧、已加载帧，以及已有真实验证码帧。
- `py -3.10 -m pytest -q tests/test_autoread_book_guard.py tests/test_qqr55_reading_shelf.py tests/test_daily_popups.py tests/test_book_device_selection.py`：84 passed。
- 全量 `py -3.10 -m pytest -q`：464 passed、4 failed、2 skipped、1 warning；4 项失败与修改前一致（广告 40/35 秒等待差异两项、直播退出一项、原有删除的验证码截图 fixture 一项）。`git diff --check` 通过。
- 正式 GUI 点击“单独运行此任务”，运行 `daily_20260930_120351_9f58b7b1`：1 次 × 1 分钟，自动选中《宇智波：从扉间人柱力开始》，观察正文持续向下翻页，日志确认 1/1 分钟、返回可截图页面；随后确认阅读奖励已领取，exit 0，GUI 显示成功（1 分 34 秒）。测试后 GUI 阅读设置恢复为 1 次 × 33 分钟，其他每日任务未重复执行。

**未覆盖 / 遗留**：本次实机列表及时加载，延迟加载和验证码分支由真实帧回放覆盖；未实机跑满 33 分钟或验证跨段返回、服务端新增阅读时长与新奖励到账；全量测试的 4 项原有失败未修。原有 `qqreader/runner/runner.py` 修改、启动脚本及验证码截图删除均保留，未纳入本次提交。
**分支**：`codex/qqr-55-reading-ocr-20260930`
**回滚**：`git log --oneline -S "等待书架列表加载后确认自动阅读书目" -- CHANGELOG.md` 定位本次提交，随后 `git revert <hash>`。

---

---

## 2026-09-29 · 计划外弹窗统一优先找关闭按钮；修复奖励页被判书架、游戏退出后不领奖空转、阅读领奖漏读币值

**触发**：用户要求不要只处理固定弹窗——任何计划外弹窗都优先找关闭按钮（X 或「关闭」），并实机完整跑一轮（自动阅读 1 轮 × 10 分钟）。实机运行 `daily_20260929_111500_9cb3bb10` 和补跑 `daily_20260929_123918_ff2993fd` 又暴露三个原有缺陷。

| 模块 | 现象 / 原因 | 修改 |
| --- | --- | --- |
| `qqreader/page/blocking_popup.py`（重写） | 上一条按“签到成功”和“居中 X + 正上方按钮”两种固定版式识别，新活动换版式就会漏 | 通用规则：背景是计划内主页面（书架 / 奖励页 / 书城的独有文案）时，在屏幕中部（按钮中心 y 120～1150）先找关闭类文字（我知道了 / 知道了 / 关闭 / 以后再说 / 下次再说 / 暂不 / 暂不需要 / 残忍拒绝 / 不了 / 取消），再找单独的 X / × / ✕，多个取最靠中线的；弹窗盖满屏、只剩底部导航「书架 / 书城」tab 时只认居中（偏离中线 ≤40）的 X。排除页面自带 X：奖励页「邀请好友」一排头像占位（同行多个 X / + 或正下方「待邀请」）、听书时书架左下角悬浮播放器的 X（同屏「正在播放」，点了会停听书）。有验证码时一律不点。不点任何「立即参与 / 看视频额外领 / 立即领取」 |
| `scripts/run_task.py::_apply_external_popup_overrides` | 外部 App 覆盖节点原来只认「我知道了」 | 改名 `ExternalPopupDismiss`，OCR 整框匹配上述关闭类文字（去掉易与任务行文字混淆的「取消」「不了」），ROI `[0,120,720,1030]`；X 图形由交接检查处理（pipeline 节点排除不了邀请头像的 X） |
| `scripts/auto_read_30min.py::classify_page` | 实机 05:15：关掉签到弹窗后停在奖励页，奖励页的「今日再读7分钟领20赠币」含书架判据「再读」，被判成书架 → 白名单拒绝 exit 3 | 新增 `REWARD_PAGE_MARKERS`，先判「奖励页」，由回书架流程按返回键 |
| `qqreader/tasks/game.py`、`qqreader/contract/conditions.py::GameFlowCompleted`、`qqreader/reward/nav.py::find_row_button` | 实机 05:41～05:50：退出游戏后奖励页因「游戏任意充值领赠币 / 去玩游戏」行被识别成 `GAME_ENTRY`，成功条件只认 `REWARD_HOME`；领奖分支看到「今日已获赠币」50 → 70（其他任务的币）就判领取成功、不点游戏行的「立即领取」，每 10 秒空转一次直到 35 分钟超时 | 成功条件改为 `REWARD_HOME` 或 `GAME_ENTRY`；有设备客户端时退出游戏即置 `game_claim_pending`，回奖励页后重新截图，点「玩游戏领赠币」同一行（纵向 ≤45）的「立即领取」，该行不再有按钮才清除标记（最多点 3 次）；`GameFlowCompleted` 在标记未清除时不判成功 |

| `qqreader/tasks/reading_reward.py::claim_reading_rewards` | 补跑 06:50：只读 13 分钟，10 分钟档领到（赠币 194 → 214、按钮变「已领取」），30 分钟档按钮是灰的点不动；最后一帧 OCR 把「今日已获赠币」和数字拆成两个框，只看最后一帧就读不到币值 → 判“缺少币值证据” exit 2 | 点击过程中每帧都读币值，保留最后一次读到的值 |

**改动文件**：上表各文件；`tests/test_daily_popups.py`、`tests/fixtures/daily_popup_ocr_frames.json`（新增实机帧：另外两期活动弹窗、听书悬浮播放器、验证码帧、「我的」页、09-29 签到弹窗、签到后的奖励页、游戏退出后的奖励页、阅读领奖三帧）；本日志。
**验证**：
- 识别离线回放：`maafw*.log` 全部 11188 帧真实 OCR，只命中签到弹窗与三期不同活动弹窗（09-24 中秋找玉兔、09-27 现金红包〈盖满屏〉、09-28 秋日豪礼）；邀请头像、悬浮播放器、验证码、「我的」页、广告页、游戏页均不命中。
- 全量 `py -3.10 -m pytest`：456 passed、4 failed（master 原有已知失败，见 `claude/known-test-failures-20260929`）、1 skipped；新增用例全部用真实 OCR 帧，修复前对应用例均失败。
- 实机（worktree 代码；命令行按 GUI「直接运行已选」同一套 `build_serial_plan` / `build_run_task_command` / `build_handoff_command` / `apply_handoff` 串行，任务间隔 3 秒 + 交接检查；用户未授权桌面操作，未点 GUI）：

| 运行 | 任务 | 结果 |
| --- | --- | --- |
| `daily_20260929_111500_9cb3bb10` | 自动阅读 1×10 分钟 | 失败 exit 3：开跑即遇今日「签到成功」弹窗，第 1 次点「我知道了」时弹窗在动画中未关，重新截图后第 2 次关掉；随后奖励页被判书架（本次修复前代码） |
| 同上 | 游戏 25 分钟 | 失败 exit 11：挂机、退出正常，回奖励页后空转到 35 分钟超时（本次修复前代码） |
| 同上 | 广告 / 等级广告 / 听书 35 分钟 / 外部 App | 全部成功；每项前的交接检查均 READY |
| `daily_20260929_123918_ff2993fd`（补跑） | 自动阅读 1×10 分钟 | 起点停在奖励页（含被 OCR 成「X X」的邀请头像，未误点）→ 判「奖励页」按返回 1 次回书架 → 选中《宇智波》读满 10 分钟；领奖 exit 2（上表阅读领奖缺陷，已修复，仅由真实帧回放测试覆盖，未再实机补跑：今日已读 23 分钟，再读 10 分钟也到不了 30 分钟档，必然无可领） |
| 同上 | 游戏 25 分钟 | **成功**（27 分钟）：退出后点游戏行「立即领取」(592,611)，重新截图确认按钮消失后判成功 |

**未覆盖 / 遗留**：书架活动海报（X 图形）与「关闭」文字弹窗本次实机没有出现，只由历史真实帧回放和单元测试覆盖；阅读领奖修复未实机复跑；旧 pipeline 任务运行中途弹出的 X 图形弹窗只靠下一项前的交接检查关闭；奖励页里性质不明、偏离中线的 X 保守不点。实机运行使用 worktree 下复制的本机配置 `configs/qqreader.local.json` 与任务表 `runtime/gui_tasks.json`（均被 .gitignore 忽略，未入库）。
**分支**：`claude/daily-popup-dismiss-20260929`
**回滚**：`git log --oneline -S "计划外弹窗统一优先找关闭按钮" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-29 · 关闭书架每日运营弹窗与奖励页签到弹窗，避免后续任务全部卡住

**触发**：用户反馈每日第一次进奖励页时的签到弹窗没有及时关闭，自动阅读之后的任务全部卡住。运行 `daily_20260928_233026_1486afea`（`runtime/records/daily_flows/`）7 项全部失败；用 `runtime/logs/auto_read.log`、`gui_*.log`、`maafw.bak.2026.09.28-18.07/18.25.log`、`maafw.log` 的 OCR 逐帧还原。

| 时间（本机） | 现象 | 根因 |
| --- | --- | --- |
| 18:02（北京 00:02 跨天） | 自动阅读第 3 段回书架后 exit 3「书架上没有白名单书目」；第 2 次阅读同样 exit 3 | 书架弹出运营海报「双倍月票开启 / 秋日豪礼开抢 / 立即参与」，海报下方单独一个 X（OCR `X (342,930,33,32)`）。海报遮住书名（「宇智波」被读成「宇餐」），背景书架文案仍在，`classify_page` 判成书架 → 白名单拒绝。原活动弹窗只认写死的活动文案（「找兔子」等），不认识这一期 |
| 18:02～18:39 | 交接检查 5 次都判 READY；游戏在 HOME 连点 694 次「再读7分钟领20赠币」直到 35 分钟超时；广告 `ad_watch_entry_not_found`；等级广告失败 | `handoff.classify_frame` 同样把弹窗后的书架判成 SHELF；`reward/nav.goto_reward_page` 只关 y<400 的 X；游戏计划在遮罩下点入口。弹窗从 18:02 一直挂到 18:39 |
| 18:40 | 外部 App 失败 | 当天第一次进奖励页弹出「签到成功，获得10赠币 / 看视频额外领 / 我知道了」。`ExternalRewardPageReady` 只认「今日已获赠币」，弹窗下照样命中，`ExternalScrollToDianping` 在弹窗上空滑 14 次 |

| 模块 | 修改 |
| --- | --- |
| 新增 `qqreader/page/blocking_popup.py` | `find_blocking_popup(boxes)`：签到弹窗（「签到成功」+「我知道了」）→ 点「我知道了」，不点「看视频额外领」；居中运营海报按版式识别——屏幕中部（水平偏离中线 ≤40、y 300～1150）单独的 X，正上方 40～320 像素有居中的短按钮文案 → 点 X。不依赖活动文案（同一活动也会以横幅出现在书城页）。`may_have_blocking_popup(texts)` 供只有文字的地方预检 |
| `qqreader/runner/handoff.py` | 新增 `FrameKind.BLOCKING_POPUP`，排在验证码 / 确认框 / 挽留弹窗之后、书架之前；点 OCR 看到的关闭按钮后重新截图确认 |
| `scripts/auto_read_30min.py` | `classify_page` 有弹窗时返回「弹窗」而不是「书架」；`dismiss_blocking_dialogs` 先关每日弹窗（升级 / 退出确认框叠在上面时仍先点它的「取消」） |
| `qqreader/reward/nav.py` | `goto_reward_page`、`find_watch_entry`、`back_to_reward` 在确认页面前先关每日弹窗；新增 `dismiss_blocking_popup(client)` |
| `qqreader/tasks/game.py`、`scripts/run_task.py` | 游戏适配器接收 `navigation_client`：HOME / REWARD_HOME / GAME_ENTRY 下 OCR 预检到 X 或「签到成功」时重新截图，点关闭按钮，下一步重新观测；同一弹窗最多点 3 次后交回原流程 |
| `scripts/run_task.py::_apply_external_checkin_popup_overrides` | 外部 App 运行时覆盖新增节点 `ExternalCheckinPopupDismiss`（OCR `^我知道了$`，ROI `[180,690,360,140]`，max_hit 3），排在 `ExternalOpenRewardFromShelf` / `ExternalRewardPageReady` / `ExternalScrollToDianping` / `ExternalBackUntilRewardOrShelf` 的 next 最前 |

**改动文件**：上表各文件；`tests/test_daily_popups.py`（17 项）、`tests/fixtures/daily_popup_ocr_frames.json`（6 帧真实 OCR：书架海报、签到弹窗、弹窗关闭后的书架、普通奖励页，以及两个反例——书城横幅上的同款活动文案、奖励页偏离中线的 X）；本日志。
**验证**：
- 识别离线回放：`maafw*.log` 全部 10207 帧真实 OCR 中，命中的只有签到弹窗（09-22、09-23、09-28）、书架运营海报（09-24「中秋找玉兔」、09-27「现金红包」、09-28「秋日豪礼」）；09-28 当天 1446 帧书架海报、179 帧签到弹窗全部命中，其余帧 0 误中。
- 新测试先写：接入前 15 项中 9 项失败（识别函数 6 项通过）；之后补的外部 App 覆盖、升级框优先 2 项未在修复前单独跑过。修复后 17 项全部通过。全量 `py -3.10 -m pytest`：441 passed、4 failed、3 skipped；4 项失败是 master 上原有的已知失败（广告等待 40/35 秒 ×2、直播退出、`live_sendevent` 未入库），在分支 `claude/known-test-failures-20260929` 另行修复。
- **未实机验证**：两类弹窗每天只在跨天后 / 第一次进奖励页出现，需等下一次每日运行自然触发。
**未覆盖 / 遗留**：旧 pipeline 任务（外部 App、听书、等级广告）运行中途才弹出的书架海报只靠下一次交接检查关闭，pipeline 内没有加 X 节点（「我的」页有图标会被 OCR 成 X，Maa 节点无法同时校验按钮文案）；广告任务的 `AdTaskAdapter` 通过 `reward/nav` 覆盖，未单独加适配器级处理；奖励页偏离中线的 X（09-22/09-26 各一帧，性质未确认）保守不点。
**分支**：`claude/daily-popup-dismiss-20260929`
**回滚**：`git log --oneline -S "关闭书架每日运营弹窗与奖励页签到弹窗" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · GUI 实机验证模拟器地址 / 书名 / 封面，修正截取对话框说明被截断

**触发**：用户要求实际操作并实机验证上一条的新功能（合并后的 `master`，`启动QQReaderGUI.cmd` 启动 GUI，通过桌面操作点击）。

| 验证项 | 结果 |
| --- | --- |
| 「扫描」 | 依次 `adb connect` 16384/16416/16448/16480，结果「127.0.0.1:16384（在线）」 |
| 「截取…」 | 模拟器停在书架，对话框显示 720×1280 截图；拖动框选《全职法师》封面，选区 x=30 y=414 92×130，保存到 `runtime/covers/audiobook_cover_20260927_173246.png`，「听书封面」自动填入，队列摘要显示「《全职法师》· 封面」 |
| 地址覆盖 | 界面选 `localhost:16384`（同一台模拟器的另一种写法）后「直接运行已选」：本轮 Maa 日志中设备地址 151 次均为 `localhost:16384`、0 次 `127.0.0.1:16384`，说明三个任务进程都用了界面选择；验证后点「跟随配置」并 `adb disconnect localhost:16384` |
| 1 分钟试跑 | run `daily_20260927_233314_e4d1416a`：每日自动阅读 成功 01:47（`--book-title 宇智波`，OCR 点中《宇智波：从扉间人柱力开始》）→ 每日游戏 成功 02:48 → 每日听书 成功 01:39（`--book-title 全职法师 --cover-image …173246.png`，`AudiobookFindBook` 命中）；pipeline md5 前后一致，封面模板已删除 |
| GUI 截取的封面 | 用 Maa TemplateMatch 在书架实拍上匹配：命中 (30,414,92,130)，score 1.0，与 OCR 标题「全职法师」(133,442) 同一行 |

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `qqreader/gui/app.py::CoverCaptureDialog` | 截取对话框顶部说明右侧被截断 | 说明 `wraplength=400`，而对话框宽度由 360px 画布决定 | 改为 340 |

**改动文件**：`qqreader/gui/app.py`、`tests/test_book_device_selection.py`（新增 `test_cover_dialog_hint_fits_canvas`，改回 400 时失败）、本日志。
**验证**：全量 424 passed、4 failed（与基线相同的 4 项已知失败）、3 skipped（环境原因）。修正后的对话框未重新实机打开。
**未覆盖 / 遗留**：试跑中听书是书名先命中，封面节点这一轮没有轮到（封面路径已在上一条的命令行实跑中验证）；自动阅读选其他小说、听书“不换书且找不到”仍只由单元测试覆盖；实机操作时误启动过一个 `python -m pydoc -b`，已按 PID 结束。
**分支**：`claude/cover-dialog-wrap-20260927`
**回滚**：`git log --oneline -S "GUI 实机验证模拟器地址" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · 两账号实机验收通过，发布 v2026.09.27-handoff-guard

**触发**：QQR-53 / 54 / 55 与「GUI 可选择模拟器地址、自动阅读小说，以及听书书名与封面」已于本机 17:14 合并进本地 `master`（`e22828d`、`91ecff0`）。用户随后在两个账号上用 GUI 跑每日流程，确认正常后要求推送、合并并发布 Release。

| 运行 ID（北京时间） | 任务与结果 |
| --- | --- |
| `daily_20260927_233314_e4d1416a` | 自动阅读 → 游戏 → 听书，3 项全部成功，流水线 `SUCCEEDED`；第 2、3 项启动前的交接检查均为 READY（返回 1 次） |
| `daily_20260928_000449_dad048be` | 自动阅读 ×2 → 游戏 → 广告 → 等级广告 → 听书，6 项全部成功，流水线 `SUCCEEDED`；第 2～6 项启动前交接检查均为 READY（返回 1～2 次） |

第二个账号的等级广告（`runtime/logs/maafw.log`）：`AdCountdown` 按完整文案「观看N秒，可获得奖励」命中，等到倒计时结束；`AdBrowseOfferModal` 没有命中（没有提前关闭广告）；最后命中积分行「今日已完成」。

**改动文件**：本日志。
**验证**：发布分支（内容等于本地 `master` `91ecff0`）全量 `py -3.10 -m pytest` 结果写在合并提交说明里。两次实机运行时，主检出里还有另一个会话未提交的 QQR-39 改动（`qqreader/runner/runner.py`），**不在本次发布内**。
**未覆盖 / 遗留**：验证码阻塞、QQR-54 的截断倒计时（「观看20秒」）和「继续观看 / 放弃奖励」挽留弹窗，实机都没有出现，仍只由单元测试和真实 OCR 回放测试覆盖；交接失败 → 跳过下一项的分支实机未出现；`dist/QQReaderGUI.exe` 未重建（启动脚本运行源码）。
**分支**：`claude/release-handoff-guard-20260927` → `master`（`--no-ff`）；合并前保护点 `backup/20260927-before-release-merge`；标签 `v2026.09.27-handoff-guard`、`verified/20260927-qqr53-55`。
**回滚**：`git log --oneline -S "两账号实机验收通过，发布" -- CHANGELOG.md` 找到后，定位对应的合并提交，执行 `git revert -m 1 <合并提交>`；功能回滚分别 revert `e22828d`、`91ecff0`（均为合并提交，用 `-m 1`）。

---

## 2026-09-27 · GUI 可选择模拟器地址、自动阅读小说，以及听书书名与封面

**触发**：用户要求在 GUI 里选择模拟器地址和小说，听书可以选择书名和封面。此前模拟器地址只能改配置（且会被启动脚本回写），阅读书目是 `auto_read_30min.py` 的常量，听书书目写死在本机 pipeline，找不到时还会打开书架第一本。

| 模块 | 修改 |
| --- | --- |
| GUI 标题栏（`qqreader/gui/app.py::_build_device_selector` 等） | 新增「模拟器」下拉框 + 应用 / 扫描 / 跟随配置。候选：配置地址、MuMu 12 多开默认端口 16384/16416/16448/16480、`adb devices` 在线设备；可手动输入。选择存到 `runtime/gui_device.json`，子进程通过环境变量 `QQREADER_ADB_ADDRESS` 覆盖（加载器原本就支持），不改配置文件——`启动QQReaderGUI.cmd` 每次启动会写回 MuMu 实例 0 的端口。任务运行中不能切换 |
| `qqreader/gui/device.py`（新增） | 地址校验、`adb devices` 解析、候选排序、选择持久化、子进程环境 |
| 任务参数（`qqreader/gui/task_catalog.py`） | 字段类型增加 `text` / `file`；自动阅读增加「小说书名」（默认「宇智波」，多个用 `/` 分隔）；听书增加「听书书名」（默认「全职法师」）、「听书封面」（默认空）、「找不到时换书」（默认勾选，保持旧行为）；新增 `carry_over_selection`，`scripts/dynamic_plan.py` 重建计划时保留书目选择 |
| 任务详情表单 / 封面截取（`app.py::_build_detail`、`CoverCaptureDialog`；`qqreader/gui/cover.py` 新增） | 文本框、封面「选择… / 截取… / 清除」；「截取…」用 `adb exec-out screencap -p` 截当前画面，缩小显示后框选，按原尺寸裁出存到 `runtime/covers/`；尺寸不对（例如整张截图）会提示。顺带修正：详情栏窄时数字框被挤掉的布局 |
| `qqreader/gui/commands.py::build_run_task_command` | 传 `--book-title` / `--cover-image` / `--no-first-book-fallback` |
| `scripts/run_task.py` | 新参数；`BookSelection`；阅读把书名以 `--book` 传给 `auto_read_30min.py`；听书在 `_patch_legacy_pipeline` 中调用 `_apply_audiobook_book_overrides`：改写 `AudiobookFindBook.expected`（`re.escape`），有封面时复制为 `<resource>/image/gui_audiobook_cover.png` 并在各 next 列表的 `AudiobookFindBook` 后插入 TemplateMatch 节点 `AudiobookFindCover`（阈值 0.8），不换书时从所有 next 中去掉 `AudiobookOpenFirstShelfBook`；结束后恢复 pipeline、删除封面模板 |
| `scripts/auto_read_30min.py` | `--book` 参数、`parse_book_keywords`；`locate_allowed_book_ui` 按所选关键词匹配（原先写死「宇智波」）；阅读完成后领奖励改用传入的 `--config`（原先写死本机配置路径） |
| 文档 | README「书目白名单」改为「书目选择」；`docs/usage.md`、`docs/configuration.md` 补充模拟器地址和书目参数 |

**改动文件**：`qqreader/gui/app.py`、`qqreader/gui/commands.py`、`qqreader/gui/task_catalog.py`、`qqreader/gui/widgets.py`、`qqreader/gui/device.py`（新增）、`qqreader/gui/cover.py`（新增）、`scripts/run_task.py`、`scripts/auto_read_30min.py`、`scripts/dynamic_plan.py`、`tests/test_book_device_selection.py`（新增）、`README.md`、`docs/usage.md`、`docs/configuration.md`、本日志。
**验证**：新增 28 项测试（书名匹配用真实书架 OCR 帧 `autoread_shelf_frames.json`；GUI 参数 → 命令行 → `run_task` 解析 → 分发的整条链路；pipeline 覆盖；地址持久化与 `load_config` 环境覆盖；封面裁剪后模板匹配回原位置）。全量 425 passed、4 failed（与基线相同的 4 项已知失败）、1 skipped；worktree 缺 `dev/` 和旧工程目录，测试时临时建目录联接指向主检出，测完已删除。
实机（MuMu 实例 0，`127.0.0.1:16384`，命令行 `run_task.py --task DailyAudiobookFlow --minutes 1`）：
- 只读：书架截图 → 用 `cover.crop_box` 截《全职法师》封面 (32,562,88,116) → Maa `TemplateMatch` 命中同一位置，score 1.0。
- 实跑 1：书名「全职法师」+ 封面 + 不换书 → `AudiobookFindBook` 命中 (133,585)，旧流程 success，听书奖励“今日奖励已领取”，exit 0。
- 实跑 2：书名「书架上没有这本书」+ 同一封面 + 不换书 → 书名未命中，`AudiobookFindCover` 命中 (32,419)（刚听过，《全职法师》已移到书架第一位，同帧 OCR 标题在 y=442），播放页 OCR 为「全职法师 / AI朗读」，exit 0。
- 两次运行后 `qq_reader_trial.json` md5 与运行前一致（`7a261df0…`），`gui_audiobook_cover.png` 已删除。
- GUI：本机构建窗口截图检查布局；切换 / 恢复模拟器地址由脚本调用界面方法验证。
**未覆盖 / 遗留**：「截取…」对话框的鼠标框选和「扫描」按钮没有人工点击验证（裁剪与解析逻辑有单元测试，截图函数在实机调用过）；自动阅读选其他书只由单元测试覆盖（没有实机去读别的书）；听书“不换书且书名、封面都找不到”时由 `AudiobookBackUntilShelf` 返回 8 次后失败，只由单元测试覆盖 pipeline 结构，实机未触发；模拟器地址覆盖只作用于 GUI 启动的子进程，`调试QQReader.cmd` 仍用配置文件；GUI 改动后未重建 `dist/QQReaderGUI.exe`。
**分支**：`claude/simulator-novel-selection-20260927`（基于未合并的 `claude/qqr-55-reading-shelf-20260927`，GUI 已在该分支上重写，合并需先合它）
**回滚**：`git log --oneline -S "GUI 可选择模拟器地址、自动阅读小说" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · 实机极端场景测试：去掉交接检查与自动阅读中的三处盲点（QQR-53 / QQR-55）

**触发**：用户要求设计极端场景并实机测试。MuMu 实例 0（`127.0.0.1:16384`），用 worktree 新代码直接运行 `scripts/run_task.py --task HandoffCheck` 和 `scripts/auto_read_30min.py`，没有经过主检出的旧 GUI。

| 场景 | 实机结果 |
| --- | --- |
| S1 冷启动开屏阶段（OCR 为空） | READY，20 秒：返回 → 退出确认框点「取消」→ 书架 |
| S2 App 被强杀、停在桌面 | READY，41 秒：返回 4 次无效 → 重启 App → 退出确认框点「取消」→ 书架 |
| S3 正文页（FLAG_SECURE，截图 0 字节） | READY，25 秒：只按返回，不点击 |
| S4a 书城 → 排行榜二级页 | **修复前 UNSAFE**：按固定坐标 (89,1262) 连点 16 次（落在空白处，未造成副作用）；**修复后** READY，11 秒：返回 1 次 → 点 OCR 看到的书架 tab |
| S4b 书城 → 排行榜 → 详情 → 目录（4 层） | READY，17 秒：返回 3 次 → 书架 tab，没有碰「加书架 / 下载 / 免费阅读」 |
| S5 书架上的「确定退出QQ阅读？」 | READY，7 秒：点「取消」(538,1241)，没有点「退出」，App 仍在前台 |
| S6 书城主页 | READY，11 秒：点书架 tab 1 次 |
| S7 从书城主页启动自动阅读 1 分钟（QQR-55） | exit 0：书城 → 书架 tab → 找到《宇智波》→ 正文读满 1 分钟。**修复前**日志出现「活动弹窗未见关闭文本，已点右上角关闭位」，即在书城页盲点 (307,764)；**修复后**复测没有这一步 |
| S8 实跑「每日等级广告」，随后交接检查 | 等级广告 exit 2：赠币入口未出现，积分入口点了 3 次广告都没拉起，随后核对“今日已完成”失败——**QQR-54 的倒计时和挽留弹窗路径没有被触发**；pipeline 运行前后 md5 一致（已恢复）。随后的交接检查在等级页上返回 2 次，READY，9.6 秒 |
| S9 「我的」/「发现」tab | 均 READY，约 7 秒：返回 1 次 |

| 模块 | 问题 | 修改 |
| --- | --- | --- |
| `qqreader/runner/handoff.py` | 排行榜二级页有「男生 / 女生」，被判为书城，然后按固定坐标盲点书架 tab，而且无限重复 | 去掉 `SHELF_TAB_FALLBACK`，只有 OCR 在底部导航区实际看到「书架」才判为书城并点它，否则按其他页面返回；新增 `_targeted_action`，同一页面类型上的定向点击连续 2 次无效后改走返回 / 重启（重启后重新计数） |
| `scripts/auto_read_30min.py::go_to_shelf_tab` | 固定坐标 (89,1242) 盲点 | 只点 OCR 看到的底部「书架」tab，看不到就不点 |
| `scripts/auto_read_30min.py::dismiss_blocking_dialogs` | 书城横幅「勋章/装扮限时返场」「免费读一年」被当成活动弹窗，盲点 (307,764) 或页面上的任意「X」；很可能就是 QQR-55 现场 05:50:04“点 X 后跳到书城”的原因 | 确认是书城页时，活动文案不算弹窗；`DISMISS_TEXTS` 由 set 改为有序 tuple，「取消」优先于「X」（set 的遍历顺序随进程哈希随机） |

**改动文件**：`qqreader/runner/handoff.py`、`scripts/auto_read_30min.py`、`tests/test_qqr53_handoff.py`、`tests/test_qqr55_reading_shelf.py`、`tests/fixtures/handoff_ocr_frames.json`（新增 2 帧实机 OCR：排行榜二级页、书城主页）、本日志。
**验证**：新增 5 项回归测试（排行榜二级页不盲点、同一定向点击不无限重复、自动阅读二级页不点书架、书城横幅不算弹窗、升级弹窗先点取消）；全量 396 passed、4 failed（与基线相同）、2 skipped。实机结果见上表，交接证据截图在 `runtime/screenshots/handoff/`。
**未覆盖 / 遗留**：验证码场景无法人为触发，只由单元测试覆盖；QQR-54 实机未触发（广告没拉起）；积分广告点了不拉起的原因未查（可能与“今日获得29积分”的上限有关，也可能是广告推荐隐私政策提示，需要单独确认，不能替用户同意协议）；App 不在前台时交接检查仍会先白按 4 次返回才重启（约 8 秒，可优化）；`find_text` 对「X」是子串匹配，会命中 “HIXAXHSOH” 这类文字，本次只调整了优先级；串行调度（GUI 先交接检查再启动下一项）的整链只由故障注入单元测试覆盖，实机是手动分步执行的。
**分支**：`claude/qqr-55-reading-shelf-20260927`
**回滚**：`git log --oneline -S "实机极端场景测试：去掉交接检查" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · 自动阅读不再把书城排行榜页当成书架（QQR-55）

**触发**：每日批次 `daily_20260927_114947_a58b6564` 第一轮 35 分钟阅读启动约 25 秒后 exit 3。`runtime/logs/auto_read.log` 05:50:12 记“已返回书架”，05:50:13 的 OCR 却是书城排行榜。用 `maafw.bak.2026.09.27-07.03.17.990.log` 第 15300～16261 行逐帧还原：05:50:02 画面是书架 + 活动弹窗，点 X 后变成书城 + 升级弹窗，点「取消」和 X 后一直停在书城；05:50:12 那帧书城页被 `is_on_shelf()` 判成书架。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 书架判定 | 书城排行榜页被确认成书架 | `SHELF_ONLY_MARKERS` 里的子串 `"章/"`（本意是进度行「84章/372章」）误中书城活动横幅 **「勋章/装扮限时返场」** | `scripts/auto_read_30min.py`：进度行改为正则 `\d+章/\d+章`；新增 `classify_page()`，命中 ≥2 个书城标记（男生 / 排行榜 / 本周强推 / 今日必读 / 高分必读）即判为书城；`is_on_shelf()` 改用它 |
| 回书架 | 书城页上按返回只会弹「确定退出」 | — | `return_to_shelf()`：确认是书城页时直接点底部「书架」tab 并重新确认 |
| 入口校验 | 白名单预检失败立即 exit 3，不区分“不在书架”和“书架上没有这本书” | `main()` 只做一次 `locate_allowed_book_ui()` | 新增 `confirm_allowed_book_on_shelf()`：先确认书架（最多 3 次，每次回书架后重新截图）；确认在书架但没有白名单书 → 仍 exit 3，白名单不放宽；始终确认不了书架 → `RuntimeError`，exit 2。两种失败都用 `record_page_evidence()` 记录页面类型、完整 OCR，并截图到 `screenshots/auto_read/` |
| 交接检查 / 退出码说明 | 同一子串判据 | — | `qqreader/runner/handoff.py` 的书架判定改用同一正则；`exit_codes` 中 3 的说明改为“致命错误或书源白名单拒绝” |

**改动文件**：`scripts/auto_read_30min.py`、`qqreader/runner/handoff.py`、`qqreader/runner/exit_codes.py`、`tests/test_qqr55_reading_shelf.py`（新）、`tests/fixtures/autoread_shelf_frames.json`（新，2 帧真实 OCR：05:50:12 被误判的书城页、05:50:27 真实书架）、本日志。
**验证**：`tests/test_qqr55_reading_shelf.py` 7 项通过：真实书城帧判为书城、真实书架帧判为书架；「勋章/装扮限时返场」不算进度行；书城 → 只点书架 tab → 确认后才找到白名单书，不点任何书；确认在书架但没有目标书时抛 `BookNotAllowed`，并记录完整 OCR；一直是书城时抛普通 `RuntimeError`，页面类型、OCR、截图都有记录。原有 `test_autoread_book_guard.py` 10 项仍通过。全量 391 passed、4 failed（与基线相同）、2 skipped。**未实机验证**（需要 GUI 从相同起点单跑「每日自动阅读」）。
**未覆盖 / 遗留**：05:50:04 点活动弹窗 X 后页面为什么从书架跳到书城，日志不足以确定（可能点到了弹窗下的元素，也可能是 App 自己切的 tab），本次没有修改 `dismiss_blocking_dialogs`。Issue 里“每轮记录实际累计阅读时长”没有做：串行记录已按轮次分别记录状态和耗时，第一轮失败不会被第二轮覆盖，但还没有“正文页累计分钟”字段。
**分支**：`claude/qqr-55-reading-shelf-20260927`（基于 `claude/qqr-54-level-ad-retention-20260927`）
**回滚**：`git log --oneline -S "自动阅读不再把书城排行榜页当成书架" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · 等级页广告：识别截断的倒计时，挽留弹窗点「继续观看」（QQR-54）

**触发**：GUI 批次 `daily_20260927_114947_a58b6564`，`DailyLevelAdFlow` 07:03:13 失败，留下的广告弹窗又拖垮了听书。逐帧核对 `runtime/logs/maafw.bak.2026.09.27-07.03.17.990.log` 第 26519～28318 行的 OCR 结果。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 倒计时识别 | 07:02:30～33 广告仍在倒计时（OCR「观看20秒」「前观看17秒」），链路却去关广告 | `AdCountdown` 只认 `观看.*秒.*可获得奖励`，截断的倒计时认不出；`AdBrowseOfferModal` 的「了解详情 / 跳转详情页或第三方应用」在普通视频广告上也有，于是倒计时中点了左上角 ×，触发挽留弹窗 | 等级广告覆盖里 `AdCountdown.expected` 增加 `观看\s*\d+\s*秒`（不会匹配弹窗正文「观看视频30秒」）；所有 next 列表里 `AdCountdown` 排到 `AdBrowseOfferModal` 之前 |
| 挽留弹窗 | 07:02:36 起弹窗停留 37 秒，返回 8 次无效后失败 | 调查结论修正了 Issue 的说法：弹窗是提前关闭造成的；`AdBrowseOfferModal` / `AdCloseByBackKey` / `AdBackUntilRewardOrShelf` 等节点的 next 都没有弹窗分支 | `scripts/run_task.py::_apply_level_ad_retention_overrides`：新增 `LevelAdRetentionContinue`（点「继续观看」，最多 3 次）和 `LevelAdRetentionGiveUp`（之后点「放弃奖励」，回等级页走原有的换广告重试和“今日已完成”核对）；插入 8 个关闭/返回/倒计时节点的 next，位置在验证码节点之后、其余节点之前。该函数放在覆盖函数末尾执行，避免被 `AdStaticDownloadClose` 的重建冲掉 |

**改动文件**：`scripts/run_task.py`、`tests/test_qqr54_level_ad_retention.py`（新）、`tests/fixtures/level_ad_ocr_frames.json`（新，3 帧真实 OCR）、本日志。
**验证**：`tests/test_qqr54_level_ad_retention.py` 9 项通过：用本机真实 pipeline 加覆盖，再按 MaaFW next 顺序模拟识别真实 OCR 帧。先复现原链：弹窗上只会落到返回键节点，截断倒计时会命中 `AdBrowseOfferModal`。修复后：倒计时帧从 4 个入口都停在 `AdCountdown` 等待；弹窗帧从 8 个入口都点真实「继续观看」框 (291,754,133,39)；3 次后改点「放弃奖励」(299,840,119,37)；验证码节点仍排在最前；可重复应用、无悬空引用。全量 384 passed、4 failed（与基线相同）、2 skipped。**未实机验证**。
**未覆盖 / 遗留**：模拟器不评估 TemplateMatch（验证码模板）和 MaaFW 的 timeout / on_error 细节，实机行为仍需 GUI 单跑「每日等级广告」确认。赠币卡没有像积分卡那样的“今日已完成”核对：我手上没有赠币卡完成状态的真实截图，没有贸然加判定，本条仍需补。覆盖只在 `DailyLevelAdFlow` 启动时注入，`DailyAdFlow`（新流程）不受影响。
**分支**：`claude/qqr-54-level-ad-retention-20260927`（基于 `claude/qqr-53-handoff-20260927`）
**回滚**：`git log --oneline -S "等级页广告：识别截断的倒计时" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · 串行任务之间先做交接检查，验证码阻塞不再继续下一项（QQR-53）

**触发**：GUI 批次 `daily_20260927_114947_a58b6564`：等级广告停在「继续观看 / 放弃奖励」挽留弹窗上失败（exit 2），听书随即从广告页启动，`AudiobookBackUntilShelf` 返回 8 次后也失败（`runtime/logs/maafw.log` 第 507 行是听书启动时的画面）。另外离线核对确认：新流程除 SUCCESS 外一律 exit 2，验证码阻塞后继续排下一项是可达的代码路径。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 退出码 | 验证码阻塞 / 超时 / 设备错误都是 2 | `scripts/run_task.py` 新流程 `return 0 if result.succeeded else 2` | 新增 `qqreader/runner/exit_codes.py`：10 验证码阻塞、11 超时、12 设备错误、13 取消、20 交接失败；0/2/3 原义不变。新流程用 `exit_code_for_outcome`；设备预检失败、重试耗尽、`MaaClientError` 改为 12 |
| 交接检查 | 前一项结束后不看现场就启动下一项 | GUI `_on_task_finished` 只看退出码并按固定间隔 `_start_next_task` | 新增 `qqreader/runner/handoff.py::check_handoff`：每帧先查验证码（有则不做任何动作，返回 CAPTCHA）；确认书架才 READY；确认框点「取消」、挽留弹窗点「放弃奖励」、书城点书架 tab、开屏点「跳过」，其余返回最多 4 次，再重启一次 App；每个动作后重新截图确认；最后一帧存证据 `screenshots/handoff/`。`run_task.py` 新增 `--task HandoffCheck --next-task --handoff-report` |
| 流水线记录 | 失败原因只剩“子进程退出码 N” | `DailyFlowRun` 只有成功/失败 | `qqreader/workflow.py`：新增步骤状态与流水线状态 `BLOCKED_BY_CAPTCHA`；步骤记录 `outcome`（退出码含义）和 `handoff`（结论、原因、动作、OCR、证据、前项结果）；`apply_handoff` 统一决定启动 / 跳过 / 验证码阻塞；`record_version` 升到 2 |
| GUI 串行 | 同上 | 同上 | `qqreader/gui/app.py`：`_on_task_finished` → `_after_step_finished` → `_start_handoff_check` → `_on_handoff_finished`；退出码 10 或交接发现验证码时停止整轮；交接失败只跳过这一项，下一项再做自己的交接检查。`theme.STEP_STYLES` 增加「验证码阻塞」 |
| `scripts/daily_all.py` | 与 GUI 语义不一致 | 自己写死 0/2 | 改用同一个 `apply_handoff`，每项（第 2 项起）启动前跑 `HandoffCheck`，记录真实退出码 |

**改动文件**：`qqreader/runner/exit_codes.py`（新）、`qqreader/runner/handoff.py`（新）、`qqreader/workflow.py`、`qqreader/gui/app.py`、`qqreader/gui/commands.py`、`qqreader/gui/theme.py`、`scripts/run_task.py`、`scripts/daily_all.py`、`docs/usage.md`、`README.md`、`tests/test_qqr53_handoff.py`（新）、`tests/fixtures/handoff_ocr_frames.json`（新，5 帧真实 OCR，来源写在文件里）、本日志。
**验证**：`tests/test_qqr53_handoff.py` 21 项通过：真实 OCR 帧分类（挽留弹窗、书架、书城+升级弹窗、书架+退出确认框、奖励页上的验证码）；挽留弹窗 → 点「放弃奖励」→ 书架 READY；验证码首帧 / 返回后出现都立即停手（无点击、无返回、无重启）；退不回去 → 返回 + 重启一次 → UNSAFE；GUI 故障注入：等级广告 exit 2 后先跑交接检查，UNSAFE 时听书记为跳过并保留原因，READY 后才启动听书；exit 10 或交接发现验证码时不再启动任何任务。全量 `py -3.10 -m pytest`：375 passed、4 failed、2 skipped，4 项失败与导入基线相同。**未实机验证**：交接检查会按返回键、重启 App，GUI 可能正在使用模拟器，未经用户同意没有在实机上跑。
**未覆盖 / 遗留**：只由单元测试覆盖——实机上的挽留弹窗交接、重启 App 分支、验证码阻塞停整轮。第 1 项任务前不做交接检查（一键执行已先启动 QQ 阅读并清理弹窗；单项运行保留用户选择的起点）。任务间隔等待期间按「停止」仍不会立即生效（原有行为）。旧流程（等级广告、听书）自身识别不到验证码，只能靠下一次交接检查发现。
**分支**：`claude/qqr-53-handoff-20260927`（基于 `claude/import-wip-20260927`）
**回滚**：`git log --oneline -S "串行任务之间先做交接检查" -- CHANGELOG.md` 定位后 `git revert <hash>`。

---

## 2026-09-27 · 入库主检出中已在使用但未提交的工作区改动（QQR-53 前置）

**触发**：用户要求依次修复 QQR-53 / 54 / 55。主检出 `G:\project_X` 的 `master` 工作区有约 2,500 行未提交改动（GUI、广告/奖励/游戏任务、自动阅读、验证码求解器），GUI 每天实际运行的是这版代码，但 Git 里没有；基于 `master` 修复会与之冲突，也会改到过时代码。用户同意先入库再修复。

| 分组 | 文件 | 对应的既有 CHANGELOG 条目 |
| --- | --- | --- |
| GUI | `qqreader/gui/app.py`、`dynamic_plan.py`、`task_catalog.py`，新增 `theme.py`、`widgets.py`；`启动QQReaderGUI.cmd`；测试 `test_dynamic_plan`、`test_gui_task_catalog`、`test_issue12_gui_observability`，新增 `test_gui_stale_settings` | 09-26「修复旧 GUI 沿用 2 分钟任务超时」、09-24「整理启动脚本」 |
| 验证码求解器 | `qqreader/captcha/factory.py`、`slide.py`；`test_qqr29_captcha` | 09-26「滑动验证每 4 次失败刷新」「修正滑块缺口定位」 |
| 自动阅读 | `scripts/auto_read_30min.py`、`_autoread_final300.py`、`_swipe280b.py`；`test_autoread_book_guard` | 09-24「修复 09-23 日志中…阅读失败」 |
| 广告 / 奖励 / 游戏任务 | `qqreader/page/*`、`reward/nav.py`、`runner/recording.py`、`tasks/*`、`scripts/run_task.py` 及对应测试，新增 `test_ad_corner_close` | 09-26「广告观看后识别左右上角 X」「恢复 45 分钟超时」「阅读卡标题 OCR 误读」、09-24 条目 |

**改动文件**：见上表；文件内容与主检出工作区逐字一致（复制，无编辑）。
**未入库**：`qqreader/runner/runner.py`、`tests/test_qqr39_observe_interrupt.py`（QQR-39，另一会话在做）；根目录 `build-gui-exe.cmd`、`start-gui.cmd` 的删除；`runtime/screenshots/ad_watch/captcha_now.png` 的删除（需用户同意）；约 480 个未跟踪的 `scripts/_*.py` 临时脚本和 `docs/` 未跟踪文档；`scripts/live_sendevent.py`（`scripts/live_captcha_auto.py` 依赖它，但内含写死的 `G:\project_X\runtime` 路径，归 QQR-34 处理）。
**验证**：worktree 通过目录联接引用主检出的 `dev/` 与 `_backup_old_project_20260909_200716/` 后，`py -3.10 -m pytest`：353 passed、4 failed、3 skipped。4 项失败都是原本就有的：`test_qqr27_ad_flow::test_ad_play_waits_40_seconds_before_handling_buttons`、`test_ad_round_regressions::test_each_ad_round_has_its_own_initial_wait`（40 秒 vs 35 秒）、`test_ad_round_regressions::test_live_exit_attempt_does_not_restart_eight_swipe_cycle`、`test_issue15_reward_nav::test_live_snap_detects_saved_png_not_raw_screenshot_data`（`live_sendevent` 未入库）。未实机验证（代码与每日实际运行版本相同）。
**未覆盖 / 遗留**：分组提交的中间状态不保证单独可测，只保证最后一个提交全量测试结果如上。
**分支**：`claude/import-wip-20260927`
**回滚**：`git log --oneline -S "入库主检出中已在使用但未提交" -- CHANGELOG.md` 定位后，对 4 个导入提交逐个 `git revert <hash>`。

---

## 2026-09-27 · README 补充每日听书书目说明，合并为「书目白名单」

**触发**：用户要求把每日听书的白名单也写进 README。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| README.md | 只写了自动阅读白名单，看不出听书固定播放哪本书 | 听书书目只写在本机 `dev/resource/pipeline/qq_reader_trial.json`（`AudiobookFindBook.expected = "全职法师"`） | 「自动阅读白名单」改为「书目白名单」表格，列出两个任务的目标书、找不到时的行为和修改位置；快速开始第 2 步改为两本书都加入书架；功能表「每日听书」注明书名 |

**改动文件**：`README.md`、本日志。
**验证**：未跑测试，原因：仅文档。内容对照 `dev/resource/pipeline/qq_reader_trial.json` 的 `DailyAudiobookFlow` → `AudiobookFindBook` / `AudiobookOpenFirstShelfBook` 节点，以及 `scripts/run_task.py`（`DailyAudiobookFlow` 走 `_run_legacy_task`，无听书相关运行时覆盖）核对。
**未覆盖 / 遗留**：听书不是严格白名单——找不到《全职法师》时 `AudiobookOpenFirstShelfBook` 会打开书架第一本书，可能听错书；这是行为问题，本次只写入文档，未修改。`dev/` 不受 Git 管理，听书书目无法通过仓库同步。
**分支**：`claude/readme-audiobook-whitelist-20260927`
**回滚**：`git log --oneline -S "README 补充每日听书书目说明" -- CHANGELOG.md` 找到提交后 `git revert <hash>`。

---

## 2026-09-27 · README 补充自动阅读白名单说明

**触发**：用户要求在 README 告知自动阅读白名单。README 此前完全没有提到这一限制，新用户书架上没有目标书时，自动阅读会以退出码 3 失败，却看不出原因。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| README.md | 看不到自动阅读只读指定书目 | 白名单只写在 `scripts/auto_read_30min.py` 的注释和常量里 | 「快速开始」新增第 2 步“把目标书加入书架”；新增「自动阅读白名单」小节：当前关键词「宇智波」、必须在书架上、失败时退出码 3 与日志文案、改书需修改 `ALLOWED_BOOK_KEYWORDS` / `TARGET_TITLE_PATTERN` 并同步测试 |

**改动文件**：`README.md`、本日志。
**验证**：未跑测试，原因：仅文档。说明内容对照 `scripts/auto_read_30min.py`（`ALLOWED_BOOK_KEYWORDS`、`BookNotAllowed` → `return 3`）和 `scripts/run_task.py::_run_reading_task`（`DailyReadingFlow` 调用该脚本）核对。
**未覆盖 / 遗留**：白名单仍是源码常量，不能从配置或 GUI 修改；`scripts/auto_read_30min.py` 工作区有未提交改动，本次未触碰。
**分支**：`claude/readme-autoread-whitelist-20260927`
**回滚**：`git log --oneline -S "README 补充自动阅读白名单说明" -- CHANGELOG.md` 找到提交后 `git revert <hash>`。

---

## 2026-09-27 · README 重构为项目首页，详细说明拆到 docs/

**触发**：用户反馈 README 不是简介页（310 行，全是操作手册），要求参考优秀开源项目重构。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| README.md | 打开后看不到项目是什么、能做什么、现在到什么程度，直接进入脚本菜单和 GUI 布局细节 | 使用手册、配置、架构、测试都堆在 README | 重写为约 110 行的首页：一句话介绍与徽章 → 功能表 → 项目状态（已验收/未验收）→ 3 步快速开始 → 文档导航 → 工作原理图 → 参与开发 → 免责声明 → 致谢 |
| docs/ | — | — | 新增 `usage.md`（启动/调试脚本、GUI、命令行）、`configuration.md`、`tasks.md`（任务一览 + 运行机制）、`architecture.md`（项目结构 + 设计约束）、`development.md`（测试与构建 + 参与开发）；内容由旧 README 对应章节原样迁移，仅修正相对链接 |

**改动文件**：`README.md`、`docs/usage.md`、`docs/configuration.md`、`docs/tasks.md`、`docs/architecture.md`、`docs/development.md`（均新增）、本日志。
**验证**：未跑测试，原因：仅文档。检查了旧 README 除「目录」「已知限制」外的全部章节都已迁入 docs/，「已知限制」并入 README 的「项目状态」。
**未覆盖 / 遗留**：仓库没有 LICENSE，README 未写许可证；没有 GUI 截图，首页暂无配图。
**分支**：`claude/readme-restructure-20260927`（工作区其余未提交改动不属于本任务，未一并提交）
**回滚**：`git log --oneline -S "README 重构为项目首页" -- CHANGELOG.md` 找到提交后 `git revert <hash>`。

---

## 2026-09-27 · 补全 .gitignore，把 GUI 下的 Git 操作流程写入 AGENTS.md

**触发**：同日把 `claude/agents-git-rules-20260927` 推到 GitHub 时遇到的问题。GitHub Desktop 未添加本仓库；授权页被全局 `.gitconfig` 的 `url.insteadOf` 转到第三方代理 `ghfast.top`，报 “Invalid input”；GitHub Desktop 因为远端叫 `github`，一度提示“Publish repository”（新建仓库）；工作区有 559 个未提交文件，其中大部分是本应忽略的 `.hermes/` 等目录。用户要求把流程写进 AGENTS.md，方便其他 agent 使用。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| `.gitignore` | `runtime/`、`configs/*.local.json`、`.hermes/`、`.serena/`、`_backup_*/`、`*.bak*`、`*.exe` 未被忽略 | 旧文件只忽略缓存和打包产物 | 补齐上述规则；`*.spec` 保留忽略，已确认 `scripts\build-gui-exe.cmd` 用命令行参数调用 PyInstaller，不读取 `QQReaderGUI.spec` |
| AGENTS.md | 只能操作 GUI 的 agent 不知道怎么建分支、只提交部分文件、推送和核对远端 | 此前只写了 git 命令 | 新增「本机操作方式」小节：GitHub Desktop 步骤、远端核对 API、ghfast 授权页警示、pytest 限制；写明远端 `master` 是主线、`main` 是旧分支 |
| 全局 git 配置 | GitHub 请求走 `ghfast.top` | 用户全局 `.gitconfig` 中的 `url "https://ghfast.top/https://github.com/"` 与对应 `credential` 段 | 由用户本人删除（非本仓库文件，未提交）；删除后直连 github.com 推送成功 |

**改动文件**：`.gitignore`、`AGENTS.md`、本日志。
**验证**：远端分支经 `https://api.github.com/repos/sdxdsadx/MaaQQReader/branches` 核对；远端 `master` 文件清单经 git/trees API 核对，只有 `runtime/screenshots/ad_watch/captcha_now.png` 属于应忽略内容。仅改文档和忽略规则，未跑 pytest。
**合并前 pytest**：用户 2026-09-27 14:00 运行（测试对象是工作区代码，含未提交改动），4 项失败：`test_qqr27_ad_flow::test_ad_play_waits_40_seconds_before_handling_buttons`、`test_ad_round_regressions::test_each_ad_round_has_its_own_initial_wait`（这两项是 40 秒与代码 35 秒不一致，见 2026-09-24 条目）、`test_issue15_reward_nav::test_detect_slide_accepts_real_captcha_fixture`（`captcha_now.png` 已被删除）、`test_ad_round_regressions::test_live_exit_attempt_does_not_restart_eight_swipe_cycle`（直播退出期望 PRESS_BACK、实际 WAIT，未单独确认是否为旧问题）。用户确认带着这 4 项已知失败合并到 `master`；合并前的 `master` 为 `4333246`，本地保护分支 `backup/20260927-before-merge`。
**未覆盖 / 遗留**：`captcha_now.png` 仍被跟踪（停止跟踪需用户同意）；远端没有 `dev/`（Maa 资源目录）和 `_backup_old_project_20260909_200716/`，从 GitHub 克隆的仓库不能直接运行；工作区其余未提交改动未处理。
**分支**：`claude/agents-git-rules-20260927`
**回滚**：`git log --oneline -S "补全 .gitignore，把 GUI 下的 Git 操作流程" -- CHANGELOG.md` 找到提交后 `git revert <hash>`。

---

## 2026-09-27 · 按 AGENTS.md 规范精简入口文档并补齐 Git / GitHub 规范

**触发**：用户要求按项目实际运行方式重写 AGENTS.md，重点是 Git 备份与 GitHub 上传规范，并参照 agents.md 官方格式和 Codex 文档。旧 AGENTS.md 约 30 KB，接近 Codex 默认读取上限 32 KiB（`project_doc_max_bytes`），而且仓库现状描述已经过期（写着“无远端”“G 盘只读”）。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| AGENTS.md | 需求、架构、审计和操作规则混在一起；Git 规则只有一句“按授权保存 Git 提交” | 入口文档承担了项目规划书的职责 | 按 agents.md 常见结构重写为约 8 KB 的操作手册：Project overview / Dev environment / Testing / Domain rules / CHANGELOG / Git & GitHub / Security & data / Done checklist |
| docs/PROJECT_PLAN.md | — | — | 新增：原 AGENTS.md 中的问卷结论、架构、验收场景、失败记录、待确认项全部迁入；附待处理的 Git 问题和推荐的 `.gitignore` / `.gitattributes` |
| 本次试跑发现 | 直接双击 `dist\QQReaderGUI.exe` 时提示“请先加载本机配置文件”；听书任务调用 `_backup_old_project_20260909_200716\tools\run_maa_ad.py` | 配置和端口由 `启动QQReaderGUI.cmd` 写入；听书尚未迁入新工程 | 写入 AGENTS.md：GUI 必须用启动脚本打开；旧工程备份目录是运行依赖，不能移动 |

**改动文件**：`AGENTS.md`、`docs/PROJECT_PLAN.md`（新增）、本日志。
**验证**：GUI（`启动QQReaderGUI.cmd` 启动）「选择1分钟试跑」→「直接运行已选」，run `daily_20260927_182428_e0624ca6`：每日自动阅读 成功 02:00、每日游戏 成功 03:10、每日听书 成功 01:45，记录 `runtime/records/daily_flows/daily_20260927_182428_e0624ca6.json`。本次只改文档，未跑 pytest。
**未覆盖 / 遗留**：`docs/PROJECT_PLAN.md` §7 列出的 Git 问题（codex 分支上游指向 master、`.gitignore` 缺项、无 `.gitattributes` 等）本次未处理；听书日志中有一条 MaaNS `adb shell settings get secure android_id` 的 ERR，但任务成功，未排查。
**分支**：`claude/agents-git-rules-20260927`
**回滚**：`git log --oneline -S "按 AGENTS.md 规范精简入口文档" -- CHANGELOG.md` 找到提交后 `git revert <hash>`。

---

## 2026-09-27 · 将 Codex 旧版 QQ 阅读脚本归档到 G 盘

**触发**：用户要求合并 Codex 文件夹中的 QQ 阅读自动化脚本与 `G:\project_X`，以后只在 G 盘记录和维护。

| 模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| QQ 阅读脚本位置 | `Documents\Codex` 还保留一套独立的 2026-07-22 脚本和启动入口 | 早期脚本在 Codex 输出目录，未归入现行 MaaFramework 工程 | 原样归档源码、任务模块、图片和说明到 `docs/legacy/codex-2026-07-22/`；历史日志及截图放 `runtime/legacy/`；三个启动文件和两个 Python 入口转向 G 盘 GUI；文档声明 G 盘为唯一维护目录 |

**改动文件**：`docs/legacy/codex-2026-07-22/`、`AGENTS.md`、`README.md`、本日志；Codex 旧目录的三个启动文件和两个 Python 入口；D 盘旧项目的 `AGENTS.md` 迁移提示。
**验证**：迁移的 24 个原始文件逐一比对 SHA-256 一致；核对旧版阅读、听书、游戏、面板功能在 G 盘已有对应实现。未运行模拟器或 GUI。
**未覆盖 / 遗留**：旧版模板未在当前设备重新标定，未加入现行识别链路；历史日志和截图仅在本机保留。
**回滚**：G 盘三个文档的修改前副本在 `runtime/migration-backups/2026-09-27-codex-script/`；Codex 原始脚本保留，旧启动入口原文见归档。

---

## 2026-09-26 · 修复旧 GUI 沿用 2 分钟任务超时

**触发**：`runtime/logs/gui_DailyAdFlow_20260926_143304.log` 仍传 `--timeout-minutes 2`，验证码首轮成功后广告任务在播放中 `TIMEOUT`；磁盘 `runtime/gui_tasks.json` 已设置广告 45 分钟，GUI 进程从前一日持续运行。

| 模块 | 根因 | 修改 |
| --- | --- | --- |
| GUI 任务启动 | 任务设置只在打开 GUI 时读取，外部更新后内存仍留旧值 | 每次开始串行或单项任务前重新读取磁盘设置 |
| 正式每日预设 | 只恢复阅读/游戏时长，不恢复 `timeout_minutes` | 正式预设一并恢复各任务默认超时，广告为 45 分钟 |

**改动文件**：`qqreader/gui/app.py`、`qqreader/gui/task_catalog.py`、`tests/test_gui_task_catalog.py`、`tests/test_gui_stale_settings.py`。
**验证**：GUI 设置与命令相关 21 项定向测试通过；测试覆盖内存 2 分钟、磁盘 45 分钟时新任务命令传 45 分钟。15:29 已关闭旧 GUI 并重新启动，新窗口正常响应；真实广告任务尚未重新运行。
**未覆盖 / 遗留**：完整广告流程是否在 45 分钟内结束仍需实机验收。
**回滚**：撤销本次 GUI 设置加载和正式预设改动。

---

## 2026-09-26 · 滑动验证每 4 次失败刷新，总计最多 16 轮

**触发**：用户要求连续 4 次失败后点击滑块框左下角刷新继续尝试；`runtime/logs/gui_DailyAdFlow_20260926_143304.log` 和 `runtime/records/DailyAdFlow_20260926_143525_874148.json` 用于排查这次“只执行一次就失败”。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 滑动验证码求解 | 轨道/缺口首轮重拍仍识别不到时，原求解器立即退出；连续滑动不通过时没有主动刷新拼图 | `solve()` 的二次检测失败分支直接 `return solved=False`，刷新按钮不在求解循环中 | 检测失败也计入失败轮次；每连续 4 轮失败且 OCR 确认验证码仍在时，点击已截图确认的左下角刷新 `(125,897)`，之后用新帧重检测；最多 16 轮且至多 16 次滑动，耗尽后等待人工 |
| 本次 DailyAdFlow 结果 | 用户观察为“一次就失败” | 这次实际第 1 次滑动成功并确认验证码消失，任务在第 3 条广告播放时因 GUI 仍传入 `--timeout-minutes 2` 而 `TIMEOUT`；保存的 `runtime/gui_tasks.json` 已是 45 分钟，但旧 GUI 进程持有 2 分钟内存值 | 验证码求解逻辑按上述临时方案更新；下次完整任务需重新打开 GUI 使 45 分钟设置生效 |

**改动文件**：`qqreader/captcha/slide.py`、`qqreader/captcha/factory.py`、`tests/test_qqr29_captcha.py`、本日志；新仓库同步修改对应求解器、测试和说明。
**验证**：针对性单元测试验证第 4、8、12 次失败后刷新 3 次、第 16 次不再刷新、检测失败后可进入下一轮；本次实际运行仅验证第 1 次滑动通过，并没有触发 4 次失败刷新分支。
**未覆盖 / 遗留**：实机连续 4 次失败后刷新尚未出现；验证码状态无法确认时停止自动点击。旧 GUI 进程在重启前仍会传入 2 分钟超时。
**回滚**：撤销本条求解器轮数、刷新逻辑与对应测试，保留先前缺口定位修复。

---

## 2026-09-26 · 广告观看后识别左右上角 X 并确认退出

**触发**：用户指出观看约 40 秒后无法识别并点击顶部关闭按钮；`runtime/screenshots/20260926/DailyAdFlow_20260926_114151_685663_008_TIMEOUT.png` 显示左上角 X 在约 `(48,70)`，当时仍停在广告页。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| DailyAdFlow 广告关闭 | 倒计时结束后仍停留广告页，部分分支点 `(53,112)` 或依赖 OCR “X” 后退回返回键 | 固定坐标低于实际 X；OCR 漏读时没有图像定位，右上角还有形似圆形关闭键的静音按钮 | 在最新截图的左右上角优先定位 X 的 OCR 框或圆圈双对角线；排除只有单斜线的静音钮；普通广告在等待结束后立即尝试，直播广告仍在规定滑动后才退出；点击后仍由页面状态确认返回 |

**改动文件**：`qqreader/tasks/ad.py`、`tests/test_ad_corner_close.py`、`tests/test_issue2_offerwall.py`、`tests/test_qqr31_live_ad.py`、本日志。
**验证**：15 个针对性测试通过；3 张留存广告截图均离线定位到约 `(48,71)`，奖励页截图不命中。实机单广告验证保存在 `runtime/screenshots/ad_close_real_20260926_130416/`：点击“立即观看”，40 秒后截图显示“恭喜获得奖励”和顶部 X，代码定位 `(48,71)` 并点击，下一帧已回到奖励页，视频计数显示 `4/12`，同时出现滑动验证码。
**未覆盖 / 遗留**：验证码出现后按阻塞规则停止自动点击；未继续完成 12/12。右上角关闭 X 由合成图像与 OCR 框测试覆盖，未在本次实机广告出现。GUI 控制工具初始化失败，本次实机为 Maa 客户端单广告验证，未运行完整 GUI 日常流程。
**回滚**：撤销上述广告关闭定位逻辑与对应测试；留存实机截图用于对照。

---

## 2026-09-26 · 恢复完整广告流程的 45 分钟超时

**触发**：`runtime/logs/gui_DailyAdFlow_20260926_104253.log` 和 `runtime/logs/gui_DailyAdFlow_20260926_113934.log` 均以 `独立超时 120s` 结束；对应运行记录分别为 `runtime/records/DailyAdFlow_20260926_104530_673468.json`、`runtime/records/DailyAdFlow_20260926_114151_686171.json`。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| DailyAdFlow 本机 GUI 设置 | 第一轮通过滑块验证并进入下一条广告、第二轮进入第 3 条广告后均超时 | `runtime/gui_tasks.json` 将完整 12 条广告任务的 `timeout_minutes` 保存为 `2.0`，短于任务所需时间；任务目录默认值为 45 分钟 | 先备份，再只将该项恢复为 `45.0` |

**改动文件**：`runtime/gui_tasks.json`（本机运行配置，Git 忽略）、本日志。
**验证**：对照备份确认仅一个超时值变化；读取 GUI 任务配置确认为 45 分钟。两次故障运行的实机记录表明广告仍在推进，第一轮滑块验证成功；修改后的完整 GUI 流程尚未运行。
**未覆盖 / 遗留**：已打开的 GUI 仍持有原设置，须重新打开 GUI 后再运行；45 分钟内完成 12 条广告的业务结果未验证。
**回滚**：用 `runtime/gui_tasks.json.bak-20260926_114525-ad-timeout` 恢复原文件。

---

## 2026-09-26 · 阅读卡标题 OCR 误读为“赠市”时仍可领奖

**触发**：`runtime/logs/gui_DailyReadingFlow_20260925_203458.log` 于 21:13:39 报“奖励页未找到‘每日阅读领赠币’卡片”；同次 Maa 日志 21:13:21~37 连续识别为“每日阅读领赠市”，同时识别到两枚“领取”按钮。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| DailyReadingFlow 领奖 | 卡片实际存在却报未找到 | `reading_card_bounds` 只匹配末字“币”，未覆盖实测 OCR 的“市” | 仅接受“每日阅读领赠[币市]”，按钮仍限定在阅读卡范围内 |

**改动文件**：`qqreader/tasks/reading_reward.py`、`tests/test_reading_reward_claim.py`、本日志。
**验证**：Luna 独立执行 `py -3.10 -m pytest tests/test_reading_reward_claim.py -q`，6 项通过；其中一项走完整假客户端领奖路径，标题始终误读为“赠市”仍完成等待刷新、点击与到账判断。没有修复后的实机 GUI 运行 ID。
**未覆盖 / 遗留**：真实设备下一次出现相同 OCR 误读时的 GUI 结果未验证；2026-09-25 21:13 后的一轮正常阅读已成功，故本次未重复运行 35 分钟任务。
**回滚**：仅撤销阅读卡标题匹配与对应两条测试；不触碰仓库其他已有修改。

---

## 2026-09-26 · 修正滑块缺口定位并将滑动上限设为 15 轮

**触发**：2026-09-25 `DailyAdFlow_20260925_221915_620426`；`runtime/logs/gui_DailyAdFlow_20260925_221713.log` 与同名运行记录显示验证码出现后滑动 6 轮仍在，结果为 `BLOCKED_BY_CAPTCHA`；对应截图在 `runtime/screenshots/20260925/`。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| 滑动验证码 | 6 轮后仍显示验证码 | 留存截图的 Canny 最强列落在缺口左边缘附近 `x=492`，原算法直接当目标；实际应取缺口边缘中点 | `qqreader/captcha/slide.py` 在可信宽度内汇总右侧强边缘，留存截图目标改为约 `x=532`；单次最多 15 轮 |
| 验证码守卫 | 整轮求解可能再次启动 | 默认 guard 允许 2 次完整求解，使实际滑动总数可能超过上限 | `qqreader/captcha/factory.py` 默认只执行 1 次完整滑动求解，未通过继续等待人工 |

**改动文件**：`qqreader/captcha/slide.py`、`qqreader/captcha/factory.py`、`tests/test_qqr29_captcha.py`、本日志。
**验证**：`py -3.10 -m pytest tests/test_qqr29_captcha.py -q` 为 13 通过、1 跳过；留存截图离线检测目标约 `x=532`。未启动实机 GUI 流程，尚无修复后的运行 ID 或任务结果。
**未覆盖 / 遗留**：实际滑动是否被 QQ 阅读接受仍须在下一次验证码出现时经 GUI 单任务运行确认；15 轮可能超过 2026-09-25 那次临时设置的 2 分钟任务超时，验证时需给广告任务足够时间。
**回滚**：仅撤销上述三个代码/测试文件中本条对应的改动；不触碰仓库其他已有修改。

---

## 2026-09-24 · 整理启动脚本：根目录只保留「启动」和「调试」两个

**触发**：用户要求仓库根目录的 bat/cmd 只保留两个，一个日常启动，一个调试。

| 项目 | 之前 | 现在 |
| --- | --- | --- |
| 日常启动 | `启动QQReaderGUI.cmd`，外加内容完全相同的 `start-gui.cmd` | 只保留 `启动QQReaderGUI.cmd`（沿用原名，桌面快捷方式不失效） |
| 调试 / 冷启动 | `冷启动QQReader.cmd`（gui/run/stop/status） | 新文件 `调试QQReader.cmd`：双击出菜单（体检、冷启动+GUI、`/cold` 重启模拟器、识别检查、单任务运行、单元测试、冷停止）；命令行参数新增 `smoke` / `task` / `test` |
| 打包 | 根目录 `build-gui-exe.cmd` | 移到 `scripts\build-gui-exe.cmd`，ROOT 改为上一级目录 |
| 其他 | 5 个 `.bak-*` 备份、`start-gui.cmd`、`启动QQReaderGUI.cmd - 快捷方式.lnk`、2 个 `验证修复_*.cmd` | 全部移到 `runtime/_claude_backup_20260924/launchers/`，没有删除 |

**踩坑（已处理）**：
- UTF-8 + `chcp 65001` 的中文批处理，在 cmd 里会随机把部分行错位解析，出现“xxx 不是内部或外部命令”（09-24 实测：新增的注释行和帮助行被当成命令执行）。
- `MuMuManager` / Python / PowerShell 执行后，会把控制台代码页改成 65001，之后读到的 GBK 行会变成乱码。
- 处理：`调试QQReader.cmd` 以 **GBK** 保存并使用 `chcp 936`；每次调用外部程序后重新执行 `chcp 936`；需要判断退出码的地方先保存 errorlevel 再切代码页；PowerShell 调用里不再设置 `[Console]::OutputEncoding`。
- **以后编辑这个文件必须保持 GBK 编码。**

**改动文件**：新增 `调试QQReader.cmd`、`scripts/build-gui-exe.cmd`；修改 `启动QQReaderGUI.cmd`（只加了一行注释）、`README.md`（快速开始、调试脚本、构建说明）、`scripts/package_release.py`（打包清单）、`tests/test_run_task_post_rewards.py`。
- 最后这个测试之前没有替阅读子进程打桩，跑测试时会真的去连模拟器；现在已打桩，测试通过。

**验证**：
- 在 Windows 上实际运行 `调试QQReader.cmd status` 和 `test`：已没有“不是内部命令”的报错，也没有乱码。
- `status` 正确输出模拟器、adb、配置端口；`test` 能正常调起 pytest。

**未覆盖 / 遗留**：
- 双击菜单需要键盘选择，没有实机点选验证。
- `smoke`、`task`、`gui` 模式需要模拟器在线，本次没跑。
- `启动QQReaderGUI.cmd` 仍是 UTF-8 + `chcp 65001`，内容没改；用户日常使用正常，如果以后也出现“不是内部命令”的报错，按同样方法改成 GBK。

**回滚**：旧脚本都在 `runtime/_claude_backup_20260924/launchers/`，移回根目录即可。

## 2026-09-24 · 修复 09-23 日志中游戏 / 广告 / 等级广告 / 阅读失败

**触发**：2026-09-23 18:36 那轮完整流水线（`runtime/records/daily_flows/daily_20260924_003633_6de90032.json`），以及当天更早的几次运行。

| 任务/模块 | 现象 | 根因 | 修改 |
| --- | --- | --- | --- |
| DailyGameFlow | 挂机 35 分钟后 TIMEOUT，“开始挂机计时”和“暂不计时”交替出现 190 多次 | `_RUNNING_BLOCK_TEXTS` 里有“活动/同意/新游”这类泛词，游戏 HUD 的「活动」按钮和聊天滚动文字会间歇命中，每次都把 `game_started_at` 清零 | 计时开始后只认强加载信号（`_RUNNING_STRONG_LOADING_TEXTS`），并且永不清零已累计的时间（`qqreader/tasks/game.py`） |
| DailyGameFlow | 从「我的」tab 开始时一直“未定位到特征 home_ocr_reward_entry”，空等到超时 | HOME 状态下没有奖励入口时不会切 tab | HOME 且没有奖励入口时，先点「书架」tab，最多 3 次（`game.py`） |
| DailyAdFlow | `ad_exit_unconfirmed`：已显示“恭喜获得奖励”，仍停在广告页 | 「了解详情」类广告不响应返回键；退出守卫只尝试一次、20 秒后直接判致命失败 | 出现“恭喜获得奖励”时直接点左上角 X；退出 20 秒没生效时，依次改点 X、再按一次返回，仍无效才判失败（`qqreader/tasks/ad.py`） |
| DailyLevelAdFlow | 点「等级」后 20 秒没进入等级页（20:30） | 点击被青少年模式提示吞掉，`LevelClickLevelIcon` 的 next 只有 `LevelPageReady`，不会重试 | 新增 `LevelTeenModeDismiss`、`LevelClickLevelIconAgain`（最多 3 次）。**不能按 OCR 识别到的 “X” 关弹窗**：「我的」页「基因」图标会被读成 X（`scripts/run_task.py` 的 `_apply_level_entry_popup_overrides`） |
| DailyLevelAdFlow | 积分行没有“今日已完成”，校验失败（18:16） | 点「看小视频」后广告没拉起来，链路把等级页当广告去下滑 | 新增 `LevelPointsAdNotStarted` / `LevelCoinAdNotStarted`（等待）和 `...AdAgain`（重新点击）（`_apply_level_ad_launch_retry_overrides`） |
| DailyLevelAdFlow | 积分广告是浏览型，被“跳过”放弃，积分没到账（09-24 验证时发现） | 返回等级页后没有重试 | `LevelAfterPointsAd` / `LevelVerifyPointsScroll` 的 next 加入 `LevelClickPointsAdAgain`，换一条广告重试，最多 2 次 |
| DailyReadingFlow | 35 分钟阅读正常完成，但领奖失败（exit 2） | 阅读刚结束时服务器还没同步阅读时长，领奖逻辑只看一次；证据截图用固定文件名，被下一次覆盖 | 没有可领按钮时，等 20 秒后刷新奖励页再看，最多 3 次；证据另存带时间戳的副本；失败原因里附上阅读卡片的文字（`qqreader/tasks/reading_reward.py`） |
| 运行记录 | 记录和截图文件名是 `19700102_…` | `FileRunRecorder` 用单调时钟（开机秒数）生成文件名 | 文件名改用墙钟时间（`qqreader/runner/recording.py`） |
| 可观测性 | `gui_*.log` 只有 “task start” 一行，看不到结果 | 结果只打印到 stdout | 写入 `task end exit=…`、`outcome/reason/record`、阅读奖励结果（`scripts/run_task.py`） |

**改动文件**：`qqreader/tasks/game.py`、`qqreader/tasks/ad.py`、`qqreader/tasks/reading_reward.py`、`qqreader/runner/recording.py`、`scripts/run_task.py`；测试 `tests/test_game_adapter_timer.py`、`tests/test_issue2_offerwall.py`、`tests/test_level_ad_runtime_overrides.py`、`tests/test_reading_reward_claim.py`。

**验证**：
- 单元测试：新增 9 个测试全部通过；Windows 上相关的 29 个测试通过。另有 14 个测试原本就失败，本次没动（见下方遗留）。
- 实机（命令行，`runtime/logs/verify_20260924.log`）：DailyGameFlow SUCCESS，挂机计时只启动 1 次。
- 实机（GUI「直接运行已选」，run `daily_20260924_101436_7366b9d7`）：DailyAdFlow SUCCESS（12/12），DailyReadingFlow SUCCESS。
- 实机（GUI「单独运行此任务」，run `daily_20260924_111017_84048d25`）：DailyLevelAdFlow SUCCESS。上一次重跑失败是 adb `input swipe` 返回 255，属于环境偶发。

**未覆盖 / 遗留**：
- 广告退出后改点 X 的兜底、阅读奖励等同步后重试、积分广告放弃后重试：这三条实机都没触发到，只由单元测试覆盖。
- 原本就失败的 14 个测试，本次没修：
  - `test_run_task_post_rewards`、`test_issue13_legacy_timeout`：测试和代码不同步（阅读已改走 `auto_read_30min.py`）。
  - `test_qqr27` / `test_ad_round_regressions`：测试期望 40 秒，代码里 `initial_wait_seconds=35`，与 README 不一致。
  - `test_issue15` 用到的 `captcha_now.png` 已被删除。
- 09-23 11:25 那次游戏任务 `OSError: [Errno 22]`：怀疑是 GUI 关闭后 stdout 管道失效，证据不足，没有处理。

**回滚**：改动前的文件在 `runtime/_claude_backup_20260924/before_fix.tgz`；本次改动还没有提交到 git。
