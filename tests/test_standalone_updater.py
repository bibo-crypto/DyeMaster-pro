"""Regression tests for the standalone DyeMasterUpdater.exe protocol."""
from __future__ import annotations
import argparse
import json
import os
import zipfile
from pathlib import Path

import updater_main as um


def package(root: Path, exe: bytes, version: str = "1.0.5") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "DyeMasterPro.exe").write_bytes(exe)
    (root / "DyeMasterUpdater.exe").write_bytes(b"updater")
    (root / "python312.dll").write_bytes(b"python-runtime")
    (root / "base_library.zip").write_bytes(b"stdlib")
    (root / "version.txt").write_text(version + "\n", encoding="ascii")
    return root


def archive(source: Path, destination: Path) -> Path:
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(source).as_posix())
    return destination


def args_for(tmp_path: Path, install: Path, update: Path, **extra):
    values = dict(
        zip=str(update), install_dir=str(install), backup_dir=str(tmp_path / "backup"),
        version="1.0.5", parent_pid=0, log=str(tmp_path / "updater.log"),
        started_marker=str(tmp_path / "started.ok"), lock_file=str(tmp_path / "update.lock"),
    )
    values.update(extra)
    return argparse.Namespace(**values)


def test_standalone_updater_updates_root_layout_and_keeps_user_data(tmp_path, monkeypatch):
    install = package(tmp_path / "install", b"old")
    (install / "settings").mkdir()
    (install / "settings" / "prefs.json").write_text("keep", encoding="utf-8")
    (install / "dye.sqlite3").write_bytes(b"database")
    new = archive(package(tmp_path / "new", b"new"), tmp_path / "update.zip")
    lock_owner = {}

    def launch_and_check(*args):
        lock_owner.update(json.loads((tmp_path / "update.lock").read_text(encoding="utf-8")))
        return True

    monkeypatch.setattr(um, "launch_and_check", launch_and_check)
    assert um.run(args_for(tmp_path, install, new)) == 0
    assert lock_owner == {"pid": os.getpid(), "install_dir": os.path.normcase(os.path.realpath(str(install)))}
    assert (install / "DyeMasterPro.exe").read_bytes() == b"new"
    assert (install / "settings" / "prefs.json").read_text(encoding="utf-8") == "keep"
    assert (install / "dye.sqlite3").read_bytes() == b"database"
    assert (install / "version.txt").read_text(encoding="ascii").strip() == "1.0.5"
    assert not (tmp_path / "update.lock").exists()
    assert not new.exists()


def test_standalone_updater_rolls_back_after_failed_health_check(tmp_path, monkeypatch):
    install = package(tmp_path / "install", b"old")
    new = archive(package(tmp_path / "new", b"broken"), tmp_path / "update.zip")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    results = iter([False, True])
    monkeypatch.setattr(um, "launch_and_check", lambda *args: next(results))
    assert um.run(args_for(tmp_path, install, new)) == 1
    assert (install / "DyeMasterPro.exe").read_bytes() == b"old"
    assert (tmp_path / "local" / "DyeMasterPro" / "update_failed.txt").is_file()
    assert not (tmp_path / "update.lock").exists()


def test_standalone_updater_removes_external_python_variables(tmp_path, monkeypatch):
    captured = {}

    class Process:
        pid = 1
        returncode = 0
        def poll(self): return 0

    def fake_popen(args, **kwargs):
        captured.update(kwargs["env"])
        return Process()

    monkeypatch.setenv("PYTHONHOME", "C:/wrong")
    monkeypatch.setenv("PYTHONPATH", "C:/wrong-path")
    monkeypatch.setattr(um.subprocess, "Popen", fake_popen)
    assert not um.launch_and_check(tmp_path / "DyeMasterPro.exe", tmp_path, tmp_path / "ok", um.logging.getLogger("test"))
    assert "PYTHONHOME" not in captured and "PYTHONPATH" not in captured
    assert captured["PYTHONNOUSERSITE"] == "1"
