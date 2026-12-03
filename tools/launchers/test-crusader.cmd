@echo off
rem Usage: test-crusader FAR-IP   (latency only; remove --idle to load the link)
if "%1"=="" (echo Usage: test-crusader FAR-IP & exit /b 1)
cd /d "%~dp0results"
"%~dp0crusader\crusader.exe" test --idle --grace-duration 30 --latency-sample-interval 100 %1
