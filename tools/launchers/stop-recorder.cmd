@echo off
cd /d "%~dp0"
"%~dp0notebooks\.venv\Scripts\python.exe" "%~dp0scripts\recorder.py" --stop
pause
