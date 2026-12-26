@echo off
rem Double-click to start the phone app's side on this PC. It doesn't touch Cozmo. Close the window to stop it.
title Jarvis app
cd /d "%~dp0"
.venv\Scripts\python.exe -u jarvis_app.py
pause
