@echo off
cd /d "%~dp0"
REM  build.bat            -> opens clickable choices; ZIP only is selected by default
REM  build.bat bundle     -> opens choices with rclone bundling enabled
REM  build.bat nobundle   -> opens choices with rclone bundling disabled
REM  build.bat zip        -> rebuild the EXE with the current icon and create a ZIP
REM  build.bat package    -> ZIP the existing dist-handova\Handova folder without rebuilding
REM  build.bat apk        -> build the Android debug APK
if /i "%~1"=="apk" goto :apk
if /i "%~1"=="zip" goto :zip
if /i "%~1"=="package" (python build.py --package-only & goto :end)
if /i "%1"=="bundle"   (python build.py --bundle   & goto :end)
if /i "%1"=="nobundle" (python build.py --no-bundle & goto :end)
python build.py
:finish
pause
exit /b 0
:apk
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0android\build-apk.ps1"
if errorlevel 1 goto :failed
goto :finish
:failed
set "build_error=%errorlevel%"
pause
exit /b %build_error%
:zip
if exist "dist-handova\Handova\rclone.exe" goto :zipbundle
if exist "dist-handova\Handova\_internal\rclone.exe" goto :zipbundle
python build.py --no-bundle --zip
goto :finish
:zipbundle
python build.py --bundle --zip
goto :finish
:end
pause
