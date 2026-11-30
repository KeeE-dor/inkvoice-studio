@echo off
setlocal
cd /d "%~dp0"

echo ==================================================
echo   InkVoice Studio - Starting Local Server
echo ==================================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Installing Python dependencies...
    uv sync
    if errorlevel 1 (
        echo Failed to install Python dependencies. Please verify uv is installed.
        pause
        exit /b 1
    )
)

if not exist "frontend\dist\index.html" (
    echo [2/3] Building Web UI...
    pushd frontend
    call npm install && call npm run build
    if errorlevel 1 (
        popd
        echo Failed to build frontend.
        pause
        exit /b 1
    )
    popd
)

echo [3/3] Launching InkVoice Studio...
set "ACTIVE_TTS_PROVIDER="
for /f "usebackq delims=" %%P in (`".venv\Scripts\python.exe" -c "from inkvoice import db; print(db.get_all_settings().get('tts_provider', 'drama3'))" 2^>nul`) do set "ACTIVE_TTS_PROVIDER=%%P"

if /I "%ACTIVE_TTS_PROVIDER%"=="drama3" (
    if exist "drama3-studio\Drama3 Windows NVIDIA\start.bat" (
        netstat -ano | findstr ":8879 " >nul 2>&1
        if errorlevel 1 (
            echo [Drama 3] Starting Drama 3 Studio on http://127.0.0.1:8879/ ...
            start "Drama 3 Studio" /min cmd /c "cd /d ""%~dp0drama3-studio\Drama3 Windows NVIDIA"" && set DRAMA_NO_PAUSE=1 && call start.bat"
        ) else (
            echo [Drama 3] Drama 3 Studio is already running on port 8879.
        )
    )
) else if /I "%ACTIVE_TTS_PROVIDER%"=="openai_compatible" (
    if exist "index-tts\openai_tts_server.py" (
        if exist "index-tts\checkpoints\config.yaml" (
            netstat -ano | findstr ":7861 " >nul 2>&1
            if errorlevel 1 (
                echo [IndexTTS] Starting local IndexTTS-2.5 API on http://127.0.0.1:7861/v1 ...
                start "IndexTTS-2.5 Local API" /min cmd /c "cd /d ""%~dp0index-tts"" && set PYTHONUTF8=1 && set HF_ENDPOINT=https://hf-mirror.com && set INDEXTTS_USE_EMO_TEXT=1 && "".venv\Scripts\python.exe"" openai_tts_server.py"
            ) else (
                echo [IndexTTS] Local IndexTTS-2.5 API is already running on port 7861.
            )
        )
    )
)
".venv\Scripts\python.exe" -m inkvoice.launcher %*
if errorlevel 1 (
    echo.
    echo Server exited with an error.
    pause
)
