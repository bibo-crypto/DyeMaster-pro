import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_version_info", ROOT / "tools" / "make_version_info.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.mark.parametrize("version,expected", [
    ("1.3.2", (1, 3, 2, 0)), ("v1.3.2", (1, 3, 2, 0)), ("2.0", (2, 0, 0, 0)),
    ("1.4.0-rc1", (1, 4, 0, 0)), ("1.2.3.4.5", (1, 2, 3, 4)), ("garbage", (0, 0, 0, 0)),
])
def test_numeric_version_is_derived_from_the_release_version_only(version, expected):
    assert tool.numeric_version(version) == expected


def test_generated_text_describes_the_product_and_matches_the_release_version(tmp_path):
    text = tool.build_version_info_text("1.3.3")
    for needle in ("filevers=(1, 3, 3, 0)", "'FileVersion', '1.3.3.0'", "'ProductName', 'DyeMaster Pro'",
                   "'CompanyName', 'DyeMaster Pro'", "'OriginalFilename', 'DyeMasterPro.exe'"):
        assert needle in text
    (tmp_path / "version.txt").write_text("1.3.3\n", encoding="utf-8")
    out = tool.write_version_info(tmp_path / "version.txt", tmp_path / "version_info.txt")
    assert out.read_text(encoding="utf-8") == text


def test_generated_text_is_valid_for_pyinstaller_parser():
    pytest.importorskip("PyInstaller")
    pytest.importorskip("pefile")
    import PyInstaller.compat as compat
    if not hasattr(compat, "win32api"):
        compat.win32api = None      # Windows-only import; the parser classes are pure Python
    from PyInstaller.utils.win32 import versioninfo
    path = ROOT / ".pytest_version_info.tmp"
    try:
        path.write_text(tool.build_version_info_text("1.3.3"), encoding="utf-8")
        info = versioninfo.load_version_info_from_text_file(str(path))
        assert len(info.toRaw()) > 200
    finally:
        path.unlink(missing_ok=True)
