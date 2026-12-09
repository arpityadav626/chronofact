@echo off
setlocal enabledelayedexpansion
title ChronoFact v3 - local run
cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python 3.10+ not found on PATH. Install from python.org and tick "Add Python to PATH".
  pause & exit /b 1
)

if not exist "venv\Scripts\activate.bat" (
  echo Creating virtual environment - first run only...
  python -m venv venv
)
call venv\Scripts\activate.bat

python -c "import fastapi, jwt, cryptography, pypdf" >nul 2>&1
if errorlevel 1 (
  echo Installing dependencies - first run only, needs internet...
  python -m pip install -q -r requirements.txt
  if errorlevel 1 ( echo [ERROR] pip install failed & pause & exit /b 1 )
)

REM ---- local demo settings (public demo accounts, synthetic data only) ----
set CHRONOFACT_ENV=development
set CHRONOFACT_DEMO_MODE=true
REM Fixed local login (overrides any CHRONOFACT_USER/PASSWORD left over in Windows environment variables)
set CHRONOFACT_USER=examiner
set CHRONOFACT_PASSWORD=ChronoFact-Local-2026
set CHRONOFACT_ANALYST_USER=
set CHRONOFACT_ANALYST_PASSWORD=
if not defined CHRONOFACT_DATA_DIR set CHRONOFACT_DATA_DIR=%CD%\chronofact-data
set CHRONOFACT_VAULT_KEY_B64=kUPIpkwEMr_-jsbuvNfCUdZIrAXE1X0OhNXhSt-tL08=

REM ---- AI settings you keep private: copy local_llm.bat.example to local_llm.bat and edit (it is git-ignored) ----
if exist "local_llm.bat" call "local_llm.bat"

REM ---- AI: use local Ollama automatically if it is installed (unless local_llm.bat chose a provider) ----
if defined LLM_PROVIDER (
  echo AI provider from local_llm.bat: %LLM_PROVIDER%
) else (
where ollama >nul 2>&1
if not errorlevel 1 (
  if not defined LLM_PROVIDER set LLM_PROVIDER=ollama
  if not defined LLM_MODEL set LLM_MODEL=llama3.1:8b
  echo Ollama found. Make sure the model is pulled:  ollama pull llama3.1:8b
) else (
  echo Ollama not found - AI analyst will show "not configured" until you set a provider in AI settings.
)
)

echo.
echo  ChronoFact v3 is starting at  http://127.0.0.1:8000
echo  LOGIN:  username  examiner      password  ChronoFact-Local-2026
echo  Press Ctrl+C to stop.
echo.
python run.py
pause
