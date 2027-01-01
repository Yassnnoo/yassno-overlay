@echo off
rem Shared Windows bootstrap. Called by the launcher, overlay, demo and diagnostics.
set "YASSNO_PYTHON="
set "YASSNO_LOCAL_PY=%LOCALAPPDATA%\Yassno\Python313\python.exe"
if exist "%~dp0runtime\python.exe" call :check "%~dp0runtime\python.exe"
if defined YASSNO_PYTHON goto packages
if exist "%YASSNO_LOCAL_PY%" call :check "%YASSNO_LOCAL_PY%"
if not defined YASSNO_PYTHON for /f "delims=" %%P in ('where.exe python.exe 2^>nul ^| findstr.exe /i /v /l /c:"WindowsApps"') do if not defined YASSNO_PYTHON call :check "%%P"
if not defined YASSNO_PYTHON for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do call :check "%%P"
if defined YASSNO_PYTHON goto packages

echo Yassno: downloading and verifying Python 3.13 for Windows x64...
powershell.exe -NoLogo -NoProfile -NonInteractive -Command ^
 "$ErrorActionPreference='Stop'; $env:PSModulePath=Join-Path $PSHOME 'Modules'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;" ^
 "$tmp=Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString()+'.exe');" ^
 "try { Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe' -OutFile $tmp -TimeoutSec 180;" ^
 "if ((Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash -ne '5DA012101BA2E17113A9A1CD901E9CE1441086F2B7ECB5DE06EC94163899A190') {throw 'Python checksum mismatch'};" ^
 "$sig=Get-AuthenticodeSignature -LiteralPath $tmp; if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike '*CN=Python Software Foundation,*') {throw 'Python signature mismatch'};" ^
 "$opts='/quiet InstallAllUsers=0 Include_launcher=0 Include_test=0 Include_pip=1 Include_tcltk=1 PrependPath=0 AssociateFiles=0 Shortcuts=0 TargetDir='+[char]34+(Split-Path $env:YASSNO_LOCAL_PY)+[char]34;" ^
 "$proc=Start-Process -FilePath $tmp -ArgumentList $opts -WindowStyle Hidden -Wait -PassThru; if ($proc.ExitCode -notin 0,3010) {throw ('Python installer exit '+$proc.ExitCode)}" ^
 "} finally {if (Test-Path -LiteralPath $tmp) {Remove-Item -LiteralPath $tmp}}"
if errorlevel 1 goto failed
call :check "%YASSNO_LOCAL_PY%"
if not defined YASSNO_PYTHON goto failed

:packages
"%YASSNO_PYTHON%" -c "import PIL.ImageTk,pystray" >nul 2>nul
if not errorlevel 1 exit /b 0
echo Yassno: installing missing Pillow and tray components...
"%YASSNO_PYTHON%" -m pip --version >nul 2>nul
if errorlevel 1 "%YASSNO_PYTHON%" -m ensurepip --default-pip
"%YASSNO_PYTHON%" -m pip install --disable-pip-version-check --only-binary=:all: Pillow pystray
if errorlevel 1 echo Yassno: offline mode. Some images and tray features may be missing.
exit /b 0

:check
if not exist "%~1" exit /b 0
"%~1" -c "import sys,tkinter as tk; sys.exit(0 if sys.version_info >= (3,10) and tk.Tcl().eval('info patchlevel') else 1)" >nul 2>nul
if not errorlevel 1 set "YASSNO_PYTHON=%~1"
exit /b 0

:failed
echo Yassno: setup failed. Check your internet connection and restart this file.
pause
exit /b 1
