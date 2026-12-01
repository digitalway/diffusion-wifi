@echo off
title Installation - Fire Stick Diffusion Wi-Fi
cd /d "%~dp0"

echo ============================================================
echo   Installation de Fire Stick Diffusion Wi-Fi
echo ============================================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creation de l'environnement virtuel Python...
    python -m venv .venv
    if errorlevel 1 (
        echo ERREUR: Python introuvable. Installez Python 3.10+ et reessayez.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Environnement virtuel .venv deja present.
)

echo [2/3] Installation des dependances Python...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt

if not exist "mediamtx\mediamtx.exe" (
    echo [3/3] Telechargement de MediaMTX v1.21.4 (Windows x64)...
    powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://github.com/bluenviron/mediamtx/releases/download/v1.21.4/mediamtx_v1.21.4_windows_amd64.zip' -OutFile 'mediamtx.zip'; Expand-Archive -Path 'mediamtx.zip' -DestinationPath 'mediamtx' -Force; Remove-Item 'mediamtx.zip' -Force"
) else (
    echo [3/3] MediaMTX deja installe.
)

echo.
echo Installation terminee ! Lancez start.bat pour demarrer la diffusion.
pause
