"""REAL Windows behaviour behind the installer's post-install launch gate.

Inno Setup reports "CreateProcess failed; code 5. Access is denied." when it launches an executable that
Windows (typically an antivirus) refuses to hand out.  The installer therefore waits until the executable can
really be READ before it offers to launch it.  These tests use a genuine NTFS deny ACL - the same Windows error
an antivirus hold produces - to prove, on real Windows, that:
  * launching fails with WinError 5, and reading the file fails at the same time (so a read probe is a valid
    readiness check),
  * a failed launch changes nothing: the installation tree and the user's database stay byte-identical,
  * the file becomes launchable and readable again once the block is lifted.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess

import pytest

pytestmark = [
    pytest.mark.windows,
    pytest.mark.skipif(os.name != "nt", reason="requires real NTFS ACLs and CreateProcess"),
]


def _tree_hash(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _icacls(*args):
    result = subprocess.run(["icacls", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def _restore_acl(path: Path, user: str):
    """Restore the test file ACL even when the deny ACE blocks normal cleanup."""
    result = subprocess.run(
        ["icacls", str(path), "/remove:d", user],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    if result.returncode == 0:
        return
    subprocess.run(
        ["takeown", "/f", str(path)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
        check=True,
    )
    _icacls(str(path), "/grant", f"{user}:F")
    _icacls(str(path), "/remove:d", user)


def test_blocked_executable_fails_with_access_denied_and_nothing_else_changes(tmp_path):
    user = os.environ["USERNAME"]
    install = tmp_path / "Local" / "Programs" / "DyeMaster Pro"
    data = tmp_path / "Local" / "DyeMasterPro" / "data"
    install.mkdir(parents=True)
    data.mkdir(parents=True)
    exe = install / "DyeMasterPro.exe"
    shutil.copy2(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE", exe)
    (install / "version.txt").write_text("1.0.4\n")
    (data / "dyemasterpro.db").write_bytes(b"SQLite format 3\x00 user data")
    before_install, before_data = _tree_hash(install), _tree_hash(data)

    _icacls(str(exe), "/deny", f"{user}:(RX)")
    try:
        with pytest.raises(PermissionError) as launch:
            subprocess.Popen([str(exe), "-n", "1", "127.0.0.1"], stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        assert launch.value.winerror == 5            # exactly the error Inno Setup reports as "code 5"
        with pytest.raises(PermissionError):
            exe.read_bytes()                         # ... and the file cannot be read either: a read probe detects it
        assert _tree_hash(data) == before_data       # user data untouched by the failed launch
    finally:
        _restore_acl(exe, user)

    assert _tree_hash(install) == before_install     # installation tree untouched
    assert _tree_hash(data) == before_data
    # once the block is lifted the very same file launches and can be read
    assert len(exe.read_bytes()) > 0
    done = subprocess.run([str(exe), "-n", "1", "127.0.0.1"], capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    assert done.returncode == 0
