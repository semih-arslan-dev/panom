@echo off
rem Panom.exe uretir: "Arkadasa gonder\Panom.exe" (tek dosya, konsolsuz).
rem Gerekli: Python 3.10+ ve PyInstaller  (pip install pyinstaller)
cd /d "%~dp0"
python -m PyInstaller --version >nul 2>&1 || (echo PyInstaller bulunamadi. Kurmak icin: pip install pyinstaller & pause & exit /b 1)

python -m PyInstaller --noconfirm --clean --onefile --windowed --name Panom ^
  --icon panom.ico ^
  --add-data "panel.html;." ^
  --add-data "panom.ico;." ^
  panom.pyw || (echo Derleme basarisiz. & pause & exit /b 1)

if not exist "Arkadasa gonder" mkdir "Arkadasa gonder"
copy /y "dist\Panom.exe" "Arkadasa gonder\Panom.exe" >nul
echo.
echo Hazir: "%~dp0Arkadasa gonder\Panom.exe"
echo Kendi bilgisayarinizi guncellemek icin bu exe'yi cift tiklayin.
pause
