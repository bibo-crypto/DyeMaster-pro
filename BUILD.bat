@echo off
setlocal EnableExtensions EnableDelayedExpansion

REM ========================================
REM DyeMaster Pro - deterministic release build
REM Usage: BUILD.bat [tag]
REM Example: BUILD.bat v1.0.5
REM Output: dist\DyeMasterPro-1.0.5.zip
REM ========================================

cd /D "%~dp0"
title DyeMaster Pro Builder

set "CI_MODE=%DYE_MASTER_CI%"
set "SKIP_INSTALL=%DYE_MASTER_SKIP_INSTALL%"
set "RELEASE_VERSION=%~1"
if not defined RELEASE_VERSION (
    for /f "usebackq delims=" %%V in ("version.txt") do if not defined RELEASE_VERSION set "RELEASE_VERSION=%%V"
)
if not defined RELEASE_VERSION goto :FAIL_NO_VERSION
if /i "!RELEASE_VERSION:~0,1!"=="v" set "RELEASE_VERSION=!RELEASE_VERSION:~1!"

REM Canonicalize and validate the requested release tag before touching version.txt.
set "CANONICAL_VERSION_FILE=%TEMP%\DyeMasterPro-canonical-%RANDOM%-%RANDOM%.txt"
python -c "from app.release import canonical_version; print(canonical_version(r'''!RELEASE_VERSION!'''))" >"!CANONICAL_VERSION_FILE!" 2>nul
if errorlevel 1 goto :FAIL_BAD_VERSION
set /p RELEASE_VERSION=<"!CANONICAL_VERSION_FILE!"
del /q "!CANONICAL_VERSION_FILE!" >nul 2>&1
if not defined RELEASE_VERSION goto :FAIL_BAD_VERSION
set "DYE_MASTER_VERSION=!RELEASE_VERSION!"

python --version >nul 2>&1
if errorlevel 1 goto :FAIL_PYTHON

if not defined SKIP_INSTALL (
    if not exist "venv\Scripts\activate.bat" (
        python -m venv venv
        if errorlevel 1 goto :FAIL
    )
    call "venv\Scripts\activate.bat"
    if errorlevel 1 goto :FAIL
    python -m pip install --upgrade pip
    if errorlevel 1 goto :FAIL
    python -m pip install -r requirements.txt
    if errorlevel 1 goto :FAIL
)

python -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    python -m pip install --upgrade pyinstaller
    if errorlevel 1 goto :FAIL
)

set "VERSION_BACKUP=%TEMP%\DyeMasterPro-version-%RANDOM%-%RANDOM%.bak"
copy /Y "version.txt" "!VERSION_BACKUP!" >nul
if errorlevel 1 goto :FAIL
>"version.txt" echo !RELEASE_VERSION!

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

pyinstaller DyeMasterPro.spec --clean --noconfirm
if errorlevel 1 goto :FAIL_RESTORE

if not exist "dist\DyeMasterPro\DyeMasterPro.exe" goto :FAIL_RESTORE
if not exist "dist\DyeMasterPro\version.txt" goto :FAIL_RESTORE
findstr /x /c:"!RELEASE_VERSION!" "dist\DyeMasterPro\version.txt" >nul
if errorlevel 1 goto :FAIL_RESTORE

set "RELEASE_ZIP=dist\DyeMasterPro-!RELEASE_VERSION!.zip"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; $zip=(Join-Path (Get-Location) '!RELEASE_ZIP!'); if(Test-Path $zip){Remove-Item $zip -Force}; Compress-Archive -Path (Join-Path (Get-Location) 'dist\DyeMasterPro') -DestinationPath $zip -CompressionLevel Optimal; Add-Type -AssemblyName System.IO.Compression.FileSystem; $a=[IO.Compression.ZipFile]::OpenRead($zip); try { $n=@($a.Entries | ForEach-Object { $_.FullName.Replace('\\','/') }); if(-not ($n -match '(^|/)DyeMasterPro\.exe$')){throw 'ZIP is missing DyeMasterPro.exe'}; if(-not ($n -match '(^|/)version\.txt$')){throw 'ZIP is missing version.txt'}; $v=$a.Entries | Where-Object { $_.FullName -match '(^|/)version\.txt$' } | Select-Object -First 1; $r=New-Object IO.StreamReader($v.Open()); try{$actual=$r.ReadToEnd().Trim()}finally{$r.Dispose()}; if($actual -ne '!RELEASE_VERSION!'){throw ('ZIP version mismatch: '+$actual)} } finally {$a.Dispose()}"
if errorlevel 1 goto :FAIL_RESTORE

REM Compile the per-user installer when Inno Setup is available.
where ISCC >nul 2>&1
if not errorlevel 1 (
    ISCC installer.iss
    if errorlevel 1 goto :FAIL_RESTORE
) else (
    echo Inno Setup compiler not found; installer build skipped.
)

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
