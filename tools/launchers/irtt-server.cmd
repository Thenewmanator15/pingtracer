@echo off
title irtt server - leave open
echo irtt server: answering tests on UDP 2112. Close this window to stop.
"%~dp0irtt.exe" server
pause
