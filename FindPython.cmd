@echo off
rem Shared launcher helper. Sets HOWIE_PY for the caller.
set "HOWIE_PY="
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -c "import sys,tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>&1
  if not errorlevel 1 set "HOWIE_PY=%~dp0runtime\python.exe"
)
if defined HOWIE_PY exit /b 0
where py.exe >nul 2>&1
if not errorlevel 1 (
  for /f "usebackq delims=" %%P in (`py -3 -c "import sys,tkinter; print(sys.executable) if sys.version_info >= (3,10) else None" 2^>nul`) do if exist "%%P" set "HOWIE_PY=%%P"
)
if defined HOWIE_PY exit /b 0
where python.exe >nul 2>&1
if not errorlevel 1 (
  for /f "usebackq delims=" %%P in (`python -c "import sys,tkinter; print(sys.executable) if sys.version_info >= (3,10) else None" 2^>nul`) do if exist "%%P" set "HOWIE_PY=%%P"
)
if defined HOWIE_PY exit /b 0
echo HowieTV needs Python 3.10 or newer with Tcl/Tk installed.
echo Install Python from https://www.python.org/downloads/windows/
echo Keep the default Tcl/Tk option enabled and enable the Python launcher.
echo Then open Start HowieTV.cmd again.
exit /b 1
