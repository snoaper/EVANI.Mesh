@echo off
rem E.Mesh: local picture-to-3D generator.
rem   emesh setup   make the Python environment, check the graphics card, download the model weights
rem   emesh         start the local server (same as "emesh start"), then open http://127.0.0.1:8931
rem   emesh test    run the quick tests
setlocal EnableExtensions
set "ROOT=%~dp0"
set "PY=%ROOT%.venv\Scripts\python.exe"
set "PYTHONPATH=%ROOT%backend"
set "PYTHONUTF8=1"
set "CMD=%~1"
set "SUB=%~2"
if "%CMD%"=="" set "CMD=start"

set "ARGS="
:collect
shift
if "%~1"=="" goto dispatch
set ARGS=%ARGS% %1
goto collect

:dispatch
if /I "%CMD%"=="setup" goto setup
if /I "%CMD%"=="start" goto start
if /I "%CMD%"=="test" goto test
if /I "%CMD%"=="ctl" goto ctl
echo Usage: emesh [start^|setup^|test^|ctl status^|ctl start^|ctl stop^|ctl install]
exit /b 2

:ctl
rem Evani.App's E.Mesh tab: status, start, stop, install (backend\emesh\launcher.py). Prints one JSON line.
rem Any Python runs the launcher (it uses the standard library only); setup's own Python 3.11 comes later.
set "EMESH_ROOT=%ROOT%"
set "CTLPY="
if exist "%PY%" set "CTLPY="%PY%""
if not defined CTLPY (
  py -3 -c "import sys" >nul 2>nul
  if not errorlevel 1 set "CTLPY=py -3"
)
if not defined CTLPY (
  python -c "import sys" >nul 2>nul
  if not errorlevel 1 set "CTLPY=python"
)
if not defined CTLPY if exist "%ROOT%vendor\uv\uv.exe" (
  for /f "delims=" %%P in ('"%ROOT%vendor\uv\uv.exe" python find 3.11 2^>nul') do set "CTLPY="%%P""
)
if not defined CTLPY if /I "%SUB%"=="install" (
  rem No Python on this PC: fetch uv (a single program, MIT/Apache) and let it bring Python 3.11.
  if not exist "%ROOT%vendor\uv\uv.exe" powershell -NoProfile -NonInteractive -WindowStyle Hidden -Command "$ErrorActionPreference='Stop'; $d=Join-Path $env:EMESH_ROOT 'vendor\uv'; New-Item -ItemType Directory -Force $d | Out-Null; $z=Join-Path $d 'uv.zip'; Invoke-WebRequest -UseBasicParsing 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $z; Expand-Archive -Force $z $d; Remove-Item $z" >nul 2>nul
  if exist "%ROOT%vendor\uv\uv.exe" "%ROOT%vendor\uv\uv.exe" python install 3.11 >nul 2>nul
  if exist "%ROOT%vendor\uv\uv.exe" for /f "delims=" %%P in ('"%ROOT%vendor\uv\uv.exe" python find 3.11 2^>nul') do set "CTLPY="%%P""
)
if not defined CTLPY (
  if /I "%SUB%"=="install" (
    echo {"ok": false, "state": "install-failed", "message": "E.Mesh could not get Python 3.11 on this PC. Check the internet connection and try again."}
  ) else (
    echo {"ok": true, "state": "not-installed", "message": "E.Mesh is not installed on this PC yet."}
  )
  exit /b 0
)
%CTLPY% "%ROOT%backend\emesh\launcher.py" %ARGS%
exit /b %ERRORLEVEL%

:setup
rem Hardware first (hardware_spec.json): on a PC that can't run E.Mesh, nothing is installed or downloaded.
where nvidia-smi >nul 2>nul
if errorlevel 1 (
  echo This PC can't run E.Mesh. It needs:
  echo   - an NVIDIA graphics card with at least 8 GB of memory ^(none was found^)
  echo Nothing was installed or downloaded.
  exit /b 3
)
set "CHECKPY="
if exist "%PY%" set "CHECKPY="%PY%""
if not defined CHECKPY (
  where py >nul 2>nul
  if not errorlevel 1 set "CHECKPY=py -3"
)
if not defined CHECKPY (
  where python >nul 2>nul
  if not errorlevel 1 set "CHECKPY=python"
)
if not defined CHECKPY (
  echo E.Mesh setup needs Python 3.11 ^(python.org^). Install it, then run "emesh setup" again.
  echo It first checks this PC: an NVIDIA graphics card with 8 GB or more, 32 GB of memory, Windows 11 and about 35 GB free.
  exit /b 1
)
%CHECKPY% "%ROOT%setup\hwcheck.py" %ARGS%
if errorlevel 1 exit /b %ERRORLEVEL%
if not exist "%PY%" (
  where uv >nul 2>nul
  if errorlevel 1 (
    py -3.11 -m venv "%ROOT%.venv" || exit /b 1
  ) else (
    uv venv --python 3.11 "%ROOT%.venv" || exit /b 1
  )
)
"%PY%" "%ROOT%setup\setup.py" %ARGS%
exit /b %ERRORLEVEL%

:start
if not exist "%PY%" (
  echo E.Mesh is not set up yet: run "emesh setup" first.
  exit /b 1
)
"%PY%" -m emesh.server %ARGS%
exit /b %ERRORLEVEL%

:test
"%PY%" -m pytest -q "%ROOT%tests" %ARGS%
exit /b %ERRORLEVEL%
