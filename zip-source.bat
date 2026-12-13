@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>&1
if not errorlevel 1 goto :use_python
where py >nul 2>&1
if not errorlevel 1 goto :use_py
goto :no_python

:use_python
python "%~dp0zip_source.py"
if errorlevel 1 goto :failed
goto :success

:use_py
py -3 "%~dp0zip_source.py"
if errorlevel 1 goto :failed
goto :success

:success
set "RESULT=0"
goto :finish

:failed
set "RESULT=%ERRORLEVEL%"
echo Source ZIP creation failed.
goto :finish

:no_python
echo Python 3 was not found. Install Python 3 and try again.
set "RESULT=1"

:finish
if /i "%~1"=="--no-pause" goto :exit
pause
:exit
exit /b %RESULT%
