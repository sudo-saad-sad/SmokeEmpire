#!/usr/bin/env bash
set -e
pyinstaller --onefile --windowed --name SmokeEmpire main.py
echo "Linux binary ready at: dist/SmokeEmpire"
