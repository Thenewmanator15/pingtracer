@echo off
rem Run once on each machine. Makes a Python 3.15 environment here (.venv) that VS Code finds by itself,
rem and installs what the notebooks need. With the "wheels" folder beside this one, no internet is used;
rem without it, the packages come from PyPI (about 113 MB), leaving out any already installed for Python 3.15.
rem Needs the ordinary 64-bit Python 3.15. Do not copy .venv to another machine: run this there instead.
cd /d "%~dp0"
py -3.15 -c "" 2>nul || (echo Python 3.15 was not found. Install the 64-bit one from python.org first. & pause & exit /b 1)
set SITE=--system-site-packages
set FROM=
if exist ..\wheels\*.whl (
    set SITE=
    set FROM=--no-index --find-links ..\wheels
    echo Installing from the wheels folder. No internet is used.
)
if not exist .venv\Scripts\python.exe py -3.15 -m venv %SITE% .venv || (echo The environment could not be made. & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -q %FROM% -r requirements.txt || (echo The packages could not be installed. & pause & exit /b 1)
echo.
echo Ready. Open this folder in VS Code and choose the kernel ".venv" at the top right of a notebook.
pause
