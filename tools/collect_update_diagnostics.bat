@echo off
rem Double-click me. Collects update diagnostics into DyeMaster_update_diagnostics.txt on the Desktop.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0collect_update_diagnostics.ps1"
echo.
echo ---- done. If you see red text above, take a photo/screenshot of it. ----
pause
