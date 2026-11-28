# QQ阅读「看小视频 +5 积分」第三方落地页退出补丁实现报告（2026-11-10）

日期：2026-11-10；机器：DESKTOP-LDDSVG1；执行：DSH（本会话）。
报告路径说明：`D:\GameFlow\docs` 实测写入被拒（访问被拒绝），按任务指令改写到本仓库 `docs/repair_20261110_qq_points_impl.md`。

## 1. 根因

文件 `E:\MaaQQReader\qqreader\tasks\level_ad.py` 的 `watch()`（落地页退出分支链）对第三方落地页的识别**写死了京东/淘宝/微信的具体文案**：

- `jd_accel_webview()` 只认「特价…价格」（对应 11-08 京东体验页「【特价】今天这价格」）。
- `webview_browse_landing()` 只认「已浏览页面/点击允许打开微信/查看内容获取奖励」。
- 其余分支（白屏购物、加载失败、跳过、挽留、登录、现金）判据都不匹配。

因此 11-10 两轮 points 落地页全部落空，走到 `watch()` 末尾「页面不明时仅观察」空转 180 秒 → 「等级广告单条等待超时」：

- run 1258（京东）：顶栏 `X` + `反馈` + 标题「上次看到没买到，这次真」，正文近乎全白（正文无 OCR）。
- run 1259（淘宝）：顶栏 `X` + `反馈`，正文大按钮「打开淘宝」「下载淘宝」。

即缺一个「顶栏 X/< + 反馈 + 稀疏白页或打开/下载引导」的**通用**第三方落地页识别。

## 2. 改了哪些文件

1. `qqreader/tasks/level_ad.py`
   - 新增 `generic_thirdparty_landing(boxes)`：通用识别，不写死平台名。命中条件为「顶栏有可点的 X/返回（`webview_landing_close` 非空）且含『反馈』」，且满足其一：正文含「打开/下载」引导（打开淘宝/下载淘宝），或正文无 OCR 文字（稀疏白页，如京东「上次看到没买到」）。先排除「我要加速/去浏览」的广告页本体，避免把正在播放的广告误当落地页提前退出。
   - `watch()` 中把 `if jd_accel_webview(fresh):` 扩为 `if jd_accel_webview(fresh) or generic_thirdparty_landing(fresh):`，退出动作完全沿用既有 `webview_landing_close`（只点页头 X/返回，退不出才 `client.click_key(4)`），**绝不点「打开淘宝/下载淘宝」**。
   - 未改动 points 成功门槛（`level_row_done` 仍要求「今日已完成/已领取/今日已达上限」等）、挽留弹窗「坚持退出」优先、阅读判定与赠币逻辑。

2. `tests/fixtures/level_thirdparty_landing_20261110.json`（新增）
   - 两张失败截图 `configs/runtime/screenshots/level_20261110_141359_points_failed.png`、`level_20261110_141904_points_failed.png` 在运行日志「未完成页面」行的**真实 read() OCR 框**。

3. `tests/test_qqr_level_ad_thirdparty_landing_20261110.py`（新增，14 项）
   - 通用识别：两页均判真；不写死平台名；广告页/挽留弹窗负例；缺「反馈」或缺顶栏 X 时判假；与 11-08 京东体验页无害重叠。
   - 退出：`webview_landing_close` 返回顶栏 X（京东 `(108,49,45,40)`、淘宝 `(111,48,41,40)`），且不等于「打开淘宝/下载淘宝」坐标（正文 y≥120，close y<110）。
   - watch() 回放（隔离环境 `exec` watch 源码）：两页都点页头 X 退出并回等级页返回成功，而非空转到 180 秒超时；绝不点打开/下载按钮。
   - points 必做：落地页 `level_row_done(points)` 为 False（不把退出落地页当领奖成功）；源码仍以 `level_row_done` 为完成门槛、未完成返回失败。

4. `CHANGELOG.md`：最上方追加一条。

## 3. 测试结果

解释器：`D:\py\python.exe`（Python 3.11.4）。本机无 pytest，沿用项目既有执行器 `dev/run_tests_no_pytest.py`。

命令：
```
D:\py\python.exe E:\MaaQQReader\dev\run_tests_no_pytest.py ^
  tests/test_qqr54_level_ad_retention.py ^
  tests/test_qqr_level_ad_thirdparty_landing_20261107.py ^
  tests/test_qqr_level_ad_manual_chain_20261108.py ^
  tests/test_qqr_level_ad_load_failed_20261108.py ^
  tests/test_level_ad_runtime_overrides.py ^
  tests/test_qqr_level_ad_thirdparty_landing_20261110.py ^
  tests/test_daily_20261110.py
```

结果（等级广告相关，共 6 文件 53 项全过）：

| 文件 | 结果 |
| --- | --- |
| test_qqr54_level_ad_retention.py | 9 过 0 败 |
| test_qqr_level_ad_thirdparty_landing_20261107.py | 9 过 0 败 |
| test_qqr_level_ad_manual_chain_20261108.py | 8 过 0 败 |
| test_qqr_level_ad_load_failed_20261108.py | 8 过 0 败 |
| test_level_ad_runtime_overrides.py | 5 过 0 败 |
| **test_qqr_level_ad_thirdparty_landing_20261110.py（新增）** | **14 过 0 败** |

`test_daily_20261110.py`：LevelAdReplayTests 5 项 + ReadingTests 6 项共 11 项通过（证明未破坏阅读判定「今日任务已完成」、凭据复用不重跑 35 分钟，以及既有 watch 回放行为）；仅 `WindowHandleTests.test_visible_window_callback_preserves_a_64_bit_hwnd` 失败，原因是 `scripts/win_capture.py` `from PIL import ...` 而 `D:\py\python.exe` 未装 PIL——**与本次改动无关，属既有环境限制**（该测试不 import `level_ad.py`）。

另跑阅读/赠币相关确认（未改动这些文件，仅验证无回归）：
- `test_qqr11_coin_growth.py`：6 过 0 败。
- `test_reading_reward_claim.py`：4 过，2 项因 pytest fixture（`monkeypatch`/`tmp_path`）在无 pytest 的执行器下 TypeError 失败（既有环境限制）。
- `test_run_task_post_rewards.py`：2 项同为 pytest fixture 失败（既有环境限制）。

以上 5 项失败均为「本机无 pytest / D:\py 无 PIL」的环境限制，与本补丁无关，未改动相关文件。

## 4. 是否重启 GameFlow 后台

**不需要重启**。本次只改 `qqreader/tasks/level_ad.py`（纯 Python 业务判据）并新增测试/夹具；GameFlow 调度核心、启动脚本、GUI 均未动。GUI 会加载当前源码，下次运行任务即生效。若 GameFlow 侧有独立缓存的 Python 进程，正常冷启动/重跑任务即可，无后台配置需要重载。

## 5. 验收标准对照

1. 通用识别第三方落地页（不写死京东/淘宝）：`generic_thirdparty_landing` 按「顶栏 X/< + 反馈 + 打开/下载或稀疏白页」判定，删除平台字样后仍命中（有测试）。
2. 只点顶栏 X/返回，绝不点打开/下载：退出沿用 `webview_landing_close` + `click_key(4)`，有测试断言 close 坐标 ≠ 打开/下载坐标。
3. 退出后继续完成积分、保留浏览时长：watch 分支点 X 回等级页后由外层核对行完成；既有 `webview_browse_landing`/`browse` 的浏览等待未被删改。
4. points 必做：成功门槛 `level_row_done` 未改，落地页不判为完成（有测试）。
5. 挽留弹窗优先「坚持退出」：`retention_exit_button` 排在 watch 分支最前，未改（既有 `test_qqr54_level_ad_retention.py` 覆盖）。
6. 不破坏阅读判定与赠币：未触碰 `reading_reward.py`/`run_task.py`/`daily_plan.py`/`ad.py`；相关测试通过。
7. 未启动模拟器、QQ 客户端或真实广告；未执行任何 git 操作；未读取 auth/token/密钥。

## 6. 遗留

- 两页「点 X 后是否立即领到积分」只能由单元/回放测试覆盖，实机是否当次即到账需下一次真实批次确认（本次按指令未启动实机）。
- 本机无 pytest、D:\py 无 PIL，导致 5 项既有测试因环境无法运行（详见第 3 节），与本补丁无关。

QQ_POINTS_FIX_DONE
