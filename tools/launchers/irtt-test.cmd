@echo off
set /p IP=Far machine address: 
set /p SECS=How many seconds [60]: 
if "%SECS%"=="" set SECS=60
cd /d "%~dp0"
"%~dp0irtt.exe" client -i 100ms -d %SECS%s -o "irtt %IP% %RANDOM%.json.gz" %IP%
pause
