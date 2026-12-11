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
rem The launcher uses the standard library only, so any Python runs it. In order: the .venv's own Python, the Python 3.11
rem that E.Mesh's pinned uv installed, and only then a Python on PATH (never for install: that gets the pinned uv).
set "EMESH_ROOT=%ROOT%"
set "CTLPY="
if exist "%PY%" set "CTLPY="%PY%""
if not defined CTLPY if exist "%ROOT%vendor\uv\uv.exe" (
  call :uvready check >nul 2>nul
  if not errorlevel 1 for /f "delims=" %%P in ('"%ROOT%vendor\uv\uv.exe" python find 3.11 --managed-python 2^>nul') do set "CTLPY="%%P""
)
if not defined CTLPY if /I "%SUB%"=="install" (
  rem No Python 3.11 from uv yet: fetch the pinned uv (SHA-256 checked before it is unpacked) and let it bring Python 3.11.
  call :uvready >nul 2>nul
  if not errorlevel 1 "%ROOT%vendor\uv\uv.exe" python install 3.11 >nul 2>nul
  if not errorlevel 1 for /f "delims=" %%P in ('"%ROOT%vendor\uv\uv.exe" python find 3.11 --managed-python 2^>nul') do set "CTLPY="%%P""
)
if not defined CTLPY if /I not "%SUB%"=="install" (
  py -3 -c "import sys" >nul 2>nul
  if not errorlevel 1 set "CTLPY=py -3"
)
if not defined CTLPY if /I not "%SUB%"=="install" (
  python -c "import sys" >nul 2>nul
  if not errorlevel 1 set "CTLPY=python"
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

:uvready
rem The pinned uv in vendor\uv (setup\get-uv.ps1 checks uv.exe's SHA-256; without "check" it downloads the pinned zip,
rem checks its SHA-256 before unpacking and refuses a mismatch). errorlevel 0 = the pinned uv.exe is in place.
set "EMESH_GETUV=%ROOT%setup\get-uv.ps1"
set "EMESH_ROOT=%ROOT%"
set "GETUV_ARGS="
if /I "%~1"=="check" set "GETUV_ARGS=-CheckOnly"
powershell -NoProfile -NonInteractive -WindowStyle Hidden -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($env:EMESH_GETUV))) %GETUV_ARGS%"
exit /b %ERRORLEVEL%

:setup
rem Hardware first (hardware_spec.json): on a PC that can't run E.Mesh, no packages or weights are downloaded.
rem setup\hwcheck.py finds the graphics card itself (nvidia-smi on PATH or in NVIDIA's folders, then Windows'
rem registry, then WMI): nvidia-smi missing from PATH is no reason to stop here.
rem Python: the .venv's own, else the Python 3.11 that E.Mesh's pinned uv installs (uv's own Python is preferred over
rem one on PATH; a Python on PATH is used only when uv can't be had).
set "EMESH_ROOT=%ROOT%"
set "CHECKPY="
set "UVOK="
if exist "%PY%" set "CHECKPY="%PY%""
if not defined CHECKPY (
  call :uvready
  if not errorlevel 1 set "UVOK=1"
)
if defined UVOK if not defined CHECKPY (
  "%ROOT%vendor\uv\uv.exe" python install 3.11
  for /f "delims=" %%P in ('"%ROOT%vendor\uv\uv.exe" python find 3.11 --managed-python 2^>nul') do set "CHECKPY="%%P""
)
if not defined CHECKPY (
  where py >nul 2>nul
  if not errorlevel 1 set "CHECKPY=py -3"
)
if not defined CHECKPY (
  where python >nul 2>nul
  if not errorlevel 1 set "CHECKPY=python"
)
if not defined CHECKPY (
  echo E.Mesh setup could not get Python 3.11. Check the internet connection and run "emesh setup" again.
  echo It first checks this PC: a graphics card with 8 GB or more, 32 GB of memory, Windows 11 and about 35 GB free.
  exit /b 1
)
%CHECKPY% "%ROOT%setup\hwcheck.py" %ARGS%
if errorlevel 1 exit /b %ERRORLEVEL%
rem The .venv's Python: 3.11, or 3.12 on the AMD path (a card on AMD's list: AMD's PyTorch for Windows is built for it).
set "PYVER=3.11"
for /f "delims=" %%V in ('call %CHECKPY% "%ROOT%setup\hwcheck.py" --python %ARGS%') do set "PYVER=%%V"
if not exist "%PY%" (
  if defined UVOK (
    "%ROOT%vendor\uv\uv.exe" venv --python %PYVER% --managed-python "%ROOT%.venv" || exit /b 1
  ) else (
    py -%PYVER% -m venv "%ROOT%.venv" || exit /b 1
  )
)
if exist "%ROOT%vendor\uv\uv.exe" if not defined UVOK (
  call :uvready check >nul 2>nul
  if not errorlevel 1 set "UVOK=1"
)
if defined UVOK set "EMESH_UV=%ROOT%vendor\uv\uv.exe"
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
