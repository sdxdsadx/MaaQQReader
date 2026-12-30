"""按真实奖励卡完成外部应用打开任务，只验收对应行。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..maa.adb import run_adb
from ..reward.nav import goto_reward_page
from .reading_reward import RewardCaptchaBlocked, checked_reward_boxes

# 2026-11-08 用户要求：外部应用只保留大众点评一个，不再打开百度地图。
# 旧实现把百度地图留在 EXTERNAL_APPS 里、靠 EXTERNAL_APP_SKIPS 跳过，
# 结果记录里仍出现「百度地图:SKIPPED」、代码里也还留着百度专属的
# 开屏广告/加速落地页分支（一旦跳过逻辑失效就会真的拉起百度地图）。现已整体移除。
EXTERNAL_APP_SKIPS: dict[str, str] = {}
EXTERNAL_APPS = (
    ("大众点评", "去大众点评发现好去处", "去大众点评", "com.dianping.v1"),
)
#: 已下线但仍可能在旧记录/旧截图里出现的应用名，仅用于识别 QQ 中转页标题。
RETIRED_APP_NAMES = ("百度地图",)

#: 所有可能需要识别标题的应用名（当前白名单 + 已下线）。
_BRIDGE_APP_NAMES = tuple(app[0] for app in EXTERNAL_APPS) + RETIRED_APP_NAMES


def external_row(boxes, app):
    return next((box for text, box in boxes if app[1] in text), None)


def external_button(boxes, app, *, completed=False):
    row = external_row(boxes, app)
    if row is None:
        return None
    labels = {"明日再来", "已领取", "今日已完成"} if completed else {app[2]}
    return next((box for text, box in boxes if text.strip() in labels
                 and box[0] >= 480 and abs(box[1] - row[1]) <= 55), None)


def bridge_back_button(boxes):
    """QQ内的已知应用中转页；排除状态栏X，只点已识别的页面返回箭头。"""
    names = _BRIDGE_APP_NAMES
    titled = any(40 <= b[1] <= 110 and b[0] >= 150
                 and any(n in t for n in names) for t, b in boxes)
    opener = any("打开" in t and any(n in t for n in names) for t, _ in boxes)
    download_bridge = (titled and any("客户端官方下载中心" in t for t, _ in boxes)
                       and any(t.strip() == "立即打开/下载" for t, _ in boxes))
    opener = opener or download_bridge
    if not (titled and opener):
        return None
    arrow = next((b for t, b in boxes if t.strip() in {"<", "〈", "く", "‹", "返回"}
                  and b[0] < 90 and 40 <= b[1] <= 110), None)
    # The verified download-center header has a graphical back chevron which
    # OCR can omit; never use this fallback on an unidentified page.
    return arrow or ((15, 45, 40, 50) if download_bridge else None)


def login_required(texts):
    text = "".join(texts)
    return ("登录后才能继续操作" in text or "手机验证码登录" in text
            or ("请输入验证码" in text and "重新发送" in text)
            or ("请输入手机号" in text and "获取验证码" in text))


def external_overlay_close(boxes, app, png):
    """Only dismiss verified upgrade / launch-ad overlays; never their offers."""
    text = "".join(t for t, _ in boxes)
    # 2026-11-08: 百度地图已从白名单整体移除（用户要求只打开大众点评）。
    # 其专属的开屏广告/加速落地页分支已删除，不再有任何代码路径会命中。
    if app[0] == "大众点评" and "APP重要升级提醒" in text and "立即升级" in text:
        return next(((b[0] + b[2] // 2, b[1] + b[3] // 2)
                     for t, b in boxes if t.strip().lower() in {"x", "×"}
                     and 480 < b[0] < 620 and 350 < b[1] < 520), None)
    return None


def external_home_visible(boxes, app):
    text = "".join(t for t, _ in boxes)
    if any(marker in text for marker in ("APP重要升级提醒", "立即升级", "了解详情", "免费获取")):
        return False
    # 2026-11-08: 仅大众点评在白名单内；其余应用不再可能进入本流程。
    if app[0] == "大众点评":
        return all(marker in text for marker in ("美食", "酒店", "我的"))
    return False


def external_error_reload(boxes, app):
    text = "".join(t for t, _ in boxes)
    if app[0] != "大众点评" or "页面加载出错" not in text or "不好意思" not in text:
        return None
    return next(((b[0]+b[2]//2, b[1]+b[3]//2) for t,b in boxes if t.strip() == "重新加载"), None)


def external_header_back(boxes):
    return next(((b[0]+b[2]//2, b[1]+b[3]//2) for t,b in boxes
                 if t.strip() in {"<", "〈", "く", "‹", "返回"}
                 and b[0] < 90 and 40 <= b[1] <= 120), None)


def external_return_point(boxes):
    point = external_header_back(boxes)
    if point is not None:
        return point
    # After the first error-page return, QQ's verified download-center header
    # can have a graphical chevron which OCR omits. Reuse its guarded fallback.
    box = bridge_back_button(boxes)
    if box is None:
        return None
    x, y, width, height = box
    return x + width // 2, y + height // 2


def external_scroll_toward_top(boxes, app):
    row = external_row(boxes, app)
    if row is not None:
        return row[1] < 130
    target = EXTERNAL_APPS.index(app)
    visible = [index for index, item in enumerate(EXTERNAL_APPS)
               if external_row(boxes, item) is not None]
    return bool(visible and min(visible) > target)


def _foreground(machine):
    result = run_adb(str(machine.adb_path), "-s", machine.adb_address,
                     "shell", "dumpsys", "activity", "activities")
    if result is None or result.returncode:
        return ""
    return "\n".join(line for line in result.stdout.splitlines()
                     if "topResumedActivity" in line or "mResumedActivity" in line)


DEFAULT_EXTERNAL_APP_TIMEOUT_SECONDS = 5 * 60


def run_external_apps(client, machine, *, timeout_seconds=DEFAULT_EXTERNAL_APP_TIMEOUT_SECONDS):
    deadline = time.monotonic() + timeout_seconds
    stamp = time.strftime("%Y%m%d_%H%M%S")
    evidence = Path(machine.screenshot_dir) / "external_apps" / stamp
    evidence.mkdir(parents=True, exist_ok=True)
    results = []

    def read():
        if time.monotonic() >= deadline:
            raise TimeoutError("外部应用任务达到超时")
        return checked_reward_boxes(client)

    def save(name):
        client.screencap().save(evidence / (name + ".png"))

    def await_reward():
        # 返回App后WebView尚在加载时只观察，不点击、不提前判失败。
        for _ in range(10):
            boxes = read()
            if any("今日已获赠币" in text for text, _ in boxes):
                return True
            back = bridge_back_button(boxes)
            if back is not None:
                x, y, w, h = back
                client.click(x + w // 2, y + h // 2)
                print("[external] 已确认应用中转页，点击页面返回箭头后复查", flush=True)
            time.sleep(1)
        for attempt in range(3):
            if goto_reward_page(client, diag_dir=Path(machine.screenshot_dir) / "nav_diag"):
                return True
            # A transient/unknown frame is observed again without blind BACK.
            shot = client.screencap()
            shot.save(evidence / f"reward_navigation_{attempt+1}.png")
            boxes = client.recognize("OCR", {}, shot).text_boxes()
            (evidence / f"reward_navigation_{attempt+1}.json").write_text(
                json.dumps(boxes, ensure_ascii=False, indent=2), encoding="utf-8")
            if login_required([t for t, _ in boxes]):
                return False
            if any(marker in t for t, _ in boxes for marker in
                   ("安全验证", "拖动滑块", "完成拼图", "滑动验证")):
                raise RewardCaptchaBlocked("进入奖励页遇到验证码")
            time.sleep(2)
        return False

    def find(app):
        for _ in range(16):
            boxes = read()
            row = external_row(boxes, app)
            if row is not None and 130 <= row[1] < 1000 and (
                    external_button(boxes, app) or external_button(boxes, app, completed=True)):
                return boxes
            text = "".join(t for t, _ in boxes)
            if "今日已获赠币" not in text:
                return boxes  # 不明页不滑动。
            top = next((b for t,b in boxes if t.strip() == "回到顶部"), None)
            if top is not None and row is None:
                x,y,w,h = top
                client.click(x+w//2,y+h//2)
            elif external_scroll_toward_top(boxes, app):
                client.swipe(360, 400, 360, 950, 500)
            else:
                client.swipe(360, 1080, 360, 550, 500)
            time.sleep(1)
        return read()

    try:
        # 导航重新确认实际奖励页，不能把启动App或返回成功当任务成功。
        initial = read()
        if login_required([t for t, _ in initial]):
            return False, "当前停留在登录/短信验证码页，保留现场等待人工", results
        if machine.package_name + "/" not in _foreground(machine):
            client.start_app(machine.package_name)
        if not await_reward():
            return False, "无法确认奖励页，未点击外部任务", results
        for index, app in enumerate(EXTERNAL_APPS):
            name, _, _, package = app
            if name in EXTERNAL_APP_SKIPS:
                results.append({"app": name, "state": "SKIPPED", "reason": EXTERNAL_APP_SKIPS[name]})
                print(f"[external] {name} 按用户要求暂时跳过", flush=True)
                continue
            boxes = find(app)
            if external_button(boxes, app, completed=True):
                results.append({"app": name, "state": "ALREADY_DONE"})
                save(f"{index}_{name}_done")
                print(f"[external] {name} 同一任务行已完成", flush=True)
                continue
            button = external_button(boxes, app)
            if button is None:
                results.append({"app": name, "state": "ENTRY_NOT_FOUND"})
                save(f"{index}_{name}_missing")
                print(f"[external] {name} 未识别到完整任务行按钮", flush=True)
                continue
            save(f"{index}_{name}_before")
            x, y, w, h = button
            client.click(x + w // 2, y + h // 2)
            opened = False
            for _ in range(8):
                time.sleep(2)
                # 外部页面仅观察；不接受隐私权限、不登录、不点现金/签到。
                shot = client.screencap()
                texts = client.recognize("OCR", {}, shot).all_texts()
                if login_required(texts):
                    results.append({"app": name, "state": "LOGIN_REQUIRED"})
                    save(f"{index}_{name}_login_required")
                    return False, f"{name} 需要登录，保留现场等待人工", results
                if any(marker in t for t in texts for marker in
                       ("安全验证", "拖动滑块", "完成拼图", "滑动验证")):
                    raise RewardCaptchaBlocked(f"{name} 跳转后遇到验证码")
                if package + "/" in _foreground(machine):
                    opened = True
                    break
            save(f"{index}_{name}_landing")
            print(f"[external] {name} 实际应用前台确认={opened}", flush=True)
            if not opened:
                # 未确认跳转就保留现场，不在未知页点击或返回。
                results.append({"app": name, "state": "OPEN_UNCONFIRMED"})
                return False, f"{name} 未确认外部应用启动，保留现场", results
            # A resumed package may still show an upgrade dialog or launch ad.
            # Start the browsing timer only after its actual home is visible.
            stable_since = None
            home_ready = False
            error_returned = False
            for _ in range(45):
                shot = client.screencap()
                boxes = client.recognize("OCR", {}, shot).text_boxes()
                texts = [t for t, _ in boxes]
                (evidence / "latest_app_ocr.json").write_text(
                    json.dumps(boxes, ensure_ascii=False, indent=2), encoding="utf-8")
                if login_required(texts):
                    results.append({"app": name, "state": "LOGIN_REQUIRED"})
                    return False, f"{name} 需要登录，保留现场等待人工", results
                if any(marker in t for t in texts for marker in
                       ("安全验证", "拖动滑块", "完成拼图", "滑动验证")):
                    raise RewardCaptchaBlocked(f"{name} 浏览时遇到验证码")
                close = external_overlay_close(boxes, app, shot.data)
                load_error = external_error_reload(boxes, app)
                if close is not None:
                    client.click(*close)
                    stable_since = None
                    print(f"[external] {name} 关闭已确认的升级提示/开屏广告，重新观察", flush=True)
                elif load_error is not None:
                    # 2026-10-30 user rule: opening Dianping's error page and
                    # returning twice completes this task; no reward is required.
                    for back_index in range(2):
                        boxes = read()
                        back = external_return_point(boxes)
                        if back is None:
                            break
                        save(f"{index}_{name}_error_back_{back_index+1}_before")
                        client.click(*back)
                        time.sleep(2)
                        save(f"{index}_{name}_error_back_{back_index+1}_after")
                    else:
                        error_returned = True
                    if error_returned:
                        print(f"[external] {name} 报错页左上角两次返回完成，按用户规则验收", flush=True)
                        break
                elif package + "/" in _foreground(machine) and external_home_visible(boxes, app):
                    if stable_since is None:
                        stable_since = time.monotonic()
                    if time.monotonic() - stable_since >= 20:
                        home_ready = True
                        break
                else:
                    stable_since = None
                if time.monotonic() >= deadline:
                    break
                time.sleep(2)
            if error_returned:
                results.append({"app": name, "state": "OPENED_ERROR_RETURNED",
                                "completion_rule": "用户指定：打开报错页后左上角两次返回",
                                "reward_confirmed": False})
                client.start_app(machine.package_name)
                if not await_reward():
                    return False, f"{name} 已完成两次返回，但未确认下一项起点", results
                continue
            if not home_ready:
                load_error = external_error_reload(boxes, app) is not None
                results.append({"app": name, "state": "LOAD_ERROR" if load_error else "HOME_UNCONFIRMED"})
                save(f"{index}_{name}_home_unconfirmed")
                if load_error:
                    print(f"[external] {name} 活动页重载后仍失败，保留失败证据，继续下一项", flush=True)
                    client.start_app(machine.package_name)
                    if await_reward():
                        continue
                return False, f"{name} 未确认实际首页停留，保留现场", results
            save(f"{index}_{name}_settled")
            client.start_app(machine.package_name)
            time.sleep(3)
            if not await_reward():
                results.append({"app": name, "state": "RETURN_UNCONFIRMED"})
                return False, f"{name} 返回后未确认奖励页", results
            done = False
            for check in range(5):
                boxes = find(app)
                if external_button(boxes, app, completed=True) is not None:
                    done = True
                    break
                if check == 1 and any("今日已获赠币" in t for t, _ in boxes):
                    # The preserved WebView can retain the pre-open task status.
                    # Reenter only from a positively identified reward page.
                    client.click_key(4)
                    time.sleep(1)
                    if not goto_reward_page(client, diag_dir=Path(machine.screenshot_dir) / "nav_diag"):
                        break
                    print(f"[external] {name} 重新进入奖励页，刷新同一任务行", flush=True)
                time.sleep(2)
            state = "SUCCEEDED" if done else "OPENED_REWARD_UNCONFIRMED"
            results.append({"app": name, "state": state})
            save(f"{index}_{name}_after")
            print(f"[external] {name} 同一任务行完成确认={done}", flush=True)
        ok = all(r["state"] in {"ALREADY_DONE", "SUCCEEDED", "OPENED_ERROR_RETURNED", "SKIPPED"} for r in results)
        return ok, "；".join(r["app"] + ":" + r["state"] for r in results), results
    finally:
        (evidence / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
