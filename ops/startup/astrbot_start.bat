@echo off
rem Run AstrBot from repo root: AstrBot derives data/ and plugins/ from cwd.
cd /d "%~dp0..\.."
if not exist "ops\watchdog" mkdir "ops\watchdog"
set "PYTHONNOUSERSITE=1"
set "PYTHONIOENCODING=utf-8"
astrbot run > "ops\watchdog\astrbot_boot.log" 2>&1
