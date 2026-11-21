@echo off
cd /d "%~dp0"

REM Sunucu zaten calisiyorsa tarayiciyi ac ve cik
curl -s -o NUL -w "%%{http_code}" http://127.0.0.1:8765/api/status 2>NUL | findstr /R "^200$" >NUL
if %errorlevel%==0 (
    start "" http://127.0.0.1:8765
    exit /b 0
)

set PYTHONPATH=src
python -m uvicorn jarviscore.server.app:app --host 127.0.0.1 --port 8765
if errorlevel 1 pause
