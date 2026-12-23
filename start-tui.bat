@echo off
rem Launch the AiCoder TUI with the project's virtual environment on PATH
rem (the backend is spawned as "python -m aicoder --serve"). Prefers .venv,
rem as the README does; falls back to an older venv\.
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PATH=%~dp0.venv\Scripts;%PATH%"
) else if exist "%~dp0venv\Scripts\python.exe" (
    set "PATH=%~dp0venv\Scripts;%PATH%"
) else (
    echo No virtual environment found. In the repository root run:
    echo     python -m venv .venv
    echo     .venv\Scripts\python.exe -m pip install -e ".[dev]"
    exit /b 1
)
cd aicoder-tui
call npm run dev
