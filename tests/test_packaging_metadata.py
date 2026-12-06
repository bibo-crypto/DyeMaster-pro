from pathlib import Path


def test_installer_uses_tag_injected_version_and_per_user_install():
    root = Path(__file__).resolve().parents[1]
    installer = (root / "installer.iss").read_text(encoding="utf-8")
    assert 'GetEnv("DYE_MASTER_VERSION")' in installer
    assert 'GetVersionNumbersString(AddBackslash(SourcePath) + "dist\\DyeMasterPro\\DyeMasterPro.exe")' in installer
    assert "VersionInfoVersion={#MyAppVersionInfo}" in installer
    assert "DefaultDirName={localappdata}" in installer
    assert "PrivilegesRequired=lowest" in installer
    assert "[Icons]" in installer
    assert 'MyAppVersion "1.0.4"' not in installer


def test_build_script_uses_explicit_release_tag_as_version_source():
    root = Path(__file__).resolve().parents[1]
    build = (root / "BUILD.bat").read_text(encoding="utf-8")
    assert "Usage: BUILD.bat [tag]" in build
    assert '"%VENV_PY%" -m pip install -r requirements-dev.txt' in build
    assert 'set "DYE_MASTER_VERSION=!RELEASE_VERSION!"' in build
    assert 'set "RELEASE_ZIP=dist\\DyeMasterPro.zip"' in build
    assert "zipfile" in build
    assert "DyeMasterUpdater.spec" in build
    assert "DyeMasterUpdater.exe" in build
    assert "DyeMasterPro.exe" in build
    assert "version.txt" in build
    assert 'if not defined ISCC_EXE for %%I in ("%ProgramFiles(x86)%\\Inno Setup 6\\ISCC.exe"' in build
    assert '"!ISCC_EXE!" installer.iss' in build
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


def test_installer_does_not_launch_unsigned_exe_after_install():
    root = Path(__file__).resolve().parents[1]
    installer = (root / "installer.iss").read_text(encoding="utf-8")
    assert "[Run]" not in installer
    assert "postinstall" not in installer


def test_spec_embeds_a_windows_version_resource_and_keeps_upx_off():
    root = Path(__file__).resolve().parents[1]
    spec = (root / "DyeMasterPro.spec").read_text(encoding="utf-8")
    assert "version=VERSION_RESOURCE" in spec and "make_version_info" in spec
    assert "upx=True" not in spec and spec.count("upx=False") >= 2
