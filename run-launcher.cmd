@echo off
setlocal
cd /d "%~dp0"
call "%~dp0yassno-start.cmd"
if errorlevel 1 exit /b 1
for %%P in ("%YASSNO_PYTHON%") do set "YASSNO_GUI=%%~dpPpythonw.exe"
if exist "%YASSNO_GUI%" (
    start "" "%YASSNO_GUI%" yassno_launcher.py %*
) else (
    "%YASSNO_PYTHON%" yassno_launcher.py %*
)
