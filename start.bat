@echo off
title Fire Stick - Diffusion Wi-Fi
cd /d "%~dp0"
echo Demarrage du serveur Fire Stick Diffusion Wi-Fi...
".venv\Scripts\python.exe" app.py
pause
