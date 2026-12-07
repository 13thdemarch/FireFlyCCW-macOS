@echo off
setlocal DisableDelayedExpansion
rem Primary FireFlyCCW desktop launcher: Live2D plus the multi-mode conversation window.
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "LOG_DIR=%~dp0.fireflycw\logs"
if defined FIREFLY_DATA_DIR set "LOG_DIR=%FIREFLY_DATA_DIR%\logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1
set "LOG_FILE=%LOG_DIR%\launcher.log"
type nul > "%LOG_FILE%" 2>nul
if not errorlevel 1 goto :log_ready

set "LOG_DIR=%TEMP%\fireflyccw-logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1
set "LOG_FILE=%LOG_DIR%\launcher.log"
type nul > "%LOG_FILE%" 2>nul

:log_ready
call :log "=== FireFlyCCW Desktop Launcher ==="
call :log "Time: %DATE% %TIME%"
call :log_var "Directory: " CD
ver >> "%LOG_FILE%" 2>&1

if not exist "pyproject.toml" goto :missing_project
if not exist "uv.lock" goto :missing_lock

set "UV_BIN="
where uv >nul 2>&1
if not errorlevel 1 set "UV_BIN=uv"
if defined UV_BIN goto :uv_ready
if exist "%USERPROFILE%\.local\bin\uv.exe" goto :use_local_uv
if exist "%USERPROFILE%\.cargo\bin\uv.exe" goto :use_cargo_uv
if exist "%LOCALAPPDATA%\Programs\uv\uv.exe" goto :use_appdata_uv
goto :missing_uv

:use_local_uv
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
set "UV_BIN=%USERPROFILE%\.local\bin\uv.exe"
goto :uv_ready

:use_cargo_uv
set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
set "UV_BIN=%USERPROFILE%\.cargo\bin\uv.exe"
goto :uv_ready

:use_appdata_uv
set "PATH=%LOCALAPPDATA%\Programs\uv;%PATH%"
set "UV_BIN=%LOCALAPPDATA%\Programs\uv\uv.exe"
goto :uv_ready

:missing_project
call :log "[FireFlyCCW] pyproject.toml was not found in the launcher directory."
call :log "Please extract the entire archive to a normal folder before running start-fireflyccw.cmd."
set "EXIT_CODE=1"
goto :finish

:missing_lock
call :log "[FireFlyCCW] uv.lock was not found in the launcher directory."
call :log "Please extract the entire archive to a normal folder before running start-fireflyccw.cmd."
set "EXIT_CODE=1"
goto :finish

:missing_uv
call :log "[FireFlyCCW] uv was not found in PATH or common user install locations."
call :log "Install uv from https://docs.astral.sh/uv/ and then reopen this launcher."
set "EXIT_CODE=1"
goto :finish

:uv_ready
call :log_var "Using uv: " UV_BIN
call "%UV_BIN%" --version >> "%LOG_FILE%" 2>&1

echo [FireFlyCCW] Starting desktop application...
echo [FireFlyCCW] First launch may take a moment while uv prepares Python and dependencies.
call :say_var "[FireFlyCCW] Launcher log: " LOG_FILE
call "%UV_BIN%" run --locked fireflyccw desktop %* >> "%LOG_FILE%" 2>&1
set "EXIT_CODE=%ERRORLEVEL%"
call :log "[FireFlyCCW] Process exited with code %EXIT_CODE%."

:finish
if "%EXIT_CODE%"=="0" exit /b 0
echo.
echo [FireFlyCCW] Desktop launcher failed with exit code %EXIT_CODE%.
call :say_var "[FireFlyCCW] Full log saved to: " LOG_FILE
echo --- Launcher Log ---
if exist "%LOG_FILE%" type "%LOG_FILE%"
echo --------------------
call :maybe_pause
exit /b %EXIT_CODE%

:log
setlocal DisableDelayedExpansion
set "_LINE=%~1"
setlocal EnableDelayedExpansion
>> "!LOG_FILE!" echo(!_LINE!
endlocal
endlocal
exit /b 0

:log_var
setlocal DisableDelayedExpansion
set "_PREFIX=%~1"
set "_VAR=%~2"
setlocal EnableDelayedExpansion
for %%V in ("!_VAR!") do >> "!LOG_FILE!" echo(!_PREFIX!!%%~V!
endlocal
endlocal
exit /b 0

:say_var
setlocal DisableDelayedExpansion
set "_PREFIX=%~1"
set "_VAR=%~2"
setlocal EnableDelayedExpansion
for %%V in ("!_VAR!") do echo(!_PREFIX!!%%~V!
endlocal
endlocal
exit /b 0

:maybe_pause
if defined CI exit /b 0
if defined FIREFLY_NO_PAUSE exit /b 0
setlocal EnableDelayedExpansion
set "_CMD=!CMDCMDLINE!"
set "_CMD=!_CMD:"=!"
if /i not "!_CMD:/c=!"=="!_CMD!" (
    endlocal
    pause
    exit /b 0
)
endlocal
exit /b 0
