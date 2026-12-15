@echo off
REM Lancé par le Planificateur de tâches Windows à 22h00
cd /d %~dp0..
call .venv\Scripts\activate.bat
python -m worker.run_nightly --until 06:00
