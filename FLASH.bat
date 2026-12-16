@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (set "PY=python") else (set "PY=py -3")
where arduino-cli >nul 2>nul
if errorlevel 1 (
  echo Arduino CLI may need installation. If not installed, run:
  echo winget install --id ArduinoSA.CLI --exact
)
%PY% -c "import serial" >nul 2>nul || %PY% -m pip install pyserial
%PY% python\setup_tool.py flash
pause
