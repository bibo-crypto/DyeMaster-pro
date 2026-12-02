"""Headless helpers for preserving application data across updates."""

from __future__ import annotations

import os


def restore_pending_database() -> bool:
    """Restore the pending database backup and remove its marker on success only."""
    try:
        from app.config import BACKUP_DIR
        marker = os.path.join(BACKUP_DIR, "pending_update_restore.txt")
        if not os.path.isfile(marker):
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
