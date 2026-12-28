@echo off
rem Batch notturno del Value Investing Tool: aggiorna il DB dai fornitori (vedi vit/batch.py).
rem Lanciato ogni notte dall'attivita' pianificata "Value Investing Tool - batch notturno".
cd /d "%~dp0.."
if not exist logs mkdir logs
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set OGGI=%%i
".venv\Scripts\python.exe" -m vit.batch >> "logs\batch_%OGGI%.log" 2>&1
