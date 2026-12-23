@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo ==============================================
echo  Tuval - Derleme (PyInstaller, onedir) %~1
echo ==============================================
rem build.bat            : bireysel surum (dist\) + kurucu
rem build.bat kurumsal   : QR aktarimi, tunel ve otomatik guncelleme olmadan (dist_kurumsal\) + ZIP
set "DIST=dist"
set "WORK=build"
set "BVENV=.buildvenv"
if exist "src\_kurumsal.py" del "src\_kurumsal.py"
if /i "%~1"=="kurumsal" (set "DIST=dist_kurumsal" & set "WORK=build_kurumsal" & set "KURUMSAL=1" & set "BVENV=.buildvenv_kurumsal")

set "PY="
where py >nul 2>nul && (py -3.12 -c "pass" >nul 2>nul && set "PY=py -3.12" || set "PY=py -3")
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (echo HATA: Python bulunamadi. & exit /b 1)

if not exist "resources\tessdata\tur.traineddata" goto :notess
if not exist "resources\tessdata\eng.traineddata" goto :notess
%PY% tools\ses_indir.py --denetle || goto :noses

rem Temiz derleme ortami: .venv'e dokunmaz
if exist "%BVENV%" rmdir /s /q "%BVENV%"
echo [1/6] Derleme ortami kuruluyor...
%PY% -m venv %BVENV% || goto :hata
set "VP=%BVENV%\Scripts\python.exe"
"%VP%" -m pip install --upgrade pip >nul || goto :hata
echo [2/6] Gereksinimler kuruluyor...
"%VP%" -m pip install -r requirements.txt pyinstaller || goto :hata
echo [3/6] Simge uretiliyor...
"%VP%" packaging\make_icon.py || goto :hata
echo [4/6] Derleniyor...
if exist "%WORK%" rmdir /s /q "%WORK%"
if exist "%DIST%" rmdir /s /q "%DIST%"
if defined KURUMSAL >"src\_kurumsal.py" echo KURUMSAL = True
"%VP%" -m PyInstaller --noconfirm --clean --distpath "%DIST%" --workpath "%WORK%" packaging\pdfannotator.spec || goto :hata
echo [5/6] Kendi kendini sinama (--selftest)...
"%DIST%\PDF Annotator\PDF Annotator.exe" --selftest "%DIST%\PDF Annotator\selftest.txt"
if errorlevel 1 (type "%DIST%\PDF Annotator\selftest.txt" & goto :hata)
type "%DIST%\PDF Annotator\selftest.txt"
"%VP%" -c "import sys;sys.path.insert(0,'src');import appinfo;print(appinfo.VERSION)" > "%WORK%\ver.txt"
set /p APPVER=<"%WORK%\ver.txt"
if defined KURUMSAL goto :zip
echo [6/6] Kurucu (Inno Setup)...
set "ISCC="
for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
if not defined ISCC (echo UYARI: Inno Setup 6 yok; kurucu atlandi ^(winget install JRSoftware.InnoSetup^). & goto :bitti)
"%VP%" -c "import sys;sys.path.insert(0,'src');import appinfo;print(appinfo.APP_ID.strip(chr(123)+chr(125)))" > build\id.txt
set /p APPGUID=<build\id.txt
"%ISCC%" /Qp "/DAppVersion=%APPVER%" "/DAppGuid=%APPGUID%" packaging\kurulum.iss || goto :hata
powershell -NoProfile -Command "Get-FileHash 'dist\Tuval-Setup-%APPVER%.exe' -Algorithm SHA256 | ForEach-Object { 'SHA-256: ' + $_.Hash }"
goto :bitti
:zip
echo [6/6] Kurumsal ZIP...
del "%DIST%\PDF Annotator\selftest.txt"
>"%DIST%\PDF Annotator\KURUMSAL.txt" echo Tuval %APPVER% - kurumsal surum. QR aktarimi, internet tuneli ve otomatik guncelleme yoktur.
"%VP%" tools\kurumsal_paket.py "%DIST%" || goto :hata
:bitti
if exist "src\_kurumsal.py" del "src\_kurumsal.py"
echo.
echo Tamam: %DIST%\PDF Annotator\PDF Annotator.exe
exit /b 0

:notess
echo HATA: resources\tessdata\tur.traineddata ve eng.traineddata gerekli (once kur.bat).
exit /b 1
:noses
echo HATA: Turkce okuma sesi gerekli. Once: %PY% tools\ses_indir.py
exit /b 1
:hata
if exist "src\_kurumsal.py" del "src\_kurumsal.py"
echo.
echo HATA: Derleme basarisiz.
exit /b 1
