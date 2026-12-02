# DyeMaster Pro Architecture Audit

## Audit scope and baseline

The audit was performed against the live GitHub `main` checkout at commit `8ce2e9cefeaa6895280dbd840bcc3e896cdac4ca`, not against the restored ZIP or a prior local working tree. The repository was clean before this audit.

The existing audit tool completed and wrote `audit_report.md`. Python compilation completed successfully. The first pytest attempt was blocked because the fresh sandbox did not have `pytest` installed; `requirements-dev.txt` declares the required test dependencies. No source files were changed before this report and the implementation plan were written.

## Current architecture overview

DyeMaster Pro is a Python/Tkinter desktop application with these broad layers:

- `app/`: domain calculations, validation, SQLite persistence, configuration, session state, PDF export, updater, and the main GUI composition/controller.
- `ui/`: Tkinter windows and controllers that directly call application services and, in two places, database internals.
- `tests/`: focused SQLite, recipe-editor, validator/calculator, updater-helper, and packaging-metadata tests.
- `DyeMasterPro.spec` and `BUILD.bat`: PyInstaller onedir packaging.
- `.github/workflows/ci.yml`: Linux tests/coverage and Windows tests/PyInstaller artifact checks.

The application is functional, but the boundaries are porous: the main GUI is a large orchestration class, some UI paths execute SQL directly, and the updater/release contract is not shared by the build script, CI, and release asset conventions.

## SOLID assessment

### Single Responsibility

`DyeMasterGUI` in `app/gui.py` combines window construction, navigation, permissions, backup/restore, update orchestration, asynchronous loading, raw SQL, and error presentation. This is a concrete SRP violation and a maintenance risk, but a large split would be high-risk without focused regression coverage.

`DatabaseManager` is also large and owns schema creation/migrations, CRUD, history, backups, production snapshots, and user management. The current task does not justify a broad rewrite.

### Open/Closed

The updater hard-codes repository identity and release asset heuristics in `app/updater.py`. New release layouts are handled by score-based selection rather than an explicit artifact contract. The build and updater can therefore drift without a compile-time signal.

### Liskov Substitution

`RecipeDetails.recipe` is typed as `Recipe`, but `ChemicalCalculator.calculate_recipe_details()` returns `RecipeDetails(recipe=None)` and callers patch the field later. This is an invalid model contract for direct consumers.

### Interface Segregation

UI classes depend on concrete `DatabaseManager`, `SessionManager`, calculator, exporter, and other Tk windows rather than narrow interfaces. `ui/colors_window.py` also contains a raw-SQL fallback, coupling UI code to schema details.

### Dependency Inversion

`SessionManager` constructs/owns a concrete `DatabaseManager` singleton while `DyeMasterGUI` constructs another database manager. Child windows recover global session state instead of receiving the same application dependencies. This makes isolated testing and lifecycle reasoning harder.

## Confirmed high-risk defects

1. **Release artifact mismatch:** `BUILD.bat` produces only `dist\\DyeMasterPro`; updater download and extraction require a ZIP. CI uploads the directory instead of the release ZIP.
2. **Build false success:** `BUILD.bat` prints a warning and exits normally when the EXE is missing.
3. **Weak deployment rollback:** the generated updater batch deletes the old executable backup after a fixed delay, does not check all copy errors, does not validate the new process startup, and cannot reliably restore a partially copied installation.
4. **Tag/payload drift:** updater reads `tag_name` as the candidate version and writes it into staged `version.txt`, but does not validate an existing payload version or require the release asset and tag to agree.
5. **Pending database restore retry loss:** startup removes the pending restore marker before a restore attempt; a failed restore cannot be retried automatically.
6. **Database initialization global gate:** `DatabaseManager._schema_verified` is process-global, so one database can suppress initialization of a second database.
7. **Migration error suppression:** migration/index code catches broad `OperationalError` and can hide real schema failures.
8. **Input contract gaps:** validators accept non-finite values and recipe validation can approve data that the calculator later indexes with missing fields.

## Dependency relationships

- `main.py` loads configuration, restores pending database backups, initializes the GUI, and starts the Tk event loop.
- `app/gui.py` calls `AppUpdater` and directly accesses database details in at least one color-management path.
- `app/updater.py` consumes GitHub Releases JSON, downloads a ZIP, extracts it safely, writes a staged version file, and emits a Windows batch swap script.
- `app/config.py` resolves `version.txt` beside the frozen executable first, making that file the runtime installed-version source.
- `DyeMasterPro.spec` places `version.txt` beside the onedir executable.
- `BUILD.bat` currently does not produce the artifact consumed by `app/updater.py`.
- `.github/workflows/ci.yml` builds PyInstaller directly and uploads the raw onedir directory.

## Recommended improvements

### Implement in this round

- Establish one release asset contract: `DyeMasterPro-<tag>.zip`, containing a single `DyeMasterPro/` onedir root with `DyeMasterPro.exe`, `version.txt`, and all PyInstaller payload files.
- Make `BUILD.bat` fail fast, create the ZIP inside `dist`, validate its contents, and support a tag/version input that writes the same value to the packaged `version.txt`.
- Make CI run the same deterministic packaging logic or an equivalent non-interactive command, validate ZIP contents, and upload the ZIP artifact.
- Make updater require a valid release tag, validate the staged payload version against the tag, and preserve/restore the complete old installation until the new executable passes a startup handshake where feasible.
- Make pending database restore markers retryable after failure and validate their paths.
- Add focused updater, packaging, rollback, version-consistency, and ZIP-content tests.

### Document instead of broad-refactoring now

- Splitting `DyeMasterGUI` into multiple controllers/services.
- Replacing the global session singleton with full dependency injection.
- Moving every raw SQL fallback behind repository interfaces.
- Redesigning the calculator input model and changing chemical validation behavior.

These are meaningful architectural improvements but require a larger staged migration and broader UI regression coverage. They are recorded rather than performed to avoid changing commercial workflows unnecessarily.

## Prioritized implementation plan

1. Install declared development dependencies and record the real baseline test result.
2. Add pure helpers for canonical release tags, payload version validation, ZIP layout validation, and safe artifact handling.
3. Update `BUILD.bat` to create and validate the release ZIP and fail on missing output.
4. Update CI to produce and validate the same ZIP artifact.
5. Harden updater extraction/version checks and generate a rollback-capable deployment script without deleting the backup prematurely.
6. Preserve pending database restore markers until successful restoration.
7. Add regression tests for all changed behavior, including traversal, digest, missing asset, tag/version mismatch, failed deployment, and ZIP layout.
8. Run the complete Linux suite, static compilation, audit, packaging checks available in the sandbox, and document Windows-only checks that cannot be executed locally.

## Unresolved issues after this planned round

- A true Windows interactive EXE startup and update replacement cannot be claimed from this Linux sandbox.
- Broad GUI/service dependency refactoring remains future work.
- Chemistry formula correctness beyond existing repository rules requires independent domain-approved reference data; this round will not invent or alter formulas.
