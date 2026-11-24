@echo off
rem JarvisCore tek baslatici — konsol penceresi acmadan masaustunu baslatir.
rem   JarvisCore.bat          -> PySide6 (qtapp)
rem   JarvisCore.bat desktop  -> pywebview (desktop.py)
rem Eski baslat.bat / masaustu.bat / qt.bat dosyalari yine de calisir;
rem bunlari kullanma, tek kapi burasi.
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
set PYTHONIOENCODING=utf-8
if /i "%~1"=="desktop" (
    start "" /min pythonw -m jarviscore.desktop
) else (
    start "" /min pythonw -m jarviscore.qtapp
)
