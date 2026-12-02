# DyeMaster Pro Implementation Report

## Starting point

- Live repository: `bibo-crypto/DyeMaster-pro`
- Starting branch: `main`
- Starting commit: `8ce2e9cefeaa6895280dbd840bcc3e896cdac4ca`
- No changes were pushed to GitHub and no GitHub Release was created.

## Implemented changes

### Release and version contract

- Added `app/release.py` with one tested contract for:
  - canonical semantic tags (`v1.0.5` -> `1.0.5`);
  - tag-aware ZIP names (`DyeMasterPro-1.0.5.zip`);
  - payload `version.txt` matching the release tag;
  - updater-compatible ZIP member validation.
- The updater now reads the GitHub `tag_name` as the authoritative candidate version, rejects malformed tags, validates the ZIP version, and writes the canonical tag into staged `version.txt`.
- Version comparison now orders prereleases before the final release and rejects malformed versions rather than silently coercing components to zero.

### BUILD.bat and CI

- Reworked `BUILD.bat` to accept an optional tag argument, default to the repository `version.txt`, fail fast on missing output, and create `dist\\DyeMasterPro-<tag>.zip`.
- The ZIP contains the full PyInstaller onedir folder, including the executable, `version.txt`, and runtime payload.
- The script validates the archive contents and restores the source `version.txt` after the build so the release tag belongs to the generated package.
- Windows CI now compiles tests/tools, runs the complete suite, invokes `BUILD.bat v1.0.4`, validates the generated ZIP and its version, and uploads the ZIP artifact instead of only uploading the raw directory.

### Updater and rollback

- Release downloads now require HTTPS and a GitHub-provided SHA-256 digest.
- ZIP validation occurs before extraction and again checks the extracted payload version.
- The generated Windows updater keeps a complete backup of the old installation, checks copy/backup results, launches the new executable with a startup marker, and restores the old installation if startup confirmation is not observed.
- Pending database restore logic moved into headless `app/update_restore.py` so it can be tested independently of Tkinter.
- Pending restore markers are retained after failure and removed only after a successful restore; paths outside the configured backup directory are rejected.

## Actual verification

- Baseline before implementation: `26 passed, 2 skipped`, total coverage `11%` after installing `requirements-dev.txt`.
- Final Linux suite: `33 passed, 2 skipped`.
- Focused release/updater/rollback/packaging tests: `10 passed, 1 skipped`.
- `python3 -m compileall -q main.py app ui tests tools`: passed.
- `git diff --check`: passed before final packaging.
- Linux PyInstaller onedir build: passed.
- Linux-generated release-layout ZIP: passed structural validation and `unzip -t`.

The Linux build emits `dist/DyeMasterPro/DyeMasterPro` without `.exe`; therefore it does not prove Windows executable behavior. The Windows CI workflow was updated but was not run from this local unpushed branch, so no Windows CI success is claimed.

## Files changed

- `BUILD.bat`
- `.github/workflows/ci.yml`
- `app/release.py`
- `app/updater.py`
- `app/update_restore.py`
- `main.py`
- `tests/test_release_contract.py`
- `tests/test_update_restore.py`
- `tests/test_updater.py`
- `tests/test_packaging_metadata.py`
- `README.md`
- `ARCHITECTURE_AUDIT.md`
- `TEST_AUDIT_REPORT.md`
- `IMPLEMENTATION_REPORT.md`

## Unresolved issues

- A real Windows runner has not executed this unpushed branch, so Windows PyInstaller, `BUILD.bat`, ZIP verification, and Windows startup/update replacement remain to be run by the user or a later authorized CI push.
- The packaged GUI EXE was not launched interactively in this Linux sandbox.
- Broad GUI dependency-injection/refactoring opportunities and the database global schema flag were documented in the audit but not changed in this focused release/update round.
- Chemistry formulas and existing business rules were not changed.
