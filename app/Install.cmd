@echo off
rem YSSVirus Assistant installer: double-click this file.
rem It installs Python if needed, then asks whether this PC runs the AI or uses the one on another PC.
setlocal
title YSSVirus Assistant setup
cd /d "%~dp0"
call :findpy
if not defined PY (
  echo Python 3.11 or newer is needed. Installing it now, one time only ...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  call :findpy
)
if not defined PY (
  echo.
  echo Couldn't install Python automatically. Get it from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH"^), then double-click this file again.
  pause
  exit /b 1
)
"%PY%" aictl.py setup %*
echo.
pause
exit /b

:findpy
set "PY="
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable) if sys.version_info >= (3, 11) else None" 2^>nul') do set "PY=%%P"
if defined PY exit /b
for %%V in (313 312 311) do if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if defined PY exit /b
for /f "delims=" %%P in ('python -c "import sys; print(sys.executable) if sys.version_info >= (3, 11) else None" 2^>nul') do set "PY=%%P"
exit /b
