@echo off
rem Far end for twampy. Leave this window open.
cd /d "%~dp0twampy\src"
py -m twampy responder :20001
