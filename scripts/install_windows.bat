@echo off
rem Krita SAM3 Magic Wand - installer for Windows (double-click, or run from a command prompt).
rem Extra options are passed to setup_windows.ps1, for example:
rem   install_windows.bat -Checkpoint D:\models\sam3.1_multiplex.pt
rem   install_windows.bat -Download
rem   install_windows.bat -PluginOnly
setlocal
set "SETUP=%~dp0scripts\setup_windows.ps1"
if not exist "%SETUP%" set "SETUP=%~dp0setup_windows.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File "%SETUP%" %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (echo Setup failed with exit code %RC%. See the messages above.) else (echo Setup finished.)
pause
exit /b %RC%
