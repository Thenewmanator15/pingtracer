@echo off
rem Starts recording in the background, as settings.py says (RECORD). It keeps going until stop-recorder.cmd.
cd /d "%~dp0"
set PY=%~dp0notebooks\.venv\Scripts\pythonw.exe
if not exist "%PY%" (echo Run notebooks\setup.cmd first. & pause & exit /b 1)
start "" "%PY%" "%~dp0scripts\recorder.py"
timeout /t 8 /nobreak >nul
"%~dp0notebooks\.venv\Scripts\python.exe" "%~dp0scripts\recorder.py" --status
pause
