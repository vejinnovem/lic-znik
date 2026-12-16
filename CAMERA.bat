@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  set "PY=python"
) else (
  set "PY=py -3"
)
%PY% -m pip install "opencv-python-headless>=4.8,<5"
if errorlevel 1 (
  echo OpenCV installation failed.
  pause
  exit /b 1
)
echo Camera dependency installed. Restart lic-znik.
pause
