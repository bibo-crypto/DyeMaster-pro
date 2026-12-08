"""TRIPWIRE for the installer and the auto-update system.

These tests pin the exact generated update/rollback helper scripts, the installer definition, the
build/release contract and the CI gates.  They exist so that unrelated future changes cannot silently
alter how DyeMaster Pro is installed or updated.

If a test here fails and the change is INTENTIONAL:
  1. run the real Windows integration tests (`pytest -m windows` on Windows / the Windows CI job),
  2. regenerate the golden files:  UPDATE_GOLDEN=1 python -m pytest tests/test_install_update_contract.py
  3. review the golden diff in the pull request like production code.
"""
import inspect
import os
from pathlib import Path
import re

import pytest
import yaml

pytest.importorskip("tkinter")

import app.updater as updater
import app.update_transaction as transaction

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _check_golden(name: str, produced: bytes):
    path = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.mkdir(exist_ok=True)
        path.write_bytes(produced)
        pytest.skip(f"golden file {name} regenerated")
    assert path.exists(), f"missing golden file {name}; run with UPDATE_GOLDEN=1 once and review it"
    assert _lf(produced) == _lf(path.read_bytes()), (
        f"{name} no longer matches its golden copy. The installation/update contract changed - "
        "see the instructions at the top of tests/test_install_update_contract.py")


# Canonical inputs (always Windows-style; the builders use ntpath so the output is identical on any OS).
CANONICAL = dict(
    install_dir=r"C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro", exe_name="DyeMasterPro.exe", pid=4242,
    backup_dir=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242",
    success_marker=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_success_4242.marker",
    journal_script=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1",
    verify_script=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1",
    stop_script=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_stop_install_processes.ps1",
    new_exe_dir=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_staging\extracted\DyeMasterPro",
    staging_dir=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_staging",
    exclude_file=r"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_exclude.txt",
    pending_restore_marker=r"C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt",
)


def _update_bat() -> str:
    return updater._build_update_bat(**CANONICAL)


# ------------------------------------------------------------------ golden (exact text)

def test_golden_update_helper_batch():
    _check_golden("update_helper.bat", _update_bat().encode("ascii"))


def test_golden_recovery_helper_batch(tmp_path):
    out = tmp_path / "recovery.bat"
    updater._write_recovery_bat(
        str(out), CANONICAL["install_dir"], CANONICAL["backup_dir"], CANONICAL["journal_script"],
        CANONICAL["verify_script"], CANONICAL["exe_name"], stop_script=CANONICAL["stop_script"],
        pending_restore_marker=CANONICAL["pending_restore_marker"])
    _check_golden("recovery_helper.bat", out.read_bytes())


@pytest.mark.parametrize("name,writer,args", [
    ("update_journal.ps1", updater._write_journal_script, (r"C:\U\_update_transaction.json",)),
    ("verify_update_tree.ps1", updater._write_verify_script, ()),
    ("stop_install_processes.ps1", updater._write_stop_script, ()),
])
def test_golden_powershell_helpers(tmp_path, name, writer, args):
    out = tmp_path / name
    writer(str(out), *args)
    _check_golden(name, out.read_bytes())


def test_golden_xcopy_exclude_list(tmp_path):
    out = tmp_path / "exclude.txt"
    updater._write_exclude_file(str(out), CANONICAL["new_exe_dir"])
    _check_golden("update_exclude.txt", out.read_bytes())


def test_golden_installer_definition():
    _check_golden("installer.iss", (ROOT / "installer.iss").read_bytes())


# ------------------------------------------------------------------ semantic invariants of the helper

def test_update_helper_safety_invariants():
    bat = _update_bat()
    lines = bat.split("\r\n")
    index = {k: next(i for i, l in enumerate(lines) if k in l) for k in
             ("-Stage backup_verified", "-Stage replacement_started", "xcopy", "-Stage launch_started",
              "start \"\" /D", ":ROLLBACK", ":ABORT")}
    assert index["-Stage backup_verified"] < index["-Stage replacement_started"] < index["xcopy"]
    assert index["xcopy"] < index["-Stage launch_started"]
    # nothing before replacement may jump to ROLLBACK; nothing after may jump to ABORT
    before = lines[:index["xcopy"]]
    after = lines[index["xcopy"]:index[":ROLLBACK"]]
    assert not any("goto ROLLBACK" in l for l in before)
    assert not any("goto ABORT" in l for l in after)
    # every journal write is checked, and every failure jump records WHY
    for i, line in enumerate(lines):
        if "_update_journal.ps1" in line and "-Stage" in line and not any(
                stage in line for stage in ("rollback_started", "rolled_back", "recovery_failed", "aborted", "confirmed")):
            assert "%ERRORLEVEL%" in lines[i + 1], f"unchecked journal write: {line}"
        if re.search(r"goto (ABORT|ROLLBACK)\)?$", line) and "%ATTEMPTS%" not in line:
            assert "FAIL_REASON" in line or "RESTORE_ERROR" in line, f"failure without a reason: {line}"
    # the verified backup is never deleted or overwritten
    assert 'rmdir /S /Q "%BACKUP_DIR%"' not in bat and "%BACKUP_DIR%.previous" in bat
    assert not any(l.startswith("del ") and "BACKUP_DIR" in l for l in lines)
    # rollback verifies the backup BEFORE it touches the installation
    assert bat.index("-RequireManifest") < bat.index("robocopy \"%BACKUP_DIR%\"")
    # user data is excluded from every copy
    for fragment in ("*.db", "*.sqlite", "\\data\"", "\\logs\"", "\\settings\""):
        assert fragment in bat
    # every tree verification reports WHY it failed into updater.log
    verify_lines = [l for l in lines if "_verify_update_tree.ps1" in l]
    assert len(verify_lines) == 4 and all("-LogPath" in l for l in verify_lines)
    # exactly one place relaunches per outcome and the success handshake variable is cleared before relaunch
    assert bat.count('set "DYEMASTER_UPDATE_SUCCESS_MARKER="') >= 3


def test_update_timing_defaults_are_pinned():
    sig = inspect.signature(updater._build_update_bat).parameters
    assert sig["max_start_attempts"].default == 120      # patience for a slow first start (antivirus scan)
    assert sig["crash_grace_attempts"].default == 8      # quick rollback when the new process is gone
    assert sig["max_wait_attempts"].default == 180
    assert sig["settle_seconds"].default == 5
    assert sig["backup_attempts"].default == 3 and sig["backup_retry_wait_seconds"].default == 5


# ------------------------------------------------------------------ transaction/state machine

def test_transaction_contract_is_pinned():
    assert transaction.PROTECTED_DIRS == {"data", "backups", "logs", "exports", "settings", "userdata", "user_data"}
    assert transaction.PROTECTED_SUFFIXES == {".db", ".sqlite", ".sqlite3"}
    assert transaction.TERMINAL_STAGES == {"confirmed", "rolled_back", "aborted"}
    assert transaction.RECOVERY_BLOCKED_STAGES == {"recovery_failed"}
    assert transaction.RECOVERY_MAX_ATTEMPTS == 3
    assert updater.UPDATE_FAILURE_REASON_NAME == "_update_failure_reason.txt"


# ------------------------------------------------------------------ release / version authority

def test_release_contract_is_pinned():
    release = (ROOT / "app" / "release.py").read_text(encoding="utf-8")
    assert "DyeMasterPro.exe" in release
    build = (ROOT / "BUILD.bat").read_text(encoding="utf-8")
    assert 'set "RELEASE_ZIP=dist\\DyeMasterPro.zip"' in build
    assert "python -m PyInstaller DyeMasterPro.spec --clean --noconfirm" in build
    source = inspect.getsource(updater.AppUpdater.__init__)
    assert '"bibo-crypto"' in source and '"DyeMaster-pro"' in source and "releases/latest" in source


def test_installer_contract_is_pinned():
    iss = (ROOT / "installer.iss").read_text(encoding="utf-8")
    for needle in ("AppId={{E2A5D7B8-2F77-49D5-9B7D-5D7E706D4E91}", "PrivilegesRequired=lowest",
                   "DefaultDirName={localappdata}\\Programs\\{#MyAppName}",
                   "OutputBaseFilename=DyeMasterPro_Setup-{#MyAppVersion}",
                   "MyAppVersion GetEnv(\"DYE_MASTER_VERSION\")", "recursesubdirs createallsubdirs"):
        assert needle in iss, needle
    run_line = next(l for l in iss.splitlines() if l.startswith("Filename:") and "postinstall" in l)
    assert "unchecked" in run_line and "skipifsilent" in run_line and "runasoriginaluser" in run_line
    # the launch is gated on the executable being READABLE (an antivirus hold shows up as CreateProcess code 5)
    assert "Check: CanLaunchNow" in run_line
    assert sum(1 for l in iss.splitlines() if l.strip() == "[Run]") == 1 and "[Code]" in iss
    for needle in ("function WaitUntilReadable", "GetSHA1OfFile(FileName)", "CurStep = ssPostInstall",
                   "Executable readable after installation", "function CanLaunchNow"):
        assert needle in iss, needle
    assert "PrivilegesRequired=lowest" in iss and "PrivilegesRequiredOverridesAllowed" not in iss


def test_pyinstaller_spec_contract_is_pinned():
    spec = (ROOT / "DyeMasterPro.spec").read_text(encoding="utf-8")
    assert "contents_directory='.'" in spec and "console=False" in spec
    assert "upx=True" not in spec and spec.count("upx=False") >= 2
    assert "icon=['icon.ico']" in spec and "version=VERSION_RESOURCE" in spec
    assert "COLLECT(" in spec           # onedir build, not onefile


# ------------------------------------------------------------------ CI gates

def test_ci_gates_cannot_be_removed():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    assert all(job.get("timeout-minutes") for job in jobs.values()), "every CI job needs a timeout"
    windows = next(job for job in jobs.values() if "windows" in str(job.get("runs-on", "")))
    steps = " ".join(str(step.get("run", "")) + " " + str(step.get("name", "")) for step in windows["steps"])
    for required in ("-m windows", "BUILD.bat", "Start-MpScan", "installer", "DyeMasterPro_Setup",
                     "/LOG=", "Executable readable after installation", "Zone.Identifier", "AccessControlType",
                     "unins000.exe", "ci-uninstall-sentinel", "python3*.dll"):
        assert required in steps, f"Windows CI no longer runs/checks: {required}"
    assert "update-manifest" not in steps and "signing" not in steps.lower()
