@echo off
rem Forces this PC's clock to sync with an internet time server now, then shows how far off it is.
rem Right-click, Run as administrator.  Run it on BOTH machines before a test.
net session >nul 2>&1
if errorlevel 1 (
    echo Needs Administrator: right-click sync-clock.cmd, Run as administrator.
    pause
    exit /b 1
)
set SERVER=pool.ntp.org
if not "%~1"=="" set SERVER=%~1
sc config w32time start= auto >nul
net start w32time >nul 2>&1
w32tm /config /manualpeerlist:"%SERVER%,0x9" /syncfromflags:manual /update
w32tm /resync /force
echo.
echo Offset from %SERVER% now (should be within a few ms; ideally the same on both machines):
w32tm /stripchart /computer:%SERVER% /samples:5 /dataonly
echo.
w32tm /query /status
pause
