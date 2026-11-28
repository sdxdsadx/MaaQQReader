"""Regression tests for 2026-11-28 organization, portability, setup_env, prompts, and release packaging."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def test_core_scripts_have_no_hardcoded_machine_root():
    for rel in ("scripts/mvp_ad_flow.py", "scripts/mvp_daily.py", "scripts/run_maa_ad.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert r'E:\MaaQQReader' not in text, f"{rel} still hardcodes E:\\MaaQQReader"
        assert r'G:\project_X' not in text, f"{rel} still hardcodes G:\\project_X"


def test_find_legacy_runner_prefers_portable_script(tmp_path: Path):
    import scripts.run_task as run_task

    portable = tmp_path / "scripts" / "run_maa_ad.py"
    portable.parent.mkdir(parents=True)
    portable.write_text("# portable\n", encoding="utf-8")
    assert run_task._find_legacy_runner(tmp_path) == portable


def test_find_legacy_runner_falls_back_to_backup_dir(tmp_path: Path):
    import scripts.run_task as run_task

    legacy = tmp_path / "_backup_old_project_20260909_200716" / "tools" / "run_maa_ad.py"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# legacy\n", encoding="utf-8")
    assert run_task._find_legacy_runner(tmp_path) == legacy


def test_example_config_loads_with_portable_relative_paths():
    from qqreader.config import load_config

    cfg = load_config(ROOT / "configs" / "qqreader.example.json")
    assert cfg.machine.emulator_vm_index == 0
    assert Path(cfg.machine.maa_runtime_dir).resolve() == (ROOT / "dev").resolve()
    assert Path(cfg.machine.record_dir).resolve() == (ROOT / "runtime" / "records").resolve()


def test_setup_env_init_config_respects_existing_and_generates_valid_json(tmp_path: Path):
    import scripts.setup_env as setup_env
    from qqreader.config import load_config
    from qqreader.maa.emulator import Detection, Installation, KIND_MUMU

    (tmp_path / "configs").mkdir()
    example_src = (ROOT / "configs" / "qqreader.example.json").read_text(encoding="utf-8")
    (tmp_path / "configs" / "qqreader.example.json").write_text(example_src, encoding="utf-8")

    fake_detection = Detection(
        adb_path=r"D:\Emulators\MuMu\adb.exe",
        address="127.0.0.1:16416",
        kind=KIND_MUMU,
        source="test",
        installation=Installation(
            kind=KIND_MUMU,
            root=Path(r"D:\Emulators\MuMu"),
            adb_path=Path(r"D:\Emulators\MuMu\adb.exe"),
            manager_path=Path(r"D:\Emulators\MuMu\MuMuManager.exe"),
        ),
    )

    with mock.patch("qqreader.maa.emulator.detect_device", return_value=fake_detection):
        out = setup_env.init_local_config(tmp_path, vm_index=1)
        assert out == tmp_path / "configs" / "qqreader.local.json"
        parsed = json.loads(out.read_text(encoding="utf-8"))
        assert parsed["machine"]["adb_address"] == "127.0.0.1:16416"
        assert parsed["machine"]["emulator_vm_index"] == 1
        loaded = load_config(out)
        assert loaded.machine.adb_address == "127.0.0.1:16416"

        # Without --force, existing local config is preserved untouched.
        out.write_text('{"sentinel": true}\n', encoding="utf-8")
        setup_env.init_local_config(tmp_path, vm_index=2, force=False)
        assert json.loads(out.read_text(encoding="utf-8")) == {"sentinel": True}


def test_quickstart_prompts_and_skill_exist_and_reference_real_entries():
    required_files = [
        "PROMPTS.md",
        "prompts/01-install-and-configure.md",
        "prompts/02-first-run-and-books.md",
        "prompts/03-daily-schedule.md",
        "prompts/04-troubleshoot.md",
        "prompts/05-extend-and-debug.md",
        ".claude/skills/qqreader-quickstart/SKILL.md",
    ]
    for rel in required_files:
        path = ROOT / rel
        assert path.is_file(), f"Missing quickstart prompt asset: {rel}"
        content = path.read_text(encoding="utf-8")
        assert len(content.strip()) > 100

    prompts_index = (ROOT / "PROMPTS.md").read_text(encoding="utf-8")
    for ref in ("scripts/setup_env.py", "scripts/run_task.py", "scripts/daily_all.py", "启动QQReaderGUI.cmd"):
        assert ref in prompts_index
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "PROMPTS.md" in readme


def test_package_release_excludes_personal_files_and_includes_prompts():
    import scripts.package_release as pkg

    files = pkg.collect_release_files(ROOT, version="2026.11.28-test", include_runtime=False)
    for expected in (
        "README.md",
        "PROMPTS.md",
        "prompts/01-install-and-configure.md",
        ".claude/skills/qqreader-quickstart/SKILL.md",
        "scripts/setup_env.py",
        "scripts/run_maa_ad.py",
        "scripts/mvp_ad_flow.py",
        "qqreader/runtime/device.py",
        "qqreader/runtime/context.py",
        "configs/qqreader.example.json",
        "启动QQReaderGUI.cmd",
        "调试QQReader.cmd",
        "使用说明.txt",
        "MANIFEST.sha256.json",
    ):
        assert expected in files, f"Missing expected release member: {expected}"

    for member in files:
        assert "qqreader.local.json" not in member
        assert ".bak" not in member
        assert not member.startswith("runtime/")
        assert not member.startswith("_agent/")
        assert not member.startswith(".venv/")
