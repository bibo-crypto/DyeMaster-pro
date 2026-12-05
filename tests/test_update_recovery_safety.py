"""Cross-platform tests for the update recovery state machine.

These cover the Python side (journal, locks, startup recovery decisions).
The batch/PowerShell helpers are exercised for real in
tests/test_windows_update_integration.py (Windows only).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("tkinter")

import app.updater as updater_module
from app.updater import AppUpdater, UpdateRecoveryBlocked, handle_blocked_recovery, recover_interrupted_update
from app.update_transaction import (
    RECOVERY_LOCK_NAME,
    RECOVERY_MAX_ATTEMPTS,
    TRANSACTION_LOCK_NAME,
    acquire_recovery_lock,
    begin_journal,
    read_journal,
    RecoveryLockHeld,
    write_journal,
)

DEAD_PID = 2 ** 22 + 12345  # far above any live pid on CI machines


@pytest.fixture
def root(monkeypatch, tmp_path):
    path = tmp_path / "updates"
    path.mkdir()
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(path))
    monkeypatch.delenv("DYEMASTER_UPDATE_SUCCESS_MARKER", raising=False)
    backups = tmp_path / "backups"
    backups.mkdir()
    monkeypatch.setattr("app.config.BACKUP_DIR", str(backups))
    return path


def _marker(tmp_path) -> Path:
    return tmp_path / "backups" / "pending_update_restore.txt"


def _launching(monkeypatch):
    launched = []

    class Proc:
        pid = 4242

    def fake_popen(args, **kwargs):
        launched.append(args)
        return Proc()

    monkeypatch.setattr("app.updater.subprocess.Popen", fake_popen)
    return launched


# ---------------------------------------------------------------- pre-replacement

@pytest.mark.parametrize("stage", ["prepared", "backup_started", "backup_verified"])
def test_interruption_before_replacement_aborts_cleans_up_and_starts_normally(root, tmp_path, stage):
    staging = tmp_path / "install" / "_update_staging"
    staging.mkdir(parents=True)
    (staging / "update.zip").write_bytes(b"partial")
    _marker(tmp_path).write_text(str(tmp_path / "x.db"), encoding="utf-8")
    write_journal(root, stage=stage, staging_dir=str(staging), helper_pid=DEAD_PID,
                  recovery_bat=str(root / "missing-recovery.bat"))
    (root / TRANSACTION_LOCK_NAME).write_text("", encoding="ascii")

    assert recover_interrupted_update() is False
    state = read_journal(root)
    assert state["stage"] == "aborted"
    assert not staging.exists()
    assert not _marker(tmp_path).exists(), "stale DB restore request must not survive an aborted update"
    assert not (root / TRANSACTION_LOCK_NAME).exists()
    # and a second start is equally clean (no recovery loop)
    assert recover_interrupted_update() is False


def test_live_helper_blocks_startup_without_touching_the_transaction(root):
    write_journal(root, stage="backup_started", helper_pid=os.getpid())
    with pytest.raises(UpdateRecoveryBlocked) as info:
        recover_interrupted_update()
    assert info.value.resettable is False
    assert read_journal(root)["stage"] == "backup_started"


def test_aborted_or_rolled_back_updates_never_restore_the_database(root, tmp_path):
    for stage in ("aborted", "rolled_back"):
        _marker(tmp_path).write_text("anything", encoding="utf-8")
        write_journal(root, stage=stage)
        assert recover_interrupted_update() is False
        assert not _marker(tmp_path).exists()


def test_confirmed_update_keeps_the_marker_for_the_new_version(root, tmp_path):
    _marker(tmp_path).write_text("anything", encoding="utf-8")
    write_journal(root, stage="confirmed")
    assert recover_interrupted_update() is False
    assert _marker(tmp_path).exists()


# ---------------------------------------------------------------- post-replacement

def _post_replacement(root, **fields):
    recovery = root / "recovery.bat"
    recovery.write_text("@echo off\n", encoding="ascii")
    write_journal(root, stage="replacement_started", recovery_bat=str(recovery), **fields)
    return recovery


def test_recovery_is_launched_once_with_owner_recorded(root, monkeypatch):
    recovery = _post_replacement(root)
    launched = _launching(monkeypatch)
    assert recover_interrupted_update() is True
    assert launched[0][:3] == ["cmd.exe", "/C", str(recovery)]
    assert launched[0][3] == str(os.getpid())
    state = read_journal(root)
    assert state["stage"] == "recovery_requested" and state["recovery_attempts"] == 1
    assert json.loads((root / RECOVERY_LOCK_NAME).read_text())["helper_pid"] == 4242


def test_running_recovery_helper_blocks_a_second_one(root, monkeypatch):
    _post_replacement(root)
    launched = _launching(monkeypatch)
    (root / RECOVERY_LOCK_NAME).write_text(json.dumps({"helper_pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(UpdateRecoveryBlocked) as info:
        recover_interrupted_update()
    assert info.value.resettable is False
    assert launched == []


def test_stale_recovery_lock_from_a_dead_helper_is_reclaimed(root, monkeypatch):
    _post_replacement(root)
    launched = _launching(monkeypatch)
    (root / RECOVERY_LOCK_NAME).write_text(json.dumps({"helper_pid": DEAD_PID}), encoding="utf-8")
    assert recover_interrupted_update() is True
    assert len(launched) == 1


def test_old_recovery_lock_is_reclaimed_by_age(root):
    lock = root / RECOVERY_LOCK_NAME
    lock.write_text("active", encoding="ascii")
    old = time.time() - 3600
    os.utime(lock, (old, old))
    acquire_recovery_lock(root)
    assert lock.exists()
    with pytest.raises(RecoveryLockHeld):
        acquire_recovery_lock(root)


def test_recovery_is_abandoned_after_bounded_attempts(root, monkeypatch):
    _post_replacement(root, recovery_attempts=RECOVERY_MAX_ATTEMPTS)
    launched = _launching(monkeypatch)
    with pytest.raises(UpdateRecoveryBlocked) as info:
        recover_interrupted_update()
    assert info.value.resettable is True
    assert read_journal(root)["stage"] == "recovery_failed"
    assert launched == []


def test_repeated_startups_after_failed_recovery_do_not_relaunch_anything(root, monkeypatch):
    _post_replacement(root)
    launched = _launching(monkeypatch)
    write_journal(root, stage="recovery_failed")
    for _ in range(3):
        with pytest.raises(UpdateRecoveryBlocked):
            recover_interrupted_update()
    assert launched == []


def test_unlaunchable_recovery_helper_fails_closed_and_releases_the_lock(root, monkeypatch):
    _post_replacement(root)

    def broken(*args, **kwargs):
        raise OSError("cmd unavailable")

    monkeypatch.setattr("app.updater.subprocess.Popen", broken)
    with pytest.raises(UpdateRecoveryBlocked):
        recover_interrupted_update()
    assert read_journal(root)["stage"] == "recovery_failed"
    assert not (root / RECOVERY_LOCK_NAME).exists()


def test_missing_recovery_script_after_replacement_blocks_with_a_message(root):
    write_journal(root, stage="launch_started", recovery_bat=str(root / "gone.bat"))
    with pytest.raises(UpdateRecoveryBlocked) as info:
        recover_interrupted_update()
    assert info.value.resettable is True
    assert read_journal(root)["stage"] == "recovery_failed"


# ---------------------------------------------------------------- user-visible handling

class _FakeTk:
    def withdraw(self):
        pass

    def destroy(self):
        pass


def test_blocked_startup_always_shows_a_message_and_reset_requires_consent(root, monkeypatch):
    shown = []
    monkeypatch.setattr("app.updater.tk.Tk", lambda: _FakeTk())
    monkeypatch.setattr("app.updater.messagebox.askyesno", lambda title, text, **kw: shown.append(text) or False)
    monkeypatch.setattr("app.updater.messagebox.showwarning", lambda title, text, **kw: shown.append(text))
    write_journal(root, stage="recovery_failed")

    exc = UpdateRecoveryBlocked("boom", resettable=True)
    assert handle_blocked_recovery(exc) is False              # user declined
    assert read_journal(root)["stage"] == "recovery_failed"   # still protected
    assert "database and user data were NOT modified" in shown[-1]

    assert handle_blocked_recovery(UpdateRecoveryBlocked("wait")) is False
    assert len(shown) == 2

    monkeypatch.setattr("app.updater.messagebox.askyesno", lambda *a, **k: True)
    assert handle_blocked_recovery(exc) is True
    assert read_journal(root)["stage"] == "aborted"
    assert recover_interrupted_update() is False


def test_corrupt_journal_is_quarantined_not_deleted_when_user_resets(root, monkeypatch):
    journal = root / "_update_transaction.json"
    journal.write_text("{not json", encoding="utf-8")
    with pytest.raises(UpdateRecoveryBlocked) as info:
        recover_interrupted_update()
    assert info.value.resettable is True
    monkeypatch.setattr("app.updater.tk.Tk", lambda: _FakeTk())
    monkeypatch.setattr("app.updater.messagebox.askyesno", lambda *a, **k: True)
    assert handle_blocked_recovery(info.value) is True
    assert list(root.glob("_update_transaction.json.corrupt-*")), "corrupt journal must be kept for inspection"
    assert read_journal(root)["stage"] == "aborted"


# ---------------------------------------------------------------- concurrency

def test_concurrent_updates_from_separate_processes_elect_exactly_one_winner(tmp_path):
    root = tmp_path / "updates"
    start = tmp_path / "go"
    script = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
        from app.update_transaction import begin_journal
        while not __import__("os").path.exists({str(start)!r}):
            time.sleep(0.005)
        try:
            begin_journal({str(root)!r}, install_dir="i", backup_dir="b", version="1.0.0", pid=1, recovery_bat="r")
            print("WON")
        except RuntimeError:
            print("LOST")
    """)
    procs = [subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True) for _ in range(6)]
    time.sleep(0.5)
    start.write_text("go", encoding="ascii")
    results = [p.communicate(timeout=60)[0].strip() for p in procs]
    assert results.count("WON") == 1 and results.count("LOST") == 5


def test_second_update_cannot_start_while_one_is_active_or_journal_is_corrupt(tmp_path):
    root = tmp_path / "updates"
    begin_journal(root, install_dir="i", backup_dir="b", version="1.0.0", pid=1, recovery_bat="r")
    with pytest.raises(RuntimeError, match="already active"):
        begin_journal(root, install_dir="i", backup_dir="b", version="1.0.1", pid=2, recovery_bat="r")
    (root / "_update_transaction.json").write_text("garbage", encoding="utf-8")
    with pytest.raises(RuntimeError, match="corrupt"):
        begin_journal(root, install_dir="i", backup_dir="b", version="1.0.1", pid=2, recovery_bat="r")


# ---------------------------------------------------------------- DB restore marker lifecycle

def _prepare_update(monkeypatch, tmp_path, popen):
    updater = AppUpdater("1.0.0")
    update_root = tmp_path / "user-updates"
    monkeypatch.setattr("app.updater.sys.frozen", True, raising=False)
    monkeypatch.setattr("app.updater.sys.executable", str(tmp_path / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(update_root))
    monkeypatch.setattr("app.updater._is_dir_writable", lambda path: True)
    monkeypatch.setattr("app.updater._get_install_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.updater.messagebox.showerror", lambda *a, **k: None)
    monkeypatch.setattr("app.updater.messagebox.showwarning", lambda *a, **k: None)
    monkeypatch.setattr(updater, "_download_file", lambda url, destination, progress_callback=None: Path(destination).write_bytes(b"zip"))
    monkeypatch.setattr("app.updater.zipfile.is_zipfile", lambda path: True)
    monkeypatch.setattr("app.updater.AppUpdater._sha256_of_file", lambda path: "digest")
    monkeypatch.setattr("app.updater.verify_update_manifest", lambda manifest, version: "digest")
    monkeypatch.setattr("app.updater.validate_release_zip", lambda *a, **k: None)
    monkeypatch.setattr("app.updater.AppUpdater._safe_extract_zip", lambda zip_path, destination: Path(destination, "DyeMasterPro.exe").write_bytes(b"exe"))
    monkeypatch.setattr("app.updater.AppUpdater._find_exe_in_dir", lambda self, root, exe_name: str(Path(root) / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater.subprocess.CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr("app.updater.subprocess.DETACHED_PROCESS", 0, raising=False)
    monkeypatch.setattr("app.updater.subprocess.Popen", popen)
    monkeypatch.setattr("app.config.BACKUP_DIR", str(tmp_path / "backups"))
    (tmp_path / "backups").mkdir()
    return updater, update_root


INFO = {"zip_url": "https://example.test/update.zip", "zip_sha256": "digest", "update_manifest": {"schema": 1}}


def test_database_restore_marker_is_written_only_when_the_helper_is_launched(monkeypatch, tmp_path):
    popen = lambda args, **kw: SimpleNamespace(pid=777)
    updater, update_root = _prepare_update(monkeypatch, tmp_path, popen)
    assert updater.download_and_install(INFO, "1.0.5", db_backup_path=str(tmp_path / "backups" / "b.db")) is True
    assert _marker(tmp_path).read_text(encoding="utf-8") == str(tmp_path / "backups" / "b.db")
    state = read_journal(update_root)
    assert state["stage"] == "prepared" and state["helper_pid"] == 777
    assert state["staging_dir"].endswith("_update_staging")


def test_failed_helper_launch_leaves_no_restore_marker_and_a_closed_journal(monkeypatch, tmp_path):
    def broken(*a, **k):
        raise OSError("cmd unavailable")

    updater, update_root = _prepare_update(monkeypatch, tmp_path, broken)
    assert updater.download_and_install(INFO, "1.0.5", db_backup_path=str(tmp_path / "backups" / "b.db")) is False
    assert not _marker(tmp_path).exists()
    assert read_journal(update_root)["stage"] == "aborted"


def test_failed_validation_leaves_no_restore_marker(monkeypatch, tmp_path):
    updater, update_root = _prepare_update(monkeypatch, tmp_path, lambda *a, **k: SimpleNamespace(pid=1))
    monkeypatch.setattr("app.updater.AppUpdater._sha256_of_file", lambda path: "different")
    assert updater.download_and_install(INFO, "1.0.5", db_backup_path=str(tmp_path / "backups" / "b.db")) is False
    assert not _marker(tmp_path).exists()
    assert read_journal(update_root) is None


def test_second_update_while_one_is_active_does_not_disturb_the_first(monkeypatch, tmp_path):
    updater, update_root = _prepare_update(monkeypatch, tmp_path, lambda *a, **k: SimpleNamespace(pid=5))
    assert updater.download_and_install(INFO, "1.0.5", db_backup_path=str(tmp_path / "backups" / "b.db")) is True
    first_script = (update_root / "_update_journal.ps1").read_bytes()
    first_bat = next(update_root.glob("*_update.bat")).read_bytes()
    staging = tmp_path / "_update_staging"
    assert staging.is_dir()
    assert updater.download_and_install(INFO, "1.0.6", db_backup_path=str(tmp_path / "backups" / "c.db")) is False
    state = read_journal(update_root)
    assert state["stage"] == "prepared" and state["version"] == "1.0.5"
    assert (update_root / "_update_journal.ps1").read_bytes() == first_script
    assert next(update_root.glob("*_update.bat")).read_bytes() == first_bat, "running helper must not be deleted"
    assert staging.is_dir(), "in-flight staging must not be cleaned by a refused second update"
    assert _marker(tmp_path).read_text(encoding="utf-8").endswith("b.db")


# ---------------------------------------------------------------- batch text properties

def test_generated_batch_escapes_percent_uses_exact_crlf_and_has_no_block_scoped_counters():
    text = updater_module._build_update_bat(
        install_dir="C:\\Program Files (x86)\\100% Dye Master", exe_name="DyeMasterPro.exe", pid=1234,
        backup_dir="C:\\Users\\a b\\_update_backup_1234", success_marker="C:\\Users\\a b\\m.marker",
        journal_script="C:\\u\\j.ps1", verify_script="C:\\u\\v.ps1", stop_script="C:\\u\\s.ps1",
        new_exe_dir="C:\\u\\stage", staging_dir="C:\\u\\stage_root", exclude_file="C:\\u\\ex.txt",
        pending_restore_marker="C:\\u\\backups\\pending_update_restore.txt")
    assert "100%% Dye Master" in text and "100% Dye" not in text
    assert text.endswith("\r\n") and "\r\r\n" not in text
    for line in text.split("\r\n"):
        # A %VAR% inside a parenthesised block is expanded once, at parse time.
        if line.startswith("  ") and ("%WAITS%" in line or "%ATTEMPTS%" in line):
            pytest.fail(f"loop counter used inside a block: {line}")
    assert text.count("\r\n:ABORT\r\n") == 1 and text.count("\r\n:ROLLBACK_FAILED\r\n") == 1


# ---------------------------------------------------------------- root-anchored protection

def test_nested_package_folders_named_like_user_data_do_not_block_or_skip_updates(tmp_path):
    import zipfile
    from app.release import validate_release_zip
    from app.update_transaction import is_protected
    archive = tmp_path / "DyeMasterPro.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("DyeMasterPro/DyeMasterPro.exe", b"exe")
        # what PyInstaller's collect_all('pypdfium2') copies from dist-info metadata
        zf.writestr("DyeMasterPro/_internal/pypdfium2-5.14.0.dist-info/licenses/data/windows_x64/BUILD_LICENSES/a.txt", b"x")
        zf.writestr("DyeMasterPro/_internal/pkg/logs/readme.txt", b"x")
    validate_release_zip(archive)
    AppUpdater._safe_extract_zip(str(archive), str(tmp_path / "out"))
    assert (tmp_path / "out" / "DyeMasterPro" / "_internal" / "pkg" / "logs" / "readme.txt").is_file()
    assert not is_protected(Path("_internal/pkg/data/x.bin"))
    assert is_protected(Path("data/anything.txt")) and is_protected(Path("Logs/a.txt"))
    assert is_protected(Path("_internal/some.db")), "database files stay protected anywhere"


@pytest.mark.parametrize("member", ["DyeMasterPro/data/x.txt", "DyeMasterPro/Settings/a.json", "DyeMasterPro/_internal/x.sqlite3"])
def test_root_level_user_data_in_a_release_zip_is_still_rejected(tmp_path, member):
    import zipfile
    from app.release import validate_release_zip
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("DyeMasterPro/DyeMasterPro.exe", b"exe")
        zf.writestr(member, b"x")
    with pytest.raises(ValueError, match="protected"):
        validate_release_zip(archive)
    with pytest.raises(ValueError, match="Protected"):
        AppUpdater._safe_extract_zip(str(archive), str(tmp_path / "out"))


def test_batch_and_exclude_file_protect_only_the_root_of_each_tree(tmp_path):
    text = updater_module._build_update_bat(
        install_dir=str(tmp_path / "inst"), exe_name="DyeMasterPro.exe", pid=1, backup_dir=str(tmp_path / "bk"),
        success_marker="m", journal_script="j", verify_script="v", stop_script="s",
        new_exe_dir=str(tmp_path / "new"), staging_dir="st", exclude_file="e")
    assert f'"{tmp_path / "inst"}\\data"' in text and '/XD "data"' not in text and ' "data" ' not in text
    exclude = tmp_path / "ex.txt"
    updater_module._write_exclude_file(str(exclude), str(tmp_path / "new"))
    lines = exclude.read_bytes().decode("ascii").split("\r\n")
    assert os.path.join(str(tmp_path / "new"), "data") + "\\" in lines
    assert ".db" in lines and "\\data\\" not in lines


def test_unsafe_staging_paths_are_refused_before_a_transaction_begins(tmp_path):
    for bad in (str(tmp_path / "my.db.files"), str(tmp_path / "caf\u00e9")):
        with pytest.raises(RuntimeError, match="not safe"):
            updater_module._prepare_update_transaction(
                update_root=str(tmp_path / "u"), install_dir=str(tmp_path / "i"), exe_name="DyeMasterPro.exe",
                exe_stem="DyeMasterPro", new_exe_dir=bad, staging_dir=bad, pid=1, version="1.0.5")
    assert read_journal(tmp_path / "u") is None


# ---------------------------------------------------------------- backup retention & PID reuse

def _confirmed_with_backups(root):
    from app.update_transaction import create_verified_backup
    src = root / "src"
    src.mkdir()
    (src / "a.txt").write_text("a")
    names = {}
    for pid in (11, 22, 33):
        d = root / f"_update_backup_{pid}"
        create_verified_backup(src, d)
        names[pid] = d
    (root / "_update_backup_22.tmp").mkdir()
    write_journal(root, stage="confirmed", backup_dir=str(names[33]))
    return names


def test_old_backups_are_pruned_only_after_a_confirmed_later_start_and_newest_is_kept(root, monkeypatch):
    names = _confirmed_with_backups(root)
    monkeypatch.setenv("DYEMASTER_UPDATE_SUCCESS_MARKER", str(root / "m.marker"))
    assert updater_module.prune_superseded_backups() == []           # first start of new version
    assert all(d.exists() for d in names.values())
    monkeypatch.delenv("DYEMASTER_UPDATE_SUCCESS_MARKER")
    assert sorted(updater_module.prune_superseded_backups()) == ["_update_backup_11", "_update_backup_22", "_update_backup_22.tmp"]
    assert names[33].exists() and (names[33] / "_backup_manifest.json").exists()
    assert (root / "src" / "a.txt").exists()


@pytest.mark.parametrize("stage", ["rolled_back", "aborted", "recovery_failed", "launch_started", "prepared"])
def test_no_backup_is_pruned_unless_the_update_is_confirmed(root, stage):
    names = _confirmed_with_backups(root)
    write_journal(root, stage=stage)
    assert updater_module.prune_superseded_backups() == []
    assert all(d.exists() for d in names.values())


def test_pruning_never_runs_when_the_newest_backup_is_not_verifiable(root):
    names = _confirmed_with_backups(root)
    (names[33] / "_backup_manifest.json").unlink()
    assert updater_module.prune_superseded_backups() == []
    assert all(d.exists() for d in names.values())


def test_a_recycled_pid_does_not_block_startup_forever(root):
    write_journal(root, stage="backup_started", helper_pid=os.getpid())
    old = time.time() - 3600
    os.utime(root / "_update_transaction.json", (old, old))
    assert recover_interrupted_update() is False
    assert read_journal(root)["stage"] == "aborted"
