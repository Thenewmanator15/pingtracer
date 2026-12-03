@echo off
rem Usage: test-voip FAR-IP [seconds]
rem Sends a stream shaped like a phone call (a 172-byte packet every 20 ms) and scores the call.
rem The far end runs far-end-irtt.cmd.
if "%1"=="" (echo Usage: test-voip FAR-IP [seconds] & exit /b 1)
set SECS=%2
if "%SECS%"=="" set SECS=60
cd /d "%~dp0results"
py -3.15 "%~dp0scripts\voip_score.py" %1 --seconds %SECS% --irtt "%~dp0irtt\irtt.exe"
