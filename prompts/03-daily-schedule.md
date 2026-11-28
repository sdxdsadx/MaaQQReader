# 提示词 03：配置每日无人值守与定时任务

试跑通过后，将下方提示词复制给 AI 助手完成每日自动化定时部署：

```text
我的 1 分钟试跑已经全部通过，现在请帮我配置 MaaQQReader 每日自动运行（希望每天早上 【例如 07:30】 自动执行）：

1. 先运行 `python scripts/daily_all.py --plan-only`（只读预览，不操作设备），确认今日待执行任务与北京时间 04:00 换日去重逻辑正常。
2. 帮我配置每日无人值守启动命令（优先推荐方式 A）：
   - 方式 A（GUI 无人值守，推荐）：设置环境变量 `QQREADER_AUTOMATED=1`，调用 `启动QQReaderGUI.cmd --config configs\qqreader.local.json --run-daily --exit-after-run`
   - 方式 B（纯命令行）：`python scripts/daily_all.py`
3. 帮我生成或注册 Windows 计划任务（保证静默无多余黑框弹窗，不要带会阻塞的 `pause`），并说明各退出码语义（0 成功 / 10 或 21 验证码阻塞 / 11 超时 / 12 设备错误 / 20 交接失败）。
4. 确认每日运行结束后会自动关闭配置中的模拟器实例，且遇到验证码阻塞时会保留现场不强杀。
```
