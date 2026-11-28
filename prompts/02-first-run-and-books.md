# 提示词 02：配置书架书目 + 首次 1 分钟试跑验收

先在模拟器里的 QQ 阅读登录账号并把书加入书架，然后将下方提示词中的【书名】替换后发送给 AI 助手：

```text
我已经在模拟器里的 QQ 阅读登录了账号，并把想挂机的书加入了书架：
- 自动阅读书名关键词：【在这里填你的书名关键词，例如：诡秘之主】
- 每日听书书名：【在这里填你的听书书名，例如：全职法师】

请帮我完成首次 1 分钟试跑验收：
1. 检查 `configs/qqreader.local.json` 是否有效，并用 `python scripts/run_task.py --config configs/qqreader.local.json --task SmokeTest` 验证页面识别与 OCR。
2. 先试跑 1 分钟自动阅读（指定我的书名）：
   `python scripts/run_task.py --config configs/qqreader.local.json --task DailyReadingFlow --minutes 1 --book-title "【你的阅读书名】"`
3. 再试跑 1 分钟听书（指定我的听书书名，加 `--no-first-book-fallback` 防止听错书）：
   `python scripts/run_task.py --config configs/qqreader.local.json --task DailyAudiobookFlow --minutes 1 --book-title "【你的听书书名】" --no-first-book-fallback`
4. 试跑游戏链路（1 分钟快速验证入口与退出）：
   `python scripts/run_task.py --config configs/qqreader.local.json --task DailyGameFlow --duration-minutes 1 --timeout-minutes 8`
5. 检查 `runtime/logs/` 和 `runtime/records/` 里的真实日志与结果记录，如实汇报每项的退出码、OCR 关键证据和是否需要调整书名/封面。

验收铁律：不要把未报错当成功，必须核对真实退出码与日志/记录里的业务证据。
```
