@echo off
rem Start the SAM 3.1 Magic Wand server (extra arguments are passed through).
set ROOT=%~dp0..
if "%SAM3_CHECKPOINT%"=="" set SAM3_CHECKPOINT=%ROOT%\models\sam3.1_multiplex.pt
cd /d "%ROOT%\server"
"%ROOT%\.venv\Scripts\python.exe" -m sam3_wand_server --checkpoint "%SAM3_CHECKPOINT%" %*
