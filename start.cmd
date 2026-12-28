@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -B luare.py %*
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
