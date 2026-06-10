@echo off
REM Launch the PokeSnipe Discord bot (5-hour deal monitor + slash commands).
cd /d "%~dp0"
".venv\Scripts\python.exe" bot.py
pause
