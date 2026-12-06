"""
In-app updater for PyInstaller --onedir builds.

GitHub Release format expected:
  - Asset: main.zip  (contains the full onedir folder: main.exe + _internal/ + DLLs)
  - Asset: version.txt  (optional, plain text version number)

Update flow:
  1. Download and validate the complete release ZIP.
  2. Stage a copy of the small standalone DyeMasterUpdater.exe.
  3. Let that updater wait for this process, verify a backup, mirror the new
     application tree, preserve user data, verify startup, and roll back on failure.
"""

import ctypes
import hashlib
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
import zipfile

import requests
from app.release import canonical_version, is_protected_member, payload_depth, validate_release_zip, version_key
from app.update_transaction import (
    JOURNAL_NAME,
    PROTECTED_DIRS,
    RECOVERY_BLOCKED_STAGES,
    RECOVERY_MAX_ATTEMPTS,
    STAGING_DIRNAME,
    TERMINAL_STAGES,
    HELPER_STALE_SECONDS,
    RecoveryLockHeld,
    acquire_recovery_lock,
    assert_can_begin,
    begin_journal,
    journal_age_seconds,
    owns_active_transaction,
    prune_old_backups,
    process_is_alive,
    read_journal,
    release_recovery_lock,
    reset_blocked_state,
    set_recovery_lock_owner,
    write_journal,
)
from ui.theme_tokens import show_on_top


# ─────────────────────────────────────────────────────────────────────────── #

def _get_install_dir() -> str:
    """Folder that contains the running executable (works for onedir & onefile)."""
    return os.path.dirname(os.path.abspath(sys.executable))


def _is_dir_writable(path: str) -> bool:
    """Best-effort check whether current user can write in target directory."""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".write_test_{os.getpid()}.tmp")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def _needs_elevation(install_dir: str) -> bool:
    """Return whether the standalone updater needs UAC to replace the install tree."""
    probe = os.path.join(install_dir, f".dyemaster_write_test_{os.getpid()}.tmp")
    try:
        with open(probe, "w", encoding="ascii") as stream:
            stream.write("x")
        os.remove(probe)
        return False
    except OSError:
        return True


def _start_standalone_updater(zip_path: str, install_dir: str, update_root: str, version: str) -> Path:
    """Stage and start DyeMasterUpdater.exe; no cmd.exe/PowerShell helper is generated."""
    installed = os.path.join(install_dir, "DyeMasterUpdater.exe")
    if not os.path.isfile(installed):
        raise RuntimeError(f"The installed updater is missing: {installed}")
    stage = tempfile.mkdtemp(prefix="DyeMaster_Update_")
    staged = os.path.join(stage, "DyeMasterUpdater.exe")
    try:
        shutil.copy2(installed, staged)
        marker = os.path.join(stage, "updater_started.ok")
        backup = os.path.join(update_root, f"_update_backup_{os.getpid()}")
        args = ["--zip", zip_path, "--install-dir", install_dir, "--backup-dir", backup,
                "--version", canonical_version(version), "--parent-pid", str(os.getpid()),
                "--started-marker", marker, "--lock-file", os.path.join(update_root, "update.lock")]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if _needs_elevation(install_dir):
            if sys.platform != "win32":
                raise RuntimeError("Administrator approval is required for this installation.")
            params = " ".join('"' + a.replace('"', '\\"') + '"' for a in args)
            result = ctypes.windll.shell32.ShellExecuteW(None, "runas", staged, params, stage, 1)
            if int(result) <= 32:
                raise RuntimeError(f"Windows refused to start the updater (ShellExecute code {int(result)}).")
        else:
            subprocess.Popen([staged, *args], cwd=stage, creationflags=flags, close_fds=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Path(stage)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def _get_user_update_root() -> str:
    """Per-user writable folder used for updater staging and batch file."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "DyeMasterPro")


def _get_pending_restore_marker() -> str:
    """Marker file that points to DB backup to restore after updater launches new version."""
    try:
        from app.config import BACKUP_DIR
        os.makedirs(BACKUP_DIR, exist_ok=True)
        return os.path.join(BACKUP_DIR, "pending_update_restore.txt")
    except Exception:
        return os.path.join(_get_user_update_root(), "pending_update_restore.txt")


def _write_pending_restore(backup_path: str):
    marker = _get_pending_restore_marker()
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(backup_path or "")
    except Exception:
        pass


def _clear_pending_restore():
    marker = _get_pending_restore_marker()
    try:
        if os.path.exists(marker):
            os.remove(marker)
    except Exception:
        pass


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _bq(value) -> str:
    """Escape a value for use inside a double-quoted token of a .bat file."""
    return str(value).replace("%", "%%")


_PROTECTED_NAMES = sorted(PROTECTED_DIRS)


def _xd(*roots: str) -> str:
    """robocopy /XD arguments: protected folders at the ROOT of each given tree only.

    ``roots`` are already escaped for a .bat file (or BAT variables).  Using full
    paths (not bare names) keeps same-named folders deep inside bundled packages
    updatable and restorable.
    """
    return " ".join(f'"{root}\\{name}"' for root in roots for name in _PROTECTED_NAMES)


_ROBOCOPY_XF = "_backup_manifest.json *.db *.sqlite *.sqlite3"
_ROBOCOPY_OPTS = "/R:3 /W:2 /NFL /NDL /NJH /NJS /NP"
UPDATE_FAILURE_REASON_NAME = "_update_failure_reason.txt"
_PS = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File"


def _write_journal_script(path: str, journal_path: str) -> None:
    """PowerShell helper that records a stage. Exits non-zero on ANY failure so
    the batch files can refuse to continue without a durable journal."""
    content = f'''param([Parameter(Mandatory=$true)][string]$Stage)
$ErrorActionPreference = 'Stop'
try {{
  $journal = {_ps_quote(journal_path)}
  if (!(Test-Path -LiteralPath $journal)) {{ exit 2 }}
  $data = $null
  for ($i = 0; $i -lt 3 -and $null -eq $data; $i++) {{
    try {{ $data = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json }} catch {{ Start-Sleep -Milliseconds 300 }}
  }}
  if ($null -eq $data) {{ exit 3 }}
  $data | Add-Member -NotePropertyName stage -NotePropertyValue $Stage -Force
  $data | Add-Member -NotePropertyName updated_at -NotePropertyValue ([DateTime]::UtcNow.ToString("o")) -Force
  $tmp = "$journal.tmp"
  $data | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tmp -Encoding UTF8
  Move-Item -LiteralPath $tmp -Destination $journal -Force
  $root = Split-Path -Parent $journal
  try {{
    $log = Join-Path (Join-Path $root 'logs') 'updater.log'
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null
    Add-Content -LiteralPath $log -Value ("[" + [DateTime]::UtcNow.ToString("o") + "] stage=" + $Stage)
  }} catch {{ }}
  if (@('confirmed','rolled_back','aborted','recovery_failed') -contains $Stage) {{
    Remove-Item -LiteralPath (Join-Path $root '_update_recovery.lock') -Force -ErrorAction SilentlyContinue
  }}
  if (@('confirmed','rolled_back','aborted') -contains $Stage) {{
    Remove-Item -LiteralPath (Join-Path $root '_update_transaction.lock') -Force -ErrorAction SilentlyContinue
  }}
  exit 0
}} catch {{
  exit 4
}}
'''
    with open(path, "w", encoding="utf-8", newline="\r\n") as stream:
        stream.write(content)


def _write_verify_script(path: str) -> None:
    content = r'''param([Parameter(Mandatory=$true)][string]$Source, [Parameter(Mandatory=$true)][string]$Backup, [string]$ManifestPath, [string]$DiagnosticsPath, [switch]$RequireManifest)
$ErrorActionPreference = 'Stop'
function Normalize([string]$Relative) { return $Relative.Replace('/','\').ToLowerInvariant() }
function Protected([string]$Relative) {
  $parts = $Relative -split '[\\/]'
  if (@('data','backups','logs','exports','settings','userdata','user_data') -contains $parts[0].ToLowerInvariant()) { return $true }
  $lower = $Relative.ToLowerInvariant()
  return $lower.EndsWith('.db') -or $lower.EndsWith('.sqlite') -or $lower.EndsWith('.sqlite3')
}
function FileSha256([string]$Path) {
  $stream = [System.IO.File]::OpenRead($Path)
  try {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
      return ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToLowerInvariant()
    } finally {
      $sha.Dispose()
    }
  } finally {
    $stream.Dispose()
  }
}
function Manifest([string]$Root) {
  $result = @{}
  $rootFull = (Get-Item -LiteralPath (Resolve-Path -LiteralPath $Root).ProviderPath -Force).FullName.TrimEnd('\')
  Get-ChildItem -LiteralPath $rootFull -File -Recurse -Force | ForEach-Object {
    $relative = $_.FullName.Substring($rootFull.Length).TrimStart([char[]]"\/")
    if (!(Protected $relative) -and $_.Name -ne '_backup_manifest.json') {
      $result[(Normalize $relative)] = FileSha256 $_.FullName
    }
  }
  return $result
}
try {
  $sourceManifest = Manifest $Source
  $backupManifest = Manifest $Backup
  if ($ManifestPath) {
    if (Test-Path -LiteralPath $ManifestPath) {
      $expected = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
      $expectedMap = @{}
      foreach ($prop in $expected.PSObject.Properties) { $expectedMap[(Normalize $prop.Name)] = [string]$prop.Value }
      if ($expectedMap.Count -ne $sourceManifest.Count -or $expectedMap.Count -eq 0) { exit 1 }
      foreach ($key in $expectedMap.Keys) { if (!$sourceManifest.ContainsKey($key) -or $sourceManifest[$key] -ne $expectedMap[$key]) { exit 1 } }
    } elseif ($RequireManifest) {
      exit 1
    } else {
      if ($sourceManifest.Count -eq 0) { exit 1 }
      $sourceManifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8
    }
  }
  $missing = @($sourceManifest.Keys | Where-Object { !$backupManifest.ContainsKey($_) })
  $extra = @($backupManifest.Keys | Where-Object { !$sourceManifest.ContainsKey($_) })
  $different = @($sourceManifest.Keys | Where-Object { $backupManifest.ContainsKey($_) -and $sourceManifest[$_] -ne $backupManifest[$_] })
  if ($DiagnosticsPath -and (($sourceManifest.Count -ne $backupManifest.Count) -or $missing.Count -or $extra.Count -or $different.Count)) {
    @(
      "source=$($sourceManifest.Count) backup=$($backupManifest.Count)",
      "missing=$($missing -join ';')",
      "extra=$($extra -join ';')",
      "different=$($different -join ';')"
    ) | Set-Content -LiteralPath $DiagnosticsPath -Encoding UTF8
  }
  if ($sourceManifest.Count -ne $backupManifest.Count) { exit 1 }
  foreach ($key in $sourceManifest.Keys) { if (!$backupManifest.ContainsKey($key) -or $sourceManifest[$key] -ne $backupManifest[$key]) { exit 1 } }
  exit 0
} catch {
  if ($DiagnosticsPath) { "verify-error=$($_.Exception.Message)" | Set-Content -LiteralPath $DiagnosticsPath -Encoding UTF8 }
  exit 1
}
'''
    with open(path, "w", encoding="utf-8", newline="\r\n") as stream:
        stream.write(content)


def _write_stop_script(path: str) -> None:
    """Stops only processes whose executable lives inside the install directory."""
    content = r'''param([Parameter(Mandatory=$true)][string]$InstallDir)
$root = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\') + '\'
foreach ($proc in Get-Process -ErrorAction SilentlyContinue) {
  if ($proc.Id -eq $PID) { continue }
  $exe = $null
  try { $exe = $proc.Path } catch { }
  if ($exe -and $exe.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
    try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop } catch { }
  }
}
Start-Sleep -Milliseconds 500
exit 0
'''
    with open(path, "w", encoding="utf-8", newline="\r\n") as stream:
        stream.write(content)


def _write_bat(path: str, lines: list[str]) -> None:
    with open(path, "w", encoding="ascii", errors="replace", newline="") as stream:
        stream.write("\r\n".join(lines) + "\r\n")


def _write_recovery_bat(path: str, install_dir: str, backup_dir: str, journal_script: str, verify_script: str,
                        exe_name: str, *, stop_script: str | None = None, pending_restore_marker: str = "") -> None:
    """Idempotent restore of the last verified backup.

    The backup is verified against its own manifest BEFORE the installation is
    touched, so a corrupt/missing backup can never overwrite a working tree.
    ``%1`` (optional) is the PID of the process that requested recovery.
    """
    manifest = ntpath.join(backup_dir, "_backup_manifest.json")
    jr = lambda stage: f'{_PS} "{_bq(journal_script)}" -Stage {stage}'
    lines = [
        "@echo off", "setlocal EnableExtensions",
        'set "TARGET_PID=%~1"',
        'set /a WAITS=0',
        ":WAIT_PID",
        'if "%TARGET_PID%"=="" goto PID_DONE',
        'tasklist /FI "PID eq %TARGET_PID%" <nul 2>nul | find "%TARGET_PID%" >nul 2>&1',
        "if errorlevel 1 goto PID_DONE",
        "set /a WAITS+=1",
        "if %WAITS% GEQ 60 goto PID_DONE",
        'ping 127.0.0.1 -n 2 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1"',
        "goto WAIT_PID",
        ":PID_DONE",
        jr("recovery_started"),
    ]
    if stop_script:
        lines.append(f'{_PS} "{_bq(stop_script)}" -InstallDir "{_bq(install_dir)}"')
    lines += [
        f'{_PS} "{_bq(verify_script)}" -Source "{_bq(backup_dir)}" -Backup "{_bq(backup_dir)}" -ManifestPath "{_bq(manifest)}" -RequireManifest',
        'if not "%ERRORLEVEL%"=="0" goto RECOVERY_FAILED',
        f'robocopy "{_bq(backup_dir)}" "{_bq(install_dir)}" /MIR /IS /IT /XD "{_bq(backup_dir)}" "_update_staging" {_xd(_bq(install_dir), _bq(backup_dir))} /XF {_ROBOCOPY_XF} {_ROBOCOPY_OPTS} >nul',
        "if errorlevel 8 goto RECOVERY_FAILED",
        f'{_PS} "{_bq(verify_script)}" -Source "{_bq(backup_dir)}" -Backup "{_bq(install_dir)}" -ManifestPath "{_bq(manifest)}" -RequireManifest',
        'if not "%ERRORLEVEL%"=="0" goto RECOVERY_FAILED',
        jr("rolled_back"),
    ]
    if pending_restore_marker:
        lines.append(f'if exist "{_bq(pending_restore_marker)}" del /F /Q "{_bq(pending_restore_marker)}"')
    lines += [
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER="',
        f'start "" /D "{_bq(install_dir)}" "{_bq(exe_name)}"',
        "goto CLEANUP", "",
        ":RECOVERY_FAILED",
        jr("recovery_failed"),
        "rem Relaunch so the application can tell the user what happened.",
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER="',
        f'start "" /D "{_bq(install_dir)}" "{_bq(exe_name)}"',
        ":CLEANUP",
        "(goto) 2>nul & exit /b 0",
    ]
    _write_bat(path, lines)


def _build_update_bat(*, install_dir: str, exe_name: str, pid: int, backup_dir: str, success_marker: str,
                      journal_script: str, verify_script: str, stop_script: str, new_exe_dir: str,
                      staging_dir: str, exclude_file: str, pending_restore_marker: str = "",
                      settle_seconds: int = 5, max_start_attempts: int = 120, max_wait_attempts: int = 180,
                      crash_grace_attempts: int = 8) -> str:
    """Return the text of the update helper batch file.

    Safety properties (each exercised by tests/test_windows_update_integration.py):
      * every journal write is checked; ``replacement_started`` is a hard gate,
      * the previous verified backup is never deleted or overwritten,
      * pre-replacement failure -> ``aborted`` and the untouched app is relaunched,
      * post-replacement failure -> processes stopped, backup verified, installation
        restored, verified, ``rolled_back`` and the old app is relaunched,
      * if restoring is impossible -> ``recovery_failed`` and the app is relaunched
        only so it can show the user a clear message,
      * user data/SQLite files are excluded from every copy and never touched.
    """
    inst, bk = _bq(install_dir), _bq(backup_dir)
    jr = lambda stage: f'{_PS} "{_bq(journal_script)}" -Stage {stage}'
    manifest = f"{bk}\\_backup_manifest.json"
    exclude_dir = ntpath.dirname(exclude_file)
    exclude_name = ntpath.basename(exclude_file)
    if exclude_dir:
        copy_lines = [
            f'pushd "{_bq(exclude_dir)}"',
            f'xcopy /E /Y /I /Q "{_bq(new_exe_dir)}\\*" "{inst}\\" /EXCLUDE:{_bq(exclude_name)} >nul',
            "if errorlevel 1 (popd & set \"FAIL_REASON=Copying the new files failed with exit code %ERRORLEVEL%\"& echo ERROR: Copy failed - rolling back.& goto ROLLBACK)",
            "popd",
        ]
    else:
        copy_lines = [
            f'xcopy /E /Y /I /Q "{_bq(new_exe_dir)}\\*" "{inst}\\" /EXCLUDE:{_bq(exclude_name)} >nul',
            "if errorlevel 1 (set \"FAIL_REASON=Copying the new files failed with exit code %ERRORLEVEL%\"& echo ERROR: Copy failed - rolling back.& goto ROLLBACK)",
        ]
    settle_line = (
        f'ping 127.0.0.1 -n {int(settle_seconds) + 1} -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds {int(settle_seconds)}"'
        if int(settle_seconds) > 0
        else "rem no settle delay"
    )
    new_exe = _bq(ntpath.join(new_exe_dir, exe_name))
    update_root_dir = ntpath.dirname(journal_script)
    logs_dir = ntpath.join(update_root_dir, "logs")
    log_file = ntpath.join(logs_dir, "updater.log")
    reason_file = ntpath.join(update_root_dir, UPDATE_FAILURE_REASON_NAME)
    backup_diagnostics = ntpath.join(logs_dir, "backup_verification.txt")
    lines = [
        "@echo off", "setlocal EnableExtensions",
        f'cd /D "{inst}"',
        f'set "BACKUP_DIR={bk}"',
        f'set "NEW_BACKUP_DIR={bk}.tmp"',
        f'set "SUCCESS_MARKER={_bq(success_marker)}"',
        'set "FAIL_REASON=Unknown reason"',
        'set "RESTORE_ERROR=Unknown reason"',
        f'if not exist "{_bq(logs_dir)}" mkdir "{_bq(logs_dir)}" >nul 2>&1',
        f'if exist "{_bq(reason_file)}" del /F /Q "{_bq(reason_file)}"',
        f'>>"{_bq(log_file)}" echo [%DATE% %TIME%] update.bat: started for {inst}',
        "",
        "rem -- wait for the old process to exit (bounded) --",
        "set /a WAITS=0",
        ":WAIT",
        f'tasklist /FI "PID eq {int(pid)}" <nul 2>nul | find "{int(pid)}" >nul 2>&1',
        "if errorlevel 1 goto WAIT_DONE",
        "set /a WAITS+=1",
        f"if %WAITS% GEQ {int(max_wait_attempts)} (set \"FAIL_REASON=the application did not exit\"& echo ERROR: the application did not exit.& goto ABORT)",
        'ping 127.0.0.1 -n 2 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1"',
        "goto WAIT",
        ":WAIT_DONE",
        settle_line,
        "",
        "rem -- verified backup of the complete current installation --",
        'set /a BACKUP_ATTEMPTS=0',
        ":BACKUP_ATTEMPT",
        'set /a BACKUP_ATTEMPTS+=1',
        jr("backup_started"),
        'if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ABORT)',
        'if exist "%NEW_BACKUP_DIR%" rmdir /S /Q "%NEW_BACKUP_DIR%"',
        f'robocopy "{inst}" "%NEW_BACKUP_DIR%" /E /XD "%BACKUP_DIR%" "%NEW_BACKUP_DIR%" "_update_staging" {_xd(inst)} /XF {_ROBOCOPY_XF} {_ROBOCOPY_OPTS} >nul',
        "if errorlevel 8 (set \"FAIL_REASON=Could not back up current installation\"& echo ERROR: Could not back up current installation.& goto ABORT)",
        f'{_PS} "{_bq(verify_script)}" -Source "{inst}" -Backup "%NEW_BACKUP_DIR%" -ManifestPath "%NEW_BACKUP_DIR%\\_backup_manifest.json" -DiagnosticsPath "{_bq(backup_diagnostics)}"',
        'if not "%ERRORLEVEL%"=="0" (if %BACKUP_ATTEMPTS% LSS 3 (echo WARNING: Backup verification failed; retrying after antivirus/file scan delay.& rmdir /S /Q "%NEW_BACKUP_DIR%" >nul 2>&1& ping 127.0.0.1 -n 4 -w 1000 >nul 2>&1& goto BACKUP_ATTEMPT) else (set "FAIL_REASON=Backup verification failed after 3 attempts; see backup_verification.txt"& echo ERROR: Backup verification failed after 3 attempts.& goto ABORT))',
        'if exist "%BACKUP_DIR%" (',
        '  if exist "%BACKUP_DIR%.previous" (set "FAIL_REASON=previous backup slot is occupied"& echo ERROR: previous backup slot is occupied.& goto ABORT)',
        '  move /Y "%BACKUP_DIR%" "%BACKUP_DIR%.previous" >nul',
        "  if errorlevel 1 (set \"FAIL_REASON=Could not preserve the previous backup\"& echo ERROR: Could not preserve the previous backup.& goto ABORT)",
        ")",
        'move /Y "%NEW_BACKUP_DIR%" "%BACKUP_DIR%" >nul',
        "if errorlevel 1 (set \"FAIL_REASON=Could not activate verified backup\"& echo ERROR: Could not activate verified backup.& goto ABORT)",
        jr("backup_verified"),
        'if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ABORT)',
        "",
        "rem -- point of no return: the journal MUST say so before any file changes --",
        jr("replacement_started"),
        'if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ABORT)',
        *copy_lines,
        f'if not exist "{inst}\\{_bq(exe_name)}" (set "FAIL_REASON=New exe not found after copy"& echo ERROR: New exe not found after copy.& goto ROLLBACK)',
        f'fc /b "{new_exe}" "{inst}\\{_bq(exe_name)}" >nul 2>&1',
        "if errorlevel 1 (set \"FAIL_REASON=New exe was not installed\"& echo ERROR: New exe was not installed.& goto ROLLBACK)",
        "",
        "rem -- launch and wait for the new version to confirm startup --",
        jr("launch_started"),
        'if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ROLLBACK)',
        'if exist "%SUCCESS_MARKER%" del /F /Q "%SUCCESS_MARKER%"',
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER=%SUCCESS_MARKER%"',
        f'start "" /D "{inst}" "{_bq(exe_name)}"',
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER="',
        f'>>"{_bq(log_file)}" echo [%DATE% %TIME%] update.bat: new version launched; waiting for it to confirm startup',
        "set /a ATTEMPTS=0",
        ":WAIT_SUCCESS",
        'if exist "%SUCCESS_MARKER%" goto SUCCESS',
        "set /a ATTEMPTS+=1",
        f'if %ATTEMPTS% GEQ {int(max_start_attempts)} (set "FAIL_REASON=The new version did not confirm startup in time"& goto ROLLBACK)',
        f"if %ATTEMPTS% LSS {int(crash_grace_attempts)} goto WAIT_SUCCESS_SLEEP",
        "rem after a short grace period: if the new process is gone (crashed or blocked by an antivirus) roll back now;",
        "rem otherwise keep waiting - a slow first start while the antivirus scans the new files is normal",
        f'tasklist /FI "IMAGENAME eq {_bq(exe_name)}" <nul 2>nul | find /I "{_bq(exe_name)}" >nul 2>&1',
        'if errorlevel 1 (set "FAIL_REASON=The new version exited or was blocked before it finished starting - an antivirus may be holding it for analysis"& goto ROLLBACK)',
        ":WAIT_SUCCESS_SLEEP",
        'ping 127.0.0.1 -n 2 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1"',
        "goto WAIT_SUCCESS",
        "",
        ":SUCCESS",
        "echo Update startup confirmed.",
        jr("confirmed"),
        f'>>"{_bq(log_file)}" echo [%DATE% %TIME%] update.bat: update confirmed',
        "goto CLEANUP",
        "",
        ":ROLLBACK",
        "echo Update failed; restoring the previous installation.",
        jr("rollback_started"),
        f'{_PS} "{_bq(stop_script)}" -InstallDir "{inst}"',
        f'if not exist "{manifest}" (set "FAIL_REASON=no verified backup available"& echo ERROR: no verified backup available.& goto ROLLBACK_FAILED)',
        f'{_PS} "{_bq(verify_script)}" -Source "%BACKUP_DIR%" -Backup "%BACKUP_DIR%" -ManifestPath "{manifest}" -RequireManifest',
        'if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=Backup failed verification; refusing to restore from it"& echo ERROR: Backup failed verification; refusing to restore from it.& goto ROLLBACK_FAILED)',
        f'robocopy "%BACKUP_DIR%" "{inst}" /MIR /XD "%BACKUP_DIR%" "_update_staging" {_xd(inst, "%BACKUP_DIR%")} /XF {_ROBOCOPY_XF} {_ROBOCOPY_OPTS} >nul',
        "if errorlevel 8 (set \"FAIL_REASON=Restoring the previous installation failed\"& echo ERROR: Restoring the previous installation failed.& goto ROLLBACK_FAILED)",
        f'{_PS} "{_bq(verify_script)}" -Source "%BACKUP_DIR%" -Backup "{inst}" -ManifestPath "{manifest}" -RequireManifest',
        'if "%ERRORLEVEL%"=="0" goto ROLLBACK_VERIFIED',
        f'robocopy "%BACKUP_DIR%" "{inst}" /MIR /IS /IT /XD "%BACKUP_DIR%" "_update_staging" {_xd(inst, "%BACKUP_DIR%")} /XF {_ROBOCOPY_XF} {_ROBOCOPY_OPTS} >nul',
        "if errorlevel 8 (set \"FAIL_REASON=Restoring the previous installation failed\"& echo ERROR: Restoring the previous installation failed.& goto ROLLBACK_FAILED)",
        f'{_PS} "{_bq(verify_script)}" -Source "%BACKUP_DIR%" -Backup "{inst}" -ManifestPath "{manifest}" -RequireManifest',
        'if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=Rollback verification failed"& echo ERROR: Rollback verification failed.& goto ROLLBACK_FAILED)',
        ":ROLLBACK_VERIFIED",
        jr("rolled_back"),
        f'>"{_bq(reason_file)}" echo %FAIL_REASON%',
        f'>>"{_bq(log_file)}" echo [%DATE% %TIME%] update.bat: rolled back - %FAIL_REASON%',
    ]
    if pending_restore_marker:
        lines.append(f'if exist "{_bq(pending_restore_marker)}" del /F /Q "{_bq(pending_restore_marker)}"')
    lines += [
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER="',
        f'start "" /D "{inst}" "{_bq(exe_name)}"',
        "goto CLEANUP",
        "",
        ":ROLLBACK_FAILED",
        jr("recovery_failed"),
        f'>"{_bq(reason_file)}" echo %FAIL_REASON% - then restoring the previous version failed: %RESTORE_ERROR%',
        f'>>"{_bq(log_file)}" echo [%DATE% %TIME%] update.bat: ROLLBACK FAILED - %FAIL_REASON% / %RESTORE_ERROR%',
        "rem Relaunch only so the application can show the user a clear message.",
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER="',
        f'start "" /D "{inst}" "{_bq(exe_name)}"',
        "goto CLEANUP",
        "",
        ":ABORT",
        "echo Update aborted before any installation file was changed.",
        jr("aborted"),
        f'>"{_bq(reason_file)}" echo %FAIL_REASON%',
        f'>>"{_bq(log_file)}" echo [%DATE% %TIME%] update.bat: aborted before any file was changed - %FAIL_REASON%',
    ]
    if pending_restore_marker:
        lines.append(f'if exist "{_bq(pending_restore_marker)}" del /F /Q "{_bq(pending_restore_marker)}"')
    lines += [
        'set "DYEMASTER_UPDATE_SUCCESS_MARKER="',
        f'start "" /D "{inst}" "{_bq(exe_name)}"',
        "",
        ":CLEANUP",
        f'if exist "{_bq(staging_dir)}" rmdir /S /Q "{_bq(staging_dir)}"',
        'if exist "%SUCCESS_MARKER%" del /F /Q "%SUCCESS_MARKER%"',
        '(goto) 2>nul & del /F /Q "%~f0"',
    ]
    return "\r\n".join(lines) + "\r\n"


def _write_exclude_file(path: str, new_exe_dir: str) -> None:
    """xcopy /EXCLUDE list.  xcopy matches these as substrings of the SOURCE path, so
    protected folders are listed as full paths under the staged payload root."""
    lines = [ntpath.join(new_exe_dir, name) + "\\" for name in _PROTECTED_NAMES] + [".db", ".sqlite", ".sqlite3"]
    with open(path, "w", encoding="ascii", errors="strict", newline="") as stream:
        stream.write("\r\n".join(lines) + "\r\n")


def _prepare_update_transaction(*, update_root: str, install_dir: str, exe_name: str, exe_stem: str,
                                new_exe_dir: str, staging_dir: str, pid: int, version: str,
                                pending_restore_marker: str = "", **bat_options) -> str:
    """Begin the journal, write every helper script and return the update .bat path.

    Used by the application AND by the real Windows integration tests, so the
    tests execute exactly the scripts the application generates.  The journal is
    begun first: it refuses a second concurrent update, so the helper scripts of
    an in-flight transaction are never overwritten.
    """
    lowered_source = new_exe_dir.lower()
    if any(token in lowered_source for token in (".db", ".sqlite")) or not new_exe_dir.isascii():
        # xcopy /EXCLUDE does substring matching on the source path (and the exclude
        # file is ASCII): such a path would silently skip files, so refuse up front.
        raise RuntimeError("The update staging path is not safe for the installer helper: " + new_exe_dir)
    backup_dir = os.path.join(update_root, f"_update_backup_{pid}")
    if os.path.realpath(backup_dir).startswith(os.path.realpath(install_dir) + os.sep):
        backup_dir = os.path.join(os.path.dirname(install_dir), f".DyeMasterPro_backup_{pid}")
    success_marker = os.path.join(update_root, f"_update_success_{pid}.marker")
    journal_file = os.path.join(update_root, "_update_transaction.json")
    journal_script = os.path.join(update_root, "_update_journal.ps1")
    verify_script = os.path.join(update_root, "_verify_update_tree.ps1")
    stop_script = os.path.join(update_root, "_stop_install_processes.ps1")
    recovery_bat = os.path.join(update_root, f"_{exe_stem}_recovery.bat")
    exclude_file = os.path.join(update_root, "_update_exclude.txt")
    bat_path = os.path.join(update_root, f"_{exe_stem}_update.bat")

    begin_journal(update_root, install_dir=install_dir, backup_dir=backup_dir, version=version,
                  pid=pid, recovery_bat=recovery_bat)
    try:
        os.remove(os.path.join(update_root, UPDATE_FAILURE_REASON_NAME))
    except OSError:
        pass
    write_journal(
        update_root,
        success_marker=success_marker, journal_script=journal_script, verify_script=verify_script,
        stop_script=stop_script, staged_dir=new_exe_dir, staging_dir=staging_dir,
        pending_restore_marker=pending_restore_marker,
    )
    _write_journal_script(journal_script, journal_file)
    _write_verify_script(verify_script)
    _write_stop_script(stop_script)
    _write_recovery_bat(recovery_bat, install_dir, backup_dir, journal_script, verify_script, exe_name,
                        stop_script=stop_script, pending_restore_marker=pending_restore_marker)
    _write_exclude_file(exclude_file, new_exe_dir)
    bat_text = _build_update_bat(
        install_dir=install_dir, exe_name=exe_name, pid=pid, backup_dir=backup_dir,
        success_marker=success_marker, journal_script=journal_script, verify_script=verify_script,
        stop_script=stop_script, new_exe_dir=new_exe_dir, staging_dir=staging_dir,
        exclude_file=exclude_file, pending_restore_marker=pending_restore_marker, **bat_options,
    )
    with open(bat_path, "w", encoding="ascii", errors="replace", newline="") as stream:
        stream.write(bat_text)
    return bat_path


class UpdateRecoveryBlocked(RuntimeError):
    """Raised when startup must not continue into an unverified installation.

    ``resettable`` means the user may explicitly accept the risk (for example
    after reinstalling) and clear the failed-update state.
    """

    def __init__(self, message: str, resettable: bool = False):
        super().__init__(message)
        self.resettable = resettable


_PRE_REPLACEMENT_STAGES = {"prepared", "backup_started", "backup_verified"}


def _cleanup_aborted_transaction(state: dict) -> None:
    """Remove leftovers of a transaction that never modified the installation."""
    staging = str(state.get("staging_dir", ""))
    if staging and os.path.basename(os.path.normpath(staging)) == STAGING_DIRNAME:
        shutil.rmtree(staging, ignore_errors=True)
    _clear_pending_restore()


def recover_interrupted_update() -> bool:
    """Start idempotent recovery for an unfinished transaction, if one exists.

    Returns True when a recovery helper was launched (the caller must exit).
    Returns False when startup may continue normally.  Raises
    UpdateRecoveryBlocked when starting would be unsafe or a helper is working.
    """
    root = _get_user_update_root()
    state = read_journal(root)
    if state is None and os.path.isfile(os.path.join(root, JOURNAL_NAME)):
        raise UpdateRecoveryBlocked("The update transaction journal is corrupt.", resettable=True)
    if not state:
        return False
    stage = state.get("stage")
    if stage in {"aborted", "rolled_back"}:
        # The database is never restored after a failed/rolled-back update.
        _clear_pending_restore()
        return False
    if stage in TERMINAL_STAGES:
        return False
    if stage in RECOVERY_BLOCKED_STAGES:
        raise UpdateRecoveryBlocked("A previous update could not be rolled back safely.", resettable=True)
    marker = os.environ.get("DYEMASTER_UPDATE_SUCCESS_MARKER", "").strip()
    if marker and os.path.abspath(marker) == os.path.abspath(str(state.get("success_marker", ""))):
        return False
    if os.path.isfile(str(state.get("success_marker", ""))):
        write_journal(root, stage="confirmed")
        return False
    if process_is_alive(state.get("helper_pid")) and journal_age_seconds(root) < HELPER_STALE_SECONDS:
        raise UpdateRecoveryBlocked("An update is still being installed. Please wait a moment and start the application again.")
    if stage in _PRE_REPLACEMENT_STAGES:
        # No installation file was modified: abort and start normally.
        write_journal(root, stage="aborted", error="update interrupted before replacement")
        _cleanup_aborted_transaction(state)
        return False
    recovery_bat = str(state.get("recovery_bat", ""))
    if not recovery_bat or not os.path.isfile(recovery_bat):
        write_journal(root, stage="recovery_failed", error="recovery helper missing after replacement started")
        raise UpdateRecoveryBlocked("The recovery helper is missing after the update had started replacing files.", resettable=True)
    attempts = int(state.get("recovery_attempts") or 0) + 1
    if attempts > RECOVERY_MAX_ATTEMPTS:
        write_journal(root, stage="recovery_failed", error=f"recovery abandoned after {RECOVERY_MAX_ATTEMPTS} attempts")
        raise UpdateRecoveryBlocked("Automatic recovery was attempted several times and did not complete.", resettable=True)
    try:
        acquire_recovery_lock(root)
    except RecoveryLockHeld as exc:
        raise UpdateRecoveryBlocked("Another recovery is already running. Please wait a moment and start the application again.") from exc
    try:
        write_journal(root, stage="recovery_requested", recovery_attempts=attempts)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(["cmd.exe", "/C", recovery_bat, str(os.getpid())], close_fds=True, creationflags=flags,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        set_recovery_lock_owner(root, proc.pid)
        return True
    except Exception as exc:
        release_recovery_lock(root)
        write_journal(root, stage="recovery_failed", error=f"could not launch recovery helper: {exc}")
        raise UpdateRecoveryBlocked("The recovery helper could not be launched.", resettable=True) from exc


def prune_superseded_backups() -> list[str]:
    """Best-effort cleanup of old update backups after a confirmed, later startup."""
    if os.environ.get("DYEMASTER_UPDATE_SUCCESS_MARKER", "").strip():
        return []  # the very first start of an updated version: keep everything
    try:
        return prune_old_backups(_get_user_update_root())
    except Exception as exc:
        print(f"[Updater] Backup pruning skipped: {exc}")
        return []


def pop_update_failure_notice() -> str | None:
    """Text explaining WHY the last update was rolled back/aborted (shown once), else None.

    The update helper writes the reason; it is consumed here so the user sees it a single time.
    """
    root = _get_user_update_root()
    standalone = os.path.join(root, "update_failed.txt")
    if os.path.isfile(standalone):
        try:
            with open(standalone, encoding="utf-8-sig", errors="replace") as stream:
                fields = dict(line.split("=", 1) for line in stream.read().splitlines() if "=" in line)
            os.remove(standalone)
        except OSError:
            return None
        version = fields.get("version", "the new version")
        reason = fields.get("reason", "unknown")
        state = fields.get("state", "restored")
        if state == "incomplete":
            outcome = "the previous version could NOT be restored completely"
        else:
            outcome = "the previous working version was restored" if state == "restored" else "nothing was changed"
        return (f"The update to version {version} was not installed: {outcome}. Your data was not changed.\n\n"
                f"Reason: {reason}\n\nDetails: {os.path.join(root, 'logs', 'updater.log')}")
    path = os.path.join(root, UPDATE_FAILURE_REASON_NAME)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            reason = " ".join(stream.read().split())
    except OSError:
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    state = read_journal(root) or {}
    if state.get("stage") not in {"rolled_back", "aborted", "recovery_failed"} or not reason:
        return None
    version = str(state.get("version") or "").strip()
    target = f"version {version}" if version else "the new version"
    outcome = ("the previous working version was restored" if state.get("stage") == "rolled_back"
               else "nothing was changed" if state.get("stage") == "aborted"
               else "the previous version could not be restored automatically")
    text = (f"The update to {target} was not installed: {outcome}. Your data was not changed.\n\n"
            f"Reason: {reason}\n")
    if "antivirus" in reason.lower():
        text += ("\nIf you use an antivirus (for example Avast CyberCapture) it may still be analysing the new "
                 "version. Try the update again after the analysis finishes.\n")
    text += f"\nDetails: {os.path.join(root, 'logs', 'updater.log')}"
    return text


def describe_blocked_recovery(exc: "UpdateRecoveryBlocked") -> str:
    root = _get_user_update_root()
    text = (
        "DyeMaster Pro cannot start because a software update did not finish cleanly.\n\n"
        f"Reason: {exc}\n\n"
        "Your database and user data were NOT modified by the update or recovery.\n"
        f"Update logs: {os.path.join(root, 'logs', 'updater.log')}\n"
    )
    if getattr(exc, "resettable", False):
        text += (
            "\nRecommended: reinstall DyeMaster Pro with the official installer (your data is kept), "
            "then start the application again.\n\n"
            "Choose Yes ONLY if you have reinstalled and want to clear the failed-update state now "
            "and start. Choose No to close the application."
        )
    return text


def handle_blocked_recovery(exc: "UpdateRecoveryBlocked") -> bool:
    """Tell the user why startup is blocked. Returns True if startup may continue."""
    message = describe_blocked_recovery(exc)
    resettable = bool(getattr(exc, "resettable", False))
    try:
        root = tk.Tk()
        root.withdraw()
        try:
            if resettable:
                accepted = bool(messagebox.askyesno("Update recovery", message, icon="warning", parent=root))
            else:
                messagebox.showwarning("Update in progress", message, parent=root)
                accepted = False
        finally:
            root.destroy()
    except Exception:
        try:
            ctypes.windll.user32.MessageBoxW(None, message, "DyeMaster Pro - Update recovery", 0x30)
        except Exception:
            print(message)
        accepted = False
    if accepted:
        reset_blocked_state(_get_user_update_root(), "cleared by user after update recovery failure")
        _clear_pending_restore()
        return True
    return False


# ─────────────────────────────────────────────────────────────────────────── #

class AppUpdater:
    def __init__(self, current_version: str = "1.0.0"):
        self.repo_owner      = "bibo-crypto"
        self.repo_name       = "DyeMaster-pro"
        self.current_version = (current_version or "1.0.0").strip()
        self.api_url = (
            f"https://api.github.com/repos/"
            f"{self.repo_owner}/{self.repo_name}/releases/latest"
        )

    # ── Public API ────────────────────────────────────────────────────── #

    def check_for_updates(self):
        ok, ver, notes, payload = self.get_latest_release()
        if not ok:
            return False, self.current_version, "", None
        return self._is_newer(ver, self.current_version), ver, notes, payload

    def get_latest_release(self):
        try:
            headers  = {"Accept": "application/vnd.github.v3+json"}
            resp     = self._http_get(self.api_url, headers=headers, timeout=15)
            resp.raise_for_status()
            data     = resp.json()
            raw_ver = data.get("tag_name", "")
            ver = canonical_version(raw_ver)
            zip_url, ver_url = self._extract_asset_urls(data)
            if not zip_url:
                return False, self.current_version, "", None
            payload = {
                "zip_url": zip_url,
                "ver_url": ver_url,
                "zip_sha256": self._find_asset_digest(data, zip_url),
            }
            return True, ver, data.get("body", ""), payload
        except Exception as exc:
            print(f"[Updater] get_latest_release: {exc}")
            return False, self.current_version, "", None

    def download_and_install(self, download_info, latest_version, parent_window=None, db_backup_path=None):
        """
        Download the zip release, extract it, then hand off to a .bat for the swap.
        Returns True when the batch updater has been launched.
        Caller must immediately call sys.exit(0).

        db_backup_path: path to database backup to be restored automatically after update.
        """
        marker_written = False
        guard_passed = False
        try:
            if not getattr(sys, "frozen", False):
                messagebox.showwarning(
                    "Update",
                    "Automatic update only works when running as a compiled EXE."
                )
                return False

            zip_url = (
                download_info.get("zip_url")
                if isinstance(download_info, dict) else download_info
            )
            if not zip_url:
                messagebox.showerror("Update Error", "No download URL found in release.")
                _clear_pending_restore()
                return False

            install_dir = _get_install_dir()          # e.g. E:\dist\main
            exe_name    = os.path.basename(sys.executable)   # main.exe
            exe_stem    = os.path.splitext(exe_name)[0]      # main

            # Staging paths – all inside install_dir (same NTFS volume)
            install_writable = _is_dir_writable(install_dir)
            staging_root = install_dir if install_writable else _get_user_update_root()
            os.makedirs(staging_root, exist_ok=True)
            update_root = _get_user_update_root()
            os.makedirs(update_root, exist_ok=True)
            # Refuse a concurrent update BEFORE touching any shared staging/helper file.
            assert_can_begin(update_root)
            if os.path.exists(os.path.join(update_root, "update.lock")):
                raise RuntimeError("Another DyeMaster Pro update is already running")
            guard_passed = True

            staging_dir  = os.path.join(staging_root, "_update_staging")
            zip_path     = os.path.join(staging_dir, "update.zip")
            extract_dir  = os.path.join(staging_dir, "extracted")

            # Clean up old staging
            if os.path.exists(staging_dir):
                shutil.rmtree(staging_dir, ignore_errors=True)
            os.makedirs(staging_dir, exist_ok=True)

            # ── Progress window ──────────────────────────────────────── #
            result_holder  = [None]
            progress_win   = None
            progress_var   = None
            progress_label = None
            speed_label    = None
            eta_label      = None

            try:
                progress_win = tk.Toplevel(parent_window)
                progress_win.title("Downloading Update")
                progress_win.geometry("520x220")
                progress_win.resizable(False, False)
                if parent_window:
                    progress_win.transient(parent_window)
                show_on_top(progress_win, parent_window)
                shell = tk.Frame(progress_win, bg="#f3f7ff", bd=1, relief="solid")
                shell.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

                tk.Label(
                    shell,
                    text="Downloading the new version",
                    font=("Segoe UI", 11, "bold"),
                    fg="#0b1f44",
                    bg="#f3f7ff",
                    pady=8,
                ).pack()

                tk.Label(
                    shell,
                    text="Please wait until the download is completed.",
                    font=("Segoe UI", 9),
                    fg="#3f5178",
                    bg="#f3f7ff",
                ).pack(pady=(0, 8))

                progress_var = tk.DoubleVar(value=0)
                style = ttk.Style(progress_win)
                style.configure(
                    "UpdateBlue.Horizontal.TProgressbar",
                    troughcolor="#d8e6ff",
                    bordercolor="#c2d8ff",
                    lightcolor="#2f8cff",
                    darkcolor="#0a66d0",
                    background="#0a66d0",
                    thickness=18,
                )
                ttk.Progressbar(
                    shell,
                    variable=progress_var,
                    maximum=100,
                    length=460,
                    mode="determinate",
                    style="UpdateBlue.Horizontal.TProgressbar",
                    orient="horizontal",
                ).pack(pady=4, padx=20)

                progress_label = tk.Label(shell, text="Connecting...", font=("Segoe UI", 9, "bold"), fg="#193763", bg="#f3f7ff")
                progress_label.pack()
                speed_label = tk.Label(shell, text="", font=("Segoe UI", 9), fg="#274977", bg="#f3f7ff")
                speed_label.pack()
                eta_label = tk.Label(shell, text="", font=("Segoe UI", 9), fg="#274977", bg="#f3f7ff")
                eta_label.pack()
                progress_win.update()
            except Exception:
                progress_win = None

            import time as _time
            _t0      = _time.monotonic()
            _state   = {"done": 0, "total": 0}
            _speed   = {"b": 0, "t": _t0, "txt": ""}

            def _on_progress(done: int, total: int):
                """Runs in the download thread: only stores numbers (no Tk calls)."""
                _state["done"] = done
                _state["total"] = total

            def _refresh_progress_ui():
                """Runs on the main thread: translate stored numbers into widgets."""
                if not progress_win:
                    return
                done, total = _state["done"], _state["total"]
                now = _time.monotonic()
                dt = now - _speed["t"]
                if dt > 0.4:
                    spd = (done - _speed["b"]) / dt
                    _speed["b"], _speed["t"] = done, now
                    _speed["txt"] = (f"Speed: {spd/1048576:.1f} MB/s" if spd >= 1048576
                                     else f"Speed: {spd/1024:.0f} KB/s")
                if total > 0:
                    pct = done / total * 100
                    elapsed = now - _t0
                    avg = done / elapsed if elapsed > 0 else 0
                    rem = (total - done) / avg if avg > 0 else 0
                    pct_text = f"{pct:.1f}%   -   {done/1048576:.1f} MB / {total/1048576:.1f} MB"
                    eta_text = (f"Time remaining: {rem:.0f} sec" if rem < 60
                                else f"Time remaining: {rem/60:.1f} min") if rem > 0 else ""
                else:
                    pct = (progress_var.get() + 1) % 100
                    pct_text = f"Downloaded: {done//1024} KB"
                    eta_text = ""
                try:
                    if progress_win.winfo_exists():
                        progress_var.set(pct)
                        progress_label.config(text=pct_text)
                        speed_label.config(text=_speed["txt"])
                        eta_label.config(text=eta_text)
                except Exception:
                    pass

            import threading as _threading

            def _do_download():
                try:
                    self._download_file(zip_url, zip_path, progress_callback=_on_progress)
                    result_holder[0] = True
                except Exception as exc:
                    result_holder[0] = exc

            dl_thread = _threading.Thread(target=_do_download, daemon=True, name="DLThread")
            dl_thread.start()
            # Poll on the main thread so the progress window stays responsive
            while dl_thread.is_alive():
                try:
                    if progress_win:
                        _refresh_progress_ui()
                        progress_win.update()
                except Exception:
                    break
                dl_thread.join(timeout=0.05)
            dl_thread.join()

            if progress_win:
                try:
                    progress_win.destroy()
                except Exception:
                    pass

            if isinstance(result_holder[0], Exception):
                messagebox.showerror("Update Error", f"Download failed:\n{result_holder[0]}")
                shutil.rmtree(staging_dir, ignore_errors=True)
                return False
            if result_holder[0] is not True:
                messagebox.showerror("Update Error", "Download did not complete.")
                shutil.rmtree(staging_dir, ignore_errors=True)
                return False

            # ── Validate & extract zip ───────────────────────────────── #
            expected_sha = download_info.get("zip_sha256") if isinstance(download_info, dict) else None
            if not expected_sha:
                messagebox.showerror(
                    "Update Error",
                    "The release ZIP has no SHA-256 digest; the update was cancelled.",
                )
                shutil.rmtree(staging_dir, ignore_errors=True)
                _clear_pending_restore()
                return False
            if type(self)._sha256_of_file(zip_path) != expected_sha:
                messagebox.showerror(
                    "Update Error",
                    "The downloaded update failed its integrity check (SHA-256 mismatch).\n"
                    "The update was cancelled; please try again later.",
                )
                shutil.rmtree(staging_dir, ignore_errors=True)
                _clear_pending_restore()
                return False

            if not zipfile.is_zipfile(zip_path):
                messagebox.showerror("Update Error", "Downloaded file is not a valid ZIP.")
                shutil.rmtree(staging_dir, ignore_errors=True)
                return False

            required_space = max(os.path.getsize(zip_path) * 3, 16 * 1024 * 1024)
            if shutil.disk_usage(staging_root).free < required_space:
                messagebox.showerror("Update Error", "Not enough free disk space to stage this update safely.")
                shutil.rmtree(staging_dir, ignore_errors=True)
                _clear_pending_restore()
                return False

            try:
                # Release packages use the canonical executable name even if
                # an older installation was launched under a legacy name.
                validate_release_zip(zip_path, exe_name="DyeMasterPro.exe")
            except (OSError, ValueError, zipfile.BadZipFile) as exc:
                messagebox.showerror("Update Error", f"Release package validation failed:\n{exc}")
                shutil.rmtree(staging_dir, ignore_errors=True)
                _clear_pending_restore()
                return False

            os.makedirs(extract_dir, exist_ok=True)
            type(self)._safe_extract_zip(zip_path, extract_dir)

            # Find the new exe inside the extracted folder.
            # Supports two layouts:
            #   Layout A: extracted/main.exe  (flat)
            #   Layout B: extracted/main/main.exe  (subfolder = zip root folder)
            new_exe = self._find_exe_in_dir(extract_dir, exe_name)
            if not new_exe:
                messagebox.showerror(
                    "Update Error",
                    f"Could not find {exe_name} inside the downloaded ZIP.\n"
                    f"Please make sure the release ZIP contains the correct files."
                )
                shutil.rmtree(staging_dir, ignore_errors=True)
                return False

            # If release executable name differs, create a copy with current executable name.
            try:
                if os.path.basename(new_exe).lower() != exe_name.lower():
                    normalized = os.path.join(os.path.dirname(new_exe), exe_name)
                    shutil.copy2(new_exe, normalized)
                    new_exe = normalized
            except Exception:
                pass

            new_exe_dir = os.path.dirname(new_exe)   # folder containing new exe

            # The GitHub Release tag is the sole version source. Ignore any
            # version.txt carried by the ZIP and overwrite it before deployment.
            ver_target_in_staging = os.path.join(new_exe_dir, "version.txt")
            with open(ver_target_in_staging, "w", encoding="utf-8") as vf:
                vf.write(canonical_version(latest_version) + "\n")

            # ── Launch the standalone updater ─────────────────────────
            # The updater is a small independently frozen EXE.  It is staged
            # outside the install tree so it can replace the installed tree
            # without replacing a running copy of itself.
            if db_backup_path:
                _write_pending_restore(db_backup_path)
                marker_written = True
            updater_stage = _start_standalone_updater(
                zip_path, install_dir, update_root, canonical_version(latest_version)
            )
            return True   # caller must immediately call sys.exit(0)

        except Exception as exc:
            try:
                if progress_win:
                    progress_win.destroy()
            except Exception:
                pass
            owned = False
            try:
                owned = guard_passed and owns_active_transaction(_get_user_update_root(), os.getpid())
                if owned:
                    # We own this transaction: close it so the next start is clean.
                    write_journal(_get_user_update_root(), stage="aborted", error=f"update preparation failed: {exc}")
            except Exception:
                pass
            if marker_written or owned:
                _clear_pending_restore()
            messagebox.showerror("Update Error", f"Failed to prepare update:\n{exc}")
            return False

    # ── Internal helpers ──────────────────────────────────────────────── #

    @staticmethod
    def _safe_extract_zip(zip_path: str, destination: str) -> None:
        """Extract a release ZIP without allowing files outside destination.

        Release archives are external input.  In addition to rejecting absolute
        and ``..`` paths, reject Unix symlink entries because a symlink can
        otherwise escape the destination after extraction.
        """
        root = os.path.realpath(destination)
        with zipfile.ZipFile(zip_path, "r") as archive:
            seen = set()
            member_names: list[str] = []
            for member in archive.infolist():
                name = member.filename.replace("\\", "/")
                if not name or name.startswith("/") or re.match(r"^[A-Za-z]:/", name):
                    raise ValueError(f"Unsafe ZIP member path: {member.filename!r}")
                normalized = name.rstrip("/")
                parts = [part for part in normalized.split("/") if part]
                if ".." in parts or not normalized:
                    raise ValueError(f"Unsafe ZIP member path: {member.filename!r}")
                key = normalized.casefold()
                if key in seen:
                    raise ValueError(f"Duplicate ZIP member path: {member.filename!r}")
                seen.add(key)
                member_names.append(normalized)
                mode = (member.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValueError(f"Symlink ZIP member is not allowed: {member.filename!r}")
                target = os.path.realpath(os.path.join(root, *name.split("/")))
                if target != root and not target.startswith(root + os.sep):
                    raise ValueError(f"Unsafe ZIP member path: {member.filename!r}")
            depth = payload_depth(member_names)
            for member_name in member_names:
                if is_protected_member(member_name.split("/"), depth):
                    raise ValueError(f"Protected user-data path in ZIP: {member_name!r}")
            archive.extractall(root)

    def _find_exe_in_dir(self, root: str, exe_name: str) -> str | None:
        """
        Search for exe_name inside root, up to 2 levels deep.
        Returns full path or None.
        """
        # Level 0: root/main.exe
        candidate = os.path.join(root, exe_name)
        if os.path.isfile(candidate):
            return candidate
        # Level 1: root/subfolder/main.exe
        try:
            for entry in os.scandir(root):
                if entry.is_dir():
                    candidate = os.path.join(entry.path, exe_name)
                    if os.path.isfile(candidate):
                        return candidate
        except Exception:
            pass

        # Fallback: pick the first executable found (flat or one nested folder).
        try:
            for entry in os.scandir(root):
                if entry.is_file() and entry.name.lower().endswith(".exe"):
                    return entry.path
                if entry.is_dir():
                    for sub in os.scandir(entry.path):
                        if sub.is_file() and sub.name.lower().endswith(".exe"):
                            return sub.path
        except Exception:
            pass
        return None

    def _extract_asset_urls(self, release_data):
        """
        Look for a .zip asset (preferred) that contains the full app folder,
        and optionally a version.txt asset.
        ZIP is required for this updater flow.
        """
        zip_url = None
        ver_url = None

        exe_stem = ""
        try:
            exe_stem = os.path.splitext(os.path.basename(sys.executable))[0].lower()
        except Exception:
            pass

        zip_candidates = []
        exe_candidates = []

        for asset in release_data.get("assets", []):
            raw  = asset.get("name", "")
            name = raw.lower()
            url  = asset.get("browser_download_url")
            if not url:
                continue

            if name == "version.txt":
                ver_url = url

            elif name.endswith(".zip"):
                score = 0
                if exe_stem and exe_stem in name: score += 50
                if name == "dyemasterpro.zip": score += 100
                elif any(t in name for t in ("dyemaster", "main")): score += 20
                zip_candidates.append((score, raw, url))

            elif name.endswith(".exe"):
                score = 0
                if exe_stem and exe_stem in name: score += 50
                if any(t in name for t in ("dyemaster", "main")): score += 20
                if any(b in name for b in ("setup", "installer")): score -= 20
                exe_candidates.append((score, raw, url))

        # Prefer zip over exe (onedir support)
        if zip_candidates:
            zip_candidates.sort(key=lambda x: x[0], reverse=True)
            _, best_name, zip_url = zip_candidates[0]
            print(f"[Updater] selected ZIP: {best_name}")
        elif exe_candidates:
            exe_candidates.sort(key=lambda x: x[0], reverse=True)
            _, best_name, _ = exe_candidates[0]
            print(f"[Updater] EXE asset found but ignored (ZIP required): {best_name}")

        return zip_url, ver_url

    @staticmethod
    def _find_asset_digest(release_data, zip_url):
        """Return the lowercase sha256 hex GitHub reports for the chosen ZIP asset (or None)."""
        for asset in release_data.get("assets", []):
            if asset.get("browser_download_url") == zip_url:
                digest = str(asset.get("digest") or "")
                if digest.lower().startswith("sha256:"):
                    return digest.split(":", 1)[1].strip().lower()
        return None

    @staticmethod
    def _sha256_of_file(path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()

    def _http_get(self, url, **kwargs):
        try:
            return requests.get(url, **kwargs)
        except requests.exceptions.RequestException:
            s = requests.Session()
            s.trust_env = False
            return s.get(url, **kwargs)

    def _download_file(self, url: str, destination: str, progress_callback=None):
        if not str(url).lower().startswith("https://"):
            raise ValueError("Release downloads must use HTTPS")
        tmp     = destination + ".part"
        written = 0
        try:
            with self._http_get(url, stream=True, timeout=(20, 600)) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length", 0))
                with open(tmp, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=256 * 1024):
                        if chunk:
                            fh.write(chunk)
                            written += len(chunk)
                            if progress_callback:
                                progress_callback(written, total)
            if written == 0:
                raise RuntimeError("Downloaded file is empty.")
            if os.path.exists(destination):
                os.remove(destination)
            os.replace(tmp, destination)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            raise

    def _is_newer(self, latest: str, current: str) -> bool:
        try:
            return version_key(latest) > version_key(current)
        except ValueError:
            return False
