@echo off
setlocal
set "AGENT_PYTHON=%~dp0runtime\python311\python.exe"
if not exist "%AGENT_PYTHON%" set "AGENT_PYTHON=python.exe"
set "AGENT_MODEL=%~1"
if "%AGENT_MODEL%"=="" set "AGENT_MODEL=primary"
"%AGENT_PYTHON%" -B -X utf8 -I -S "%~dp0download_models.py" --model "%AGENT_MODEL%" --output "%~dp0models"
set "AGENT_EXIT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %AGENT_EXIT%
