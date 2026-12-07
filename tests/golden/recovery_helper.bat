@echo off
setlocal EnableExtensions
set "TARGET_PID=%~1"
set /a WAITS=0
:WAIT_PID
if "%TARGET_PID%"=="" goto PID_DONE
tasklist /FI "PID eq %TARGET_PID%" <nul 2>nul | find "%TARGET_PID%" >nul 2>&1
if errorlevel 1 goto PID_DONE
set /a WAITS+=1
if %WAITS% GEQ 60 goto PID_DONE
ping 127.0.0.1 -n 2 -w 1000 >nul 2>&1 || powershell.exe -NoProfile -NonInteractive -Command "Start-Sleep -Seconds 1"
goto WAIT_PID
:PID_DONE
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage recovery_started
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_stop_install_processes.ps1" -InstallDir "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro"
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1" -Source "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242" -Backup "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242" -ManifestPath "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\_backup_manifest.json" -RequireManifest -LogPath "C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
if not "%ERRORLEVEL%"=="0" goto RECOVERY_FAILED
robocopy "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" /MIR /IS /IT /XD "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242" "_update_staging" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\backups" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\exports" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\logs" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\settings" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\user_data" "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro\userdata" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\backups" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\data" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\exports" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\logs" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\settings" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\user_data" "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\userdata" /XF _backup_manifest.json *.db *.sqlite *.sqlite3 /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto RECOVERY_FAILED
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_verify_update_tree.ps1" -Source "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242" -Backup "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" -ManifestPath "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_backup_4242\_backup_manifest.json" -RequireManifest -LogPath "C:\Users\Test User\AppData\Local\DyeMasterPro\logs\updater.log"
if not "%ERRORLEVEL%"=="0" goto RECOVERY_FAILED
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage rolled_back
if exist "C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt" del /F /Q "C:\Users\Test User\AppData\Local\DyeMasterPro\backups\pending_update_restore.txt"
set "DYEMASTER_UPDATE_SUCCESS_MARKER="
start "" /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "DyeMasterPro.exe"
goto CLEANUP

:RECOVERY_FAILED
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Users\Test User\AppData\Local\DyeMasterPro\_update_journal.ps1" -Stage recovery_failed
rem Relaunch so the application can tell the user what happened.
set "DYEMASTER_UPDATE_SUCCESS_MARKER="
start "" /D "C:\Users\Test User\AppData\Local\Programs\DyeMaster Pro" "DyeMasterPro.exe"
:CLEANUP
(goto) 2>nul & exit /b 0
