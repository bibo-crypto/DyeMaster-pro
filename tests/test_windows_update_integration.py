import os
from pathlib import Path

import pytest

from app.update_transaction import (
    create_verified_backup,
    restore_verified_backup,
    verify_backup,
    write_journal,
)

pytestmark = pytest.mark.windows


@pytest.mark.skipif(os.name != "nt", reason="requires Windows file replacement semantics")
def test_windows_replacement_rollback_and_locked_file_with_spaces(tmp_path):
    install = tmp_path / "DyeMaster Pro Install"
    install.mkdir()
    exe = install / "DyeMasterPro.exe"
    exe.write_bytes(b"old-executable")
    (install / "runtime.dll").write_bytes(b"old-runtime")
    (install / "data").mkdir()
    database = install / "data" / "dyemasterpro.db"
    database.write_bytes(b"live-database")
    backup = tmp_path / "DyeMaster Pro Backup"

    with exe.open("rb") as locked:
        create_verified_backup(install, backup)
        assert verify_backup(backup)
        assert locked.read(4) == b"old-"

    exe.write_bytes(b"new-executable")
    (install / "runtime.dll").write_bytes(b"new-runtime")
    restore_verified_backup(backup, install)
    assert exe.read_bytes() == b"old-executable"
    assert (install / "runtime.dll").read_bytes() == b"old-runtime"
    assert database.read_bytes() == b"live-database"


@pytest.mark.skipif(os.name != "nt", reason="requires Windows recovery helper")
def test_windows_interrupted_journal_recovery_request(monkeypatch, tmp_path):
    root = tmp_path / "DyeMaster Pro Updates"
    root.mkdir()
    recovery = root / "recovery.bat"
    recovery.write_text("@echo off\r\n", encoding="ascii")
    marker = root / "success.marker"
    write_journal(root, stage="replacement_started", recovery_bat=str(recovery), success_marker=str(marker))

    calls = []
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(root))
    monkeypatch.setattr("app.updater.subprocess.Popen", lambda args, **kwargs: calls.append(args))
    from app.updater import recover_interrupted_update

    assert recover_interrupted_update() is True
    assert calls and calls[0][0].lower() == "cmd.exe"
