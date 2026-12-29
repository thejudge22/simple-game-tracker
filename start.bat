@echo off
setlocal
cd /d "%~dp0"

if "%HOST%"=="" set "HOST=127.0.0.1"
if "%PORT%"=="" set "PORT=8765"

set "DEMO=0"
set "DEV=0"
set "OPEN_BROWSER=1"

:parse_args
if "%~1"=="" goto after_args
if /I "%~1"=="--no-open" set "OPEN_BROWSER=0"
if /I "%~1"=="--dev" set "DEV=1"
if /I "%~1"=="--demo" set "DEMO=1"
if /I "%~1"=="--help" goto usage
if /I "%~1"=="-h" goto usage
shift
goto parse_args

:usage
echo Usage: start.bat [--no-open] [--dev] [--demo] [--help]
exit /b 0

:after_args
if "%DEMO%"=="1" (
  if "%GAME_TRACKER_SEED_ON_EMPTY%"=="" set "GAME_TRACKER_SEED_ON_EMPTY=%~dp0examples\sample_library.json"
)

set "RELOAD_FLAG="
if "%DEV%"=="1" set "RELOAD_FLAG=--reload"

set "URL=http://%HOST%:%PORT%"
if "%OPEN_BROWSER%"=="1" start "" cmd /c "timeout /t 2 /nobreak >nul & start \"\" \"%URL%\""

echo Starting Simple Game Tracker at %URL% ... (Ctrl+C to stop)

where uv >nul 2>&1
if %ERRORLEVEL%==0 (
  uv run uvicorn app.main:app --host %HOST% --port %PORT% %RELOAD_FLAG%
  exit /b %ERRORLEVEL%
)

if exist ".venv\Scripts\uvicorn.exe" (
  ".venv\Scripts\uvicorn.exe" app.main:app --host %HOST% --port %PORT% %RELOAD_FLAG%
  exit /b %ERRORLEVEL%
)

python -m uvicorn app.main:app --host %HOST% --port %PORT% %RELOAD_FLAG%
exit /b %ERRORLEVEL%
