@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=py
where py >nul 2>nul || set PY=python
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python не найден.
  echo Скачай его с сайта python.org и при установке поставь галочку "Add Python to PATH".
  echo Потом запусти этот файл ещё раз.
  echo.
  pause
  exit /b
)
%PY% -c "import PIL" >nul 2>nul || (
  echo Ставлю библиотеку Pillow, это один раз...
  %PY% -m pip install pillow
)
%PY% RustPainter.py
if errorlevel 1 pause
