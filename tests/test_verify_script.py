"""Runs the REAL tree-verification PowerShell script (Windows PowerShell on Windows, pwsh elsewhere).

Regression: in a per-user install the update's own staging folder lives INSIDE the install directory.
robocopy excludes it from the backup, so the verifier must ignore it too - otherwise every update fails
with "Backup verification failed" before a single file is replaced.
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

pytest.importorskip("tkinter")

from app.update_transaction import is_protected
from app.updater import _write_verify_script

SHELL = shutil.which("powershell") if os.name == "nt" else shutil.which("pwsh")
pytestmark = pytest.mark.skipif(SHELL is None, reason="needs PowerShell (pwsh on Linux/macOS)")


@pytest.fixture
def verify(tmp_path):
    script = tmp_path / "verify.ps1"
    _write_verify_script(str(script))
    log = tmp_path / "updater.log"

    def run(source, backup, manifest=None, require=False):
        cmd = [SHELL, "-NoProfile", "-NonInteractive", "-File", str(script), "-Source", str(source),
               "-Backup", str(backup), "-LogPath", str(log)]
        if manifest is not None:
            cmd += ["-ManifestPath", str(manifest)]
        if require:
            cmd.append("-RequireManifest")
        code = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=180).returncode
        return code, (log.read_text(encoding="utf-8") if log.exists() else "")
    return run


def _tree(root: Path, files: dict):
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


APP = {"DyeMasterPro.exe": b"exe", "version.txt": b"1.0.4", "lib/Sub Dir/Core.DLL": b"dll", "PIL/x.pyd": b"pyd"}


def test_python_and_script_agree_that_staging_is_not_part_of_the_installation():
    assert is_protected(Path("_update_staging/extracted/DyeMasterPro.exe"))
    assert is_protected(Path("lib/_update_staging/a.bin"))
    assert not is_protected(Path("lib/Core.DLL"))


def test_staging_folder_inside_the_install_dir_is_ignored(verify, tmp_path):
    install = _tree(tmp_path / "install", {**APP, "_update_staging/DyeMasterPro.zip": b"zip" * 100,
                                          "_update_staging/extracted/DyeMasterPro.exe": b"NEW exe",
                                          "_update_staging/extracted/x/y.dll": b"y"})
    backup = _tree(tmp_path / "backup", APP)          # what robocopy produces: no staging folder
    code, log = verify(install, backup, tmp_path / "backup" / "_backup_manifest.json")
    assert code == 0, log
    # and the rollback check (backup vs install-with-staging) passes as well
    code, log = verify(backup, install, tmp_path / "backup" / "_backup_manifest.json", require=True)
    assert code == 0, log


def test_user_data_at_the_root_is_ignored_but_same_named_package_folders_are_not(verify, tmp_path):
    install = _tree(tmp_path / "i", {**APP, "data/live.db": b"x", "logs/a.log": b"l", "other.db": b"d"})
    backup = _tree(tmp_path / "b", APP)
    assert verify(install, backup)[0] == 0
    install2 = _tree(tmp_path / "i2", {**APP, "PIL/data/extra.bin": b"x"})
    backup2 = _tree(tmp_path / "b2", APP)
    code, log = verify(install2, backup2)
    assert code == 1 and "pil\\data\\extra.bin" in log.lower().replace("/", "\\")


def test_differences_are_reported_in_the_log_with_the_file_name(verify, tmp_path):
    install = _tree(tmp_path / "i", APP)
    changed = _tree(tmp_path / "b", {**APP, "version.txt": b"9.9.9"})
    code, log = verify(install, changed)
    assert code == 1 and "content differs" in log and "version.txt" in log
    missing = _tree(tmp_path / "m", {k: v for k, v in APP.items() if k != "PIL/x.pyd"})
    code, log = verify(install, missing)
    assert code == 1 and "missing from backup tree" in log


def test_manifest_is_created_then_enforced_and_nested_mixed_case_paths_work(verify, tmp_path):
    install = _tree(tmp_path / "i", APP)
    backup = _tree(tmp_path / "b", APP)
    manifest = tmp_path / "b" / "_backup_manifest.json"
    assert verify(install, backup, manifest)[0] == 0 and manifest.exists()
    assert verify(backup, backup, manifest, require=True)[0] == 0
    (backup / "lib" / "Sub Dir" / "Core.DLL").write_bytes(b"TAMPERED")
    code, log = verify(backup, backup, manifest, require=True)
    assert code == 1 and "manifest" in log
    assert verify(backup, backup, tmp_path / "nope.json", require=True)[0] == 1
