"""Shared release-version and package contract helpers."""

from __future__ import annotations

import re
from pathlib import Path
import zipfile


RELEASE_ZIP_PREFIX = "DyeMasterPro-"
_VERSION_RE = re.compile(
    r"^(?:v|V)?(?P<core>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?P<suffix>[-+][0-9A-Za-z.-]+)?$"
)
_COMPARISON_VERSION_RE = re.compile(
    r"^(?:v|V)?(?P<core>0|[1-9]\d*)"
    r"(?:\.(?P<minor>0|[1-9]\d*))?"
    r"(?:\.(?P<patch>0|[1-9]\d*))?"
    r"(?P<suffix>[-+][0-9A-Za-z.-]+)?$"
)


def canonical_version(value: str) -> str:
    """Return a normalized version without a leading v, or raise ValueError."""
    raw = str(value or "").strip()
    match = _VERSION_RE.fullmatch(raw)
    if not match:
        raise ValueError(f"Invalid release tag/version: {value!r}")
    return f"{match.group('core')}.{match.group('minor')}.{match.group('patch')}{match.group('suffix') or ''}"


def version_key(value: str) -> tuple[int, int, int, tuple]:
    """Return a comparable key, accepting abbreviated numeric versions."""
    raw = str(value or "").strip()
    match = _COMPARISON_VERSION_RE.fullmatch(raw)
    if not match:
        raise ValueError(f"Invalid release tag/version: {value!r}")
    suffix = match.group("suffix") or ""
    if not suffix:
        pre_key = (1,)
    else:
        parts = suffix[1:].split(".")
        parsed = []
        for part in parts:
            parsed.append((0, int(part)) if part.isdigit() else (1, part.lower()))
        pre_key = (0, *parsed)
    return (
        int(match.group("core")),
        int(match.group("minor") or 0),
        int(match.group("patch") or 0),
        pre_key,
    )


def release_zip_name(tag: str) -> str:
    """Return the deterministic ZIP filename used by BUILD.bat and CI."""
    return f"{RELEASE_ZIP_PREFIX}{canonical_version(tag)}.zip"


def read_payload_version(payload_dir: str | Path) -> str:
    """Read and normalize the version.txt beside the packaged executable."""
    version_path = Path(payload_dir) / "version.txt"
    if not version_path.is_file():
        raise ValueError("Release payload is missing version.txt")
    try:
        return canonical_version(version_path.read_text(encoding="utf-8").strip())
    except OSError as exc:
        raise ValueError(f"Could not read release payload version.txt: {exc}") from exc


def validate_payload_version(payload_dir: str | Path, expected_tag: str) -> str:
    """Require the payload version.txt to match the release tag."""
    expected = canonical_version(expected_tag)
    actual = read_payload_version(payload_dir)
    if actual != expected:
        raise ValueError(f"Release tag {expected!r} does not match payload version {actual!r}")
    return actual


def zip_member_names(zip_path: str | Path) -> list[str]:
    """Return normalized ZIP member names for deterministic layout checks."""
    with zipfile.ZipFile(zip_path, "r") as archive:
        return [info.filename.replace("\\", "/").lstrip("./") for info in archive.infolist()]


def validate_release_zip(zip_path: str | Path, expected_tag: str, exe_name: str = "DyeMasterPro.exe") -> None:
    """Validate the complete onedir ZIP contract without extracting it."""
    expected = canonical_version(expected_tag)
    names = zip_member_names(zip_path)
    normalized = {name.rstrip("/") for name in names}
    version_paths = [name for name in normalized if name.endswith("/version.txt") or name == "version.txt"]
    exe_paths = [name for name in normalized if name.endswith("/" + exe_name) or name == exe_name]
    if not exe_paths:
        raise ValueError(f"Release ZIP is missing {exe_name}")
    if not version_paths:
        raise ValueError("Release ZIP is missing version.txt")
    with zipfile.ZipFile(zip_path, "r") as archive:
        version_name = sorted(version_paths, key=lambda item: (item.count("/"), item))[0]
        actual = canonical_version(archive.read(version_name).decode("utf-8").strip())
    if actual != expected:
        raise ValueError(f"Release tag {expected!r} does not match ZIP version {actual!r}")
