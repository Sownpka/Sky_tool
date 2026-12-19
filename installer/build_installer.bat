@echo off
REM ===========================================================================
REM Tao trinh cai dat SkyAutoPlayer-Setup.exe tu Inno Setup script.
REM Can: Inno Setup 6.5 tro len (da test voi 7.1.1) (https://jrsoftware.org/isdl.php) -> ISCC.exe
REM Truoc do phai chay build.bat o thu muc goc de co thu muc dist\SkyAutoPlayer\
REM
REM Ky so: neu da dat SKY_SIGN_THUMBPRINT / SKY_SIGN_PFX / SKY_SIGN_ARGS (xem sign_files.ps1)
REM thi Inno ky luon trinh cai + trinh go (unins000.exe). Chua dat thi tao ban chua ky.
REM
REM SKY_SIGN_EXTERNAL=1: ky bang dich vu ngoai (SignPath, xem .github\workflows\release.yml). Lan chay dau
REM Inno xuat trinh go ra dist\uninstaller\*.e32 roi DUNG (ma loi khac 0); ky file do, chep de len, chay lai
REM thi moi ra trinh cai. File .e32 cung la chuong trinh tam ma Setup chay luc cai nen bat buoc phai ky.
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

if "%SKY_SIGN_EXTERNAL%"=="1" (
  if not exist "..\dist\uninstaller" mkdir "..\dist\uninstaller"
  %ISCC% /DMyAppVersion=%APPVER% /DExternalSigning SkyAutoPlayer.iss || goto :fail
  goto :done
)

set SIGN=0
if defined SKY_SIGN_THUMBPRINT set SIGN=1
if defined SKY_SIGN_PFX set SIGN=1
if defined SKY_SIGN_ARGS set SIGN=1

if "%SIGN%"=="1" (
  echo Ky so trinh cai dat bang installer\sign_files.ps1 ...
  %ISCC% /DMyAppVersion=%APPVER% /DSignToolName=sky "/Ssky=powershell.exe -NoProfile -ExecutionPolicy Bypass -File $q%~dp0sign_files.ps1$q -File $f" SkyAutoPlayer.iss || goto :fail
) else (
  if "%SKY_SIGN_REQUIRED%"=="1" (
    echo SKY_SIGN_REQUIRED=1 nhung chua cau hinh chung chi ky so - xem installer\sign_files.ps1
    exit /b 1
  )
  echo [canh bao] Chua cau hinh chung chi ky so - trinh cai dat se KHONG duoc ky.
  %ISCC% /DMyAppVersion=%APPVER% SkyAutoPlayer.iss || goto :fail
)
:done
echo.
echo Xong! Trinh cai dat %APPVER%: dist\SkyAutoPlayer-Setup.exe
exit /b 0

:fail
echo.
echo Bien dich installer that bai. Kiem tra log cua ISCC o tren.
exit /b 1
