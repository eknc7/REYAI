@echo off
chcp 65001 >nul
setlocal
title REYAI Kurulum Sihirbazi

echo REYAI kurulumu baslatiliyor...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [HATA] Kurulum sirasinda bir sorun olustu (kod: %EXIT_CODE%).
    pause
)
exit /b %EXIT_CODE%
