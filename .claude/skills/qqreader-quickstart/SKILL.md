---
name: qqreader-quickstart
description: Help users quickly install, configure, verify, schedule, and troubleshoot MaaQQReader (QQ阅读每日任务自动化) on Windows with MuMu 12 / LDPlayer 9 / other Android emulators. Use when the user wants to set up QQReader, configure books, run a 1-minute smoke test, schedule daily runs, or diagnose failures.
---

# MaaQQReader Quickstart & Operations Skill

Guide users from fresh clone or Windows Release ZIP to a verified daily automation run without guesswork or false-green claims.

## 1. Environment Bootstrap & Verification

1. Run read-only diagnostics first:
   ```powershell
   python scripts/setup_env.py --json
   ```
2. Check prerequisites from the JSON report:
   - **MaaFramework runtime (`dev/`)**: If `maa_runtime_ready` is `false`, instruct the user to download the latest Windows release package from GitHub Releases and extract its `dev/` directory into the repo root.
   - **Python & dependencies**: Built-in GUI needs Python 3.9+ with `tkinter`. Automatic slide captcha solving and cover normalization need `numpy` and `opencv-python-headless`. Install into an isolated repo `.venv` (never pollute global Python):
     ```powershell
     python scripts/setup_env.py --create-venv --install-deps --mirror
     ```
   - **Local config**: Generate `configs/qqreader.local.json` (auto-detects MuMu 12 / LDPlayer 9 / BlueStacks 5 / Nox / MEmu & ADB port):
     ```powershell
     python scripts/setup_env.py --init-config --vm-index 0
     ```
3. Run live emulator & display compatibility check:
   ```powershell
   python scripts/setup_env.py --doctor
   ```
   - Reference display: **portrait `720x1280`, `240 DPI`** (proportional 9:16 such as `1080x1920 / 360 DPI` also works for reading/game/ad, though 720x1280 is recommended for slide captcha).
   - LDPlayer 9 defaults to 320 DPI and will be rejected until changed to 240 DPI.

## 2. First 1-Minute Smoke Test & Book Setup

Ask the user to log in to QQ 阅读 inside the emulator and add their target reading/audiobook titles to the bookshelf (NEVER log in on their behalf).

Run fast smoke tests via GUI (**「选择1分钟试跑」→「直接运行已选」**) or CLI:
```powershell
python scripts/run_task.py --config configs/qqreader.local.json --task SmokeTest
python scripts/run_task.py --config configs/qqreader.local.json --task DailyReadingFlow --minutes 1 --book-title "<书名关键词>"
python scripts/run_task.py --config configs/qqreader.local.json --task DailyAudiobookFlow --minutes 1 --book-title "<听书书名>" --no-first-book-fallback
python scripts/run_task.py --config configs/qqreader.local.json --task DailyGameFlow --duration-minutes 1 --timeout-minutes 8
```

Verify actual records in `runtime/records/` and logs in `runtime/logs/` before claiming success.

## 3. Daily Unattended Execution

- **Recommended GUI unattended command** (respects Beijing 04:00 business-day dedup, handoff checks, captcha preservation, and emulator shutdown cleanup):
  ```powershell
  $env:QQREADER_AUTOMATED = "1"
  .\启动QQReaderGUI.cmd --config configs\qqreader.local.json --run-daily --exit-after-run
  ```
- **CLI daily planner**:
  ```powershell
  python scripts/daily_all.py --plan-only   # read-only preview
  python scripts/daily_all.py               # run remaining tasks for today
  ```

## 4. Common Failure Diagnostics

| Symptom / Exit Code | Likely Cause | Diagnostic Command / Action |
| --- | --- | --- |
| `exit 12` / `4000` / ADB offline | Emulator stopped or ADB port drifted | `python -m qqreader.maa.emulator detect --config configs/qqreader.local.json` |
| Display rejected | Non-9:16 or mismatched DPI | `python scripts/setup_env.py --doctor`; set emulator to `720x1280 / 240 DPI` |
| `exit 10` / `exit 21` | Captcha blocked | Verify `captcha.solver="slide"` and `cv2`/`numpy` installed in configured Python, or solve manually in emulator |
| `LEVEL_CONSENT_REQUIRED` / `AD_INVENTORY_UNAVAILABLE` | App privacy consent not granted or ad inventory only serving untimed invite pages | Inform the user to decide in-app; NEVER click privacy consent or invite/share buttons automatically |
| `exit 3` on reading | Bookshelf book title not matched | Check OCR output in `runtime/logs/` and update book title keyword in GUI |

## 5. Non-Negotiable Safety & Anti-False-Green Rules

- NEVER perform recharge, purchase, invite, share, personal info submission, third-party OAuth login, or privacy consent clicking in the App.
- NEVER click blindly on `UNKNOWN` pages; NEVER bypass captcha with back/restart recovery.
- NEVER relax success conditions (e.g. `12/12` gifts, coin gain, or confirmed claimed badge) to turn a failing run green.
- NEVER commit `runtime/`, `configs/*.local.json`, or credentials to Git.
