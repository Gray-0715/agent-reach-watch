@echo off
setlocal
set "SKILL_ROOT=%USERPROFILE%\.agents\skills\agent-reach"
set "VENV_PY=%SKILL_ROOT%\reel_helper\.venv\Scripts\python.exe"
set "WATCH_DIR=%SKILL_ROOT%\video_watch"
if /I "%~1"=="doctor" (
    "%VENV_PY%" "%WATCH_DIR%\setup.py" --json
    exit /b %ERRORLEVEL%
)
if /I "%~1"=="--doctor" (
    "%VENV_PY%" "%WATCH_DIR%\setup.py" --json
    exit /b %ERRORLEVEL%
)
if /I "%~1"=="setup" (
    "%VENV_PY%" "%WATCH_DIR%\setup.py" %2 %3 %4 %5 %6 %7 %8 %9
    exit /b %ERRORLEVEL%
)
"%VENV_PY%" "%WATCH_DIR%\watch.py" %*
exit /b %ERRORLEVEL%
