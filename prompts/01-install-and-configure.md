# 提示词 01：一键环境体检与自动配置

将下方代码块完整复制发送给你的 AI 助手（Claude Code / Codex / Cursor / Antigravity / Trae 等）：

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
