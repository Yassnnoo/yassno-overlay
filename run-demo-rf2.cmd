@echo off
setlocal
cd /d "%~dp0"
call "%~dp0yassno-start.cmd"
if errorlevel 1 exit /b 1
"%YASSNO_PYTHON%" yassno_overlay.py --demo --unlock --game rf2 %*
pause
