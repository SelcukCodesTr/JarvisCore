@echo off
rem ============================================================================
rem  MARJIO - HUD LAUNCHER & COCKPIT (v2.0)
rem ============================================================================
cd /d "%~dp0"
title MarjioCore
prompt MarjioCore$G
set PYTHONPATH=%~dp0src
set PYTHONIOENCODING=utf-8

rem Teshis: her calistirmayi data\bat_debug.log'a yaz (stdout konsolda kalir,
rem stderr loga gider — cokme olursa traceback orada gorunur).
if not exist data mkdir data
echo [%date% %time%] bat start >> data\bat_debug.log

rem Dogru PythonSec: PATH'te birden fazla Python olabilir ve birincisi
rem projeyi calistiracak paketlere (fastapi, rich) sahip olmayabilir
rem (or. Python313 oncelikli). fastapi+rich import edebilen ilk
rem yorumu kullan; hicbiri yoksa anlasilir hata ver.
set "JC_PY="
python -c "import fastapi, rich" >nul 2>nul
if not errorlevel 1 set "JC_PY=python"
if not defined JC_PY (
    py -3.12 -c "import fastapi, rich" >nul 2>nul
    if not errorlevel 1 set "JC_PY=py -3.12"
)
if not defined JC_PY (
    py -3.13 -c "import fastapi, rich" >nul 2>nul
    if not errorlevel 1 set "JC_PY=py -3.13"
)
if not defined JC_PY (
    echo [HATA] fastapi+rich iceren bir Python bulunamadi.
    echo        PATH'teki 'python' baska bir surume isaret ediyor olabilir.
    echo [%date% %time%] uygun python bulunamadi >> data\bat_debug.log
    pause
    exit /b 1
)
echo [%date% %time%] python: %JC_PY% >> data\bat_debug.log

call %JC_PY% -m marjio.launcher %* 2>> data\bat_debug.log
echo [%date% %time%] launcher exit=%errorlevel% >> data\bat_debug.log
