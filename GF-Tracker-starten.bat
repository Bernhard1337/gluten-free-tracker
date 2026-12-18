@echo off
title GF-Tracker

:: Alten Server auf Port 8042 beenden (falls noch laufend)
for /f "tokens=5" %%a in ('netstat -aon 2^>nul ^| findstr ":8042 "') do (
    taskkill /F /PID %%a >nul 2>&1
)
timeout /t 1 /nobreak >nul

:: Python-Befehl ermitteln
set PYCMD=
where py >nul 2>&1 && set PYCMD=py
if "%PYCMD%"=="" where python >nul 2>&1 && set PYCMD=python

if "%PYCMD%"=="" (
    echo Python nicht gefunden! https://www.python.org/downloads/
    pause
    exit /b
)

:: Neuen Server starten (minimiert)
start /min "GF-Tracker Server" %PYCMD% "%~dp0server.py"

:: Warten bis bereit
timeout /t 2 /nobreak >nul

:: Firefox oeffnen
start "" "http://localhost:8042"
