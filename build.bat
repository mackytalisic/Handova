@echo off
setlocal
cd /d "%~dp0"
REM  build.bat            -> opens a terminal menu; ZIP only is selected by default
REM  build.bat bundle     -> opens the terminal menu with dufs bundling enabled
REM  build.bat nobundle   -> opens the terminal menu with dufs bundling disabled
REM  build.bat zip        -> rebuild the EXE and create a ZIP with dufs.exe in bin\
REM  build.bat installer  -> build PasSend-Setup.exe (Inno Setup is installed with winget if missing)
REM  build.bat package    -> ZIP the existing dist\PasSend folder without rebuilding
REM  build.bat apk        -> build the Android debug APK
REM  If dufs.exe is missing, it is installed with winget first.
if /i "%~1"=="apk" goto :apk
if /i "%~1"=="installer" goto :installer
if /i "%~1"=="package" goto :package
if /i "%~1"=="nobundle" goto :nobundle
if /i "%~1"=="zip" goto :zip
if /i "%~1"=="bundle" goto :bundle

REM  Plain run: carry on even without dufs, because bundling can be left unticked.
call :ensure_dufs
python build.py
goto :result

:bundle
call :ensure_dufs
if errorlevel 1 goto :failed
python build.py --bundle
goto :result

:zip
call :ensure_dufs
if errorlevel 1 goto :failed
python build.py --bundle --zip
goto :result

:installer
call :ensure_dufs
if errorlevel 1 goto :failed
python build.py --bundle --installer --no-zip
goto :result

:nobundle
python build.py --no-bundle
goto :result

:package
python build.py --package-only
goto :result

:apk
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0android\build-apk.ps1"
goto :result

:result
if errorlevel 1 goto :failed
pause
exit /b 0

:failed
echo.
echo Build failed. See the messages above.
pause
exit /b 1

:ensure_dufs
python -c "import sys, build; sys.exit(0 if build.find_dufs() else 1)"
if not errorlevel 1 exit /b 0
echo dufs.exe was not found. Installing it with winget...
winget install -e --id sigoden.Dufs --accept-source-agreements --accept-package-agreements
python -c "import sys, build; sys.exit(0 if build.find_dufs() else 1)"
if not errorlevel 1 exit /b 0
echo Could not get dufs. Copy dufs.exe into windows\bin\ and run this again.
exit /b 1
