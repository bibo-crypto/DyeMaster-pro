import hashlib
from pathlib import Path
import zipfile
from types import SimpleNamespace

import pytest

pytest.importorskip("tkinter")

from app.updater import AppUpdater, UpdateRecoveryBlocked, recover_interrupted_update
from app.update_transaction import RECOVERY_LOCK_NAME, read_journal, write_journal


def test_version_comparison_handles_v_prefix_prereleases_and_invalid_tags():
    updater = AppUpdater("1.2.3")
    assert updater._is_newer("v1.2.4", "1.2.3")
    assert updater._is_newer("1.10", "1.9.9")
    assert updater._is_newer("1.2.3-rc2", "1.2.3-rc1")
    assert updater._is_newer("1.2.3", "1.2.3-rc2")
    assert not updater._is_newer("1.2.3-rc1", "1.2.3")
    assert not updater._is_newer("not-a-version", "1.2.3")


def test_release_asset_digest_and_zip_selection():
    updater = AppUpdater("1.0.0")
    release = {
        "assets": [
            {"name": "DyeMasterPro.zip", "browser_download_url": "https://example.test/app.zip", "digest": "sha256:ABC"},
            {"name": "version.txt", "browser_download_url": "https://example.test/version.txt"},
            {"name": "setup.exe", "browser_download_url": "https://example.test/setup.exe"},
        ]
    }
    zip_url, version_url = updater._extract_asset_urls(release)
    assert zip_url.endswith("app.zip")
    assert version_url.endswith("version.txt")
    assert updater._find_asset_digest(release, zip_url) == "abc"


def test_download_file_rejects_local_file_urls(tmp_path):
    updater = AppUpdater("1.0.0")
    with pytest.raises(ValueError, match="HTTPS"):
        updater._download_file("file:///tmp/update.zip", str(tmp_path / "update.zip"))


def test_safe_extract_zip_rejects_traversal(tmp_path):
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../escaped.txt", "bad")
    with pytest.raises(ValueError, match="Unsafe ZIP"):
        AppUpdater._safe_extract_zip(str(archive), str(tmp_path / "out"))


def test_sha256_helper_and_release_payload_validation(tmp_path):
    payload = tmp_path / "DyeMasterPro"
    payload.mkdir()
    (payload / "DyeMasterPro.exe").write_bytes(b"exe")
    (payload / "version.txt").write_text("1.0.5\n", encoding="utf-8")
    archive = tmp_path / "DyeMasterPro-1.0.5.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(payload / "DyeMasterPro.exe", "DyeMasterPro/DyeMasterPro.exe")
        zf.write(payload / "version.txt", "DyeMasterPro/version.txt")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert AppUpdater._sha256_of_file(str(archive)) == digest


def test_generated_update_batch_retains_rollback_and_startup_handshake(monkeypatch, tmp_path):
    updater = AppUpdater("1.0.0")
    generated = {}

    monkeypatch.setattr("app.updater.sys.frozen", True, raising=False)
    monkeypatch.setattr("app.updater.sys.executable", str(tmp_path / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(tmp_path / "user-updates"))
    monkeypatch.setattr("app.updater._is_dir_writable", lambda path: True)
    monkeypatch.setattr("app.updater._get_install_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.updater.messagebox.showerror", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.updater.messagebox.showwarning", lambda *args, **kwargs: None)
    monkeypatch.setattr(updater, "_download_file", lambda url, destination, progress_callback=None: Path(destination).write_bytes(b"zip"))
    monkeypatch.setattr("app.updater.zipfile.is_zipfile", lambda path: True)
    monkeypatch.setattr("app.updater.AppUpdater._sha256_of_file", lambda path: "digest")
    monkeypatch.setattr("app.updater.validate_release_zip", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.updater.AppUpdater._safe_extract_zip", lambda zip_path, destination: (
        Path(destination, "DyeMasterPro.exe").write_bytes(b"exe"),
        Path(destination, "version.txt").write_text("1.0.5\n", encoding="utf-8"),
    ))
    monkeypatch.setattr("app.updater.AppUpdater._find_exe_in_dir", lambda self, root, exe_name: str(Path(root) / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater.subprocess.CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr("app.updater.subprocess.DETACHED_PROCESS", 0, raising=False)
    class DummyProcess:
        pass
    monkeypatch.setattr("app.updater.subprocess.Popen", lambda args, **kwargs: generated.setdefault("popen", args) or DummyProcess())
    monkeypatch.setattr("app.updater.ctypes.windll", None, raising=False)

    monkeypatch.setattr("app.updater.verify_update_manifest", lambda manifest, version: "digest")
    ok = updater.download_and_install(
        {"zip_url": "https://example.test/update.zip", "zip_sha256": "digest", "update_manifest": {"schema": 1}},
        "1.0.5",
    )
    assert ok is True
    batch_files = list((tmp_path / "user-updates").glob("*_update.bat"))
    assert batch_files
    content = batch_files[0].read_text(encoding="ascii")
    assert "robocopy" in content
    assert ":ROLLBACK" in content and ":SUCCESS" in content and ":ABORT" in content
    assert "DYEMASTER_UPDATE_SUCCESS_MARKER" in content
    assert "if %ATTEMPTS% GEQ 30 goto ROLLBACK" in content
    # A verified backup is never deleted by the helper (only a temp copy is).
    assert 'rmdir /S /Q "%BACKUP_DIR%"' not in content
    assert 'rmdir /S /Q "%BACKUP_DIR%.previous"' not in content
    for stage in ("backup_started", "backup_verified", "replacement_started", "launch_started",
                  "confirmed", "rollback_started", "rolled_back", "aborted", "recovery_failed"):
        assert f"-Stage {stage}" in content
    assert "_verify_update_tree.ps1" in content
    # The journal must record replacement_started (checked) before any file is copied.
    gate = content.index("-Stage replacement_started")
    assert "%ERRORLEVEL%" in content[gate:gate + 200]
    assert gate < content.index("xcopy")
    # No batch block may rely on %VAR% that is modified inside the same block.
    assert "DEPLOY_STARTED" not in content


def test_update_rejects_insufficient_staging_space(monkeypatch, tmp_path):
    updater = AppUpdater("1.0.0")
    monkeypatch.setattr("app.updater.sys.frozen", True, raising=False)
    monkeypatch.setattr("app.updater.sys.executable", str(tmp_path / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(tmp_path / "user-updates"))
    monkeypatch.setattr("app.updater._is_dir_writable", lambda path: True)
    monkeypatch.setattr("app.updater._get_install_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.updater.messagebox.showerror", lambda *args, **kwargs: None)
    monkeypatch.setattr(updater, "_download_file", lambda url, destination, progress_callback=None: Path(destination).write_bytes(b"zip"))
    monkeypatch.setattr("app.updater.zipfile.is_zipfile", lambda path: True)
    monkeypatch.setattr("app.updater.AppUpdater._sha256_of_file", lambda path: "digest")
    monkeypatch.setattr("app.updater.validate_release_zip", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.updater.shutil.disk_usage", lambda path: SimpleNamespace(free=0))

    monkeypatch.setattr("app.updater.verify_update_manifest", lambda manifest, version: "digest")
    assert updater.download_and_install({"zip_url": "https://example.test/update.zip", "zip_sha256": "digest", "update_manifest": {"schema": 1}}, "1.0.5") is False


def test_interrupted_pre_replacement_transaction_is_aborted_without_helper(monkeypatch, tmp_path):
    root = tmp_path / "updates"
    write_journal(root, stage="prepared", success_marker=str(root / "marker"))
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(root))
    assert recover_interrupted_update() is False
    assert read_journal(root)["stage"] == "aborted"


def test_recovery_failure_blocks_startup_and_is_not_retried(monkeypatch, tmp_path):
    root = tmp_path / "updates"
    write_journal(root, stage="replacement_started", recovery_bat=str(root / "missing.bat"))
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(root))
    with pytest.raises(UpdateRecoveryBlocked):
        recover_interrupted_update()
    assert read_journal(root)["stage"] == "recovery_failed"
    with pytest.raises(UpdateRecoveryBlocked):
        recover_interrupted_update()


def test_concurrent_recovery_is_blocked(monkeypatch, tmp_path):
    root = tmp_path / "updates"
    root.mkdir()
    recovery = root / "recovery.bat"
    recovery.write_text("@echo off\n", encoding="ascii")
    write_journal(root, stage="replacement_started", recovery_bat=str(recovery))
    (root / RECOVERY_LOCK_NAME).write_text("active", encoding="ascii")
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(root))
    with pytest.raises(UpdateRecoveryBlocked):
        recover_interrupted_update()


def test_corrupt_transaction_journal_blocks_startup(monkeypatch, tmp_path):
    root = tmp_path / "updates"
    root.mkdir()
    (root / "_update_transaction.json").write_text("not-json", encoding="utf-8")
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(root))
    with pytest.raises(UpdateRecoveryBlocked):
        recover_interrupted_update()


def test_helper_launch_failure_marks_transaction_aborted(monkeypatch, tmp_path):
    updater = AppUpdater("1.0.0")
    update_root = tmp_path / "user-updates"
    monkeypatch.setattr("app.updater.sys.frozen", True, raising=False)
    monkeypatch.setattr("app.updater.sys.executable", str(tmp_path / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater._get_user_update_root", lambda: str(update_root))
    monkeypatch.setattr("app.updater._is_dir_writable", lambda path: True)
    monkeypatch.setattr("app.updater._get_install_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.updater.messagebox.showerror", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.updater.messagebox.showwarning", lambda *args, **kwargs: None)
    monkeypatch.setattr(updater, "_download_file", lambda url, destination, progress_callback=None: Path(destination).write_bytes(b"zip"))
    monkeypatch.setattr("app.updater.zipfile.is_zipfile", lambda path: True)
    monkeypatch.setattr("app.updater.AppUpdater._sha256_of_file", lambda path: "digest")
    monkeypatch.setattr("app.updater.validate_release_zip", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.updater.AppUpdater._safe_extract_zip", lambda zip_path, destination: Path(destination, "DyeMasterPro.exe").write_bytes(b"exe"))
    monkeypatch.setattr("app.updater.AppUpdater._find_exe_in_dir", lambda self, root, exe_name: str(Path(root) / "DyeMasterPro.exe"))
    monkeypatch.setattr("app.updater.subprocess.CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr("app.updater.subprocess.DETACHED_PROCESS", 0, raising=False)
    def fail_launch(*args, **kwargs):
        raise OSError("cmd unavailable")
    monkeypatch.setattr("app.updater.subprocess.Popen", fail_launch)

    monkeypatch.setattr("app.updater.verify_update_manifest", lambda manifest, version: "digest")
    assert updater.download_and_install({"zip_url": "https://example.test/update.zip", "zip_sha256": "digest", "update_manifest": {"schema": 1}}, "1.0.5") is False
    assert read_journal(update_root)["stage"] == "aborted"
