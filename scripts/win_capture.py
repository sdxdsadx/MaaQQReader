"""Windows 侧截取 MuMu 模拟器画面（绕过 QQ 阅读正文页的 FLAG_SECURE）。

## 为什么需要这个模块

QQ 阅读的正文页（``ReaderPageActivity``）启用了 ``FLAG_SECURE``。实测证据：

* ``adb exec-out screencap -p`` 在正文页恒返回 **0 字节**（rc=0）；
* ``adb shell screencap`` 写到 ``/sdcard``、``/data/local/tmp`` 同样是 0 字节文件；
* ``adb logcat`` 里对应 ``W SurfaceFlinger: FB is protected: PERMISSION_DENIED``；
* 同一时刻对桌面（``MainFlutterActivity`` / Launcher）截图却是 1.1–1.5 MB 正常 PNG；
* ``screenrecord`` 能录出合法 mp4，说明 SurfaceFlinger 抓帧通道本身没坏。

结论：**不是模拟器坏了，是 QQ 阅读自己在正文页拒绝被截图**。

但 ``FLAG_SECURE`` 只拦 Android 内部的截图通道，**不拦模拟器把画面渲染到
Windows 窗口**。所以正文页上要「看一眼屏幕」时，走 Windows 侧按窗口标题
抓客户端区域像素即可。2026-10-25 实测：抓到的正文页画面清晰可读。

## 前提

模拟器窗口必须**可见且不被其它窗口遮挡**（本模块用屏幕区域抓取，``PrintWindow``
对 D3D 渲染的 MuMu 窗口返回全黑，实测不可用）。若控制台窗口压在模拟器上，
请先用 ``place_windows`` 之类的方式把两者错开。

## 坐标换算（实测）

900×1600 的设备对应客户端区 900×1670：

    device_x = image_x * device_w / image_w    # x 方向 1:1
    device_y = image_y * device_h / image_h    # 1600/1670 ≈ 0.958
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

EMULATOR_TITLES = ("qq阅读", "QQ阅读")

_u = ctypes.windll.user32
_u.SetProcessDPIAware()
_EP = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _configure_user32(user32) -> None:
    """显式声明指针宽度，避免64位HWND被ctypes默认按32位整数转换。"""
    signatures = {
        "IsWindowVisible": ([wt.HWND], wt.BOOL),
        "GetWindowTextLengthW": ([wt.HWND], ctypes.c_int),
        "GetWindowTextW": ([wt.HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
        "EnumWindows": ([_EP, wt.LPARAM], wt.BOOL),
        "GetClientRect": ([wt.HWND, ctypes.POINTER(wt.RECT)], wt.BOOL),
        "ClientToScreen": ([wt.HWND, ctypes.POINTER(wt.POINT)], wt.BOOL),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(user32, name)
        function.argtypes = arguments
        function.restype = result


_configure_user32(_u)


def list_windows() -> list[tuple[int, str]]:
    """列出所有可见顶层窗口的 (hwnd, 标题)。"""
    out: list[tuple[int, str]] = []

    def _cb(hwnd, _lparam):
        if not _u.IsWindowVisible(hwnd):
            return True
        n = _u.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _u.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if title:
            out.append((hwnd, title))
        return True

    _u.EnumWindows(_EP(_cb), 0)
    return out


def find_emulator(titles: tuple[str, ...] = EMULATOR_TITLES) -> int | None:
    """按标题找模拟器窗口句柄；找不到返回 None。"""
    for hwnd, title in list_windows():
        if title in titles:
            return hwnd
    return None


def client_rect(hwnd: int) -> tuple[int, int, int, int]:
    """客户端区在屏幕坐标系里的 (left, top, width, height)。"""
    r = wt.RECT()
    _u.GetClientRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    pt = wt.POINT(0, 0)
    _u.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, w, h


def grab_emulator(titles: tuple[str, ...] = EMULATOR_TITLES) -> Image.Image | None:
    """抓取模拟器客户端区域的当前画面；窗口不在时返回 None。"""
    hwnd = find_emulator(titles)
    if hwnd is None:
        return None
    left, top, w, h = client_rect(hwnd)
    if w <= 0 or h <= 0:
        return None
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=(left, top, left + w, top + h), all_screens=True).convert("RGB")


def content_change_ratio(
    before: Image.Image,
    after: Image.Image,
    top_frac: float = 0.15,
    bottom_frac: float = 0.80,
    noise: int = 12,
) -> float:
    """两张同尺寸画面的「正文区」变化像素比例。

    默认只看纵向 15%–80% 的那一段，避开顶部状态栏/章节名与底部工具栏/自动
    阅读浮条——它们本身不随翻页变化，纳入统计会稀释信号。
    """
    if before.size != after.size:
        return 1.0
    w, h = before.size
    box = (0, int(h * top_frac), w, int(h * bottom_frac))
    a = before.crop(box)
    b = after.crop(box)
    from PIL import ImageChops
    diff = ImageChops.difference(a, b).convert("L")
    hist = diff.histogram()
    total = a.width * a.height or 1
    changed = sum(hist[noise:])
    return changed / total


def is_mostly_black(img: Image.Image, threshold: int = 45, step: int = 7) -> bool:
    """画面是否基本全黑（用于识别「渲染没出来 / 抓错了窗口」）。"""
    px = img.load()
    w, h = img.size
    total = 0
    nonblack = 0
    for y in range(0, h, step):
        for x in range(0, w, step):
            total += 1
            r, g, b = px[x, y]
            if r + g + b > threshold:
                nonblack += 1
    return total > 0 and (nonblack / total) < 0.02
