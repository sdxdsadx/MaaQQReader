# 提示词 04：故障一键诊断与修复

运行遇到报错或任务未完成时，把现象/报错粘贴到提示词中发送给 AI 助手：

```text
我运行 MaaQQReader 时遇到了问题，现象如下：
【把报错信息、退出码或异常现象贴在这里】

请按以下顺序帮我只读取证定位根因，再给出/执行最小修复：
1. 读取 `runtime/logs/` 下最新的任务日志、`runtime/records/daily_flows/` 下的最新串行记录，以及 `runtime/screenshots/` 下的最新失败截图/OCR。
2. 先对照已知常见根因逐项排查（不要靠猜）：
   - **ADB 离线 / 端口漂移（exit 12）**：运行 `python -m qqreader.maa.emulator detect --config configs/qqreader.local.json` 检查真实端口是否变化。
   - **分辨率 / DPI 被拒**：运行 `python scripts/setup_env.py --doctor` 确认是否为 `720x1280 / 240 DPI`（雷电 9 默认 320 DPI 会被拒）。
   - **滑块验证码阻塞（exit 10 / 21）**：确认 `configs/qqreader.local.json` 中 `captcha.solver` 是否为 `"slide"`，且配置指定的 Python 已安装 `cv2` 和 `numpy`。
   - **主广告 0/12 或等级页报 `LEVEL_CONSENT_REQUIRED`**：检查日志是否出现「看小视频领奖，请同意广告推荐隐私政策」或 `AD_INVENTORY_UNAVAILABLE`（无计时邀请落地页）。隐私政策需人工在 App 内自行决定，不要代点。
   - **书架找不到书（exit 3）**：核对书架页 OCR 识别到的真实书名，更新 GUI 里的书名关键词或截取听书封面。
   - **Windows `PermissionError` 写入 `runtime/records` 失败**：检查目标目录权限与 Windows 完整性标签。
3. 告诉我明确根因（附日志原始证据行）与最小修复方案，不要通过放宽成功判据来制造假绿。
```
