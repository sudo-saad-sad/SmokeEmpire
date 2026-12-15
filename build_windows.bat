@echo off
pyinstaller --onefile --windowed --name SmokeEmpire main.py
pyinstaller --onefile --console --name SmokeEmpireServer server.py
echo Windows EXEs ready in dist\: SmokeEmpire.exe and SmokeEmpireServer.exe
pause
