# 修复报告：等级页积分广告被拉起第三方登录页后卡死（run 1269）

- 日期：2026-11-10
- 触发：实盘 run 1269（已取消）DailyLevelAdFlow，「看小视频 +5积分」进入淘宝登录页后空转到被取消
- 主改文件：`qqreader/tasks/level_ad.py`
- 测试：`tests/test_qqr_level_ad_login_wall_20261110.py` + `tests/fixtures/level_login_wall_20261110.json`
- 未做实盘复测（按要求不复测、不 POST `/api/run`、不重启 GameFlow 后台、未启动模拟器/GUI）

---

## 1. 现象与根因

run 1269 日志 `runtime/logs/gui_output_122128.log`：

```
[preflight] 冒烟截屏正常 720x1280
[level-ad] coin 今日已有成功凭据, 跳过
[observe 1] … 滴露消毒喷雾 … 29s跳过
[level-ad] 等待 5s
[observe 2] … 去浏览15秒 … 请勿中断浏览以免任务失败
[level-ad] 已识别15秒浏览广告, 点击「我要加速」拉起体验页
[observe 3] ocr=['5:23', '+86请输入手机号', '*已阅读并同意以下协议《淘宝平台服务协议》《隐私权',
                 '营商协议》，未注册手机号将自动为您创建账号。',
                 '政策》《法律声明》《支付宝及客户端服务协议》《运',
                 '但凡你早点知道这个#国', '太好逛了吧！', '账号密码登录',
                 '获取验证码', '淘', '请重新登录', '0']
[observe 4] …（与 observe 3 完全相同，一直重复到 observe 51）
```

「我要加速」之后**没有**任何点 X、返回键、`click_key(4)`、`webview_landing_close`、`坚持退出` 的记录，run 在登录页被取消。

根因：`level_ad.py` 里三个落地页判据都要求特定文案，登录页一个都不命中。

| 判据 | 需要什么 | 登录页有吗 |
| --- | --- | --- |
| `jd_accel_webview` | 「特价…价格」+「反馈」 | 否 |
| `webview_browse_landing` | 微信/浏览奖励文案（`已浏览页面…获得奖励`、`点击允许打开微信`…） | 否 |
| `generic_thirdparty_landing`（改动前） | 「反馈」+ 顶栏 X/`く` | 否（两者都没有） |

于是 `watch()` 每轮都落到「页面不明时仅观察」，`clock.sleep(1)` 空转到 180 秒 / 被取消。

## 2. 改了哪些文件和函数

### `qqreader/tasks/level_ad.py`

| 名称 | 类型 | 作用 |
| --- | --- | --- |
| `LOGIN_WALL_MARKERS` | 常量 | `("请输入手机号", "获取验证码", "账号密码登录", "请重新登录")` |
| `LOGIN_WALL_BROWSE_SECONDS` | 常量 | `15`：广告方要求的浏览时长 |
| `LOGIN_WALL_MARGIN_SECONDS` | 常量 | `4`：给「积分计入」留的余量 |
| `_flatten(boxes)` | 新增 | 拼接全部 OCR 文本并去掉空白，容忍词条被换行/分框截断 |
| `thirdparty_login_wall(boxes)` | 新增 | 识别第三方登录页；**只返回布尔**，不产生任何点击坐标 |
| `login_wall_exit_ready(accelerate_at, first_seen, now)` | 新增 | 退出门槛：从点「我要加速」起满 `15 + 4 = 19` 秒 |
| `generic_thirdparty_landing(boxes)` | 修改 | 先排除广告页本体，随后**接受登录页**（不再要求「反馈」+顶栏 X） |
| `watch()` | 修改 | 新增登录页分支：未满浏览时间只观察；满后只点页头 X 或发返回键；两次退不出才 `client.start_app(package)` |
| `run_level_ads(...)` | 未改签名 | 仍以 `package` 传入 `watch()`，用于 StartApp 切前台 |

`watch()` 内新增三个局部状态：`experience_clicked_at`（点「我要加速」的时刻）、`login_wall_seen_at`（第一次看见登录页的时刻）、`login_wall_attempts`（退出次数）。

分支顺序（关键）：`retention(坚持退出)` → `carrier` → `blank_shop` → `ad_load_failed` → **`experience_browse_button`（点我要加速）** → **`thirdparty_login_wall`（新增）** → `jd_accel_webview / generic_thirdparty_landing` → `experience_skip_button` → `webview_browse_landing` → `ad_login_landing_back` → … 。登录页分支排在「跳过」与通用落地页之前，保证它不会被别的退出路径抢走。

没有改动的部分：积分成功门槛（`level_row_done` / `coin_completion`）、coin 凭据与赠币逻辑、验证码守卫、外层 12 次换广告循环、`run_level_ads` 的独立超时。

### 其它文件

- `tests/test_qqr_level_ad_login_wall_20261110.py`（新增，16 项）
- `tests/fixtures/level_login_wall_20261110.json`（新增夹具）
- `CHANGELOG.md`（本条改动记录）
- `docs/repair_20261110_login_wall.md`（本报告）

## 3. 识别规则

登录页判据（`thirdparty_login_wall`）：

1. 把该帧全部 OCR 文本拼接后**去掉所有空白**（`\s+`），因此「+86请输入手机号」「请输入手机/号」这类换行、分框、空格截断都能命中；
2. 命中以下任一即认定第三方登录页，取「整词」或「少一个字的前缀」双判据以容忍 OCR 截断尾字：

   | 词条 | 允许的截断前缀 |
   | --- | --- |
   | `请输入手机号`（含 `+86请输入手机号`） | `请输入手机` |
   | `获取验证码` | `获取验证` |
   | `账号密码登录` | `账号密码登` |
   | `请重新登录` | `请重新登` |

3. 负例保护：`is_level_page(text)` 为真时一律不认（QQ阅读等级页自身也可能弹「请重新登录」）；带「我要加速 / 去浏览」的广告页本体一律不认（`generic_thirdparty_landing` 与 `watch()` 均先排除）。

**这些词条只用于识别，永远不被当作可点按钮**：`thirdparty_login_wall` 返回 `bool`，不产生任何坐标；`watch()` 的登录页分支里没有任何以这些文案构造点击的代码（测试用源码守卫 + 事件回放双重断言）。

`generic_thirdparty_landing` 现在在排除广告页本体之后、检查「反馈/顶栏 X」之前先调用 `thirdparty_login_wall`，因此「第三方登录页也当作落地页处理」这一条在识别层和 `watch()` 层都成立。

## 4. 退出时机（15s + 余量，从「我要加速」起算）

`login_wall_exit_ready(accelerate_at, first_seen, now)`：

- `accelerate_at`：点「我要加速」成功后的 `time.monotonic()`（在 `_tap` 之后、`clock.sleep(browse_wait_seconds(...))` 之前记录）；
- 门槛 `LOGIN_WALL_BROWSE_SECONDS + LOGIN_WALL_MARGIN_SECONDS = 15 + 4 = 19` 秒；
- 未满：只 `print` 一行「已识别第三方登录页, 浏览时间未满, 只观察不交互」并 `clock.sleep(2)`，**不点击、不输入、不退出**；
- 已满：才允许进入退出动作；
- 退化情形：没有「我要加速」记录（例如复跑时第一帧就在登录页），以「第一次看见登录页」为基准，同样等满 19 秒，绝不秒退。

实际时间线（正常链路）：点「我要加速」→ `clock.sleep(browse_wait_seconds(...))`（广告页含「去浏览15秒」，函数返回 `15+2=17` 秒）→ 下一帧识别登录页时已过约 17 秒 → 再观察 2 秒 → 19 秒时退出。整段浏览时间 ≥ 15 秒 + 余量。

## 5. 退出方式（只允许以下三种）

1. 页头 X / 返回箭头：复用既有 `webview_landing_close`（只认 `X × ✕ ╳`（`y<110`、`10≤x≤220`）或 `< く 〈 ‹`（`y<110`），有 X 时优先 X）；
2. 没有页头控件（run 1269 就是这种）→ `client.click_key(4)`，即 keyevent BACK；
3. 返回两次仍停在登录页 → `client.start_app(package)`，即项目既有的 Maa StartApp 拉起方式（等价 `am start`，**不发明坐标**）；四次仍失败则返回 `False, "第三方登录页退出四次后仍未回到等级页, 未输入任何登录信息"`，保留现场。

退出成功后回到「等级页」判定分支（`is_level_page`），由既有逻辑继续核实任务行：外层 `boxes = read()` + `level_row_done(boxes, "points")`（`今日已完成 / 明日再来 / 已领取 / 已完成 / 今日已达上限`）确认「看小视频 +5积分」是否完成；未完成则在该任务的独立超时内换下一条广告重试。挽留弹窗由既有 `retention_exit_button` 先点「坚持退出」。

## 6. 绝对禁止点击的控件（代码与测试双重约束）

- 手机号输入框 / `+86请输入手机号` 区域；
- `获取验证码`；
- `账号密码登录` 入口；
- 任何登录/注册按钮（`立即登录` 等）；
- 任何输入动作（手机号、验证码、密码一律不输入）；
- 登录页上除「页头 X / 返回键 / StartApp 切回 QQ阅读」以外的其它控件；
- 「打开淘宝 / 下载淘宝」等外部 App 引流按钮（只在挽留弹窗点「坚持退出」）。

## 7. 测试命令与结果

命令（全量，不能用缺 pytest 的 venv）：

```powershell
cd E:\MaaQQReader
$targets = Get-ChildItem tests\test_*.py | ForEach-Object { "tests/" + $_.Name }
D:\py\python.exe dev\run_tests_no_pytest.py @targets
```

| 口径 | 文件 | 通过 | 失败 | 总数 |
| --- | --- | --- | --- | --- |
| 改动前基线 | 46 | 269 | 31 | 300 |
| 改动后 | 47 | **285** | **31** | **316** |

- 新增 16 项全部通过，失败项与基线**逐文件完全一致**（`Compare-Object` 逐一核对，无新增失败，无删除断言）。
- 26 个测试文件在 `D:\py` 上因缺依赖被跳过（未打印摘要）：`pytest` 缺失 21 个、`tkinter` 4 个、`numpy` 1 个。属既有环境限制，与本次改动无关。
- 新增文件单独跑：`---- test_qqr_level_ad_login_wall_20261110.py: 16 passed, 0 failed, 16 total`。
- 等级广告相关 10 个文件（98 项）只有 4 项既有失败：`test_daily_20261110::WindowHandleTests`（`D:\py` 缺 PIL）、`test_extra_tasks_20261029` 3 项（改动前就失败）。

### 既有失败项（与本次改动无关，基线同样失败）

| 文件 | 失败项 |
| --- | --- |
| `test_acceptance_cleanup.py` | `test_gui_failed_daily_run_cleans_configured_machine` |
| `test_autoread_book_guard.py` | 7 项（书架截图/白名单相关） |
| `test_daily_20261110.py` | `WindowHandleTests.test_visible_window_callback_preserves_a_64_bit_hwnd`（缺 PIL） |
| `test_daily_plan_history.py` | `test_gui_does_not_start_a_process_when_all_six_daily_tasks_are_done` |
| `test_dynamic_plan.py` | `test_checkin_popup_is_dismissed_by_recognized_button` |
| `test_extra_tasks_20261029.py` | 3 项（广告进程树/广告入口脚本/白屏落地页） |
| `test_issue2_offerwall.py` | `test_offerwall_corrupted_countdown_waits_before_back` |
| `test_maa_adb.py` | 5 项（adb 桩环境） |
| `test_qqr10_records.py` | 6 项（录制环境） |
| `test_qqr27_ad_flow.py` | `test_ad_play_waits_40_seconds_before_handling_buttons` |
| `test_reading_reward_claim.py` | 2 项 |
| `test_run_task_post_rewards.py` | 2 项 |

## 8. 如何用 1269 OCR 覆盖

夹具 `tests/fixtures/level_login_wall_20261110.json`：

- `taobao_login_wall_run1269`：把 `gui_output_122128.log` 第 7 行 `[observe 3]` 的 12 条 OCR 文本**逐字**录入（observe 3..51 文本完全相同），并按 720×1280 给出代表性坐标。该 run 在登录页被取消，`watch()` 没有走「未完成页面」落盘，所以**坐标不是该帧真实 OCR 框**，夹具 `_comment` 已注明；判据只依赖文本，退出只依赖页头控件或返回键，不依赖这些坐标。
- `taobao_login_wall_header_close`：同一登录页 + 左上页头 X(107,49) 与 `<`(40,55)，覆盖「有 X 时只点 X」；已在夹具里标明是合成帧。
- `login_wall_truncated_and_split`：截断/换行变体（`+86请输入`+`手机号`、`获取验证`、`账号密码登`、`请重新登`）。
- `level_page_relogin_toast`：负例，等级页自身出现「请重新登录」时不得判为登录页。

对应的 16 项测试：

| # | 测试 | 覆盖点 |
| --- | --- | --- |
| 1 | `test_run1269_ocr_is_recognised_as_login_wall` | 1269 OCR 识别为登录页 + 通用落地页 |
| 2 | `test_run1269_frame_has_no_header_close_and_no_feedback` | 记录旧判据为何空转（无反馈、无 X、无京东/微信文案） |
| 3 | `test_login_wall_tolerates_truncated_and_split_ocr` | 截断/换行容忍 + 反例 |
| 4 | `test_login_wall_is_boolean_not_a_click_target` | 识别只给布尔，不产生点击目标 |
| 5 | `test_login_wall_never_claims_level_page_relogin_toast` | 等级页「请重新登录」不是登录页 |
| 6 | `test_login_wall_excludes_ad_page_body` | 「我要加速」广告页本体不被提前退出 |
| 7 | `test_browse_threshold_is_15s_plus_margin` | 15s+余量门槛与基准选择 |
| 8 | `test_watch_waits_before_leaving_login_wall` | 未满只观察，满 19s 才返回键 |
| 9 | `test_watch_after_accelerate_waits_full_browse_time_then_goes_back` | run 1269 完整回放：我要加速 → 登录页 → 19s 返回键 |
| 10 | `test_watch_clicks_header_x_when_login_page_has_one` | 有 X 时点页头 X（y<110），不点正文 |
| 11 | `test_watch_falls_back_to_start_app_when_back_does_not_leave` | StartApp 切前台分支被调用后仍不点登录控件 |
| 12 | `test_watch_never_types_or_taps_login_controls_in_any_path` | 四种回放均无输入动作、无登录控件点击 |
| 13 | `test_watch_wires_login_wall_branch_before_generic_landing` | 源码级顺序守卫：登录页分支在跳过/通用落地页之前 |
| 14 | `test_existing_generic_landings_still_recognised` | 京东稀疏白页、淘宝「打开/下载」页回归 |
| 15 | `test_existing_generic_landing_still_requires_feedback_and_header` | 通用骨架判据没有被放宽 |
| 16 | `test_existing_generic_landing_watch_replay_unchanged` | 两个 11-10 落地页 watch() 回放仍点原页头 X |

`watch()` 回放方式：用 `ast` 取出 `watch` 函数体，在隔离 globals 中执行，`read/observer/clock/_tap/client` 全部为桩，事件只记录 `tap / back / start_app`，因此「有没有点登录控件」「什么时候才退」都能被断言，不需要模拟器。

## 9. 未覆盖 / 遗留

- 未实机验证：按要求不重启 GameFlow 后台、不 POST `/api/run`、不复测；下次真实批次需确认「返回后积分是否到账」。
- run 1269 登录页坐标是代表性布局（文本真实、坐标合成），因为该 run 在登录页被取消、没有失败帧落盘。
- `client.start_app(package)`（am start 切前台）分支只由桩测试覆盖，实机未触发。
- 若登录页本身带「坚持退出」挽留弹窗，由既有 `retention_exit_button` 先处理（本页未出现该弹窗，属既有逻辑回归范围）。

LOGIN_WALL_FIX_DONE
---

# 追加 · 2026-11-10 run 1270 / 1271：没有页头 X/返回的第三方落地页也按落地页退出

上一轮（登录墙）的修复已在 `run 1269` 的登录页上生效，但复测的两轮**没有打到登录页**，
落在另一种第三方页上，同样卡住：

- `run 1270`（`runtime/logs/gui_output_124372.log`）：点「我要加速」后落到**天猫商品落地页**。
  observe 循环只 OCR 到「天猫 / 旗舰店 / 商品名」，超时帧（`未完成页面`）更完整：右上
  「反馈」(651,53,49,31)、底部「打开淘宝App」(276,1132,164,40)、大量商品文案；页头没有
  任何可识别的 X/返回。无「请输入手机号 / 获取验证码」。
- `run 1271`（`runtime/logs/gui_output_122044.log`）：落到**淘宝 App 详情页**。OCR 有
  「应用名：淘宝|开发者：浙江淘宝网络有限公司」「打开淘宝」(285,842,146,42)
  「下载淘宝」(289,965,142,43)「反馈」(651,53,50,31)，还有一个被 OCR 成 `BüY` 的块
  （装饰块，不可点）。同样没有页头 X/返回，没有登录字段。

两轮都是观察到 180 秒后 `等级广告单条等待超时`，「看小视频 +5积分」未完成。

## 1. 根因

`qqreader/tasks/level_ad.py` 里能退出的落地页判据都要求**页头有可点的退出控件**：

- `generic_thirdparty_landing` = 「反馈」+ `webview_landing_close` 必须找到 X/`く`；
- `jd_accel_webview` 要「特价…价格」+「反馈」；
- `webview_browse_landing` 要微信/浏览奖励文案；
- 上一轮新增的 `thirdparty_login_wall` 只认登录字段。

天猫商品页与淘宝 App 详情页只有「反馈」，没有页头 X/返回 → 四条判据全不命中；
`unknown` 分支按域规则「状态不明时只观察、不点击」空转到超时。**不是缺 X，而是缺
「没有 X 也要退」的策略。**

## 2. 改了哪些文件和函数

`qqreader/tasks/level_ad.py`（唯一生产代码文件，`run_level_ads` 签名与成功判据未动）：

| 位置 | 内容 |
| --- | --- |
| 常量 | 新增 `LANDING_OCR_MARKERS`（反馈 / 打开淘宝 / 下载淘宝 / 天猫 / 应用名：淘宝 / 淘宝）、`AD_BODY_MARKERS`（我要加速 / 去浏览 / 免看此广告 / 去体验 / 跳过 / 上滑或点击 / 点击允许打开微信 / 查看内容，获取奖励 / 请勿中断浏览 / 恭喜获得 / 奖励已领取） |
| `foreign_foreground_app(current_app, package)` | 新增。前台包名已知且不是 QQ阅读（含 `com.qq.reader:xxx` 子进程）→ 第三方 App 前台。包名来自项目既有探测，本函数不发任何 adb 命令、不产生坐标 |
| `thirdparty_exit_ready(accelerate_at, first_seen, now)` | 新增。所有第三方落地页共用的退出门槛 = `LOGIN_WALL_BROWSE_SECONDS(15) + LOGIN_WALL_MARGIN_SECONDS(4)`，从点「我要加速」起算；无加速时刻则从第一次看见该页起算 |
| `login_wall_exit_ready(...)` | 改为直接委派 `thirdparty_exit_ready`，**登录页与新落地页共用同一套计时**，不再有两份阈值 |
| `unknown_thirdparty_landing(boxes, *, current_app=None, package=None)` | 新增。判定「点过我要加速之后的未知第三方落地页」，只返回布尔，不产生任何点击坐标 |
| `watch()` | 新增 `current_app = getattr(observation, "current_app", None)`；新增状态 `landing_exit_seen / landing_back_attempts / landing_start_app_done`；新增退出分支（位置：登录墙、既有通用落地页、跳过、浏览奖励页、`ad_login_landing_back` **之后**，挽留弹窗等既有分支之前） |

新测试与夹具（未改动任何既有测试或断言）：

- `tests/test_qqr_level_ad_landing_20261110.py`（新增，16 项）
- `tests/fixtures/level_landing_20261110_runs.json`（新增，2 帧，文本与坐标**逐字取自两轮日志的
  `未完成页面` 行**，即 `read()` 的真实输出，720×1280，无合成坐标）

## 3. 判定规则（包名优先，OCR 回退）

前置条件是「**已经点过「我要加速」**」（`experience_browsed`），然后：

1. **包名/activity 优先**：`PageObservation.current_app` 已知且不等于 `com.qq.reader`
   （允许 `com.qq.reader:push` 这类子进程后缀）→ 直接判为第三方落地页，不看 OCR。
   来源是项目已有的 `qqreader/maa/probes.py::ForegroundAppProbe`（`dumpsys window windows`
   → `dumpsys activity activities` → `parse_foreground_package`），由
   `MaaPageObserver.observe()` 填进 `PageObservation.current_app`。本次**没有新增任何
   adb/dumpsys 调用，也没有新增坐标**。
   > 注意：这两轮日志里都是 `app=None`（探测没拿到包名），所以实际起作用的是第 2 条。
2. **OCR 特征回退**：拼接去空白后含 `反馈 / 打开淘宝 / 下载淘宝 / 天猫 / 应用名：淘宝 /
   淘宝` 之一 → 判为第三方落地页（允许换行、分框、截断）。
3. **两重排除**（避免误退）：
   - `is_level_page(...)` 为真 → 不是落地页（QQ阅读等级/积分页）；
   - 含 `AD_BODY_MARKERS` 任一 → 不是落地页（广告素材页、领奖页、跳过页）。

这些词**只用于识别，永远不是可点按钮**：`unknown_thirdparty_landing` 只返回布尔值，
不返回任何坐标；「打开淘宝」「下载淘宝」「`BüY`」从来没有进入过点击目标集合。

## 4. 退出顺序与时机

- **时机**：从点击「我要加速」算起满 **15 秒 + 4 秒余量 = 19 秒**才允许退出（与登录墙
  完全同一阈值、同一函数）。未满时只打印「浏览时间未满, 只观察不交互」并 `sleep(2)`，
  **不点、不返回、不输入**。早退会让广告方判浏览未完成、积分不计。
- **顺序**（固定，不可颠倒）：
  1. `client.click_key(4)`（keyevent BACK），最多 **2 次**，每次之间 `sleep(1.5)`；
  2. 两次返回后仍在该第三方页 → `client.start_app(package)` 把 QQ阅读切回前台（Maa
     StartApp，等价 `am start`，项目既有的拉起方式，不发明坐标）；
  3. 仍未回到 QQ阅读 → `return False, "未知第三方落地页两次返回并切前台后仍未回到等级页, 保留现场"`，
     由外层换下一条广告重试（`for attempt in range(12)` 不变，成功判据仍是等级行完成）。
- 若中途弹出「坚持退出」挽留弹窗，由既有 `retention_exit_button` 分支（排在最前）点
  「坚持退出」，不会去点「打开淘宝 / 下载淘宝 / 去领取奖励」。

## 5. 禁止点击的控件（本轮同样保持）

输入框、`+86请输入手机号`、`获取验证码`、登录按钮、`账号密码登录`、`请重新登录`；
`打开淘宝`、`打开淘宝App`、`下载淘宝`；`BüY` 这类 OCR 乱码块。登录墙规则不变：
第三方登录页仍由 `thirdparty_login_wall` 识别，只用返回键 / 页头 X（若有）/ `start_app`
退出，绝不与登录控件交互，也不输入任何内容。

## 6. 1270 / 1271 夹具如何覆盖

`tests/fixtures/level_landing_20261110_runs.json`：

- `run1270_tmall_product_landing`：77 个 OCR 框，含「反馈」「打开淘宝App」「天猫」「旗舰店」，
  无 X、无 `く`、无登录字段 —— 真实坐标。
- `run1271_taobao_app_detail`：15 个 OCR 框，含「应用名：淘宝」「打开淘宝」「下载淘宝」
  「反馈」「BüY」，无页头退出 —— 真实坐标。

用例对应关系：

| 需求 | 用例 |
| --- | --- |
| 1270 天猫页识别为落地页、不是 QQ阅读自身页 | `test_run1270_tmall_landing_is_thirdparty_landing` |
| 1271 淘宝详情页同样识别（`BüY` 不当判据、不当点击） | `test_run1271_taobao_detail_is_thirdparty_landing` |
| 未满只观察，不返回 / 不点打开下载 / 不输入 | `test_watch_observes_until_browse_time_then_backs_once` |
| 满了先 `click_key(4)` 最多 2 次（间隔 1.5s），仍不回来才 `start_app` | `test_watch_backs_twice_then_start_app_when_back_does_not_leave`、`test_watch_1271_taobao_detail_exits_by_back_only` |
| 两次返回 + 切前台仍不离开则保留现场判失败 | `test_watch_gives_up_after_two_backs_and_start_app` |
| 全程不点打开/下载/登录控件、不输入 | `test_no_tap_ever_lands_on_open_download_or_login_controls` |
| 包名优先（OCR 为空也能判） | `test_foreground_package_is_the_primary_signal`、`test_watch_uses_foreground_package_when_ocr_is_empty` |
| 广告素材页 / 领奖页 / 等级页不被误判 | `test_ad_page_body_is_never_treated_as_landing`、`test_qq_reader_reward_page_is_not_a_landing`、`test_level_page_with_feedback_ocr_is_not_landing` |
| 登录墙旧用例 + 有页头 X 的既有落地页回归 | `test_previous_landings_still_handled_by_their_own_branches`（上一轮 16 项也原样通过） |
| 挽留弹窗仍走既有分支 | `test_retention_dialog_still_uses_existing_branch` |
| 计时只有一套、顺序固定、分支里没有打开/下载文案 | `test_browse_time_uses_one_shared_threshold`、`test_watch_source_exit_order_and_no_open_download` |

## 7. 测试命令与结果

```powershell
cd E:\MaaQQReader
$targets = Get-ChildItem tests\test_*.py | ForEach-Object { "tests/" + $_.Name }
D:\py\python.exe dev\run_tests_no_pytest.py @targets
```

| 口径 | 文件 | 通过 | 失败 | 总数 |
| --- | --- | --- | --- | --- |
| 基线（上一轮改后） | 47 | 285 | 31 | 316 |
| 本轮改后 | 48 | **301** | **31** | **332** |

- 新增 16 项全部通过；失败数与基线相同（31），**无新增失败**，未删任何断言、未跳过用例。
- 31 项既有失败与基线逐条一致（`test_offershelf_daily` / `test_qqr10_records` / `test_maa_adb`
  等环境与既有缺陷，另有 `test_daily_20261110::WindowHandleTests` 缺 PIL、`test_extra_tasks_20261029`
  3 项）。
- 另有 26 个测试文件在 `D:\py` 上因缺依赖被跳过（pytest 21 / tkinter 4 / numpy 1），与基线相同。
- 等级广告相关 11 个测试文件合计 114 项，其中 4 项为既有失败（`test_daily_20261110` 1 项 +
  `test_extra_tasks_20261029` 3 项），其余全绿。

## 8. 未覆盖 / 遗留

- **未实机验证**：按要求不重启 GameFlow 后台、不 POST `/api/run`、不复测；下一轮实盘需确认
  ①返回 2 次是否足够退出天猫/淘宝详情页、②回到 QQ阅读后「看小视频 +5积分」是否到账。
- 后台包名分支在这两轮实盘里是 `app=None`，只由单元测试覆盖；实机若拿到包名会走优先分支。
- 若第三方页其实是 QQ阅读**自有 WebView**（包名仍是 `com.qq.reader`）内渲染的，包名分支
  不生效，只能靠 OCR 回退——本次夹具正是这种情况的文本证据。
- 两次返回 + 一次切前台仍不离开时保留现场判失败（外层换下一条，上限 12 次不变），
  届时需要重启 App 或人工介入，本轮不扩大动作集。

LANDING_EXIT_FIX_DONE
