@echo off
rem Records latency both ways, without stopping.  Run it on BOTH machines, each given the OTHER machine's address.
rem Each end sends a numbered, timestamped packet 10 times a second, and writes every packet it receives to its log
rem the moment it arrives, so stopping (close the window, Ctrl+C, a crash, a power cut) loses nothing already received.
rem The far machine's log is the forward way, this machine's log the way back.  Read both with:
rem     py -3.15 scripts\bidir.py HERE.drc FAR.drc
rem Firewall: let in UDP 47904 on both machines.  Clocks: both should be synced (see TEST-PLAN.md step 0.4).
if "%~1"=="" (
    echo Usage: bidir OTHER-MACHINE-ADDRESS
    pause
    exit /b 1
)
cd /d "%~dp0"
set RATE=10
set SIZE=64
set PORT=47904
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HH-mm-ss"') do set STAMP=%%t
if not exist "%~dp0results\bidir" mkdir "%~dp0results\bidir"
set OUT=%~dp0results\bidir\%COMPUTERNAME% %STAMP%.drc
title bidir: to %~1, logging to %OUT%
echo Sending %RATE% packets a second to %~1, port %PORT%, and logging every packet that arrives here to
echo     %OUT%
echo Leave this window open.  Close it to stop.
"%~dp0mgen\mgen.exe" ipv4 epochtimestamp flush rxbuffer 8000000 event "LISTEN UDP %PORT%" event "0.0 ON 1 UDP DST %~1/%PORT% PERIODIC [%RATE% %SIZE%]" output "%OUT%"
echo MGEN stopped.
pause
