@echo off
rem Compatibility alias for start-fireflyccw.cmd; both launch the unified Live2D desktop application.
call "%~dp0start-fireflyccw.cmd" %*
exit /b %ERRORLEVEL%
