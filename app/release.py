"""Shared release-version and package contract helpers."""

from __future__ import annotations

import re
from pathlib import Path
import zipfile


RELEASE_ZIP_NAME = "DyeMasterPro.zip"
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
_PROTECTED_DIRS = {"data", "backups", "logs", "exports", "settings", "userdata", "user_data"}
_PROTECTED_SUFFIXES = {".db", ".sqlite", ".sqlite3"}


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
    """Return the stable ZIP filename, independent of release tag."""
    canonical_version(tag)
    return RELEASE_ZIP_NAME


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


def payload_depth(names, exe_name: str = "DyeMasterPro.exe") -> int:
    """Number of leading path components that precede the application root.

    The application root is the folder that holds the executable (the ZIP may
    wrap it in one folder).  Protected user-data folders are those directly
    inside that root - NOT same-named folders deep inside bundled packages such
    as ``_internal/pkg.dist-info/licenses/data``.
    """
    depths = []
    for name in names:
        parts = [p for p in str(name).replace("\\", "/").split("/") if p]
        if parts and parts[-1].casefold() == exe_name.casefold():
            depths.append(len(parts) - 1)
    return min(depths) if depths else 0


def is_protected_member(parts, depth: int = 0) -> bool:
    """True for a root-level protected folder member or any database file."""
    parts = [p for p in parts if p]
    if not parts:
        return False
    relative = parts[depth:] if len(parts) > depth else parts
    if relative[0].casefold() in _PROTECTED_DIRS:
        return True
    return Path(parts[-1]).suffix.casefold() in _PROTECTED_SUFFIXES


def zip_member_names(zip_path: str | Path, exe_name: str = "DyeMasterPro.exe") -> list[str]:
    """Return normalized ZIP member names for deterministic layout checks."""
    with zipfile.ZipFile(zip_path, "r") as archive:
        if archive.testzip() is not None:
            raise ValueError("Release ZIP contains a corrupt member")
        names = []
        seen = set()
        for info in archive.infolist():
            raw = info.filename.replace("\\", "/")
            if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:/", raw):
                raise ValueError(f"Release ZIP contains an unsafe member path: {info.filename!r}")
            normalized = raw
            while normalized.startswith("./"):
                normalized = normalized[2:]
            normalized = normalized.rstrip("/")
            parts = [part for part in normalized.split("/") if part]
            if ".." in parts or not normalized:
                raise ValueError(f"Release ZIP contains an unsafe member path: {info.filename!r}")
            key = normalized.casefold()
            if key in seen:
                raise ValueError(f"Release ZIP contains duplicate member paths: {normalized!r}")
            seen.add(key)
            names.append(normalized)
        depth = payload_depth(names, exe_name)
        for original in names:
            if is_protected_member(original.split("/"), depth):
                raise ValueError(f"Release ZIP contains a protected user-data member: {original!r}")
        return names


def validate_release_zip(zip_path: str | Path, exe_name: str = "DyeMasterPro.exe") -> None:
    """Validate ZIP integrity and required executable, independent of tag/version."""
    names = zip_member_names(zip_path)
    normalized = {name.rstrip("/") for name in names}
    exe_paths = [name for name in normalized if name.endswith("/" + exe_name) or name == exe_name]
    if not exe_paths:
        raise ValueError(f"Release ZIP is missing {exe_name}")
