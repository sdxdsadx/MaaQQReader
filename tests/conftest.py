"""全局 pytest 隔离与文件系统写入金丝雀。

防止单元测试向真实 ``runtime/`` 或 ``configs/runtime/`` 写入诊断截图或日志。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, Tuple

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CANARY_DIRS = (_REPO_ROOT / "runtime", _REPO_ROOT / "configs" / "runtime")


def _snapshot_tree(root: Path) -> Dict[str, Tuple[int, int]]:
    snap: Dict[str, Tuple[int, int]] = {}
    if not root.exists():
        return snap
    for dirpath, _, filenames in os.walk(root):
        for fn in filenames:
            fp = Path(dirpath) / fn
            try:
                st = fp.stat()
            except OSError:
                continue
            snap[fp.relative_to(_REPO_ROOT).as_posix()] = (st.st_size, st.st_mtime_ns)
    return snap


@pytest.fixture(autouse=True, scope="session")
def _runtime_write_canary():
    """会话前后对比真实运行目录；若测试泄漏任何写入立即判失败。"""
    before_all: Dict[str, Tuple[int, int]] = {}
    for d in _CANARY_DIRS:
        before_all.update(_snapshot_tree(d))
    yield
    after_all: Dict[str, Tuple[int, int]] = {}
    for d in _CANARY_DIRS:
        after_all.update(_snapshot_tree(d))
    added = sorted(set(after_all) - set(before_all))
    changed = sorted(
        k for k in (set(after_all) & set(before_all)) if after_all[k] != before_all[k]
    )
    if added or changed:
        pytest.fail(
            f"测试泄漏写入真实运行目录！新增={added[:10]} (共{len(added)})，"
            f"修改={changed[:10]} (共{len(changed)})"
        )


@pytest.fixture(autouse=True)
def _isolate_prod_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """默认把全部硬编码日志/诊断/台账与双读回退目录重定向至 tmp_path。"""
    import importlib

    import qqreader.reward.nav as nav_mod

    monkeypatch.setattr(nav_mod, "DEFAULT_NAV_DIAG_DIR", tmp_path / "nav_diag")

    def _mods(pkg_name: str, bare_name: str):
        found = []
        for name in (pkg_name, bare_name):
            mod = sys.modules.get(name)
            if mod is None and name == pkg_name:
                try:
                    mod = importlib.import_module(name)
                except Exception:
                    mod = None
            if mod is not None and mod not in found:
                found.append(mod)
        return found

    for mod in _mods("scripts.auto_read_30min", "auto_read_30min"):
        if hasattr(mod, "LOG"):
            monkeypatch.setattr(mod, "LOG", tmp_path / "auto_read.log")

    adflow = tmp_path / "adflow"
    for mod in _mods("scripts.mvp_ad_flow", "mvp_ad_flow"):
        monkeypatch.setattr(mod, "LOG_DIR", adflow)
        monkeypatch.setattr(mod, "CREATIVE_SKIP_DIR", tmp_path / "records")
        if hasattr(mod, "RESTART_LEDGER"):
            monkeypatch.setattr(mod, "RESTART_LEDGER", adflow / "bounded_restart_ledger.jsonl")
        if hasattr(mod, "CLOSE_LADDER_LEDGER"):
            monkeypatch.setattr(mod, "CLOSE_LADDER_LEDGER", adflow / "close_ladder_ledger.jsonl")

    daily = tmp_path / "daily"
    for mod in _mods("scripts.mvp_daily", "mvp_daily"):
        monkeypatch.setattr(mod, "LOG_DIR", daily)
        monkeypatch.setattr(mod, "LOG_FILE", daily / "mvp_daily.txt")

    fallback_records = tmp_path / "fallback_records"
    for mod in _mods("scripts.run_task", "run_task"):
        if hasattr(mod, "_FALLBACK_RECORD_DIR"):
            monkeypatch.setattr(mod, "_FALLBACK_RECORD_DIR", fallback_records)

    for mod in _mods("scripts.run_weekly_burst", "run_weekly_burst"):
        if hasattr(mod, "FALLBACK_RECORD_DIR"):
            monkeypatch.setattr(mod, "FALLBACK_RECORD_DIR", fallback_records)
