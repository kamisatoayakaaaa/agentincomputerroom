@echo off
setlocal
set "AGENT_PYTHON=%~dp0runtime\python311\python.exe"
if not exist "%AGENT_PYTHON%" set "AGENT_PYTHON=python.exe"
"%AGENT_PYTHON%" -B -X utf8 -I -S "%~dp0check_env.py" %*
set "AGENT_EXIT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %AGENT_EXIT%
