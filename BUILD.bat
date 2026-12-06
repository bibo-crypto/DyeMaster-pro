@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /D "%~dp0"
title DyeMaster Pro Builder
REM Usage: BUILD.bat [tag]

echo.
echo ========================================
echo   DyeMaster Pro - deterministic release build
echo ========================================
echo.

set "CI_MODE=%DYE_MASTER_CI%"
set "SKIP_INSTALL=%DYE_MASTER_SKIP_INSTALL%"
set "RELEASE_VERSION=%~1"
if not defined RELEASE_VERSION for /f "usebackq delims=" %%V in ("version.txt") do if not defined RELEASE_VERSION set "RELEASE_VERSION=%%V"
if not defined RELEASE_VERSION goto :FAIL_NO_VERSION
if /i "!RELEASE_VERSION:~0,1!"=="v" set "RELEASE_VERSION=!RELEASE_VERSION:~1!"

python -c "from app.release import canonical_version; print(canonical_version(r'''!RELEASE_VERSION!'''))" > "%TEMP%\DyeMasterPro-version.txt" 2>nul
if errorlevel 1 goto :FAIL_BAD_VERSION
set /p RELEASE_VERSION=<"%TEMP%\DyeMasterPro-version.txt"
del /q "%TEMP%\DyeMasterPro-version.txt" >nul 2>&1
if not defined RELEASE_VERSION goto :FAIL_BAD_VERSION
set "DYE_MASTER_VERSION=!RELEASE_VERSION!"

python --version >nul 2>&1
if errorlevel 1 goto :FAIL_PYTHON

set "VENV_PY=%~dp0venv\Scripts\python.exe"
if not defined SKIP_INSTALL (
    if not exist "%VENV_PY%" python -m venv venv
    if errorlevel 1 goto :FAIL
    "%VENV_PY%" -m pip --version >nul 2>&1
    if errorlevel 1 "%VENV_PY%" -m ensurepip --upgrade
    if errorlevel 1 goto :FAIL
    "%VENV_PY%" -m pip install -r requirements-dev.txt
    if errorlevel 1 goto :FAIL
)
if not exist "%VENV_PY%" set "VENV_PY=python"

set "VERSION_BACKUP=%TEMP%\DyeMasterPro-version-%RANDOM%-%RANDOM%.bak"
copy /Y "version.txt" "!VERSION_BACKUP!" >nul
if errorlevel 1 goto :FAIL
>"version.txt" echo !RELEASE_VERSION!

if exist dist rmdir /s /q dist
if exist build rmdir /s /q build

"%VENV_PY%" -m PyInstaller "%~dp0DyeMasterPro.spec" --clean --noconfirm
if errorlevel 1 goto :FAIL_RESTORE
"%VENV_PY%" -m PyInstaller "%~dp0DyeMasterUpdater.spec" --clean --noconfirm
if errorlevel 1 goto :FAIL_RESTORE

if not exist "dist\DyeMasterPro\DyeMasterPro.exe" goto :FAIL_RESTORE
if not exist "dist\DyeMasterUpdater.exe" goto :FAIL_RESTORE
copy /Y "dist\DyeMasterUpdater.exe" "dist\DyeMasterPro\DyeMasterUpdater.exe" >nul
copy /Y "icon.ico" "dist\DyeMasterPro\icon.ico" >nul
copy /Y "version.txt" "dist\DyeMasterPro\version.txt" >nul
if not exist "dist\DyeMasterPro\DyeMasterUpdater.exe" goto :FAIL_RESTORE
findstr /x /c:"!RELEASE_VERSION!" "dist\DyeMasterPro\version.txt" >nul
if errorlevel 1 goto :FAIL_RESTORE

REM Runtime state must never enter a release package.
for %%D in (data backups logs exports settings userdata user_data _update_staging) do if exist "dist\DyeMasterPro\%%D" rmdir /s /q "dist\DyeMasterPro\%%D"
for /r "dist\DyeMasterPro" %%F in (*.db *.sqlite *.sqlite3 *.pkl) do del /q "%%F" >nul 2>&1

set "RELEASE_ZIP=dist\DyeMasterPro.zip"
"%VENV_PY%" -c "import pathlib,zipfile,sys; root=pathlib.Path(r'dist/DyeMasterPro'); out=pathlib.Path(r'dist/DyeMasterPro.zip'); out.unlink(missing_ok=True); z=zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=6); [z.write(p,p.relative_to(root).as_posix()) for p in sorted(root.rglob('*')) if p.is_file()]; z.close(); names={n.casefold() for n in zipfile.ZipFile(out).namelist()}; required={'dyemasterpro.exe','dyemasterupdater.exe','version.txt'}; missing=required-names; assert not missing, f'missing release files: {sorted(missing)}'; assert any(n.endswith('base_library.zip') for n in names), 'missing base_library.zip'; assert any(pathlib.PurePosixPath(n).name.startswith('python3') and n.endswith('.dll') for n in names), 'missing python DLL'; print(f'ZIP size: {out.stat().st_size/(1024*1024):.1f} MB')"
if errorlevel 1 goto :FAIL_RESTORE

set "ISCC_EXE="
where ISCC >nul 2>&1
if not errorlevel 1 set "ISCC_EXE=ISCC"
if not defined ISCC_EXE for %%I in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if not defined ISCC_EXE if exist "%%~I" set "ISCC_EXE=%%~I"
if defined ISCC_EXE (
    "!ISCC_EXE!" installer.iss
    if errorlevel 1 goto :FAIL_RESTORE
) else echo Inno Setup compiler not found; installer build skipped.

copy /Y "!VERSION_BACKUP!" "version.txt" >nul
if errorlevel 1 goto :FAIL
 del /q "!VERSION_BACKUP!" >nul 2>&1

echo.
echo ========================================
echo BUILD COMPLETED SUCCESSFULLY
echo ========================================
echo Release tag: v!RELEASE_VERSION!
echo ZIP: %CD%\!RELEASE_ZIP!
if /i not "!CI_MODE!"=="1" pause
endlocal
exit /b 0

:FAIL_NO_VERSION
echo ERROR: No release tag or version.txt was provided.
goto :FAIL
:FAIL_BAD_VERSION
echo ERROR: Invalid release tag. Use a semantic version such as v1.0.5.
goto :FAIL
:FAIL_PYTHON
echo ERROR: Python is not installed or not available on PATH.
goto :FAIL
:FAIL_RESTORE
if defined VERSION_BACKUP if exist "!VERSION_BACKUP!" copy /Y "!VERSION_BACKUP!" "version.txt" >nul
del /q "!VERSION_BACKUP!" >nul 2>&1
:FAIL
echo.
echo ========================================
echo BUILD FAILED
echo ========================================
if /i not "!CI_MODE!"=="1" pause
endlocal
exit /b 1
