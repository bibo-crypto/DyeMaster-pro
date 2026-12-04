import json
from pathlib import Path

import pytest

from app.update_transaction import (
    JOURNAL_NAME,
    create_verified_backup,
    journal_path,
    read_journal,
    restore_verified_backup,
    tree_manifest,
    verify_backup,
    write_journal,
)


def test_journal_write_is_readable_and_replaces_atomically(tmp_path):
    root = tmp_path / "updates"
    write_journal(root, stage="prepared", install_dir="C:/App")
    assert journal_path(root).name == JOURNAL_NAME
    assert read_journal(root)["stage"] == "prepared"
    write_journal(root, stage="backup_verified")
    assert read_journal(root)["stage"] == "backup_verified"
    assert not list(root.glob(".*.tmp"))


def test_corrupt_journal_is_ignored(tmp_path):
    root = tmp_path / "updates"
    root.mkdir()
    (root / JOURNAL_NAME).write_text("{not json", encoding="utf-8")
    assert read_journal(root) is None


def test_backup_and_restore_preserve_user_data_and_verify_result(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    (install / "DyeMasterPro.exe").write_bytes(b"old")
    (install / "config.json").write_text("old", encoding="utf-8")
    (install / "data").mkdir()
    (install / "data" / "dyemasterpro.db").write_bytes(b"live-db")
    backup = tmp_path / "backup"

    manifest = create_verified_backup(install, backup)
    assert manifest == tree_manifest(backup)
    assert verify_backup(backup)
    assert not (backup / "data").exists()

    (install / "DyeMasterPro.exe").write_bytes(b"new")
    (install / "config.json").write_text("new", encoding="utf-8")
    restore_verified_backup(backup, install)
    assert (install / "DyeMasterPro.exe").read_bytes() == b"old"
    assert (install / "config.json").read_text(encoding="utf-8") == "old"
    assert (install / "data" / "dyemasterpro.db").read_bytes() == b"live-db"


def test_corrupt_backup_is_not_restored(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    (install / "app.exe").write_bytes(b"app")
    backup = tmp_path / "backup"
    create_verified_backup(install, backup)
    (backup / "app.exe").write_bytes(b"tampered")
    assert not verify_backup(backup)
    with pytest.raises(RuntimeError, match="corrupt"):
        restore_verified_backup(backup, install)
