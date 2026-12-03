@echo off
rem Usage: test-twampy FAR-IP [count]
if "%1"=="" (echo Usage: test-twampy FAR-IP [count] & exit /b 1)
set COUNT=%2
if "%COUNT%"=="" set COUNT=600
cd /d "%~dp0results"
py -3.15 "%~dp0scripts\twampy_stats.py" %1:20001 --count %COUNT% --interval 100 --twampy-src "%~dp0twampy\src" --plots
