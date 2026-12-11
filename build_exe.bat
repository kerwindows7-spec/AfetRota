@echo off
rem Builds dist\AfetRota\AfetRota.exe  (run on Windows, needs Python 3.11+ and internet)
setlocal
cd /d "%~dp0"

set "PY=python"
%PY% -c "import venv" >nul 2>&1 && goto :make_venv
set "PY=py -3"
%PY% -c "import venv" >nul 2>&1 && goto :make_venv
echo No working Python was found. Install Python 3.12 from https://www.python.org/downloads/
goto :fail

:make_venv
rem Always a fresh environment, so that unrelated packages (such as PyQt5) cannot get in
if exist .venv-build rmdir /s /q .venv-build
%PY% -m venv .venv-build || goto :fail
set "VPY=.venv-build\Scripts\python.exe"
%VPY% -m pip install --upgrade pip || goto :fail
%VPY% -m pip install -r requirements.txt pyinstaller || goto :fail
%VPY% -m PyInstaller --noconfirm --clean --windowed --name AfetRota ^
  --add-data "rota\web;rota\web" ^
  --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide2 ^
  --exclude-module PySide6 --exclude-module qtpy --exclude-module tkinter ^
  run.py || goto :fail
%VPY% tools\collect_licenses.py dist\AfetRota || goto :fail
echo.
echo OK: share the whole folder dist\AfetRota (zip it). Start AfetRota.exe inside.
pause
exit /b 0

:fail
echo.
echo BUILD FAILED - see the messages above.
pause
exit /b 1
