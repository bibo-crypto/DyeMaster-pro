import sqlite3

from app.update_restore import restore_pending_database
from app.update_transaction import write_journal


def _launched_by_helper(monkeypatch, tmp_path):
    """Make this process look like the one started by the update helper."""
    updates = tmp_path / "updates"
    marker = updates / "_update_success_1.marker"
    write_journal(updates, stage="launch_started", success_marker=str(marker))
    monkeypatch.setenv("DYEMASTER_UPDATE_SUCCESS_MARKER", str(marker))


def _intact_database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE colors(id); CREATE TABLE recipes(id); CREATE TABLE users(id);"
                       "INSERT INTO colors VALUES (1);")
    conn.commit()
    conn.close()


def test_pending_restore_marker_is_kept_after_failure_and_removed_after_success(monkeypatch, tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "before-update.db"
    backup.write_bytes(b"sqlite")
    marker = backup_dir / "pending_update_restore.txt"
    marker.write_text(str(backup), encoding="utf-8")
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backup_dir))
    monkeypatch.setattr("app.config.DATABASE_FILE", str(tmp_path / "missing" / "live.db"))
    _launched_by_helper(monkeypatch, tmp_path)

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
    monkeypatch.setattr("app.config.DATABASE_FILE", str(tmp_path / "missing" / "live.db"))
    _launched_by_helper(monkeypatch, tmp_path)

    called = []

    class Database:
        def restore_database(self, path):
            called.append(path)

    monkeypatch.setattr("app.database.DatabaseManager", Database)
    assert restore_pending_database() is False
    assert marker.exists()
    assert called == []


def _marker_with_backup(tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "before-update.db"
    backup.write_bytes(b"older-data")
    marker = backup_dir / "pending_update_restore.txt"
    marker.write_text(str(backup), encoding="utf-8")
    return backup_dir, marker


def test_stale_marker_never_overwrites_database_when_not_started_by_update_helper(monkeypatch, tmp_path):
    backup_dir, marker = _marker_with_backup(tmp_path)
    live = tmp_path / "data" / "live.db"
    live.parent.mkdir()
    live.write_bytes(b"newer-user-data")
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backup_dir))
    monkeypatch.setattr("app.config.DATABASE_FILE", str(live))
    monkeypatch.delenv("DYEMASTER_UPDATE_SUCCESS_MARKER", raising=False)

    called = []

    class Database:
        def restore_database(self, path):
            called.append(path)

    monkeypatch.setattr("app.database.DatabaseManager", Database)
    assert restore_pending_database() is False
    assert called == []
    assert live.read_bytes() == b"newer-user-data"
    assert not marker.exists()


def test_intact_live_database_is_never_replaced_even_after_update(monkeypatch, tmp_path):
    backup_dir, marker = _marker_with_backup(tmp_path)
    live = tmp_path / "data" / "live.db"
    _intact_database(live)
    before = live.read_bytes()
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backup_dir))
    monkeypatch.setattr("app.config.DATABASE_FILE", str(live))
    _launched_by_helper(monkeypatch, tmp_path)

    called = []

    class Database:
        def restore_database(self, path):
            called.append(path)

    monkeypatch.setattr("app.database.DatabaseManager", Database)
    assert restore_pending_database() is False
    assert called == []
    assert live.read_bytes() == before
    assert not marker.exists()


def test_damaged_live_database_is_restored_after_update(monkeypatch, tmp_path):
    backup_dir, marker = _marker_with_backup(tmp_path)
    live = tmp_path / "data" / "live.db"
    live.parent.mkdir()
    live.write_bytes(b"this is not sqlite")
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backup_dir))
    monkeypatch.setattr("app.config.DATABASE_FILE", str(live))
    _launched_by_helper(monkeypatch, tmp_path)

    restored = []

    class Database:
        def restore_database(self, path):
            restored.append(path)

    monkeypatch.setattr("app.database.DatabaseManager", Database)
    assert restore_pending_database() is True
    assert restored == [str(backup_dir / "before-update.db")]
    assert not marker.exists()
