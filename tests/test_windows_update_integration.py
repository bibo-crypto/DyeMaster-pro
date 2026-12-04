import os
from pathlib import Path
import shutil
import subprocess

import pytest

from app.update_transaction import create_verified_backup, verify_backup, write_journal, read_journal
from app.updater import _write_journal_script, _write_recovery_bat, _write_verify_script

pytestmark = pytest.mark.windows


def _run_recovery(tmp_path, *, corrupt_backup=False, remove_backup=False):
    install = tmp_path / "DyeMaster Pro Install"
    updates = tmp_path / "DyeMaster Pro Updates"
    install.mkdir(parents=True)
    updates.mkdir(parents=True)
    exe = install / "DyeMasterPro.exe"
    exe.write_bytes(b"new-installation")
    (install / "runtime.dll").write_bytes(b"new-runtime")
    (install / "Runtime Files" / "SubFolder").mkdir(parents=True)
    (install / "Runtime Files" / "SubFolder" / "MixedCase.DLL").write_bytes(b"new-nested-runtime")
    (install / "data").mkdir()
    database = install / "data" / "dyemasterpro.db"
    database.write_bytes(b"live-database")
    healthy = install / "healthy.cmd"
    healthy.write_text("@echo off\r\nexit /b 0\r\n", encoding="ascii", newline="")

    original = tmp_path / "DyeMaster Pro Original"
    original.mkdir()
    (original / "DyeMasterPro.exe").write_bytes(b"old-installation")
    (original / "runtime.dll").write_bytes(b"old-runtime")
    (original / "Runtime Files" / "SubFolder").mkdir(parents=True)
    (original / "Runtime Files" / "SubFolder" / "MixedCase.DLL").write_bytes(b"old-nested-runtime")
    (original / "healthy.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="ascii", newline="")
    backup = updates / "backup"
    create_verified_backup(original, backup)
    assert verify_backup(backup)
    if corrupt_backup:
        (backup / "DyeMasterPro.exe").write_bytes(b"corrupt-backup")
    if remove_backup:
        shutil.rmtree(backup)

    journal = updates / "_update_transaction.json"
    journal_script = updates / "_update_journal.ps1"
    verify_script = updates / "_verify_update_tree.ps1"
    recovery = updates / "recovery helper.bat"
    _write_journal_script(str(journal_script), str(journal))
    _write_verify_script(str(verify_script))
    _write_recovery_bat(str(recovery), str(install), str(backup), str(journal_script), str(verify_script), "healthy.cmd")
    write_journal(updates, stage="replacement_started", recovery_bat=str(recovery), success_marker=str(updates / "marker"))

    completed = subprocess.run(
        ["cmd.exe", "/C", str(recovery)],
        cwd=str(install),
        capture_output=True,
        text=True,
        timeout=60,
    )
    return completed, install, database, journal


@pytest.mark.skipif(os.name != "nt", reason="requires Windows cmd.exe and robocopy")
def test_actual_recovery_helper_restores_with_spaces_and_preserves_database(tmp_path):
    completed, install, database, journal = _run_recovery(tmp_path)
    assert completed.returncode == 0
    assert (install / "DyeMasterPro.exe").read_bytes() == b"old-installation"
    assert (install / "runtime.dll").read_bytes() == b"old-runtime"
    assert (install / "Runtime Files" / "SubFolder" / "MixedCase.DLL").read_bytes() == b"old-nested-runtime"
    assert database.read_bytes() == b"live-database"
    state = read_journal(tmp_path / "DyeMaster Pro Updates")
    assert state["stage"] == "rolled_back", (
        f"recovery helper output: {completed.stdout!r}; "
        f"error output: {completed.stderr!r}; journal: {state!r}"
    )


@pytest.mark.skipif(os.name != "nt", reason="requires Windows cmd.exe and robocopy")
def test_actual_recovery_helper_rejects_corrupt_or_missing_backup_without_starting_app(tmp_path):
    completed, install, _, journal = _run_recovery(tmp_path, corrupt_backup=True)
    assert completed.returncode == 0
    assert read_journal(tmp_path / "DyeMaster Pro Updates")["stage"] == "recovery_failed"
    assert (install / "DyeMasterPro.exe").read_bytes() != b"old-installation"

    completed, _, _, _ = _run_recovery(tmp_path / "missing", remove_backup=True)
    assert completed.returncode == 0
    assert read_journal(tmp_path / "missing" / "DyeMaster Pro Updates")["stage"] == "recovery_failed"


@pytest.mark.skipif(os.name != "nt", reason="requires Windows file locking semantics")
def test_windows_locked_executable_is_retried_by_real_backup_command(tmp_path):
    install = tmp_path / "Locked DyeMaster Install"
    install.mkdir()
    locked = install / "DyeMasterPro.exe"
    locked.write_bytes(b"locked-old")
    with locked.open("rb") as handle:
        backup = tmp_path / "Locked DyeMaster Backup"
        create_verified_backup(install, backup)
        assert verify_backup(backup)
        assert handle.read() == b"locked-old"

def test_generated_windows_manifest_verifier_normalizes_paths_and_reads_json_properties(tmp_path):
    script = tmp_path / "verify.ps1"
    _write_verify_script(str(script))
    content = script.read_text(encoding="utf-8")
    assert ".Replace('/',[char]92).ToLowerInvariant()" in content
    assert "$expectedProperties = @($expected.PSObject.Properties)" in content
    assert "$expectedHash = [string]$property.Value" in content
    assert "$expected.$key" not in content
