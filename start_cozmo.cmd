@echo off
rem Double-click to start Cozmo. He waits on his charger and answers "Hey Jarvis". Once you have said hello that day, he goes out by himself while the room is bright.
rem If he is already running, this waits until he is on his charger and then takes over.
title Cozmo
cd /d "%~dp0"
.venv\Scripts\python.exe -u cozmo_alive.py --take-over --watching --all-day --wait --no-map --blocks 2 3 --may-fall 3
echo.
pause
