#!/usr/bin/env bash
set -e
pyinstaller --onefile --windowed --name SmokeEmpire main.py
pyinstaller --onefile --console --name SmokeEmpireServer server.py
echo "Linux binaries ready in dist/: SmokeEmpire and SmokeEmpireServer"
