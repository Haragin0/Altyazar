@echo off
rem OtoVideoAltyazi'yi konsol penceresi olmadan başlatır.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Python ortami bulunamadi. README.md dosyasindaki kurulum adimlarini uygulayin.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m otoaltyazi %*
