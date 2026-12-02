# DyeMaster Pro Test Audit Report

## Measured baseline and final result

The audit started from the live `main` commit `8ce2e9cefeaa6895280dbd840bcc3e896cdac4ca`. Before implementation, the declared development dependencies were installed because the fresh sandbox had no pytest. The baseline was `26 passed, 2 skipped` with 11% total coverage.

After the focused release/update implementation, the final Linux suite was `33 passed, 2 skipped`. The focused release, updater, packaging, and rollback set was `10 passed, 1 skipped`. Python compilation for application, UI, tests, and tools passed. The Linux PyInstaller onedir build passed, and a ZIP generated from that onedir output passed the release-contract validator and `unzip -t`.

The two skipped tests are Tkinter/UI tests that cannot run in this headless Linux environment. No Windows result is claimed for this unpushed branch.

## New regression coverage

The new tests cover canonical release tags, prerelease ordering, tag/payload version mismatch, ZIP member validation, updater traversal rejection, HTTPS-only download policy, SHA-256 helper behavior, generated rollback/startup-handshake batch content, pending database restore retry behavior, unsafe restore paths, and BUILD.bat release-ZIP contract markers.

## Remaining coverage gaps

The repository still needs a real Windows execution of the updated `BUILD.bat` and CI workflow. That run should verify the `.exe` payload, the tag-generated ZIP, Windows startup, and actual update replacement/rollback. Broad GUI startup and service-boundary tests, comprehensive calculator boundary tests, and database migration edge cases remain documented in `ARCHITECTURE_AUDIT.md` rather than being expanded in this focused round.

No tests were removed or weakened, and no chemistry formulas were changed.
