@echo off
rem Buyee Bid Finder launcher
cd /d "%~dp0"
".venv\Scripts\pythonw.exe" main.py %*
