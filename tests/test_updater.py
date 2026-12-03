import hashlib
from pathlib import Path
import zipfile
from types import SimpleNamespace

import pytest

pytest.importorskip("tkinter")

from app.updater import AppUpdater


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

    ok = updater.download_and_install(
        {"zip_url": "https://example.test/update.zip", "zip_sha256": "digest"},
        "1.0.5",
    )
    assert ok is True
    batch_files = list((tmp_path / "user-updates").glob("*_update.bat"))
    assert batch_files
    content = batch_files[0].read_text(encoding="ascii")
    assert "robocopy" in content
    assert "ROLLBACK" in content
    assert "DYEMASTER_UPDATE_SUCCESS_MARKER" in content
    assert "if %ATTEMPTS% GEQ 30 goto ROLLBACK" in content
    assert content.index(":ROLLBACK") < content.index(":SUCCESS")
    assert content.index('if exist "%BACKUP_DIR%" robocopy "%BACKUP_DIR%" "' + str(tmp_path)) < content.index(":SUCCESS")
    success_block = content.split(":SUCCESS", 1)[1]
    assert 'rmdir /S /Q "%BACKUP_DIR%"' not in success_block
    assert "backup_verified" in content
    assert "rollback_started" in content
    assert "_verify_update_tree.ps1" in content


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

    assert updater.download_and_install({"zip_url": "https://example.test/update.zip", "zip_sha256": "digest"}, "1.0.5") is False
