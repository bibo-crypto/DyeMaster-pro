from pathlib import Path
import zipfile

import pytest

from app.release import (
    canonical_version,
    release_zip_name,
    validate_payload_version,
    validate_release_zip,
    version_key,
)


def _make_payload(root: Path, version: str = "1.0.5") -> Path:
    payload = root / "DyeMasterPro"
    payload.mkdir()
    (payload / "DyeMasterPro.exe").write_bytes(b"exe")
    (payload / "version.txt").write_text(version + "\n", encoding="utf-8")
    (payload / "_internal").mkdir()
    (payload / "_internal" / "runtime.dll").write_bytes(b"dll")
    return payload


def test_canonical_version_and_release_zip_name():
    assert canonical_version("v1.0.5") == "1.0.5"
    assert release_zip_name("v1.0.5") == "DyeMasterPro.zip"
    assert version_key("1.0.5-rc1") < version_key("1.0.5-rc2") < version_key("1.0.5")
    with pytest.raises(ValueError):
        canonical_version("latest")


def test_version_key_accepts_abbreviated_numeric_versions():
    assert version_key("1.10") > version_key("1.9.9")
    with pytest.raises(ValueError):
        canonical_version("1.10")


def test_payload_version_must_match_tag(tmp_path):
    payload = _make_payload(tmp_path)
    assert validate_payload_version(payload, "v1.0.5") == "1.0.5"
    (payload / "version.txt").write_text("1.0.4\n", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        validate_payload_version(payload, "1.0.5")


def test_release_zip_contract_accepts_nested_onedir_payload_with_any_embedded_version(tmp_path):
    payload = _make_payload(tmp_path, version="0.9.9")
    archive = tmp_path / "DyeMasterPro.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in payload.rglob("*"):
            if path.is_file():
                zf.write(path, Path("DyeMasterPro") / path.relative_to(payload))
    # The Release tag is authoritative; ZIP's embedded version is ignored.
    validate_release_zip(archive)


def test_release_zip_contract_rejects_missing_executable_independent_of_version(tmp_path):
    payload = _make_payload(tmp_path, "0.9.9")
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(payload / "version.txt", "DyeMasterPro/version.txt")
    with pytest.raises(ValueError, match="missing DyeMasterPro.exe"):
        validate_release_zip(archive)


def test_release_zip_rejects_duplicate_case_or_separator_members(tmp_path):
    archive = tmp_path / "duplicate.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("DyeMasterPro/DyeMasterPro.exe", b"one")
        zf.writestr("dyemasterpro\\dyemasterpro.exe", b"two")
    with pytest.raises(ValueError, match="duplicate"):
        validate_release_zip(archive)


def test_release_zip_rejects_traversal_and_protected_database(tmp_path):
    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w") as zf:
        zf.writestr("../DyeMasterPro.exe", b"bad")
    with pytest.raises(ValueError, match="unsafe"):
        validate_release_zip(traversal)

    protected = tmp_path / "protected.zip"
    with zipfile.ZipFile(protected, "w") as zf:
        zf.writestr("DyeMasterPro/DyeMasterPro.exe", b"exe")
        zf.writestr("DyeMasterPro/data/dyemasterpro.db", b"db")
    with pytest.raises(ValueError, match="protected"):
        validate_release_zip(protected)
