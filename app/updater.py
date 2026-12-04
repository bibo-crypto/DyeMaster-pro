"""
In-app updater for PyInstaller --onedir builds.

GitHub Release format expected:
  - Asset: main.zip  (contains the full onedir folder: main.exe + _internal/ + DLLs)
  - Asset: version.txt  (optional, plain text version number)

Update flow:
  1. Download main.zip into a staging folder next to the current exe
  2. Extract zip into staging/_new_version/
  3. Write a .bat that:
       a) Waits for this process to exit (tasklist loop)
       b) Renames current folder contents to .old
       c) Moves new contents into place
       d) Launches new main.exe
       e) Cleans up .old files and itself
"""

import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import zipfile

import requests
from app.release import canonical_version, validate_release_zip, version_key
from app.update_transaction import (
    JOURNAL_NAME,
    PROTECTED_DIRS,
    PROTECTED_SUFFIXES,
    RECOVERY_BLOCKED_STAGES,
    RECOVERY_LOCK_NAME,
    TERMINAL_STAGES,
    begin_journal,
    read_journal,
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


def _write_journal_script(path: str, journal_path: str) -> None:
    content = f'''param([Parameter(Mandatory=$true)][string]$Stage)
$journal = {_ps_quote(journal_path)}
if (!(Test-Path -LiteralPath $journal)) {{ exit 2 }}
$data = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
$data.stage = $Stage
$data.updated_at = [DateTime]::UtcNow.ToString("o")
$tmp = "$journal.tmp"
$data | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tmp -Encoding UTF8
Move-Item -LiteralPath $tmp -Destination $journal -Force
$log = Join-Path (Join-Path (Split-Path -Parent $journal) 'logs') 'updater.log'
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null
Add-Content -LiteralPath $log -Value ("[" + [DateTime]::UtcNow.ToString("o") + "] stage=" + $Stage)
if (@('confirmed','rolled_back','aborted') -contains $Stage) {{
  Remove-Item -LiteralPath (Join-Path (Split-Path -Parent $journal) '_update_recovery.lock') -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath (Join-Path (Split-Path -Parent $journal) '_update_transaction.lock') -Force -ErrorAction SilentlyContinue
}}
'''
    with open(path, "w", encoding="utf-8", newline="\r\n") as stream:
        stream.write(content)


def _write_verify_script(path: str) -> None:
    content = r'''param([Parameter(Mandatory=$true)][string]$Source, [Parameter(Mandatory=$true)][string]$Backup, [string]$ManifestPath, [switch]$RequireManifest)
function Protected([string]$Relative) {
  $parts = $Relative -split '[\\/]'
  foreach ($part in $parts) { if (@('data','backups','logs','exports','settings','userdata','user_data') -contains $part.ToLowerInvariant()) { return $true } }
  $lower = $Relative.ToLowerInvariant()
  return $lower.EndsWith('.db') -or $lower.EndsWith('.sqlite') -or $lower.EndsWith('.sqlite3')
}
function Manifest([string]$Root) {
  $result = @{}
  Get-ChildItem -LiteralPath $Root -File -Recurse | ForEach-Object {
    $relative = $_.FullName.Substring($Root.Length).TrimStart([char[]]"\\/")
    if (!(Protected $relative) -and $_.Name -ne '_backup_manifest.json') {
      $result[$relative.Replace('/',[char]92).ToLowerInvariant()] = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
    }
  }
  return $result
}
$sourceManifest = Manifest $Source
$backupManifest = Manifest $Backup
if ($ManifestPath) {
  if (Test-Path -LiteralPath $ManifestPath) {
    $expected = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
    $expectedProperties = @($expected.PSObject.Properties)
    if ($expectedProperties.Count -ne $sourceManifest.Count) { exit 1 }
    foreach ($property in $expectedProperties) {
      $key = ([string]$property.Name).Replace('/',[char]92).ToLowerInvariant()
      $expectedHash = [string]$property.Value
      if (!$sourceManifest.ContainsKey($key) -or $sourceManifest[$key] -ne $expectedHash) { exit 1 }
    }
  } elseif ($RequireManifest) {
    exit 1
  } else {
    $sourceManifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8
  }
}
if ($sourceManifest.Count -ne $backupManifest.Count) { exit 1 }
foreach ($key in $sourceManifest.Keys) { if (!$backupManifest.ContainsKey($key) -or $sourceManifest[$key] -ne $backupManifest[$key]) { exit 1 } }
exit 0
'''
    with open(path, "w", encoding="utf-8", newline="\r\n") as stream:
        stream.write(content)


def _write_recovery_bat(path: str, install_dir: str, backup_dir: str, journal_script: str, verify_script: str, exe_name: str) -> None:
    lines = [
        "@echo off", "setlocal", "",
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage recovery_started',
        f'robocopy "{backup_dir}" "{install_dir}" /MIR /XD "data" "backups" "logs" "exports" "settings" "userdata" "user_data" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >nul',
        'if errorlevel 8 (echo RECOVERY_ROBOCOPY_FAILED& goto RECOVERY_FAILED)',
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{verify_script}" -Source "{backup_dir}" -Backup "{install_dir}" -ManifestPath "{os.path.join(backup_dir, "_backup_manifest.json")}" -RequireManifest',
        'if errorlevel 1 (echo RECOVERY_VERIFY_FAILED& goto RECOVERY_FAILED)',
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage rolled_back',
        f'start "" /D "{install_dir}" "{exe_name}"',
        'goto CLEANUP', "", ":RECOVERY_FAILED",
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage recovery_failed',
        ":CLEANUP", "endlocal", "",
    ]
    with open(path, "w", encoding="ascii", errors="replace", newline="\r\n") as stream:
        stream.write("\r\n".join(lines))


class UpdateRecoveryBlocked(RuntimeError):
    """Raised when startup must not continue into an unverified installation."""


def recover_interrupted_update() -> bool:
    """Start idempotent recovery for an unfinished transaction, if one exists."""
    root = _get_user_update_root()
    state = read_journal(root)
    if state is None and os.path.isfile(os.path.join(root, JOURNAL_NAME)):
        raise UpdateRecoveryBlocked("Transaction journal is corrupt and startup is blocked")
    if not state or state.get("stage") in TERMINAL_STAGES:
        return False
    if state.get("stage") in RECOVERY_BLOCKED_STAGES:
        raise UpdateRecoveryBlocked("Previous update recovery failed; installation remains blocked")
    marker = os.environ.get("DYEMASTER_UPDATE_SUCCESS_MARKER", "").strip()
    if marker and os.path.abspath(marker) == os.path.abspath(str(state.get("success_marker", ""))):
        return False
    if os.path.isfile(str(state.get("success_marker", ""))):
        write_journal(root, stage="confirmed")
        return False
    stage = state.get("stage")
    pre_replacement = stage in {"prepared", "backup_started", "backup_verified"}
    recovery_bat = str(state.get("recovery_bat", ""))
    if not recovery_bat or not os.path.isfile(recovery_bat):
        if pre_replacement:
            write_journal(root, stage="aborted", error="recovery helper missing before replacement")
            return False
        write_journal(root, stage="recovery_failed", error="recovery helper missing after replacement started")
        raise UpdateRecoveryBlocked("Recovery helper is unavailable after replacement started")
    if pre_replacement:
        write_journal(root, stage="aborted", error="update interrupted before replacement")
        return False
    recovery_lock = os.path.join(root, RECOVERY_LOCK_NAME)
    try:
        fd = os.open(recovery_lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError as exc:
        raise UpdateRecoveryBlocked("Another recovery helper is already running") from exc
    try:
        write_journal(root, stage="recovery_requested")
        subprocess.Popen(["cmd.exe", "/C", recovery_bat], close_fds=True)
        return True
    except Exception as exc:
        try:
            os.remove(recovery_lock)
        except OSError:
            pass
        write_journal(root, stage="recovery_failed", error=f"could not launch recovery helper: {exc}")
        raise UpdateRecoveryBlocked("Recovery helper could not be launched") from exc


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

            if db_backup_path:
                _write_pending_restore(db_backup_path)

            install_dir = _get_install_dir()          # e.g. E:\dist\main
            exe_name    = os.path.basename(sys.executable)   # main.exe
            exe_stem    = os.path.splitext(exe_name)[0]      # main

            # Staging paths – all inside install_dir (same NTFS volume)
            install_writable = _is_dir_writable(install_dir)
            staging_root = install_dir if install_writable else _get_user_update_root()
            os.makedirs(staging_root, exist_ok=True)
            update_root = _get_user_update_root()
            os.makedirs(update_root, exist_ok=True)

            staging_dir  = os.path.join(staging_root, "_update_staging")
            zip_path     = os.path.join(staging_dir, "update.zip")
            extract_dir  = os.path.join(staging_dir, "extracted")
            bat_path     = os.path.join(update_root, f"_{exe_stem}_update.bat")

            # Clean up old staging
            for path in (bat_path,):
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except Exception:
                    pass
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

            # ── Build the batch updater ──────────────────────────────── #
            # Keep a complete copy of the old installation until the new
            # process confirms startup.  This is deliberately a batch helper
            # because the running Windows executable must exit before files
            # can be replaced.

            pid = os.getpid()
            backup_dir = os.path.join(_get_user_update_root(), f"_update_backup_{pid}")
            if os.path.realpath(backup_dir).startswith(os.path.realpath(install_dir) + os.sep):
                backup_dir = os.path.join(os.path.dirname(install_dir), f".DyeMasterPro_backup_{pid}")
            success_marker = os.path.join(_get_user_update_root(), f"_update_success_{pid}.marker")
            journal_path = os.path.join(_get_user_update_root(), "_update_transaction.json")
            journal_script = os.path.join(_get_user_update_root(), "_update_journal.ps1")
            verify_script = os.path.join(_get_user_update_root(), "_verify_update_tree.ps1")
            recovery_bat = os.path.join(_get_user_update_root(), f"_{exe_stem}_recovery.bat")
            _write_journal_script(journal_script, journal_path)
            _write_verify_script(verify_script)
            _write_recovery_bat(recovery_bat, install_dir, backup_dir, journal_script, verify_script, exe_name)
            exclude_file = os.path.join(update_root, "_update_exclude.txt")
            with open(exclude_file, "w", encoding="ascii", newline="\r\n") as stream:
                stream.write("\\data\\\r\n\\backups\\\r\n\\logs\\\r\n\\exports\\\r\n\\settings\\\r\n\\userdata\\\r\n\\user_data\\\r\n.db\r\n.sqlite\r\n.sqlite3\r\n")
            begin_journal(
                update_root,
                install_dir=install_dir,
                backup_dir=backup_dir,
                version=canonical_version(latest_version),
                pid=pid,
                recovery_bat=recovery_bat,
            )
            write_journal(
                update_root,
                success_marker=success_marker,
                journal_script=journal_script,
                verify_script=verify_script,
                staged_dir=new_exe_dir,
            )

            bat = [
                "@echo off",
                "setlocal",
                f'cd /D "{install_dir}"',
                f'set "BACKUP_DIR={backup_dir}"',
                f'set "NEW_BACKUP_DIR={backup_dir}.tmp"',
                f'set "SUCCESS_MARKER={success_marker}"',
                'set "DEPLOY_STARTED=0"',
                "",
                ":: ── Wait for old process to exit ──────────────────────────",
                ":WAIT",
                f'  tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul 2>&1',
                "  if not errorlevel 1 (",
                "    ping 127.0.0.1 -n 2 -w 1000 >nul",
                "    goto WAIT",
                "  )",
                ":: Extra settle – wait for Windows to release file handles",
                "ping 127.0.0.1 -n 5 -w 1000 >nul",
                "",
                ":: ── Backup the complete current installation ───────────────",
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage backup_started',
                'if exist "%NEW_BACKUP_DIR%" rmdir /S /Q "%NEW_BACKUP_DIR%"',
                'robocopy "' + install_dir + '" "%NEW_BACKUP_DIR%" /E /XD "%BACKUP_DIR%" "%NEW_BACKUP_DIR%" "_update_staging" "data" "backups" "logs" "exports" "settings" "userdata" "user_data" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >nul',
                'if errorlevel 8 (echo ERROR: Could not back up current installation.& goto ABORT)',
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{verify_script}" -Source "{install_dir}" -Backup "%NEW_BACKUP_DIR%" -ManifestPath "%NEW_BACKUP_DIR%\\_backup_manifest.json"',
                'if errorlevel 1 (echo ERROR: Backup verification failed.& goto ABORT)',
                'if exist "%BACKUP_DIR%" move /Y "%BACKUP_DIR%" "%BACKUP_DIR%.previous" >nul',
                'move /Y "%NEW_BACKUP_DIR%" "%BACKUP_DIR%" >nul',
                'if errorlevel 1 (echo ERROR: Could not activate verified backup.& goto ABORT)',
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage backup_verified',
                "",
                ":: ── Copy new files into place ───────────────────────────────",
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage replacement_started',
                'set "DEPLOY_STARTED=1"',
                f'xcopy /E /Y /I /Q "{new_exe_dir}\\*" "{install_dir}\\" /EXCLUDE:"{os.path.join(update_root, "_update_exclude.txt")}" >nul',
                'if errorlevel 1 (echo ERROR: Copy failed - rolling back.& goto ROLLBACK)',
                f'if not exist "{exe_name}" (',
                '  echo ERROR: New exe not found after copy.',
                '  goto ROLLBACK',
                ')',
                "",
                ":: ── Launch and wait for main.py startup confirmation ───────",
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage launch_started',
                'set "DYEMASTER_UPDATE_SUCCESS_MARKER=%SUCCESS_MARKER%"',
                f'start "" /D "{install_dir}" "{exe_name}"',
                'set /a ATTEMPTS=0',
                ':WAIT_SUCCESS',
                'if exist "%SUCCESS_MARKER%" goto SUCCESS',
                'set /a ATTEMPTS+=1',
                'if %ATTEMPTS% GEQ 30 goto ROLLBACK',
                'ping 127.0.0.1 -n 2 -w 1000 >nul',
                'goto WAIT_SUCCESS',
                "",
                ":ROLLBACK",
                'echo Update failed; restoring the previous installation.',
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage rollback_started',
                'if exist "%BACKUP_DIR%" robocopy "%BACKUP_DIR%" "' + install_dir + '" /MIR /XD "%BACKUP_DIR%" "_update_staging" "data" "backups" "logs" "exports" "settings" "userdata" "user_data" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >nul',
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{verify_script}" -Source "%BACKUP_DIR%" -Backup "{install_dir}" -ManifestPath "%BACKUP_DIR%\\_backup_manifest.json" -RequireManifest',
                'if errorlevel 1 (echo ERROR: Rollback verification failed.& goto ABORT)',
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage rolled_back',
                'goto CLEANUP',
                "",
                ":SUCCESS",
                'echo Update startup confirmed.',
                f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{journal_script}" -Stage confirmed',
                "goto CLEANUP",
                "",
                ":ABORT",
                "echo Update aborted before deployment.",
                'if "%DEPLOY_STARTED%"=="0" powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + journal_script + '" -Stage aborted',
                'if "%DEPLOY_STARTED%"=="1" powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + journal_script + '" -Stage recovery_failed',
                ":CLEANUP",
                f'if exist "{staging_dir}" rmdir /S /Q "{staging_dir}"',
                'if exist "%SUCCESS_MARKER%" del /F /Q "%SUCCESS_MARKER%"',
                'del /F /Q "%~f0"',
                "endlocal",
            ]

            bat_content = "\r\n".join(bat) + "\r\n"
            with open(bat_path, "w", encoding="ascii", errors="replace") as bf:
                bf.write(bat_content)

            # ── Launch batch ─────────────────────────────────────────── #
            try:
                if install_writable:
                    subprocess.Popen(
                        ["cmd.exe", "/C", bat_path],
                        cwd=install_dir,
                        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
                        close_fds=True,
                    )
                else:
                    # Protected install path (Program Files): require elevation for file replacement.
                    rc = ctypes.windll.shell32.ShellExecuteW(
                        None,
                        "runas",
                        "cmd.exe",
                        f'/C "{bat_path}"',
                        install_dir,
                        0,
                    )
                    if int(rc) <= 32:
                        raise RuntimeError(
                            "Failed to start elevated updater (UAC denied or unavailable)."
                        )
            except Exception as launch_exc:
                write_journal(update_root, stage="aborted", error=f"helper launch failed: {launch_exc}")
                raise
            return True   # caller must immediately call sys.exit(0)

        except Exception as exc:
            try:
                if progress_win:
                    progress_win.destroy()
            except Exception:
                pass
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
                if any(part.casefold() in PROTECTED_DIRS for part in parts) or os.path.splitext(parts[-1])[1].casefold() in PROTECTED_SUFFIXES:
                    raise ValueError(f"Protected user-data path in ZIP: {member.filename!r}")
                mode = (member.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValueError(f"Symlink ZIP member is not allowed: {member.filename!r}")
                target = os.path.realpath(os.path.join(root, *name.split("/")))
                if target != root and not target.startswith(root + os.sep):
                    raise ValueError(f"Unsafe ZIP member path: {member.filename!r}")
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
