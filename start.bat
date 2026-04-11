@echo off
cd /d "%~dp0"
if exist venv\Scripts\activate.bat (
    call venv\Scripts\activate.bat
)
start "" /B python app.py
timeout /t 2 /nobreak >nul
start http://localhost:5000
