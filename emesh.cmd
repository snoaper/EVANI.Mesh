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
echo Usage: emesh [start^|setup^|test]
exit /b 2

:setup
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
