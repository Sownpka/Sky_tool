@echo off
REM ===========================================================================
REM Tao trinh cai dat SkyAutoPlayer-Setup.exe tu Inno Setup script.
REM Can: Inno Setup 6.5 tro len (da test voi 7.1.1) (https://jrsoftware.org/isdl.php) -> ISCC.exe
REM Truoc do phai chay build.bat o thu muc goc de co thu muc dist\SkyAutoPlayer\
REM ===========================================================================
cd /d "%~dp0"

REM Tim ISCC.exe: uu tien Inno Setup 7 (Program Files), roi toi ban 6 (Program Files x86)
set ISCC="%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not exist %ISCC% set ISCC="%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not exist %ISCC% set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% (
  echo Khong tim thay ISCC.exe.
  echo Cai Inno Setup 6.5+ hoac 7 tu https://jrsoftware.org/isdl.php roi chay lai.
  exit /b 1
)

if not exist "..\dist\SkyAutoPlayer\SkyAutoPlayer.exe" (
  echo Chua co ..\dist\SkyAutoPlayer\SkyAutoPlayer.exe
  echo Chay build.bat o thu muc goc truoc de dong goi app.
  exit /b 1
)

REM Phien ban = app_config.APP_VERSION (cung so voi exe, updater so sanh theo so nay)
set PY=%~dp0..\.venv-build\Scripts\python.exe
if not exist "%PY%" set PY=python
pushd ..
for /f "delims=" %%v in ('call "%PY%" -c "import app_config; print(app_config.APP_VERSION)"') do set APPVER=%%v
popd
if "%APPVER%"=="" (
  echo Khong doc duoc APP_VERSION trong app_config.py
  exit /b 1
)

REM Trang chinh sach quyen rieng tu trong trinh cai: PRIVACY.md -> dist\privacy-vi.rtf, privacy-en.rtf
"%PY%" build_privacy_rtf.py || goto :fail

%ISCC% /DMyAppVersion=%APPVER% SkyAutoPlayer.iss || goto :fail
echo.
echo Xong! Trinh cai dat %APPVER%: dist\SkyAutoPlayer-Setup.exe
exit /b 0

:fail
echo.
echo Bien dich installer that bai. Kiem tra log cua ISCC o tren.
exit /b 1
