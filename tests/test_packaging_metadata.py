from pathlib import Path


def test_installer_uses_tag_injected_version_and_per_user_install():
    root = Path(__file__).resolve().parents[1]
    installer = (root / "installer.iss").read_text(encoding="utf-8")
    assert 'GetEnv("DYE_MASTER_VERSION")' in installer
    assert "DefaultDirName={localappdata}" in installer
    assert "PrivilegesRequired=lowest" in installer
    assert "runasoriginaluser" in installer
    assert 'MyAppVersion "1.0.4"' not in installer


def test_build_script_uses_explicit_release_tag_as_version_source():
    root = Path(__file__).resolve().parents[1]
    build = (root / "BUILD.bat").read_text(encoding="utf-8")
    assert "Usage: BUILD.bat [tag]" in build
    assert 'set "DYE_MASTER_VERSION=!RELEASE_VERSION!"' in build
    assert 'set "RELEASE_ZIP=dist\\DyeMasterPro.zip"' in build
    assert "Compress-Archive" in build
    assert "DyeMasterPro.exe" in build
    assert "version.txt" in build
    assert "ISCC installer.iss" in build
    assert "goto :FAIL_RESTORE" in build


def test_spec_places_version_file_next_to_executable():
    root = Path(__file__).resolve().parents[1]
    spec = (root / "DyeMasterPro.spec").read_text(encoding="utf-8")
    assert "('version.txt',  '.')" in spec
    assert "contents_directory='.'" in spec


def test_packaged_version_resolution_prefers_executable_directory(monkeypatch, tmp_path):
    import sys
    import app.config as config

    version_file = tmp_path / "version.txt"
    version_file.write_text("1.7.3\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "DyeMasterPro.exe"))
    assert config._resolve_version_file_path() == str(version_file)
