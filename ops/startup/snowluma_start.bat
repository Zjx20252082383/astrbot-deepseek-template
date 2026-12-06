@echo off
rem ASCII only
set "SNOWLUMA_ACCEPT_EULA=1"
set "SNOWLUMA_ACCEPT_PRIVACY=1"
cd /d "%~dp0..\.."
if not exist "ops\watchdog" mkdir "ops\watchdog"
"%~dp0..\..\src\clients\snowluma\node.exe" .\src\clients\snowluma\index.mjs > "ops\watchdog\snowluma_boot.log" 2>&1
