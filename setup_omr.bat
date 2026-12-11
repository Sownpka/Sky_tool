@echo off
setlocal
REM Cai cong cu doc anh / PDF ban nhac (homr) vao moi truong ao .venv-omr canh app.
REM App tu tim thay .venv-omr, ke ca khi chay ban .exe (dat file nay canh SkyAutoPlayer.exe).
REM homr can Python 3.11 tro len; gioi han 3.11 - 3.13 cho chac co du ban dung san cua thu vien.
cd /d "%~dp0"
REM pip cu doc requirements-omr.txt (chu thich tieng Viet) theo bang ma Windows -> loi; ep doc UTF-8
set "PYTHONUTF8=1"
set "PYCHECK=import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 13) else 1)"

REM Moi truong cu tao bang Python khong ho tro (hoac Python goc da bi go) -> tao lai
if exist ".venv-omr\Scripts\python.exe" (
  ".venv-omr\Scripts\python.exe" -c "%PYCHECK%" >nul 2>nul
  if errorlevel 1 (
    echo Moi truong .venv-omr cu khong dung duoc, dang tao lai ...
    rmdir /s /q ".venv-omr"
  )
)
if exist ".venv-omr\Scripts\python.exe" goto install

call :find_python
if defined PY goto create
echo Khong tim thay Python 3.11 - 3.13 tren may.
where winget >nul 2>nul
if errorlevel 1 goto nopython
choice /c YN /m "Tu dong cai Python 3.11 cho tai khoan nay bang winget"
if errorlevel 2 goto nopython
winget install -e --id Python.Python.3.11 --scope user --accept-package-agreements --accept-source-agreements
call :find_python
if not defined PY goto nopython

:create
echo Dang tao moi truong ao .venv-omr bang %PY% ...
%PY% -m venv .venv-omr
if errorlevel 1 goto fail

:install
echo Dang cai thu vien cho homr ^(tai vai tram MB, co the mat vai phut^)...
".venv-omr\Scripts\python.exe" -m pip install --disable-pip-version-check --upgrade pip
".venv-omr\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements-omr.txt
if errorlevel 1 goto fail
echo Dang tai model nhan dang cua homr ^(~140 MB, mot lan^)...
".venv-omr\Scripts\python.exe" -I -m homr.main --init --no-title
if errorlevel 1 goto fail
echo.
echo Xong! Quay lai Sky Auto Player, bam Convert lai voi file anh hoac PDF.
pause
exit /b 0

:nopython
echo.
echo Hay cai Python 3.11 tai https://www.python.org/downloads/release/python-3119/
echo ^(nho tick "Add python.exe to PATH"^), roi chay lai file nay.
pause
exit /b 1

:fail
echo.
echo Cai dat that bai. Kiem tra ket noi mang va thu lai.
pause
exit /b 1

REM Tim Python 3.11 - 3.13: py launcher -> thu muc cai mac dinh theo nguoi dung -> "python" trong PATH
:find_python
set "PY="
for %%v in (3.12 3.11 3.13) do (
  if not defined PY (
    py -%%v -c "import sys" >nul 2>nul && set "PY=py -%%v"
  )
)
if defined PY exit /b 0
for %%d in (Python312 Python311 Python313) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\%%d\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\%%d\python.exe"
)
if defined PY exit /b 0
python -c "%PYCHECK%" >nul 2>nul && set "PY=python"
exit /b 0
