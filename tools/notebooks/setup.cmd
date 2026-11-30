@echo off
rem Run once on each machine. Makes a Python 3.15 environment here (.venv) that VS Code finds by itself,
rem and installs what the notebooks need. Packages already installed for Python 3.15 are used as they are.
rem Do not copy .venv to another machine: run this there instead.
cd /d "%~dp0"
py -3.15 -c "" 2>nul || (echo Python 3.15 was not found. Install it from python.org first. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe py -3.15 -m venv --system-site-packages .venv || (echo The environment could not be made. & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt || (echo The packages could not be installed. & pause & exit /b 1)
echo.
echo Ready. Open this folder in VS Code and choose the kernel ".venv" at the top right of a notebook.
pause
