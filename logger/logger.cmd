@echo off
if not exist "%~dp0.build\native\karity-logger.exe" (
    echo Run python build.py first. 1>&2
    exit /b 2
)
"%~dp0.build\native\karity-logger.exe" %*
exit /b %errorlevel%
