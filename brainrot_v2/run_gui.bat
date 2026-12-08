@echo off
chcp 65001 >nul
title Brainrot Video Studio V8 Multi-Cast - Server [Port 8000]
cd /d "%~dp0"

set "NO_BROWSER=0"
for %%A in (%*) do if /I "%%~A"=="--no-browser" set "NO_BROWSER=1"

set "PY_EXE=python"
if exist "D:\SetUpPython\python.exe" set "PY_EXE=D:\SetUpPython\python.exe"

set "URL=http://127.0.0.1:8000"
set "TS_IP="
for /f "delims=" %%I in ('tailscale ip -4 2^>nul') do if not defined TS_IP set "TS_IP=%%I"

echo ========================================================================
echo   BRAINROT VIDEO STUDIO V8 MULTI-CAST - LOCAL ^& TAILSCALE [0.0.0.0:8000]
echo   - Chrome cuc bo : %URL%
if defined TS_IP echo   - Tailscale IP  : http://%TS_IP%:8000
if not defined TS_IP echo   - Tailscale IP  : [Tu dong kiem tra trong Python]
if "%NO_BROWSER%"=="1" echo   - Che do        : Chay ngam [--no-browser]
echo ========================================================================
echo.

for /f "tokens=5" %%P in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING"') do if not "%%P"=="0" taskkill /F /PID %%P >nul 2>nul

if "%NO_BROWSER%"=="1" goto RUN_SERVER

set "CHROME_EXE="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LocalAppData%\Google\Chrome\Application\chrome.exe"

if defined CHROME_EXE start "" cmd /c "timeout /t 2 /nobreak >nul & start "" "%CHROME_EXE%" "%URL%""
if not defined CHROME_EXE start "" cmd /c "timeout /t 2 /nobreak >nul & start "" "%URL%""

:RUN_SERVER
"%PY_EXE%" web_app.py
if "%NO_BROWSER%"=="0" pause
