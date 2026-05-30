@echo off
setlocal
title JARVIS Setup
color 0B

echo ============================================================
echo            JARVIS SETUP — Sit tight, sir.
echo ============================================================
echo.

REM --- 1. Verify Python ----------------------------------------------
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python is not on PATH. Install Python 3.11 from python.org
    echo         and re-run this script.
    pause
    exit /b 1
)

for /f "tokens=2 delims= " %%i in ('python --version 2^>^&1') do set PYVER=%%i
echo [INFO] Found Python %PYVER%
echo.

REM --- 2. Verify pip -------------------------------------------------
python -m pip --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] pip is not available. Reinstall Python with pip enabled.
    pause
    exit /b 1
)

REM --- 3. Upgrade pip ------------------------------------------------
echo [STEP] Upgrading pip...
python -m pip install --upgrade pip
echo.

REM --- 4. Install Python requirements --------------------------------
echo [STEP] Installing Python packages (this takes a while)...
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [WARN] Some packages failed to install. Inspect the log above.
    echo        Common fix: use Python 3.11 in a venv.
)
echo.

REM --- 5. Playwright browsers ----------------------------------------
echo [STEP] Installing Playwright Chromium...
python -m playwright install chromium
echo.

REM --- 6. Whisper model ----------------------------------------------
echo [STEP] Downloading Whisper 'base' model (~150MB)...
python -c "import whisper; whisper.load_model('base')"
echo.

REM --- 7. Ollama ------------------------------------------------------
where ollama >nul 2>nul
if errorlevel 1 goto no_ollama
echo [STEP] Pulling deepseek-r1:8b model (~5GB, one-time)...
ollama pull deepseek-r1:8b
goto after_ollama
:no_ollama
echo [WARN] Ollama is not installed. Download from https://ollama.com/download
echo        Re-run this script after installing.
:after_ollama
echo.

REM --- 8. Data directories -------------------------------------------
if not exist data mkdir data
if not exist data\logs mkdir data\logs
echo [OK] Data directories ready.
echo.

REM --- 9. Done -------------------------------------------------------
echo ============================================================
echo                 SETUP COMPLETE
echo ============================================================
echo.
echo Next steps, sir:
echo   1. Open .env and paste your TELEGRAM_BOT_TOKEN
echo      (create one at @BotFather on Telegram).
echo   2. Paste your PICOVOICE_ACCESS_KEY in .env
echo      (free key at https://console.picovoice.ai/).
echo   3. Drop your Google OAuth credentials JSON at
echo      data\google_credentials.json, then run:
echo         python google_auth.py
echo      to authorize Gmail and Calendar.
echo   4. Double-click start_jarvis.bat to launch.
echo.
pause
endlocal
