@echo off
pyinstaller --onefile --windowed --name SmokeEmpire main.py
echo Windows EXE ready at: dist\SmokeEmpire.exe
pause
