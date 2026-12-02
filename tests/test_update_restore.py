from app.update_restore import restore_pending_database


def test_pending_restore_marker_is_kept_after_failure_and_removed_after_success(monkeypatch, tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "before-update.db"
    backup.write_bytes(b"sqlite")
    marker = backup_dir / "pending_update_restore.txt"
    marker.write_text(str(backup), encoding="utf-8")
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backup_dir))

    class FailingDatabase:
        def restore_database(self, path):
            raise RuntimeError("temporary failure")

    monkeypatch.setattr("app.database.DatabaseManager", FailingDatabase)
    assert restore_pending_database() is False
    assert marker.exists()

    class SuccessfulDatabase:
        def restore_database(self, path):
            assert path == str(backup)

    monkeypatch.setattr("app.database.DatabaseManager", SuccessfulDatabase)
    assert restore_pending_database() is True
    assert not marker.exists()


def test_pending_restore_marker_rejects_path_outside_backup_directory(monkeypatch, tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    outside = tmp_path / "outside.db"
    outside.write_bytes(b"sqlite")
    marker = backup_dir / "pending_update_restore.txt"
    marker.write_text(str(outside), encoding="utf-8")
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backup_dir))

    called = []

    class Database:
        def restore_database(self, path):
            called.append(path)

    monkeypatch.setattr("app.database.DatabaseManager", Database)
    assert restore_pending_database() is False
    assert marker.exists()
    assert called == []
