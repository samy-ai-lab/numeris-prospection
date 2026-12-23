#!/bin/sh
# Numeris : installation du PC de nuit (Mac et Linux)
# Utilisation : sh worker/installer-mac-linux.sh [--url https://... --key ...]
set -e
cd "$(dirname "$0")/.."
echo ""
echo "=== Numeris : installation du PC de nuit ==="
echo ""
PY=$(command -v python3 || command -v python || true)
if [ -z "$PY" ]; then
  echo "Python 3 est introuvable. Mac : https://www.python.org/downloads/ ; Linux : sudo apt install python3 python3-venv"
  exit 1
fi
if [ ! -d .venv ]; then
  echo "Création de l'environnement Python..."
  "$PY" -m venv .venv
fi
. .venv/bin/activate
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r worker/requirements.txt
python -m worker.setup "$@"
