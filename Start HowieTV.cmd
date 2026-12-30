@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0dist\HowieTV.exe" (
  start "" "%~dp0dist\HowieTV.exe" %*
  exit /b
)
call "%~dp0FindPython.cmd"
if errorlevel 1 (
  pause
  exit /b 1
)
for %%P in ("%HOWIE_PY%") do set "HOWIE_PYW=%%~dpPpythonw.exe"
if exist "%HOWIE_PYW%" (
  start "" "%HOWIE_PYW%" -B "%~dp0app\howietv.py" %*
) else (
  "%HOWIE_PY%" -B "%~dp0app\howietv.py" %*
  if errorlevel 1 pause
)
