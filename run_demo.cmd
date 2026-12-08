@echo off
cd /d "%~dp0"
python -m trading_team --demo
echo.
echo Artificial test data only. No orders were submitted.
pause
