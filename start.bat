@echo off
cd /d "%~dp0"
set PY=py
where py >nul 2>nul || set PY=python
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python was not found.
  echo Download it from python.org and tick "Add Python to PATH" in the installer.
  echo Then run this file again.
  echo.
  pause
  exit /b
)
%PY% -c "import PIL" >nul 2>nul || (
  echo Installing the Pillow library, this happens only once...
  %PY% -m pip install pillow
)
%PY% RustPainter.py
if errorlevel 1 pause
