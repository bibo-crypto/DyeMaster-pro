"""Headless helpers for preserving application data across updates."""

from __future__ import annotations

import os
import sqlite3


def _discard_marker(marker: str, reason: str) -> None:
    """Drop a restore request that must not be honoured. Never touches any data."""
    print(f"[Updater] Discarding pending DB restore marker ({reason}).")
    try:
        os.remove(marker)
    except OSError as exc:
        print(f"[Updater] Could not remove restore marker: {exc}")


def _launched_by_update_helper() -> bool:
    """True only for the process the update helper started after replacing files."""
    env_marker = os.environ.get("DYEMASTER_UPDATE_SUCCESS_MARKER", "").strip()
    if not env_marker:
        return False
    try:
        from app.update_transaction import read_journal
        state = read_journal(os.path.dirname(env_marker)) or {}
        expected = str(state.get("success_marker", ""))
        return bool(expected) and os.path.abspath(expected) == os.path.abspath(env_marker)
    except Exception:
        return False


def _live_database_is_healthy(path: str) -> bool:
    """A readable, intact DyeMaster Pro database that must never be overwritten."""
    if not path or not os.path.isfile(path):
        return False
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        row = conn.execute("PRAGMA quick_check").fetchone()
        if not row or str(row[0]).lower() != "ok":
            return False
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {"colors", "recipes", "users"} <= tables
    except Exception:
        return False
    finally:
        if conn is not None:
            conn.close()


def restore_pending_database() -> bool:
    """Restore the pending database backup and remove its marker on success only.

    The user's live database is the source of truth.  A restore is performed
    only for the process started by the update helper AND only when the live
    database is missing or damaged; otherwise the (stale) request is discarded
    and no user data is ever replaced.
    """
    try:
        from app.config import BACKUP_DIR, DATABASE_FILE
        marker = os.path.join(BACKUP_DIR, "pending_update_restore.txt")
        if not os.path.isfile(marker):
            return False

        if not _launched_by_update_helper():
            _discard_marker(marker, "not started by the update helper")
            return False
        if _live_database_is_healthy(DATABASE_FILE):
            _discard_marker(marker, "live database is intact")
            return False

        try:
            with open(marker, "r", encoding="utf-8") as mf:
                backup_path = mf.read().strip()
        except OSError as exc:
            print(f"[Updater] Could not read restore marker: {exc}")
            return False

        if not backup_path:
            print("[Updater] Restore marker was empty — will retry.")
            return False

        backup_dir = os.path.realpath(BACKUP_DIR)
        resolved_backup = os.path.realpath(backup_path)
        if not (resolved_backup == backup_dir or resolved_backup.startswith(backup_dir + os.sep)):
            print(f"[Updater] Refusing restore outside backup directory: {backup_path}")
            return False

        if not os.path.isfile(resolved_backup):
            print(f"[Updater] Backup file not found; will retry: {resolved_backup}")
            return False

        from app.database import DatabaseManager
        db = DatabaseManager()
        db.restore_database(resolved_backup)
        try:
            os.remove(marker)
        except OSError as exc:
            print(f"[Updater] Database restored but marker cleanup failed: {exc}")
        print(f"[Updater] Database restored from: {resolved_backup}")
        return True
    except Exception as exc:
        print(f"[Updater] Failed pending DB restore: {exc}")
        return False
