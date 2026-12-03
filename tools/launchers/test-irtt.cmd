@echo off
rem Usage: test-irtt FAR-IP [seconds]
if "%1"=="" (echo Usage: test-irtt FAR-IP [seconds] & exit /b 1)
set SECS=%2
if "%SECS%"=="" set SECS=60
cd /d "%~dp0results"
py -3.15 "%~dp0scripts\irtt_stats.py" %1 --seconds %SECS% --interval 100 --irtt "%~dp0irtt\irtt.exe" --plots
