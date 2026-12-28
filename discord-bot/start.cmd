@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto failed
)
if not exist ".venv\installed.txt" goto install
fc /b requirements.txt .venv\installed.txt >nul
if not errorlevel 1 goto run
:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
copy /y requirements.txt .venv\installed.txt >nul
:run
if not exist ".env" if not defined DISCORD_TOKEN (
    copy config.example .env >nul
    echo Enter DISCORD_TOKEN and DISCORD_GUILD_ID in discord-bot\.env and restart.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B bot.py
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1
