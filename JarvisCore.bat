@echo off
rem ============================================================================
rem  JARVISCORE - HUD LAUNCHER & COCKPIT (v2.0)
rem ============================================================================
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
set PYTHONIOENCODING=utf-8

where python >nul 2>nul
if errorlevel 1 (
    echo [HATA] Python bulunamadi! Lutfen Python'un PATH'te oldugundan emin olun.
    pause
    exit /b 1
)

python -m jarviscore.launcher %*
