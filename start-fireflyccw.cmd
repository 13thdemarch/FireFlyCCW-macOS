@echo off
setlocal
rem Primary FireFlyCCW desktop launcher: Live2D plus the multi-mode conversation window.
cd /d "%~dp0"

where uv >nul 2>&1
if errorlevel 1 (
    echo [FireFlyCCW] uv was not found in PATH.
    echo Install uv from https://docs.astral.sh/uv/
    set "EXIT_CODE=1"
    goto :finish
)

uv run --locked fireflyccw desktop %*
set "EXIT_CODE=%ERRORLEVEL%"

:finish
if not "%EXIT_CODE%"=="0" (
    echo [FireFlyCCW] Desktop launcher failed with exit code %EXIT_CODE%.
    echo %CMDCMDLINE% | find /i "/c" >nul 2>&1
    if not errorlevel 1 if not defined CI pause
)
exit /b %EXIT_CODE%
