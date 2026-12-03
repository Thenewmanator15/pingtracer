@echo off
rem Usage: test-trippy FAR-IP [rounds] [tcp-port]
rem Runs Trippy three times at once (ping, UDP, TCP) to the same far end and saves one JSON file for each.
rem Trippy needs Administrator on Windows: this asks for it (the Windows "allow?" box) if it does not have it.
if "%1"=="" (echo Usage: test-trippy FAR-IP [rounds] [tcp-port] & exit /b 1)
net session >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0' -ArgumentList '%*'"
    exit /b
)
set ROUNDS=%2
if "%ROUNDS%"=="" set ROUNDS=240
set PORT=%3
if "%PORT%"=="" set PORT=80
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HH-mm-ss"') do set STAMP=%%t
cd /d "%~dp0results"
set TRIP="%~dp0trippy\trip.exe"
set COMMON=-m json -C %ROUNDS% -i 250ms -T 1s
echo Testing %1 with ping, UDP and TCP port %PORT%: %ROUNDS% rounds, about 4 a second ...
start "" /b cmd /c "%TRIP% %1 --icmp %COMMON% > "trippy %STAMP% icmp.json" 2> "trippy %STAMP% icmp.err""
start "" /b cmd /c "%TRIP% %1 --udp %COMMON% > "trippy %STAMP% udp.json" 2> "trippy %STAMP% udp.err""
%TRIP% %1 --tcp -P %PORT% %COMMON% > "trippy %STAMP% tcp.json" 2> "trippy %STAMP% tcp.err"
:wait
tasklist /fi "imagename eq trip.exe" 2>nul | "%SystemRoot%\System32\find.exe" /i "trip.exe" >nul && (timeout /t 1 /nobreak >nul & goto wait)
for %%f in ("trippy %STAMP% *.err") do if %%~zf==0 del "%%f"
echo Saved in %cd%:
dir /b "trippy %STAMP% *"
pause
