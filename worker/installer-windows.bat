@echo off
chcp 65001 >nul
title Numeris - installation du PC de nuit
cd /d %~dp0..
echo.
echo === Numeris : installation du PC de nuit (Windows) ===
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo Python est introuvable. Installe-le depuis https://www.python.org/downloads/
  echo en cochant "Add Python to PATH", puis relance ce fichier.
  pause
  exit /b 1
)
if not exist .venv (
  echo Creation de l'environnement Python...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r worker\requirements.txt
echo.
echo Copie la commande affichee dans l'appli (page Connexions), ou reponds aux questions :
echo.
python -m worker.setup %*
pause
