# QQ阅读「看小视频 +5 积分」落地页退出修复记录（2026-11-10 第二轮）

日期：2026-11-10；机器：DESKTOP-LDDSVG1。

## 0. 沙箱受阻，未改码（按指令第 8 条跳过）

本轮 DSH 文件沙箱策略为 `workspace-write`，仅允许写 `D:\GameFlow`。实测对 `E:\MaaQQReader\` 与 `E:\MaaQQReader\qqreader\tasks\` 写入均返回「访问被拒绝」。按任务指令第 8 条「不要绕过沙箱，直接在报告里写明，跳过第 1 步改码」，本轮**未修改任何 E:\MaaQQReader 代码/测试**，也未用 `sandbox_permissions` 或其它方式绕过。QQ 复测（第 2 步）照常进行。

以下为只读分析得出的根因与建议修法，供后续有写权限者（如 Codex 于 17:35 恢复）直接落地。

## 1. 根因（只读代码定位）

文件：`E:\MaaQQReader\qqreader\tasks\level_ad.py`（608 行，上一轮 13:02:50 版本）。

`watch()`（294–540 行）里的退出分支链依次是：挽留弹窗「坚持退出」→ 运营商认证页 → 白屏购物落地页（「海量爆款好物」）→ 广告加载失败弹窗 → 15 秒浏览广告（点「我要加速」）→ 京东加速体验页 `jd_accel_webview` → 顶部「跳过」→ 第三方浏览落地页 `webview_browse_landing` → 登录落地页 → 现金挽留。

run 1258（京东）失败帧 OCR：顶栏 `X`/`<`/`反馈`，正文「上次看到没买到，这次真…」。
run 1259（淘宝）失败帧 OCR：顶栏 `X`/`<`/`反馈`，正文「打开淘宝」「下载淘宝」「应用名：淘宝|…」。

这两页落到所有分支都不命中，最终走到 528–539 行「页面不明时仅观察、不点、不返回」，原地空转到 180 秒 → 「等级广告单条等待超时」。

不命中的原因：

- `jd_accel_webview`（219–236 行）只认 `"特价" in label and "价格" in label`（对应 11-08 京东页「【特价】今天这价格」），而 11-10 京东页文案是「上次看到没买到，这次真」，无「特价/价格」。
- `webview_browse_landing`（109–122 行）只认「点击允许打开微信 / 查看内容获取奖励 / 已浏览页面获得奖励」，淘宝「打开淘宝」页不命中。
- 其余分支（白屏购物、加载失败、跳过、挽留）判据都不匹配。

即：**落地页识别写死了京东/淘宝/微信的具体文案，缺一个「顶栏 X/< + 反馈 + 稀疏白页或『打开XX/下载XX』引导」的通用第三方落地页识别**。

## 2. 建议修法（供后续落地，未执行）

1. 在 `level_ad.py` 新增通用识别（参考现有 `jd_accel_webview` 与 `blank_shop_ad_close` 的写法）：

```python
def generic_thirdparty_landing(boxes):
    """通用第三方落地页：顶栏 X/< 且有「反馈」，正文是稀疏白页或「打开XX/下载XX」引导。
    覆盖京东「上次看到没买到」、淘宝「打开淘宝/下载淘宝」等非固定文案。"""
    labels = [t.strip() for t, _ in boxes]
    text = "".join(labels)
    if "我要加速" in text or "去浏览" in text:
        return False  # 仍是广告页本体，交给加速分支
    if "反馈" not in labels:
        return False
    if webview_landing_close(boxes) is None:  # 顶栏必须有 X 或 <
        return False
    has_open = any(re.search(r"打开|下载", t) for t in labels)  # 打开淘宝/下载淘宝
    # 稀疏白页可复用 blank_shop_ad_close 的像素比例思路（截图传入），或仅按 has_open 判定
    return has_open
```

2. 在 `watch()` 里，把 `jd_accel_webview(fresh)` 分支（453 行）扩为「`jd_accel_webview(fresh) or generic_thirdparty_landing(fresh)`」，退出动作完全沿用现有代码（`webview_landing_close` 点页头 X/返回，退不出时 `client.click_key(4)`），它已经**只点 X/<，绝不点「打开淘宝/下载淘宝」**，天然满足要求 2。

3. 退出后仍在 549–608 行既有收尾逻辑里核对积分行完成；`points` 仍必须 `level_row_done`（「今日已完成/已领取/今日已达上限」），否则 12 条广告后判失败。**不改动任何成功门槛**。

4. 挽留弹窗：现有 `retention_exit_button`（125–130 行）+ `watch()` 390–398 行已优先「坚持退出」，落地页退出路径会自然经过，无需再改。

5. 不触碰阅读判定（`reading_reward.py`/`run_task.py`/`daily_plan.py`）与赠币逻辑，避免回归已验证内容。

## 3. 离线测试（未执行，建议补）

- 用两张失败截图 `E:\MaaQQReader\configs\runtime\screenshots\level_20261110_141359_points_failed.png`、`level_20261110_141904_points_failed.png` 与日志 `gui_output_122292.log`、`gui_output_108188.log` 生成 OCR 夹具，断言 `generic_thirdparty_landing` 对两页返回真、`webview_landing_close` 返回顶栏 X、且不会返回「打开淘宝/下载淘宝」坐标。
- 断言 `watch()` 在这两页会点 X/返回而不是空转到 180 秒超时；退出后 points 行仍按「已完成」才算成功，未完成仍判失败。
- 解释器 `D:\py\python.exe`，跑 `E:\MaaQQReader\tests\test_qqr54_level_ad_retention.py`、`test_qqr_level_ad_thirdparty_landing_20261107.py`、`test_qqr_level_ad_manual_chain_20261108.py` 及相关回归，确保既有用例仍通过。

## 4. 结论

- 根因：第三方落地页识别写死京东/淘宝/微信具体文案，缺通用「顶栏 X/< + 反馈 + 稀疏白页/打开下载引导」识别。
- 修复应聚焦「新增通用识别 + 沿用现有 `webview_landing_close` 点 X/返回退出」，不点任何打开/下载外部 App 按钮，不放宽 points 成功标准。
- 本轮因沙箱不可写 `E:\MaaQQReader` 未改码、未补测试；QQ 实机复测照常进行（仍会因该缺陷而 points 失败，作为对照证据记录）。
