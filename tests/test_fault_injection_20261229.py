"""L5 故障注入与混沌测试（无模拟器、全确定性桩）。"""

from __future__ import annotations

from pathlib import Path

from qqreader.gui import device as gui_device
from qqreader.maa import factory as maa_factory
from qqreader.maa.adb import ensure_capture_ready
from qqreader.maa.client import MaaClientError
from qqreader.maa.ctypes_client import CtypesMaaClient
from qqreader.page.observation import PageObservation
from qqreader.page.states import Orientation
from tests.helpers import SimulatedDevice, make_context, make_recognizer, reward_observation
from tests.test_qqr31_live_ad import _adapter
import scripts.adb_guard as adb_guard
import scripts.auto_read_30min as arm
import scripts.mvp_ad_flow as maf
import scripts.run_weekly_burst as rwb


def test_fault_maa_4000_calls_ensure_capture_ready_only_once(monkeypatch) -> None:
    calls = []
    client = CtypesMaaClient.__new__(CtypesMaaClient)
    client._config = type(
        "C",
        (),
        {
            "controller": "adb",
            "adb_path": "adb.exe",
            "adb_address": "127.0.0.1:16512",
            "package_name": "com.qq.reader",
        },
    )()
    client._connected = True
    client._controller = type("P", (), {"value": 1})()
    client._tasker = type("P", (), {"value": 1})()
    client._lib = type(
        "L",
        (),
        {
            "MaaControllerPostScreencap": lambda *a: 1,
            "MaaControllerWait": lambda *a: 4000,
        },
    )()
    monkeypatch.setattr(
        "qqreader.maa.adb.ensure_capture_ready",
        lambda *a, **kw: calls.append(a) or (False, "FLAG_SECURE"),
    )
    monkeypatch.setattr("qqreader.maa.ctypes_client.time.sleep", lambda _s: None)
    try:
        client.screencap()
    except MaaClientError as exc:
        assert "4000" in str(exc)
    else:
        raise AssertionError("Expected MaaClientError on 4000")
    assert len(calls) == 1, f"ensure_capture_ready should run only on attempt 0, ran {len(calls)}"


def test_fault_flag_secure_unwinds_protected_activity_with_back(monkeypatch) -> None:
    cmds = []
    focus_seq = iter([
        "mCurrentFocus=com.qq.reader/.ReaderPageActivity",
        "mCurrentFocus=com.qq.reader/.MainFlutterActivity",
    ])

    def fake_run(adb, *args, timeout=15.0):
        cmds.append(args)

        class R:
            returncode = 0
            stdout = next(focus_seq, "mCurrentFocus=com.qq.reader/.MainFlutterActivity")
            stderr = ""

        return R()

    monkeypatch.setattr("qqreader.maa.adb.run_adb", fake_run)
    monkeypatch.setattr("qqreader.maa.adb.capture_ready", lambda *a, **kw: len(cmds) >= 2)
    monkeypatch.setattr("qqreader.maa.adb.time.sleep", lambda _s: None)
    ok, _msg = ensure_capture_ready("adb.exe", "127.0.0.1:16512", timeout=5.0)
    assert ok is True
    assert any(c[:4] == ("-s", "127.0.0.1:16512", "shell", "input") for c in cmds)
    assert not any("force-stop" in c for c in cmds)


def test_fault_device_scan_includes_instance_4_and_filters_closed_ports(monkeypatch) -> None:
    assert gui_device.MUMU_SCAN_INSTANCES >= 5
    addrs = gui_device.mumu_default_addresses()
    assert "127.0.0.1:16512" in addrs
    monkeypatch.setattr(gui_device, "_is_port_open", lambda addr, timeout=0.2: addr.endswith(":16512"))
    assert gui_device.mumu_default_addresses(only_open=True) == ["127.0.0.1:16512"]


def test_fault_weekly_burst_launch_uses_nonblocking_launch_instance(monkeypatch, tmp_path: Path) -> None:
    from qqreader.maa.emulator import KIND_MUMU

    called = []
    monkeypatch.setattr(
        "qqreader.maa.emulator.launch_instance",
        lambda install, idx: called.append((install.kind, install.manager_path, idx)) or True,
    )
    monkeypatch.setattr(rwb, "ensure_maa_ready", lambda *a, **kw: (True, "ok"))
    mgr = tmp_path / "MuMuManager.exe"
    cfg = type(
        "Cfg",
        (),
        {
            "machine": type(
                "M",
                (),
                {
                    "emulator_path": str(mgr),
                    "emulator_vm_index": 4,
                    "adb_path": "adb.exe",
                    "adb_address": "127.0.0.1:16512",
                    "package_name": "com.qq.reader",
                },
            )()
        },
    )()
    rwb.launch_mumu_instance(cfg, lambda _m: None)
    assert called == [(KIND_MUMU, mgr, 4)]


def test_fault_adb_guard_never_calls_global_kill_server(monkeypatch) -> None:
    cmds = []
    monkeypatch.setattr(adb_guard, "_run", lambda cmd, timeout=40: cmds.append(list(cmd)) or "")
    monkeypatch.setattr(adb_guard, "list_devices", lambda _adb: {})
    monkeypatch.setattr(adb_guard, "find_mumu_manager", lambda: None)
    monkeypatch.setattr(adb_guard.time, "sleep", lambda _s: None)
    res = adb_guard.resolve_device(
        "adb.exe", "127.0.0.1:16512", vm_index=4, tries=1, delay=0.0, log=lambda _m: None
    )
    assert res is None
    assert not any("kill-server" in c for c in cmds), f"Global kill-server invoked: {cmds}"
    assert any("disconnect" in c for c in cmds)


def test_fault_status_bar_x_injection_all_fixed_sites() -> None:
    assert maf.find_corner_x([("X", (690, 6, 20, 20))]) is None
    assert maf.find_corner_x([("X", (690, 48, 20, 20))]) == (700, 58)
    xml = '<hierarchy><node bounds="[0,0][720,1280]" clickable="false"><node bounds="[10,6][40,34]" clickable="true" content-desc="back"/></node></hierarchy>'
    assert maf.parse_uia_left_close_nodes(xml) == []
    cands = maf._close_candidates([("关闭", (650, 20, 40, 20))])
    assert all(y > 35 for _, y, _ in cands)
    assert arm.find_text([("X", (50, 6, 20, 20))], "X") is None
    assert arm.find_text([("X", (50, 60, 20, 20))], "X") is not None


def test_fault_experience_ad_does_not_blindly_tap_status_bar_without_skip() -> None:
    device = SimulatedDevice()
    adapter = _adapter(device)
    context = make_context(reward_observation())
    obs = PageObservation(orientation=Orientation.PORTRAIT, ocr_texts=("广告", "去体验15秒"))
    context.update_observation(obs, make_recognizer().evaluate(obs))
    step = adapter.advance(context)
    assert step.actions == ("WAIT",)
    assert ("tap_point", 684, 24) not in device.calls


def test_fault_factory_roi_uses_xywh_height_480() -> None:
    src = Path(maa_factory.__file__).read_text(encoding="utf-8")
    assert '"game_ocr_online_play": (0, 800, 720, 480)' in src
    assert '"game_ocr_online_play": (0, 800, 720, 1280)' not in src
