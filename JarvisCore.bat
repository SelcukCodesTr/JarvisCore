@echo off
rem JarvisCore tek baslatici — konsol penceresi acmadan calisir.
rem Tek arayuz: web UI. Iki mod:
rem   JarvisCore.bat          -> pywebview masaustu penceresi (onerilen)
rem   JarvisCore.bat browser  -> tarayicida ac; sunucu kapaliysa gizli baslat
rem Eski baslat.bat / masaustu.bat / qt.bat emekli — tek kapi burasi.
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
set PYTHONIOENCODING=utf-8
if /i "%~1"=="browser" (
    curl -s -o NUL -w "%%{http_code}" http://127.0.0.1:8765/api/status 2>NUL | findstr /R "^200$" >NUL
    if errorlevel 1 (
        start "" /min pythonw -m uvicorn jarviscore.server.app:app --host 127.0.0.1 --port 8765
        timeout /t 3 /nobreak >NUL
    )
    start "" http://127.0.0.1:8765
) else (
    start "" pythonw -m jarviscore.desktop
)
