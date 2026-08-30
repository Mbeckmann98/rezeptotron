@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title Rezeptotron - Cookies exportieren

echo.
echo   ============================================================
echo    Cookies fuer Instagram / TikTok exportieren
echo   ============================================================
echo.
echo   Damit kann Rezeptotron Posts oeffnen, die einen angemeldeten
echo   Account brauchen. Die Datei enthaelt deine Sitzung - nicht
echo   weitergeben und nicht ins Git legen (steht in .gitignore).
echo.
echo   WICHTIG: Der gewaehlte Browser muss VOLLSTAENDIG geschlossen
echo   sein. Chromium-Browser sperren ihre Cookie-Datenbank, solange
echo   sie laufen - auch im Hintergrund (Tray-Symbol pruefen).
echo.

if exist venv\Scripts\python.exe (
    set "YTDLP=venv\Scripts\python.exe -m yt_dlp"
) else (
    set "YTDLP=python -m yt_dlp"
)

set "OUT=%USERPROFILE%\cookies.txt"

echo   Ziel: !OUT!
echo.
echo   Aus welchem Browser?
echo     [1] Firefox   (empfohlen - keine Verschluesselungsprobleme)
echo     [2] Edge
echo     [3] Chrome
echo     [4] Brave
echo.
choice /C 1234 /N /M "   Auswahl [1-4]: "
if errorlevel 4 set "BROWSER=brave"
if errorlevel 4 goto :run
if errorlevel 3 set "BROWSER=chrome"
if errorlevel 3 goto :run
if errorlevel 2 set "BROWSER=edge"
if errorlevel 2 goto :run
set "BROWSER=firefox"

:run
echo.
echo   Lese Cookies aus !BROWSER! ...
echo.

rem yt-dlp liest den Cookie-Speicher selbst und schreibt eine Netscape-Datei.
rem Die harmlose about:blank-URL dient nur als Aufhaenger fuer den Aufruf.
!YTDLP! --cookies-from-browser !BROWSER! --cookies "!OUT!" --skip-download --no-warnings --simulate "https://www.instagram.com/" 2>&1

if not exist "!OUT!" goto :failed

echo.
echo   Datei geschrieben. Pruefe Inhalt ...
echo.
if exist venv\Scripts\python.exe (
    venv\Scripts\python.exe -c "import os,sys; sys.path.insert(0,'.'); os.environ['YTDLP_COOKIES_FILE']=r'!OUT!'; os.environ.pop('YTDLP_COOKIES_BROWSER',None); from modules.cookies import cookie_status; s=cookie_status(); print('  ', s['message']); sys.exit(0 if s['ok'] else 1)"
    if errorlevel 1 goto :nologin
)

echo.
echo   Fertig. Trage in notDB.env ein ^(falls noch nicht geschehen^):
echo      YTDLP_COOKIES_FILE=!OUT!
echo.
pause
goto :eof

:nologin
echo.
echo   Die Datei wurde erzeugt, enthaelt aber keine brauchbare Sitzung.
echo   Melde dich in !BROWSER! bei Instagram bzw. TikTok an und starte
echo   dieses Skript danach erneut.
echo.
pause
goto :eof

:failed
echo.
echo   Export fehlgeschlagen. Haeufigste Ursachen:
echo.
echo   1. Der Browser laeuft noch. Komplett beenden, auch im Tray.
echo   2. Chrome/Edge ab Version 127 verschluesseln Cookies zusaetzlich
echo      ^(App-Bound Encryption^) - yt-dlp kommt da nicht heran.
echo      Loesung: Firefox nutzen, oder die Cookies mit einer
echo      Browser-Erweiterung ^("Get cookies.txt LOCALLY"^) exportieren
echo      und die Datei nach !OUT! speichern.
echo.
pause
goto :eof
