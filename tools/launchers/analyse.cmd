@echo off
rem Drag a result file onto this, or: analyse FILE
if "%~1"=="" (echo Drag a result file onto this, or run: analyse FILE & pause & exit /b 1)
py -3.15 "%~dp0scripts\analyse.py" "%~1"
pause
