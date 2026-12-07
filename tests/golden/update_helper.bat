@echo off
setlocal EnableExtensions
cd /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro"
set "BACKUP_DIR=C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242"
set "NEW_BACKUP_DIR=C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242.tmp"
set "SUCCESS_MARKER=C:\Users\Test User\AppData\Local\DyeMasterPro\_update_success_4242.marker"
set "FAIL_REASON=Unknown reason"
set "RESTORE_ERROR=Unknown reason"
if not exist "C:\Users\Test User\AppData\Local\DyeMasterPro\logs" mkdir "C:\Users\Test User\AppData\Local\DyeMasterPro\logs" >nul 2>&1
if exist "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_failure_reason.txt" del /F /Q "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_failure_reason.txt"
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: started for C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro

rem -- wait for the old process to exit (bounded) --
set /a WAITS=0
:WAIT
tasklist /FI "PID eq 4242" <nul 2>nul | find "4242" >nul 2>&1
if errorlevel 1 goto WAIT_DONE
set /a WAITS+=1
if %WAITS% GEQ 180 (set "FAIL_REASON=the application did not exit"& echo ERROR: the application did not exit.& goto ABORT)
ping 127.0.0.1 -n 2 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1"
goto WAIT
:WAIT_DONE
ping 127.0.0.1 -n 6 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 5"

rem -- verified backup of the complete current installation --
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage backup_started
if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ABORT)
rem -- bounded retry: an antivirus scan can lock files for a few seconds; nothing is modified yet --
set /a BACKUP_TRY=0
:BACKUP_ATTEMPT
set /a BACKUP_TRY+=1
if exist "%NEW_BACKUP_DIR%" rmdir /S /Q "%NEW_BACKUP_DIR%"
robocopy "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "%NEW_BACKUP_DIR%" /E /XD "%BACKUP_DIR%" "%NEW_BACKUP_DIR%" "_update_staging" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\backups" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\exports" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\logs" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\settings" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\user_data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\userdata" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP /LOG+:"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
set "BACKUP_RC=%ERRORLEVEL%"
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: backup attempt %BACKUP_TRY% robocopy exit code %BACKUP_RC%
if %BACKUP_RC% GEQ 8 (set "BACKUP_FAIL=Could not back up current installation"& goto BACKUP_FAILED_TRY)
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1" -Source "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" -Backup "%NEW_BACKUP_DIR%" -ManifestPath "%NEW_BACKUP_DIR%\_backup_manifest.json" -LogPath "C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
if "%ERRORLEVEL%"=="0" goto BACKUP_OK
set "BACKUP_FAIL=Backup verification failed"
:BACKUP_FAILED_TRY
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: backup attempt %BACKUP_TRY% failed - %BACKUP_FAIL%
if %BACKUP_TRY% GEQ 3 (set "FAIL_REASON=%BACKUP_FAIL% after %BACKUP_TRY% attempts"& echo ERROR: %BACKUP_FAIL%.& goto ABORT)
ping 127.0.0.1 -n 6 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 5"
goto BACKUP_ATTEMPT
:BACKUP_OK
if exist "%BACKUP_DIR%" (
  if exist "%BACKUP_DIR%.previous" (set "FAIL_REASON=previous backup slot is occupied"& echo ERROR: previous backup slot is occupied.& goto ABORT)
  move /Y "%BACKUP_DIR%" "%BACKUP_DIR%.previous" >nul
  if errorlevel 1 (set "FAIL_REASON=Could not preserve the previous backup"& echo ERROR: Could not preserve the previous backup.& goto ABORT)
)
move /Y "%NEW_BACKUP_DIR%" "%BACKUP_DIR%" >nul
if errorlevel 1 (set "FAIL_REASON=Could not activate verified backup"& echo ERROR: Could not activate verified backup.& goto ABORT)
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage backup_verified
if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ABORT)

rem -- point of no return: the journal MUST say so before any file changes --
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage replacement_started
if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ABORT)
pushd "C:\Users\Test User\AppData\Local\DyeMasterPro"
xcopy /E /Y /I /Q "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_staging\extracted\DyeMasterPro\*" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\" /EXCLUDE:_update_exclude.txt >nul
if errorlevel 1 (popd & set "FAIL_REASON=Copying the new files failed with exit code %ERRORLEVEL%"& echo ERROR: Copy failed - rolling back.& goto ROLLBACK)
popd
if not exist "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\DyeMasterPro.exe" (set "FAIL_REASON=New exe not found after copy"& echo ERROR: New exe not found after copy.& goto ROLLBACK)
fc /b "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_staging\extracted\DyeMasterPro\DyeMasterPro.exe" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\DyeMasterPro.exe" >nul 2>&1
if errorlevel 1 (set "FAIL_REASON=New exe was not installed"& echo ERROR: New exe was not installed.& goto ROLLBACK)

rem -- launch and wait for the new version to confirm startup --
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage launch_started
if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=transaction journal is not writable"& echo ERROR: transaction journal is not writable.& goto ROLLBACK)
if exist "%SUCCESS_MARKER%" del /F /Q "%SUCCESS_MARKER%"
set "DYEMASTER_UPDATE_SUCCESS_MARKER=%SUCCESS_MARKER%"
start "" /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "DyeMasterPro.exe"
set "DYEMASTER_UPDATE_SUCCESS_MARKER="
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: new version launched; waiting for it to confirm startup
set /a ATTEMPTS=0
:WAIT_SUCCESS
if exist "%SUCCESS_MARKER%" goto SUCCESS
set /a ATTEMPTS+=1
if %ATTEMPTS% GEQ 120 (set "FAIL_REASON=The new version did not confirm startup in time"& goto ROLLBACK)
if %ATTEMPTS% LSS 8 goto WAIT_SUCCESS_SLEEP
rem after a short grace period: if the new process is gone (crashed or blocked by an antivirus) roll back now;
rem otherwise keep waiting - a slow first start while the antivirus scans the new files is normal
tasklist /FI "IMAGENAME eq DyeMasterPro.exe" <nul 2>nul | find /I "DyeMasterPro.exe" >nul 2>&1
if errorlevel 1 (set "FAIL_REASON=The new version exited or was blocked before it finished starting - an antivirus may be holding it for analysis"& goto ROLLBACK)
:WAIT_SUCCESS_SLEEP
ping 127.0.0.1 -n 2 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1"
goto WAIT_SUCCESS

:SUCCESS
echo Update startup confirmed.
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage confirmed
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: update confirmed
goto CLEANUP

:ROLLBACK
echo Update failed; restoring the previous installation.
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage rollback_started
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_stop_install_processes.ps1" -InstallDir "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro"
if not exist "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\_backup_manifest.json" (set "FAIL_REASON=no verified backup available"& echo ERROR: no verified backup available.& goto ROLLBACK_FAILED)
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1" -Source "%BACKUP_DIR%" -Backup "%BACKUP_DIR%" -ManifestPath "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\_backup_manifest.json" -RequireManifest -LogPath "C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=Backup failed verification; refusing to restore from it"& echo ERROR: Backup failed verification; refusing to restore from it.& goto ROLLBACK_FAILED)
robocopy "%BACKUP_DIR%" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" /MIR /XD "%BACKUP_DIR%" "_update_staging" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\backups" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\exports" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\logs" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\settings" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\user_data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\userdata" "%BACKUP_DIR%\backups" "%BACKUP_DIR%\data" "%BACKUP_DIR%\exports" "%BACKUP_DIR%\logs" "%BACKUP_DIR%\settings" "%BACKUP_DIR%\user_data" "%BACKUP_DIR%\userdata" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (set "FAIL_REASON=Restoring the previous installation failed"& echo ERROR: Restoring the previous installation failed.& goto ROLLBACK_FAILED)
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1" -Source "%BACKUP_DIR%" -Backup "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" -ManifestPath "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\_backup_manifest.json" -RequireManifest -LogPath "C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
if "%ERRORLEVEL%"=="0" goto ROLLBACK_VERIFIED
robocopy "%BACKUP_DIR%" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" /MIR /IS /IT /XD "%BACKUP_DIR%" "_update_staging" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\backups" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\exports" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\logs" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\settings" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\user_data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\userdata" "%BACKUP_DIR%\backups" "%BACKUP_DIR%\data" "%BACKUP_DIR%\exports" "%BACKUP_DIR%\logs" "%BACKUP_DIR%\settings" "%BACKUP_DIR%\user_data" "%BACKUP_DIR%\userdata" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (set "FAIL_REASON=Restoring the previous installation failed"& echo ERROR: Restoring the previous installation failed.& goto ROLLBACK_FAILED)
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1" -Source "%BACKUP_DIR%" -Backup "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" -ManifestPath "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\_backup_manifest.json" -RequireManifest -LogPath "C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
if not "%ERRORLEVEL%"=="0" (set "FAIL_REASON=Rollback verification failed"& echo ERROR: Rollback verification failed.& goto ROLLBACK_FAILED)
:ROLLBACK_VERIFIED
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage rolled_back
>"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_failure_reason.txt" echo %FAIL_REASON%
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: rolled back - %FAIL_REASON%
if exist "C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt" del /F /Q "C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt"
set "DYEMASTER_UPDATE_SUCCESS_MARKER="
start "" /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "DyeMasterPro.exe"
goto CLEANUP

:ROLLBACK_FAILED
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage recovery_failed
>"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_failure_reason.txt" echo %FAIL_REASON% - then restoring the previous version failed: %RESTORE_ERROR%
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: ROLLBACK FAILED - %FAIL_REASON% / %RESTORE_ERROR%
rem Relaunch only so the application can show the user a clear message.
set "DYEMASTER_UPDATE_SUCCESS_MARKER="
start "" /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "DyeMasterPro.exe"
goto CLEANUP

:ABORT
echo Update aborted before any installation file was changed.
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage aborted
>"C:\Users\Test User\AppData\Local\DyeMasterPro\_update_failure_reason.txt" echo %FAIL_REASON%
>>"C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log" echo [%DATE% %TIME%] update.bat: aborted before any file was changed - %FAIL_REASON%
if exist "C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt" del /F /Q "C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt"
set "DYEMASTER_UPDATE_SUCCESS_MARKER="
start "" /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "DyeMasterPro.exe"

:CLEANUP
if exist "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_staging" rmdir /S /Q "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_staging"
if exist "%SUCCESS_MARKER%" del /F /Q "%SUCCESS_MARKER%"
(goto) 2>nul & del /F /Q "%~f0"
