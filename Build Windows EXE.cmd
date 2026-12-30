@echo off
setlocal
cd /d "%~dp0"
call "%~dp0FindPython.cmd"
if errorlevel 1 goto fail
echo.
echo This optional build will make a portable, standalone HowieTV.exe.
echo It downloads PyInstaller into a local build environment if needed.
echo The remote itself never needs the internet.
pause
if not exist ".build-venv\Scripts\python.exe" "%HOWIE_PY%" -m venv ".build-venv"
if errorlevel 1 goto fail
".build-venv\Scripts\python.exe" -m pip install --disable-pip-version-check pyinstaller
if errorlevel 1 goto fail
".build-venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name HowieTV --icon "%~dp0app\howietv.ico" --paths "%~dp0app\third_party" --hidden-import websockets.sync.client --hidden-import websockets.exceptions --add-data "%~dp0app\third_party;third_party" --add-data "%~dp0app\howietv.png;." --distpath "%~dp0dist" --workpath "%~dp0build" --specpath "%~dp0build" "%~dp0app\howietv.py"
if errorlevel 1 goto fail
echo.
echo Built: "%~dp0dist\HowieTV.exe"
echo Test it with Try Demo.cmd before connecting to your TV.
pause
exit /b 0
:fail
echo.
echo Build did not complete. Start HowieTV.cmd still runs from source if Python is installed.
pause
exit /b 1
