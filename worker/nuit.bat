@echo off
REM Lance le PC de nuit en mode veille (il attend la nuit et répond au bouton « Lancer maintenant »).
REM Pour un démarrage automatique : Planificateur de tâches > Créer une tâche > « À l'ouverture de session » > ce fichier.
chcp 65001 >nul
cd /d %~dp0..
call .venv\Scripts\activate.bat
python -m worker --veille
