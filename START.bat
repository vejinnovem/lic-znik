@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Install Python 3.10+ from https://www.python.org/downloads/windows/
    echo Select Add Python to PATH.
    pause
    exit /b 1
  )
  set "PY=python"
) else (
  set "PY=py -3"
)
%PY% -c "import serial; from serial.tools import list_ports" >nul 2>nul
if errorlevel 1 (
  %PY% -m pip install pyserial
  if errorlevel 1 (
    echo pyserial installation failed. MOCK mode remains available.
  )
)
%PY% python\setup_tool.py beamng --auto
%PY% python\launcher.py
pause
