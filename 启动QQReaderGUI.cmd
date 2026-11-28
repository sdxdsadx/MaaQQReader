@echo off
rem ============================================================
rem  QQReader GUI 启动器（日常使用）；排障/调试请用 调试QQReader.cmd
rem  1) 定位 Python（configs/qqreader.local.json -> .venv -> py -3.10 -> python）
rem  2) 若处于自动化模式 (QQREADER_AUTOMATED=1)，交由 GUI 自主管理模拟器启停
rem  3) 交互模式：若本机配置缺失或设备未在线，通过 qqreader.maa.emulator 自动发现
rem     MuMu 12 / 雷电 9 / BlueStacks 5 / 夜神 / 逍遥，探测真实 ADB 端口、必要时拉起
rem     并回写 configs\qqreader.local.json（支持多开 emulator_vm_index / QQREADER_EMULATOR_INDEX）
rem  4) 默认启动内置零依赖 Tkinter GUI（亦兼容 classic 参数）；传参 mfa 启动 MFAAvalonia
rem ============================================================
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "QQREADER_CAPTCHA_SOLVER="
set "ROOT=%~dp0"
cd /d "%ROOT%"

set "CONFIG=%ROOT%configs\qqreader.local.json"
set "EXAMPLE=%ROOT%configs\qqreader.example.json"
set "PS=powershell -NoProfile -ExecutionPolicy Bypass -Command"
for /f "usebackq delims=" %%i in (`%PS% "[DateTime]::UtcNow.ToString('o')"`) do set "QQREADER_MUMU_RUN_START_UTC=%%i"

rem ---------- 1) 定位 Python ----------
set "PYEXE="
set "PYARGS="
set "PYCFG="
if exist "%CONFIG%" (
  for /f "usebackq delims=" %%i in (`%PS% "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); $OutputEncoding = [Console]::OutputEncoding; try{(Get-Content -Raw -Encoding UTF8 -LiteralPath '%CONFIG%' ^| ConvertFrom-Json).machine.python_executable}catch{}"`) do set "PYCFG=%%i"
)
if defined PYCFG if exist "%PYCFG%" set "PYEXE=%PYCFG%"
if not defined PYEXE if exist "%ROOT%.venv\Scripts\python.exe" set "PYEXE=%ROOT%.venv\Scripts\python.exe"
if not defined PYEXE (
  py -3.10 -c "import sys" >nul 2>nul && (
    set "PYEXE=py"
    set "PYARGS=-3.10"
  )
)
if not defined PYEXE (
  py -3 -c "import sys" >nul 2>nul && (
    set "PYEXE=py"
    set "PYARGS=-3"
  )
)
if not defined PYEXE ( python -c "import sys" >nul 2>nul && set "PYEXE=python" )
if not defined PYEXE (
  echo [ERROR] 未找到可用的 Python（建议 Python 3.10+ 且含 tkinter）。
  echo         请先安装 Python 或运行 python scripts\setup_env.py。
  if not defined QQREADER_AUTOMATED pause
  exit /b 2
)

set "PYTHONPATH=%ROOT%"
if "!PYTHONPATH:~-1!"=="\" set "PYTHONPATH=!PYTHONPATH:~0,-1!"

rem ---------- 可选：MFAAvalonia 入口（启动QQReaderGUI.cmd mfa）----------
if /i "%~1"=="mfa" goto :launch_mfa

rem 兼容旧参数 classic（内置 Tkinter GUI 即为默认入口）
if /i "%~1"=="classic" shift

rem 无人值守模式（如 GameFlow / 计划任务）：直接进 GUI，由 GUI 托管模拟器启停。
if defined QQREADER_AUTOMATED goto :gui_ready

rem ---------- 2) 读取已有配置的 ADB / 实例序号 ----------
set "ADB="
set "ADBADDR="
set "VMINDEX="
if exist "%CONFIG%" (
  for /f "usebackq delims=" %%i in (`%PS% "try{(Get-Content -Raw -Encoding UTF8 -LiteralPath '%CONFIG%' ^| ConvertFrom-Json).machine.adb_path}catch{}"`) do set "ADB=%%i"
  for /f "usebackq delims=" %%i in (`%PS% "try{(Get-Content -Raw -Encoding UTF8 -LiteralPath '%CONFIG%' ^| ConvertFrom-Json).machine.adb_address}catch{}"`) do set "ADBADDR=%%i"
  for /f "usebackq delims=" %%i in (`%PS% "try{(Get-Content -Raw -Encoding UTF8 -LiteralPath '%CONFIG%' ^| ConvertFrom-Json).machine.emulator_vm_index}catch{}"`) do set "VMINDEX=%%i"
)
if not defined QQREADER_EMULATOR_INDEX if defined VMINDEX set "QQREADER_EMULATOR_INDEX=%VMINDEX%"

rem 已有配置设备直接在线时跳过耗时扫描。
if defined ADBADDR if exist "%ADB%" (
  "%ADB%" -s "%ADBADDR%" get-state 2>nul | findstr /x "device" >nul
  if not errorlevel 1 (
    echo [env] 配置设备已在线: %ADBADDR%
    goto :gui_ready
  )
)

rem ---------- 3) 自动发现模拟器 / 端口 / 首次生成本机配置 ----------
echo [env] 正在检测模拟器与 ADB 端口（支持 MuMu 12 / 雷电 9 / BlueStacks / 夜神 / 逍遥）...
"%PYEXE%" %PYARGS% -m qqreader.maa.emulator prepare --launch --config "%CONFIG%" --example "%EXAMPLE%"
if errorlevel 1 echo [warn] 未检测到在线设备，仍继续启动 GUI（可在右上角手动扫描或输入端口）。

:gui_ready
rem ---------- 4) 启动内置 Tkinter GUI ----------
"%PYEXE%" %PYARGS% -c "import tkinter" >nul 2>nul
if errorlevel 1 (
  echo [ERROR] 当前 Python 缺少 Tkinter。请安装标准 Python（勾选 tcl/tk）或在 configs\qqreader.local.json 指定支持 Tkinter 的解释器。
  if not defined QQREADER_AUTOMATED pause
  exit /b 2
)
echo [env] PYTHONPATH=!PYTHONPATH!
echo [env] 启动 QQReader GUI ...

if "%~1"=="" (
  if exist "%CONFIG%" (
    "%PYEXE%" %PYARGS% -m qqreader.gui --config "%CONFIG%"
  ) else (
    "%PYEXE%" %PYARGS% -m qqreader.gui
  )
) else (
  if exist "%CONFIG%" (
    "%PYEXE%" %PYARGS% -m qqreader.gui --config "%CONFIG%" %*
  ) else (
    "%PYEXE%" %PYARGS% -m qqreader.gui %*
  )
)

set GUIRC=%errorlevel%
if not %GUIRC%==0 (
  echo [ERROR] GUI exit=%GUIRC%
  if not defined QQREADER_AUTOMATED pause
)
endlocal & exit /b %GUIRC%

:launch_mfa
set "MFAEXE=%ROOT%mfa\MFAAvalonia.exe"
if not exist "%MFAEXE%" (
  echo [ERROR] 未找到 %MFAEXE%
  echo         如需使用 MFAAvalonia，请下载 win-x64 解压到 mfa\ 并安装 MaaFw==5.12.3；
  echo         或直接双击 启动QQReaderGUI.cmd 使用内置 GUI。
  pause
  exit /b 3
)
"%PYEXE%" %PYARGS% -c "import maa" >nul 2>nul
if errorlevel 1 (
  echo [ERROR] 当前 Python 未安装 MaaFw。请运行: "%PYEXE%" %PYARGS% -m pip install "MaaFw==5.12.3"
  pause
  exit /b 4
)
for /f "usebackq delims=" %%D in (`"%PYEXE%" %PYARGS% -c "import os,sys;print(os.path.dirname(sys.executable))"`) do set "PATH=%%D;!PATH!"
"%PYEXE%" %PYARGS% -m qqreader.mfa.first_use "%ROOT%mfa"
echo [env] 启动 MFAAvalonia ...
start "" /D "%ROOT%mfa" "%MFAEXE%"
endlocal
exit /b 0
