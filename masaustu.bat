@echo off
cd /d "%~dp0"
set PYTHONPATH=src
python -m jarviscore.desktop
if errorlevel 1 pause
