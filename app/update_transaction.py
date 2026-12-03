"""Durable transaction state and safe application-tree operations for updates."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Iterable

JOURNAL_NAME = "_update_transaction.json"
TRANSACTION_LOCK_NAME = "_update_transaction.lock"
RECOVERY_LOCK_NAME = "_update_recovery.lock"
TERMINAL_STAGES = {"confirmed", "rolled_back", "aborted"}
RECOVERY_BLOCKED_STAGES = {"recovery_failed"}
PROTECTED_DIRS = {"data", "backups", "logs", "exports", "settings", "userdata", "user_data"}
PROTECTED_SUFFIXES = {".db", ".sqlite", ".sqlite3"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def journal_path(update_root: str | Path) -> Path:
    return Path(update_root) / JOURNAL_NAME


def _atomic_write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    finally:
        temp.unlink(missing_ok=True)


def read_journal(update_root: str | Path) -> dict | None:
    path = journal_path(update_root)
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def write_journal(update_root: str | Path, **fields) -> Path:
    path = journal_path(update_root)
    current = read_journal(update_root) or {}
    current.update(fields)
    current["updated_at"] = utc_now()
    _atomic_write_json(path, current)
    if current.get("stage") in TERMINAL_STAGES:
        try:
            (Path(update_root) / TRANSACTION_LOCK_NAME).unlink()
        except OSError:
            pass
    return path


def begin_journal(update_root: str | Path, *, install_dir: str, backup_dir: str, version: str, pid: int, recovery_bat: str) -> Path:
    root = Path(update_root)
    existing_path = journal_path(root)
    existing = read_journal(root)
    if existing_path.exists() and existing is None:
        raise RuntimeError("Cannot start an update with a corrupt transaction journal")
    if existing and existing.get("stage") not in TERMINAL_STAGES:
        raise RuntimeError("Another update transaction is already active")
    lock_path = root / TRANSACTION_LOCK_NAME
    if existing and existing.get("stage") in TERMINAL_STAGES:
        lock_path.unlink(missing_ok=True)
    try:
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError as exc:
        raise RuntimeError("Another update transaction is already active") from exc
    try:
        return write_journal(
            update_root,
            schema=1,
            stage="prepared",
            install_dir=os.path.abspath(install_dir),
            backup_dir=os.path.abspath(backup_dir),
            version=str(version),
            pid=int(pid),
            recovery_bat=os.path.abspath(recovery_bat),
            started_at=utc_now(),
        )
    except BaseException:
        lock_path.unlink(missing_ok=True)
        raise


def is_protected(relative: Path) -> bool:
    parts = {part.casefold() for part in relative.parts}
    return bool(parts & PROTECTED_DIRS) or relative.suffix.casefold() in PROTECTED_SUFFIXES


def iter_application_files(root: str | Path) -> Iterable[Path]:
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != "_backup_manifest.json" and not is_protected(path.relative_to(root)):
            yield path


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_manifest(root: str | Path) -> dict[str, str]:
    root = Path(root)
    return {path.relative_to(root).as_posix(): _file_digest(path) for path in iter_application_files(root)}


def verify_tree(root: str | Path, expected: dict[str, str] | None = None) -> bool:
    try:
        actual = tree_manifest(root)
    except (OSError, ValueError):
        return False
    return actual == expected if expected is not None else bool(actual)


def create_verified_backup(source: str | Path, destination: str | Path) -> dict[str, str]:
    """Create a verified backup without copying user data or SQLite files."""
    source = Path(source)
    destination = Path(destination)
    if not source.is_dir():
        raise ValueError(f"Installation directory is missing: {source}")
    temp = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True, exist_ok=True)
    try:
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            if is_protected(relative):
                continue
            target = temp / relative
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif path.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
        manifest = tree_manifest(temp)
        if not manifest or not verify_tree(temp, manifest):
            raise RuntimeError("Backup verification failed")
        (temp / "_backup_manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        if destination.exists():
            old = destination.with_name(f"{destination.name}.previous")
            if old.exists():
                shutil.rmtree(old, ignore_errors=True)
            os.replace(destination, old)
        os.replace(temp, destination)
        return manifest
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def verify_backup(destination: str | Path) -> bool:
    destination = Path(destination)
    try:
        manifest_path = destination / "_backup_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return isinstance(manifest, dict) and verify_tree(destination, manifest)
    except (OSError, ValueError, TypeError):
        return False


def sync_application_tree(source: str | Path, target: str | Path) -> None:
    """Mirror application files while retaining all protected user-data paths."""
    source, target = Path(source), Path(target)
    source_manifest = tree_manifest(source)
    for path in sorted(target.rglob("*"), reverse=True):
        if path.is_file() and not is_protected(path.relative_to(target)) and path.relative_to(target).as_posix() not in source_manifest:
            path.unlink()
        elif path.is_dir() and not is_protected(path.relative_to(target)) and not any(path.iterdir()):
            path.rmdir()
    for relative in source_manifest:
        src, dst = source / relative, target / relative
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and dst.is_dir():
            shutil.rmtree(dst)
        shutil.copy2(src, dst)


def restore_verified_backup(backup: str | Path, target: str | Path) -> None:
    if not verify_backup(backup):
        raise RuntimeError("Verified backup is unavailable or corrupt")
    sync_application_tree(backup, target)
    expected = json.loads((Path(backup) / "_backup_manifest.json").read_text(encoding="utf-8"))
    if not verify_tree(target, expected):
        raise RuntimeError("Restored installation failed verification")
