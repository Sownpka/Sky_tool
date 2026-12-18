@echo off
REM ===========================================================================
REM Build Sky Auto Player -> dist\SkyAutoPlayer\SkyAutoPlayer.exe (bien dich bang Nuitka)
REM
REM Nuitka bien dich Python -> ma may native: CHONG DICH NGUOC manh (khong con
REM file .pyc de decompile nhu PyInstaller). Nuitka tu di theo import nen khong
REM can liet ke tung module.
REM
REM   1) Tao moi truong ao sach .venv-build (chi requirements + nuitka)
REM      -> tranh keo ca torch/pandas/... da cai san tren may vao exe.
REM   2) Nuitka bien dich gui.py -> thu muc dist\SkyAutoPlayer\ (standalone).
REM      Lan dau Nuitka co the tai trinh bien dich MinGW64 (--assume-yes).
REM   3) Ky so cac file trong thu muc do (installer\sign_files.ps1) neu da
REM      cau hinh chung chi; chua cau hinh thi bo qua.
REM
REM Khong dung --onefile nua: exe tu giai nen vao %%TEMP%% roi chay la kieu
REM antivirus / SmartScreen hay nghi ngo. Trinh cai dat Inno da dong goi ca
REM thu muc thanh 1 file nen onefile khong can thiet.
REM
REM Ban dong goi KHONG kem assets\sounds (tieng mau thu tu game, khong phai ma nguon
REM mo - dieu kien cua SignPath Foundation, xem CODE_SIGNING_POLICY.md): app dung tieng
REM tong hop, nguoi dung tu them goi tieng .zip (sound_pack.py).
REM
REM Sau do dung installer\build_installer.bat de tao trinh cai dat (Inno Setup).
REM ===========================================================================
cd /d "%~dp0"
set VENV=.venv-build
set OUTDIR=dist\SkyAutoPlayer

if not exist "%VENV%\Scripts\python.exe" (
  echo [1/3] Tao moi truong build sach %VENV% ...
  python -m venv "%VENV%" || goto :fail
)
echo [1/3] Cai thu vien build (requirements + nuitka) ...
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt nuitka || goto :fail

REM Phien ban lay tu app_config.APP_VERSION (nguon duy nhat - updater so sanh theo so nay)
REM ("call" o dau: cmd khong cat mat dau nhay khi lenh bat dau bang dau nhay)
for /f "delims=" %%v in ('call "%VENV%\Scripts\python.exe" -c "import app_config; print(app_config.APP_VERSION)"') do set APPVER=%%v
if "%APPVER%"=="" goto :fail

REM Xoa ban build cu (ca file onefile cu dist\SkyAutoPlayer.exe) de khong lan file thua vao trinh cai dat
if exist "%OUTDIR%" rmdir /s /q "%OUTDIR%"
if exist "%OUTDIR%.dist" rmdir /s /q "%OUTDIR%.dist"
if exist "dist\SkyAutoPlayer.exe" del /q "dist\SkyAutoPlayer.exe"

echo [2/3] Bien dich %APPVER% bang Nuitka (lan dau co the tai MinGW, mat vai phut) ...
"%VENV%\Scripts\python.exe" -m nuitka --standalone --assume-yes-for-downloads ^
  --windows-console-mode=disable ^
  --enable-plugin=tk-inter ^
  --include-package-data=customtkinter ^
  --include-package-data=pygame ^
  --include-data-files=assets/*.*=assets/ ^
  --include-data-files=PRIVACY.md=PRIVACY.md ^
  --windows-icon-from-ico=assets\icon.ico ^
  --company-name="Fernxel Studio" ^
  --product-name="Sky Auto Player" ^
  --file-description="Sky Auto Player" ^
  --copyright="Fernxel Studio. MIT License." ^
  --file-version=%APPVER% ^
  --product-version=%APPVER% ^
  --output-dir=dist ^
  --output-folder-name=SkyAutoPlayer ^
  --output-filename=SkyAutoPlayer.exe ^
  --remove-output ^
  gui.py || goto :fail
REM Nuitka luon them duoi ".dist" vao ten thu muc -> doi ve dist\SkyAutoPlayer
move "%OUTDIR%.dist" "%OUTDIR%" >nul || goto :fail
if not exist "%OUTDIR%\SkyAutoPlayer.exe" goto :fail
if not exist "%OUTDIR%\assets\icon.ico" goto :fail

echo [3/3] Ky so cac file trong %OUTDIR% ...
powershell -NoProfile -ExecutionPolicy Bypass -File "installer\sign_files.ps1" -Dir "%OUTDIR%" || goto :fail

echo.
echo Xong! Thu muc: %OUTDIR%\  (chay %OUTDIR%\SkyAutoPlayer.exe)
echo Tiep theo: chay installer\build_installer.bat de tao trinh cai dat.
exit /b 0

:fail
echo.
echo Build that bai. Kiem tra:
echo   - Python co trong PATH khong (python --version)
echo   - Ket noi mang de pip install requirements.txt + nuitka (va tai MinGW lan dau)
echo   - Neu loi o buoc ky so: xem thong bao cua installer\sign_files.ps1
exit /b 1
