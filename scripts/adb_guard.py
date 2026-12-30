"""adb 在线守卫：脚本自己把模拟器 + adb 拉起来，再交给 Maa。

活体实证（2026-10-25）��MuMu 实例重启、长时间空闲、或换输入/调试设置后，
`adb devices` 会变空（127.0.0.1:16512 从列表消失或转 offline），此时
Maa 的 `build_maa_client().connect()` 立刻抛
`MaaClientError: Maa 控制器连接失败，状态码 4000（已重试 3 次）`，
整条流程在第一步就死掉，而且看起来像「脚本坏了」。

所以所有入口在 connect 之前都必须先过这里：

    from adb_guard import resolve_device
    dev = resolve_device(adb, dev, vm_index=4)   # None = 救不回来
    if dev is None:
        return 2

分层自愈（每层都写日志，事后能判断是哪一层的锅）：
L0  serial 已在 `adb devices` 且状态 device            → 直接用
L1  serial 含 ':' → `adb connect`（MuMu 走 TCP）；本地 emulator-xxxx → `reconnect offline`
L2  `kill-server` + `start-server` 后重查 + 重连
L3  仍不行 → 问 `MuMuManager info -v <vm_index>`：
      · is_android_started / is_process_started 为假 → `control -v <n> launch`
        并轮询 is_android_started（最多 90s），再回到 L1
      · adb_port 与传入 serial 不一致（换端口了）→ 用真实 host:port 重连
L4  最后再重启一次 adb server 并重连，失败返回 None

MuMuManager info 返回 JSON（实测 2026-10-26）：
    {"index":"4","name":"qq阅读","is_android_started":true,
     "adb_host_ip":"127.0.0.1","adb_port":16512,"player_state":"start_finished",...}
"""
from __future__ import annotations

import json
import os
import subprocess
import time

# MuMuManager 常见安装位置（8.3 短路径，避免中文/空格路径问题）
_MUMU_CANDIDATES = (
    r"D:\PROGRA~1\Netease\MuMu\nx_main\MuMuManager.exe",
    r"C:\PROGRA~1\Netease\MuMu\nx_main\MuMuManager.exe",
    r"D:\Program Files\Netease\MuMu\nx_main\MuMuManager.exe",
    r"C:\Program Files\Netease\MuMu\nx_main\MuMuManager.exe",
)


def _run(cmd: list, timeout: float = 60) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or "") + (r.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return f"<{type(exc).__name__}: {exc}>"


def list_devices(adb: str) -> dict:
    """{serial: state}。只解析 'adb devices' 的数据行。"""
    out: dict = {}
    for line in _run([adb, "devices"], 40).splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            out[parts[0]] = parts[1]
    return out


# ------------------------------------------------------------ 页面归位（QQ 阅读）
QR_LAUNCHER = "com.qq.reader/.activity.DefaultAliasActivity"
QR_HOME_ACT = "activity.MainFlutterActivity"


def focus_activity(adb: str, dev: str) -> str:
    """当前前台 Activity 短名（如 activity.MainFlutterActivity）；拿不到返回 ""。"""
    import re
    out = _run([adb, "-s", dev, "shell", "dumpsys window | grep mCurrentFocus"], 30)
    m = re.search(r"com\.qq\.reader/([\w.$]+)", out)
    return m.group(1) if m else ""


def ensure_home(adb: str, dev: str, tries: int = 3, log=None) -> str:
    """把 QQ 阅读拉回主页 MainFlutterActivity，**不杀进程**。

    为什么需要（2026-10-26 实测）：
      - 听书播放页 `audio.player.QRAudioFlutterActivity` 是全屏 Flutter，吃掉 BACK，
        左上返回箭头点击也无效；
      - 正文章节页 `activity.ReaderPageActivity` 不响应 am start（任务栈不会 pop）；
      - 广告 SDK 页（如拼多多 `com.byazt.dv.Stub_Standard_Portrait_Activity`）同理。
    只靠其中一种手段都不行，所以两种交替试：
      am start 导入的 launcher 别名 DefaultAliasActivity（MainFlutterActivity 本身
      not exported，直接 start 会 SecurityException）+ BACK 退栈。
    """
    say = log or (lambda m: None)
    act = focus_activity(adb, dev)
    if act.endswith(QR_HOME_ACT):
        return act
    for i in range(tries):
        say(f"  归位[{i + 1}]：{act or '?'} → am start DefaultAliasActivity")
        _run([adb, "-s", dev, "shell", f"am start -n {QR_LAUNCHER}"], 40)
        time.sleep(3.0)
        act = focus_activity(adb, dev)
        if act.endswith(QR_HOME_ACT):
            say("  归位完成 → MainFlutterActivity")
            return act
        say(f"  仍未归位（{act or '?'}）→ BACK")
        _run([adb, "-s", dev, "shell", "input keyevent 4"], 30)
        time.sleep(2.0)
        act = focus_activity(adb, dev)
        if act.endswith(QR_HOME_ACT):
            say("  BACK 后归位完成 → MainFlutterActivity")
            return act
    say(f"  ⚠️ 归位失败，仍在 {act or '?'}")
    return act


def find_mumu_manager() -> str | None:
    for p in _MUMU_CANDIDATES:
        if os.path.exists(p):
            return p
    try:
        from qqreader.maa.emulator import KIND_MUMU, discover_installations

        for inst in discover_installations():
            if inst.kind == KIND_MUMU and inst.manager_path and inst.manager_path.is_file():
                return str(inst.manager_path)
    except Exception:  # noqa: BLE001 - 发现器不可用时退回已有候选
        pass
    return None


def mumu_info(mm: str, vm_index: int) -> dict:
    """解析 `MuMuManager info -v <n>` 的 JSON；失败返回 {}。"""
    raw = _run([mm, "info", "-v", str(vm_index)], 60)
    start = raw.find("{")
    if start < 0:
        return {}
    try:
        return json.loads(raw[start:])
    except Exception:  # noqa: BLE001
        return {}


def _connect(adb: str, serial: str, log) -> bool:
    if ":" in serial:
        msg = _run([adb, "connect", serial], 40).strip()
        if msg:
            log(f"[adb] connect {serial} → {msg.splitlines()[0]}")
    else:
        _run([adb, "reconnect", "offline"], 40)
    return list_devices(adb).get(serial) == "device"


def resolve_device(adb: str, dev: str, vm_index: int | None = None,
                   tries: int = 5, delay: float = 2.0, log=print) -> str | None:
    """返回真正可用的 serial（端口可能被 MuMu 改掉）；救不回来返回 None。"""
    for attempt in range(1, tries + 1):
        state = list_devices(adb).get(dev)
        if state == "device":
            if attempt > 1:
                log(f"[adb] 设备已就绪 {dev}（第 {attempt} 次探测）")
            return dev
        if attempt == 1:
            log(f"[adb] 设备 {dev} 当前状态={state or '不在列表'}")
        _connect(adb, dev, log)
        time.sleep(delay)

    # ---- L2：定向断连重连（禁全局 kill-server，避免轰断 5037 上同机其他模拟器） ----
    log(f"[adb] L2 仍不可用 → 定向 disconnect/reconnect {dev}")
    if ":" in dev:
        _run([adb, "disconnect", dev], 20)
        time.sleep(0.5)
    _run([adb, "reconnect", "offline"], 20)
    time.sleep(1.0)
    _connect(adb, dev, log)
    if list_devices(adb).get(dev) == "device":
        log(f"[adb] L2 定向重连后恢复 {dev}")
        return dev

    # ---- L3：让 MuMuManager 拉起实例 / 纠正端口 ----
    mm = find_mumu_manager()
    if vm_index is not None and mm:
        info = mumu_info(mm, vm_index)
        log(f"[adb] L3 MuMuManager info: {info or '(解析失败)'}")
        host = str(info.get("adb_host_ip") or "127.0.0.1")
        port = info.get("adb_port")
        # 端口变了 → 直接连真实端口
        if port and f"{host}:{port}" != dev:
            real = f"{host}:{port}"
            log(f"[adb] L3 端口不一致 → 改用 {real}（配置里是 {dev}）")
            if _connect(adb, real, log):
                log(f"[adb] ⚠️ 设备 serial 已变为 {real}，请同步更新配置里的 adb_address")
                return real
        # 实例没起来 → 拉起
        started = info.get("is_android_started")
        if started is False or info.get("is_process_started") is False:
            log(f"[adb] L3 实例 {vm_index} 未启动 → control launch")
            log(f"[adb] {_run([mm, 'control', '-v', str(vm_index), 'launch'], 120).strip()[:200]}")
            for _ in range(30):                     # 最多等 90s 开机
                time.sleep(3.0)
                st = mumu_info(mm, vm_index)
                if st.get("is_android_started"):
                    log(f"[adb] L3 实例 {vm_index} 已开机，重连")
                    break
            if _connect(adb, dev, log):
                return dev
    elif vm_index is not None:
        log("[adb] L3 未找到 MuMuManager.exe，跳过实例自愈")

    # ---- L4：最终兜底定向重连（不全局 kill-server，保护并行实例） ----
    log(f"[adb] L4 最终兜底：定向 disconnect/reconnect {dev}")
    if ":" in dev:
        _run([adb, "disconnect", dev], 20)
        time.sleep(0.5)
    _run([adb, "reconnect", "offline"], 20)
    time.sleep(1.0)
    for _ in range(6):
        if _connect(adb, dev, log):
            log(f"[adb] L4 恢复 {dev}")
            return dev
        time.sleep(3.0)

    log(f"[adb] ✗ 无法连接 {dev}；现存设备={list_devices(adb)}")
    return None


def ensure_device(adb: str, dev: str, vm_index: int | None = None,
                  tries: int = 5, delay: float = 2.0, log=print) -> bool:
    """兼容旧调用：只关心通不通。"""
    return resolve_device(adb, dev, vm_index=vm_index, tries=tries,
                          delay=delay, log=log) is not None
