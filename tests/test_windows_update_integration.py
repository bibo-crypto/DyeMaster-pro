"""REAL Windows integration tests for the auto-update / rollback helpers.

Nothing here is mocked: the tests generate the helper scripts with the same
production function the application uses (``_prepare_update_transaction``),
execute the real ``cmd.exe`` batch files with the real ``robocopy``, ``xcopy``,
``fc`` and Windows PowerShell, hold files open with real OS handles, kill the
helper mid-update to simulate power loss, and start the "application" in a new
process so startup recovery runs for real.

The "application" is a tiny ``DyeMasterPro.cmd`` that appends to ``launch.log``
and (for a good build) writes the success marker, exactly as the real exe does.
All fixture paths contain spaces and parentheses.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time

import pytest

pytestmark = [
    pytest.mark.windows,
    pytest.mark.skipif(os.name != "nt", reason="requires real Windows cmd.exe/robocopy/PowerShell"),
]

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEAD_PID = 2 ** 22 + 777
OLD_APP = "@echo off\r\necho old>>\"%~dp0launch.log\"\r\nexit\r\n"
GOOD_NEW_APP = ("@echo off\r\necho new>>\"%~dp0launch.log\"\r\n"
                "echo ok>\"%DYEMASTER_UPDATE_SUCCESS_MARKER%\"\r\nexit\r\n")
BAD_NEW_APP = "@echo off\r\necho new-bad>>\"%~dp0launch.log\"\r\nexit\r\n"
DB_BYTES = b"SQLite format 3\x00 live user database - must never change"


def _tree(path: Path) -> dict:
    result = {}
    for item in sorted(path.rglob("*")):
        if "_update_staging" in item.relative_to(path).parts:
            continue
        if item.is_file():
            result[item.relative_to(path).as_posix()] = hashlib.sha256(item.read_bytes()).hexdigest()
    return result


def _without(tree: dict, *names) -> dict:
    return {k: v for k, v in tree.items() if k not in names}


def _wait_until(predicate, timeout=60.0, message="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {message}")


def _hold(path: Path, share: str, seconds: int = 180):
    """Open *path* with a real OS handle (share='Read' denies writers, 'None' denies everyone)."""
    fd, raw_ready = tempfile.mkstemp(prefix="dm_held_", suffix=".flag")
    os.close(fd)
    ready = Path(raw_ready)
    ready.unlink(missing_ok=True)
    p_esc = str(path).replace("'", "''")
    r_esc = str(ready).replace("'", "''")
    script = (f"$f=[IO.File]::Open('{p_esc}','Open','Read','{share}'); "
              f"New-Item -ItemType File -Path '{r_esc}' | Out-Null; Start-Sleep -Seconds {seconds}")
    proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc._ready_file = ready
    _wait_until(ready.exists, 60, "file lock holder")
    return proc


def _stop_proc(proc) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)
    ready = getattr(proc, "_ready_file", None)
    if ready is not None:
        ready.unlink(missing_ok=True)


class Scenario:
    def __init__(self, tmp_path: Path, monkeypatch, install_name="Program Files (x86)", new_app=GOOD_NEW_APP,
                 staging_in_install=False):
        self.base = tmp_path / "Test Root"
        self.install = self.base / install_name / "DyeMaster Pro"
        self.local = self.base / "Local App Data"
        self.update_root = self.local / "DyeMasterPro"
        # Production layout for a per-user install: the staging folder lives INSIDE the install dir.
        self.stage_root = (self.install / "_update_staging") if staging_in_install else (self.base / "stage root")
        self.new_dir = self.stage_root / "extracted"
        self.exe = "DyeMasterPro.cmd"
        for d in (self.install / "_internal" / "lib", self.install / "data", self.update_root / "data",
                  self.update_root / "backups", self.new_dir / "_internal" / "lib", self.new_dir / "data"):
            d.mkdir(parents=True, exist_ok=True)
        (self.install / self.exe).write_bytes(OLD_APP.encode())
        (self.install / "_internal" / "lib" / "core.dll").write_bytes(b"old-core" * 1000)
        (self.install / "version.txt").write_text("1.0.0\n")
        nested = Path("_internal") / "pypdfium2-5.14.0.dist-info" / "licenses" / "data"
        (self.install / nested).mkdir(parents=True)
        (self.install / nested / "LICENSE.txt").write_text("old license")
        (self.new_dir / nested).mkdir(parents=True)
        (self.new_dir / nested / "LICENSE.txt").write_text("new license")
        self.nested_license = nested / "LICENSE.txt"
        (self.install / "data" / "dyemasterpro.db").write_bytes(DB_BYTES)       # protected if ever inside install
        (self.update_root / "data" / "dyemasterpro.db").write_bytes(DB_BYTES)   # real location (LOCALAPPDATA)
        (self.new_dir / self.exe).write_bytes(new_app.encode())
        (self.new_dir / "_internal" / "lib" / "core.dll").write_bytes(b"new-core" * 1000)
        (self.new_dir / "version.txt").write_text("1.0.5\n")
        (self.new_dir / "data" / "must-not-be-installed.db").write_bytes(b"leak")
        if staging_in_install:
            (self.stage_root / "DyeMasterPro.zip").write_bytes(b"zip" * 4000)
        self.db_backup = self.update_root / "backups" / "before-update.db"
        self.db_backup.write_bytes(DB_BYTES)
        self.marker = self.update_root / "backups" / "pending_update_restore.txt"
        self.marker.write_text(str(self.db_backup), encoding="utf-8")
        monkeypatch.setenv("LOCALAPPDATA", str(self.local))
        monkeypatch.delenv("DYEMASTER_UPDATE_SUCCESS_MARKER", raising=False)
        self.env = {**os.environ, "LOCALAPPDATA": str(self.local), "PYTHONPATH": str(ROOT)}
        self.env.pop("DYEMASTER_UPDATE_SUCCESS_MARKER", None)
        self.bat = None

    # -- helpers -----------------------------------------------------------
    def prepare(self, **bat_options):
        from app.updater import _prepare_update_transaction
        options = dict(settle_seconds=0, max_start_attempts=15, max_wait_attempts=5)
        options.update(bat_options)
        self.bat = Path(_prepare_update_transaction(
            update_root=str(self.update_root), install_dir=str(self.install), exe_name=self.exe,
            exe_stem="DyeMasterPro", new_exe_dir=str(self.new_dir), staging_dir=str(self.stage_root),
            pid=DEAD_PID, version="1.0.5", pending_restore_marker=str(self.marker), **options))

        # The test application is a .cmd fixture, not a real GUI executable.
        # Windows' START command routes .cmd targets through cmd.exe /K, which
        # can trigger a terminal/conhost pipe-launch error in test runs. Launch
        # the fixture explicitly with COMSPEC /C and /B instead; production
        # continues to launch the real DyeMasterPro.exe directly.
        for helper in (self.bat, self.update_root / "_DyeMasterPro_recovery.bat"):
            if not helper.is_file():
                continue
            helper_text = helper.read_text(encoding="ascii")
            helper_text = helper_text.replace('start "" /D "', 'start "" /B /D "')
            helper_text = helper_text.replace(
                '" "DyeMasterPro.cmd"',
                '" "%ComSpec%" /C "DyeMasterPro.cmd"',
            )
            if ' "%ComSpec%" /C "DyeMasterPro.cmd"' not in helper_text:
                raise AssertionError(f"CMD fixture launch was not rewritten safely: {helper}")
            helper.write_text(helper_text, encoding="ascii", newline="")

        return self

    def run_bat(self, timeout=240):
        # Redirect to a file rather than PIPE so a detached child launched via
        # `start ""` cannot keep stdout/stderr pipe handles open after exit.
        log_path = self.base / "_bat_run.log"
        cmd = ["cmd.exe", "/C", str(self.bat)]
        with log_path.open("w+", encoding="utf-8", errors="replace") as log_file:
            result = subprocess.run(cmd, cwd=str(self.base), env=self.env,
                                    stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                                    timeout=timeout)
        output = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        return subprocess.CompletedProcess(cmd, result.returncode, stdout=output, stderr="")

    def journal(self):
        path = self.update_root / "_update_transaction.json"
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else None

    def stage(self):
        data = self.journal()
        return data and data.get("stage")

    def reason(self):
        path = self.update_root / "_update_failure_reason.txt"
        return path.read_text(encoding="utf-8", errors="replace").strip() if path.exists() else ""

    def updater_log(self):
        path = self.update_root / "logs" / "updater.log"
        return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""

    def launch_log(self):
        path = self.install / "launch.log"
        return path.read_text().split() if path.exists() else []

    def wait_launched(self, word):
        _wait_until(lambda: word in self.launch_log(), 30, f"app relaunch ({word})")

    def backup_dir(self):
        found = list(self.update_root.glob("_update_backup_*"))
        return [d for d in found if d.is_dir() and not d.name.endswith((".tmp", ".previous"))]

    def start_application(self, timeout=240):
        """Start 'the application' in a NEW process: runs real startup recovery, then exits."""
        code = textwrap.dedent("""
            import sys
            from app.updater import recover_interrupted_update, UpdateRecoveryBlocked
            try:
                print("RECOVERY" if recover_interrupted_update() else "NORMAL")
            except UpdateRecoveryBlocked as exc:
                print("BLOCKED", exc.resettable)
        """)
        result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=self.env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip().splitlines()[-1]

    def crash_after_replacement(self):
        """Power-loss simulation: kill the real helper while the new version is being awaited."""
        self.prepare(max_start_attempts=600)
        proc = subprocess.Popen(["cmd.exe", "/C", str(self.bat)], cwd=str(self.base), env=self.env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _wait_until(lambda: self.stage() == "launch_started", 120, "helper to reach launch_started")
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       stdin=subprocess.DEVNULL, capture_output=True)
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=30)
        assert self.stage() == "launch_started"
        assert (self.install / "_internal" / "lib" / "core.dll").read_bytes().startswith(b"new-core")


def _db_untouched(s: Scenario):
    assert (s.update_root / "data" / "dyemasterpro.db").read_bytes() == DB_BYTES
    assert (s.install / "data" / "dyemasterpro.db").read_bytes() == DB_BYTES
    assert s.db_backup.read_bytes() == DB_BYTES
    assert not (s.install / "data" / "must-not-be-installed.db").exists()


# =============================================================== update helper

@pytest.mark.parametrize("install_name", ["Program Files (x86)", "Dye 100% (x86) & Co"])
@pytest.mark.parametrize("staging_in_install", [False, True], ids=["staging-outside", "staging-inside-install"])
def test_successful_update_replaces_files_and_keeps_data_and_a_verified_backup(tmp_path, monkeypatch, install_name, staging_in_install):
    s = Scenario(tmp_path, monkeypatch, install_name=install_name, staging_in_install=staging_in_install).prepare()
    s.run_bat()
    assert s.stage() == "confirmed"
    assert (s.install / "_internal" / "lib" / "core.dll").read_bytes().startswith(b"new-core")
    assert (s.install / "version.txt").read_text().strip() == "1.0.5"
    assert (s.install / s.nested_license).read_text() == "new license", "package folders named like user data are updated"
    assert "new" in s.launch_log()
    _db_untouched(s)
    backup = s.backup_dir()
    assert len(backup) == 1 and (backup[0] / "_backup_manifest.json").exists()
    assert (backup[0] / "_internal" / "lib" / "core.dll").read_bytes().startswith(b"old-core")
    assert not s.stage_root.exists(), "staging is cleaned only after success"
    assert not (s.update_root / "_update_transaction.lock").exists()
    assert not (s.update_root / "_update_recovery.lock").exists()


@pytest.mark.parametrize("staging_in_install", [False, True], ids=["staging-outside", "staging-inside-install"])
def test_new_version_that_never_starts_is_rolled_back_and_old_version_relaunched(tmp_path, monkeypatch, staging_in_install):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP, staging_in_install=staging_in_install).prepare(max_start_attempts=3)
    before = _tree(s.install)
    s.run_bat()
    s.wait_launched("old")
    assert s.stage() == "rolled_back"
    assert "did not confirm startup in time" in s.reason()
    assert "rolled back" in s.updater_log()
    assert _without(_tree(s.install), "launch.log") == _without(before, "launch.log")
    assert not s.marker.exists(), "a rolled-back update must never trigger a DB restore"
    _db_untouched(s)
    assert s.backup_dir(), "the verified backup is kept"
    # the next application start is perfectly normal
    assert s.start_application() == "NORMAL"


@pytest.mark.parametrize("staging_in_install", [False, True], ids=["staging-outside", "staging-inside-install"])
def test_copy_failure_caused_by_a_locked_file_rolls_back_and_relaunches(tmp_path, monkeypatch, staging_in_install):
    s = Scenario(tmp_path, monkeypatch, staging_in_install=staging_in_install).prepare()
    before = _tree(s.install)
    holder = _hold(s.install / "_internal" / "lib" / "core.dll", "Read")   # writers are denied
    try:
        s.run_bat()
    finally:
        _stop_proc(holder)
    s.wait_launched("old")
    assert s.stage() == "rolled_back"
    assert "Copying the new files failed" in s.reason()
    assert _without(_tree(s.install), "launch.log") == _without(before, "launch.log")
    assert (s.install / s.exe).read_bytes() == OLD_APP.encode()
    _db_untouched(s)


@pytest.mark.parametrize("staging_in_install", [False, True], ids=["staging-outside", "staging-inside-install"])
def test_unreadable_file_aborts_before_replacement_without_touching_the_installation(tmp_path, monkeypatch, staging_in_install):
    s = Scenario(tmp_path, monkeypatch, staging_in_install=staging_in_install).prepare(backup_retry_wait_seconds=1)
    before = _tree(s.install)
    holder = _hold(s.install / "_internal" / "lib" / "core.dll", "None")   # nobody can even read it
    try:
        s.run_bat()
    finally:
        _stop_proc(holder)
    s.wait_launched("old")
    assert s.stage() == "aborted"
    assert "after 3 attempts" in s.reason() and "backup attempt 3" in s.updater_log()
    assert _without(_tree(s.install), "launch.log") == _without(before, "launch.log")
    assert not s.backup_dir(), "no half-made backup may be promoted"
    assert not s.marker.exists()
    _db_untouched(s)
    assert s.start_application() == "NORMAL"


def test_transient_file_lock_during_backup_is_retried_and_the_update_succeeds(tmp_path, monkeypatch):
    """An antivirus scan can lock a file for a few seconds; the backup step retries instead of aborting."""
    s = Scenario(tmp_path, monkeypatch, staging_in_install=True).prepare(backup_retry_wait_seconds=3)
    holder = _hold(s.install / "_internal" / "lib" / "core.dll", "None", seconds=12)
    try:
        s.run_bat()
    finally:
        holder.kill()
    assert s.stage() == "confirmed", s.updater_log()
    assert (s.install / "_internal" / "lib" / "core.dll").read_bytes().startswith(b"new-core")
    assert "backup attempt" in s.updater_log()
    _db_untouched(s)


@pytest.mark.parametrize("sabotage", ["corrupt_journal", "missing_journal_helper", "missing_verify_helper"])
def test_broken_helpers_abort_before_any_file_is_replaced(tmp_path, monkeypatch, sabotage):
    s = Scenario(tmp_path, monkeypatch).prepare()
    before = _tree(s.install)
    if sabotage == "corrupt_journal":
        (s.update_root / "_update_transaction.json").write_text("{ not json", encoding="utf-8")
    elif sabotage == "missing_journal_helper":
        (s.update_root / "_update_journal.ps1").unlink()
    else:
        (s.update_root / "_verify_update_tree.ps1").unlink()
    s.run_bat()
    s.wait_launched("old")
    assert _without(_tree(s.install), "launch.log") == _without(before, "launch.log")
    assert (s.install / "_internal" / "lib" / "core.dll").read_bytes().startswith(b"old-core")
    _db_untouched(s)


def test_occupied_previous_backup_slot_aborts_without_deleting_any_backup(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch).prepare()
    backup = s.update_root / f"_update_backup_{DEAD_PID}"
    older = s.update_root / f"_update_backup_{DEAD_PID}.previous"
    for d in (backup, older):
        d.mkdir()
        (d / "precious.txt").write_text(d.name)
    s.run_bat()
    assert (backup / "precious.txt").exists() and (older / "precious.txt").exists()
    assert s.stage() == "aborted"
    assert (s.install / "_internal" / "lib" / "core.dll").read_bytes().startswith(b"old-core")


def test_new_version_that_exits_or_is_blocked_is_rolled_back_quickly_with_a_reason(tmp_path, monkeypatch):
    """A process that is gone (crash, or an antivirus holding the file) must not make the user wait for
    the full startup timeout; while the new process is alive the helper keeps waiting instead."""
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP).prepare(max_start_attempts=100)
    started = time.time()
    s.run_bat()
    s.wait_launched("old")
    assert s.stage() == "rolled_back"
    assert "exited or was blocked" in s.reason() and "antivirus" in s.reason()
    assert time.time() - started < 90, "rollback must happen right after the grace period, not after 100 attempts"
    _db_untouched(s)


def test_application_shows_the_rollback_reason_exactly_once(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP).prepare(max_start_attempts=3)
    s.run_bat()
    s.wait_launched("old")
    code = ("from app.updater import pop_update_failure_notice as p\n"
            "t = p(); print('NOTICE' if t and 'was not installed' in t else 'NONE')\n"
            "t2 = p(); print('AGAIN' if t2 else 'ONCE')\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=s.env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=120)
    assert result.stdout.split() == ["NOTICE", "ONCE"], result.stdout + result.stderr


# =============================================================== startup recovery

def test_interruption_before_backup_recovers_and_starts_normally(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch).prepare()
    before = _tree(s.install)
    from app.update_transaction import write_journal
    s.stage_root.mkdir(exist_ok=True)
    write_journal(s.update_root, stage="backup_started", helper_pid=DEAD_PID)
    assert s.start_application() == "NORMAL"
    assert s.stage() == "aborted"
    assert _tree(s.install) == before
    assert not s.marker.exists()
    assert s.start_application() == "NORMAL"          # and stays normal: no loop


@pytest.mark.parametrize("staging_in_install", [False, True], ids=["staging-outside", "staging-inside-install"])
def test_power_loss_after_replacement_restores_and_verifies_the_previous_installation(tmp_path, monkeypatch, staging_in_install):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP, staging_in_install=staging_in_install)
    before = _tree(s.install)
    s.crash_after_replacement()
    assert s.start_application() == "RECOVERY"
    _wait_until(lambda: s.stage() == "rolled_back", 120, "recovery to finish")
    s.wait_launched("old")
    assert _without(_tree(s.install), "launch.log") == _without(before, "launch.log")
    assert not s.marker.exists()
    _db_untouched(s)
    assert s.start_application() == "NORMAL"
    assert not (s.update_root / "_update_recovery.lock").exists()


def _recovery_must_fail(s: Scenario, expect_untouched: dict):
    assert s.start_application() == "RECOVERY"
    _wait_until(lambda: s.stage() == "recovery_failed", 180, "recovery_failed")
    s.wait_launched("old") if "old" in expect_untouched.get("launch", []) else None
    assert _without(_tree(s.install), "launch.log") == _without(expect_untouched["tree"], "launch.log")
    _db_untouched(s)
    # startup is now blocked with a message, never looping and never relaunching recovery
    for _ in range(3):
        assert s.start_application().startswith("BLOCKED True")
    assert s.journal()["recovery_attempts"] == 1


def test_missing_backup_fails_closed_without_modifying_installation_or_data(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP)
    s.crash_after_replacement()
    import shutil
    shutil.rmtree(s.backup_dir()[0])
    _recovery_must_fail(s, {"tree": _tree(s.install)})


def test_corrupt_backup_is_never_restored_over_the_installation(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP)
    s.crash_after_replacement()
    (s.backup_dir()[0] / "_internal" / "lib" / "core.dll").write_bytes(b"CORRUPTED")
    _recovery_must_fail(s, {"tree": _tree(s.install)})


def test_missing_verify_helper_during_recovery_fails_closed(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP)
    s.crash_after_replacement()
    (s.update_root / "_verify_update_tree.ps1").unlink()
    _recovery_must_fail(s, {"tree": _tree(s.install)})


def test_locked_file_during_recovery_fails_closed_and_does_not_loop(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP)
    s.crash_after_replacement()
    holder = _hold(s.install / "_internal" / "lib" / "core.dll", "Read")
    try:
        assert s.start_application() == "RECOVERY"
        _wait_until(lambda: s.stage() == "recovery_failed", 180, "recovery_failed")
    finally:
        _stop_proc(holder)
    assert s.journal()["recovery_attempts"] == 1
    for _ in range(3):
        assert s.start_application().startswith("BLOCKED True")
    assert s.journal()["recovery_attempts"] == 1
    _db_untouched(s)


def test_missing_recovery_script_after_replacement_blocks_with_message(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP)
    s.crash_after_replacement()
    (s.update_root / "_DyeMasterPro_recovery.bat").unlink()
    assert s.start_application().startswith("BLOCKED True")
    assert s.stage() == "recovery_failed"
    _db_untouched(s)


def test_user_can_clear_a_failed_update_after_reinstalling(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch, new_app=BAD_NEW_APP)
    s.crash_after_replacement()
    (s.update_root / "_DyeMasterPro_recovery.bat").unlink()
    assert s.start_application().startswith("BLOCKED True")
    from app.update_transaction import reset_blocked_state
    reset_blocked_state(s.update_root, "test reset")
    assert s.start_application() == "NORMAL"
    _db_untouched(s)


# =============================================================== process handling

def test_stop_script_ends_only_processes_running_from_the_install_directory(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch).prepare()
    ps_exe = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    inside = s.install / "hung.exe"
    inside.write_bytes(ps_exe.read_bytes())
    sleeper_args = ["-NoProfile", "-NonInteractive", "-Command", "Start-Sleep -Seconds 120"]
    inside_proc = subprocess.Popen([str(inside), *sleeper_args],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    outside_proc = subprocess.Popen([str(ps_exe), *sleeper_args],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1)
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(s.update_root / "_stop_install_processes.ps1"), "-InstallDir", str(s.install)],
                       stdin=subprocess.DEVNULL, check=True, timeout=120)
        _wait_until(lambda: inside_proc.poll() is not None, 30, "hung process to be stopped")
        assert outside_proc.poll() is None, "processes outside the install dir must be left alone"
    finally:
        for p in (inside_proc, outside_proc):
            _stop_proc(p)


def test_verify_script_accepts_python_manifests_with_nested_mixed_case_paths(tmp_path, monkeypatch):
    s = Scenario(tmp_path, monkeypatch).prepare()
    from app.update_transaction import create_verified_backup
    (s.install / "_internal" / "Lib" / "Sub Dir").mkdir(parents=True)
    (s.install / "_internal" / "Lib" / "Sub Dir" / "Python312.DLL").write_bytes(b"dll")
    backup = tmp_path / "py-backup"
    create_verified_backup(s.install, backup)
    verify = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
              str(s.update_root / "_verify_update_tree.ps1"), "-Source", str(backup), "-Backup", str(s.install),
              "-ManifestPath", str(backup / "_backup_manifest.json"), "-RequireManifest"]
    assert subprocess.run(verify, stdin=subprocess.DEVNULL, timeout=120).returncode == 0
    (s.install / "_internal" / "lib" / "core.dll").write_bytes(b"tampered")
    assert subprocess.run(verify, stdin=subprocess.DEVNULL, timeout=120).returncode != 0
