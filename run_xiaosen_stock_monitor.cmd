@echo off
cd /d "%~dp0"
"tools\stock-monitor\worker-env\Scripts\python.exe" -m scanner.office_pipeline scan
if errorlevel 1 goto finish
"tools\stock-monitor\worker-env\Scripts\python.exe" -m scanner.office_pipeline chart
if not errorlevel 1 call run_ai_office.cmd
:finish
pause
