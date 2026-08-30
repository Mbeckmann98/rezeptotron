@echo off
setlocal
cd /d "%~dp0"
title Rezeptotron Start

rem "timeout" bricht ab, sobald stdin umgeleitet ist - "ping" wartet ueberall.
set "WAIT1=ping -n 2 127.0.0.1 >nul 2>&1"

rem --- Laeuft schon eine Instanz auf Port 5000? ---
rem netstat ist sprachabhaengig (deutsch: ABHOEREN statt LISTENING), darum
rem Get-NetTCPConnection - das liefert die PID unabhaengig von der Sprache.
set "OLDPID="
for /f %%P in ('powershell -NoProfile -Command "$c=Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue; if($c){@($c)[0].OwningProcess}"') do set "OLDPID=%%P"

if defined OLDPID (
    echo.
    echo   Auf Port 5000 laeuft bereits ein Prozess ^(PID %OLDPID%^) - vermutlich eine
    echo   aeltere Rezeptotron-Instanz, die die neuen Funktionen nicht kennt.
    echo.
    choice /C JN /N /M "   Alten Prozess beenden und neu starten? [J/N] "
    if errorlevel 2 goto :openbrowser
    taskkill /PID %OLDPID% /F >nul 2>&1
    %WAIT1%
)

rem --- Ollama muss laufen, sonst gehen Videos und Fotos nicht ---
curl -s -o nul --max-time 3 http://localhost:11434/api/tags
if errorlevel 1 (
    echo   Ollama laeuft nicht - wird gestartet...
    start /MIN "Ollama" ollama serve
)

if exist venv\Scripts\python.exe (
    set "PY=venv\Scripts\python.exe"
) else (
    echo.
    echo   WARNUNG: Kein venv gefunden. Anlegen mit:
    echo      python -m venv venv
    echo      venv\Scripts\python -m pip install -r requirements.txt
    echo.
    set "PY=python"
)

echo   Rezeptotron wird gestartet...
start /MIN "Rezeptotron" %PY% app.py

rem --- Warten bis die App wirklich antwortet, statt blind zu raten ---
for /L %%i in (1,1,20) do (
    %WAIT1%
    curl -s -o nul --max-time 2 http://localhost:5000/
    if not errorlevel 1 goto :openbrowser
)

echo.
echo   Die App antwortet nicht. Zur Fehlersuche manuell starten:
echo      %PY% app.py
echo.
pause
goto :eof

:openbrowser
start http://localhost:5000
endlocal
exit
