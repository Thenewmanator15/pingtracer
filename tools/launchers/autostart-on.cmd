@echo off
rem Makes the recorder start whenever you log in to Windows: puts a shortcut in your own Startup folder. No Administrator.
set LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Link test recorder.lnk
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK); $s.TargetPath='%~dp0notebooks\.venv\Scripts\pythonw.exe'; $s.Arguments='\"%~dp0scripts\recorder.py\"'; $s.WorkingDirectory='%~dp0'; $s.Save()"
if exist "%LINK%" (echo The recorder now starts when you log in. autostart-off.cmd undoes this.) else (echo The shortcut could not be made.)
pause
