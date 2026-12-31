@echo off
setlocal
cd /d "%~dp0"
where ffmpeg >nul 2>&1 || goto :missing
where ffprobe >nul 2>&1 || goto :missing
if not exist .venv\Scripts\python.exe (
    py -3 -m venv .venv || goto :error
)
.venv\Scripts\python.exe -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 'Install Python 3.11 or newer.')" || goto :error
fc /b requirements.txt .venv\.installed-requirements >nul 2>&1
if errorlevel 1 (
    .venv\Scripts\python.exe -m pip install -r requirements.txt || goto :error
    copy /y requirements.txt .venv\.installed-requirements >nul
)
.venv\Scripts\python.exe app.py %*
if errorlevel 1 goto :error
exit /b 0
:missing
echo FFmpeg and ffprobe must be on PATH. See README.md.
:error
pause
exit /b 1
