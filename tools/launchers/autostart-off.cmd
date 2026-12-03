@echo off
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Link test recorder.lnk" 2>nul
echo The recorder no longer starts when you log in. It is still running if it was; stop-recorder.cmd stops it.
pause
