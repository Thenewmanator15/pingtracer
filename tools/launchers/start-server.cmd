@echo off
rem The far machine without VS Code: starts every far end, each in its own window. Close the windows to stop.
rem irtt and Crusader need nothing installed. twampy needs Python 3.11 or newer; without it, set USE_TWAMPY = False on the other machine.
cd /d "%~dp0"
start "irtt server" "%~dp0irtt\irtt.exe" server
start "Crusader server" "%~dp0crusader\crusader.exe" serve
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (echo twampy NOT started: Python 3.11 or newer was not found.) else (start "twampy responder" "%~dp0far-end-twampy.cmd")
echo.
echo This machine's addresses, for SERVERS in settings.py on the other machine:
ipconfig | "%SystemRoot%\System32\findstr.exe" /c:"IPv4"
echo.
echo Allow irtt, Crusader and Python if the Windows firewall asks.
pause
