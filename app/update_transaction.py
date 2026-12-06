"""Durable transaction state and safe application-tree operations for updates."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from typing import Iterable

JOURNAL_NAME = "_update_transaction.json"
TRANSACTION_LOCK_NAME = "_update_transaction.lock"
RECOVERY_LOCK_NAME = "_update_recovery.lock"
TERMINAL_STAGES = {"confirmed", "rolled_back", "aborted"}
RECOVERY_BLOCKED_STAGES = {"recovery_failed"}
RECOVERY_LOCK_STALE_SECONDS = 15 * 60
RECOVERY_MAX_ATTEMPTS = 3
STAGING_DIRNAME = "_update_staging"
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
    if current.get("stage") in TERMINAL_STAGES | RECOVERY_BLOCKED_STAGES:
        # A finished (or permanently failed) recovery must never leave a lock
        # behind that could make the next startup look like a second helper.
        release_recovery_lock(update_root)
    return path


class RecoveryLockHeld(RuntimeError):
    """Another live recovery helper owns the recovery lock."""


def process_is_alive(pid: int | None) -> bool:
    """Best-effort liveness check used for helper and lock ownership."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not handle:
                return ctypes.get_last_error() == 5  # ACCESS_DENIED: the process is still alive
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _recovery_lock_is_stale(path: Path) -> bool:
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return True
    if age > RECOVERY_LOCK_STALE_SECONDS:
        return True
    try:
        owner = json.loads(path.read_text(encoding="utf-8")).get("helper_pid")
    except (OSError, ValueError, AttributeError):
        return False
    return bool(owner) and not process_is_alive(owner)


def acquire_recovery_lock(update_root: str | Path) -> Path:
    """Take the recovery lock; reclaim it only when its owner is provably gone."""
    root = Path(update_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / RECOVERY_LOCK_NAME
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _recovery_lock_is_stale(path):
                try:
                    path.unlink()
                except OSError as exc:
                    raise RecoveryLockHeld("Stale recovery lock could not be removed") from exc
                continue
            raise RecoveryLockHeld("Another recovery helper is already running")
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"pid": os.getpid(), "created_at": utc_now()}, stream)
        return path
    raise RecoveryLockHeld("Another recovery helper is already running")


def set_recovery_lock_owner(update_root: str | Path, helper_pid: int) -> None:
    path = Path(update_root) / RECOVERY_LOCK_NAME
    try:
        path.write_text(json.dumps({"pid": os.getpid(), "helper_pid": int(helper_pid), "created_at": utc_now()}), encoding="utf-8")
    except OSError:
        pass


def release_recovery_lock(update_root: str | Path) -> None:
    try:
        (Path(update_root) / RECOVERY_LOCK_NAME).unlink()
    except OSError:
        pass


def reset_blocked_state(update_root: str | Path, reason: str) -> None:
    """Explicit user-approved reset of a blocked/corrupt transaction.

    A corrupt journal is quarantined (never deleted) so it can be inspected.
    Nothing under the installation or the user's data is touched.
    """
    root = Path(update_root)
    path = journal_path(root)
    if path.exists() and read_journal(root) is None:
        quarantine = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        try:
            os.replace(path, quarantine)
        except OSError:
            pass
    write_journal(root, stage="aborted", error=str(reason), reset_by_user=True)
    for name in (TRANSACTION_LOCK_NAME, RECOVERY_LOCK_NAME):
        try:
            (root / name).unlink()
        except OSError:
            pass


HELPER_STALE_SECONDS = 15 * 60


def journal_age_seconds(update_root: str | Path) -> float:
    try:
        return max(0.0, time.time() - journal_path(update_root).stat().st_mtime)
    except OSError:
        return float("inf")


def prune_old_backups(update_root: str | Path) -> list[str]:
    """Delete superseded update backups once the newest update is CONFIRMED.

    Only runs on a later, normal startup (the update is confirmed and has been
    running), only when the newest backup still verifies structurally, and the
    newest verified backup is never touched.
    """
    root = Path(update_root)
    state = read_journal(root)
    if not state or state.get("stage") != "confirmed":
        return []
    keep_value = str(state.get("backup_dir") or "")
    if not keep_value:
        return []
    keep = Path(keep_value)
    try:
        if keep.parent.resolve() != root.resolve() or not (keep / "_backup_manifest.json").is_file():
            return []
        keep_resolved = keep.resolve()
    except OSError:
        return []
    removed = []
    for entry in root.iterdir():
        if not entry.is_dir() or not entry.name.startswith("_update_backup_"):
            continue
        try:
            if entry.resolve() == keep_resolved:
                continue
        except OSError:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed.append(entry.name)
    return removed


def assert_can_begin(update_root: str | Path) -> dict | None:
    """Raise unless a new update transaction may start; returns the old journal."""
    root = Path(update_root)
    existing = read_journal(root)
    if journal_path(root).exists() and existing is None:
        raise RuntimeError("Cannot start an update with a corrupt transaction journal")
    if existing and existing.get("stage") not in TERMINAL_STAGES:
        raise RuntimeError("Another update transaction is already active")
    return existing


def owns_active_transaction(update_root: str | Path, pid: int) -> bool:
    state = read_journal(update_root)
    return bool(state) and state.get("stage") not in TERMINAL_STAGES and state.get("pid") == int(pid)


def begin_journal(update_root: str | Path, *, install_dir: str, backup_dir: str, version: str, pid: int, recovery_bat: str) -> Path:
    root = Path(update_root)
    existing = assert_can_begin(root)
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
    """User data: root-level protected folders and any database file.

    Anchored at the application root so same-named folders inside bundled
    packages (e.g. ``_internal/pkg.dist-info/licenses/data``) stay updatable.
    """
    parts = relative.parts
    if parts and parts[0].casefold() in PROTECTED_DIRS:
        return True
    return relative.suffix.casefold() in PROTECTED_SUFFIXES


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
