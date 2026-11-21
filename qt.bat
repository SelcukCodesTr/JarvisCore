@echo off
rem JarvisCore PySide6 masaustu baslaticisi
set PYTHONPATH=%~dp0src
set PYTHONIOENCODING=utf-8
python -m jarviscore.qtapp
