@echo off
setlocal
rem Prefer the explicitly enabled portable interpreter, otherwise use Python 3.11.
set "JAVA_AGENT_PYTHON=python.exe"
if exist "%~dp0runtime\python311\python.exe" set "JAVA_AGENT_PYTHON=%~dp0runtime\python311\python.exe"
"%JAVA_AGENT_PYTHON%" -B -X utf8 -I -S "%~dp0launch.py" %*
set "JAVA_AGENT_EXIT=%ERRORLEVEL%"
if not "%JAVA_AGENT_EXIT%"=="0" echo Java Agent exited with code %JAVA_AGENT_EXIT%.
if "%~1"=="" pause
exit /b %JAVA_AGENT_EXIT%
