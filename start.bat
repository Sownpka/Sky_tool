@echo off
REM Run Sky Auto Player from source; installs dependencies on first run.
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Khong tim thay Python. Cai Python 3.10+ tai https://www.python.org/downloads/
  echo ^(nho tick "Add python.exe to PATH" khi cai^)
  pause
  exit /b 1
)
python -c "import customtkinter, mido, pydirectinput, keyboard, PIL, pygame" >nul 2>nul
if errorlevel 1 (
  echo Dang cai thu vien lan dau...
  python -m pip install -r requirements.txt
)
start "" pythonw gui.py
