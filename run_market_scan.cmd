@echo off
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
python -m trading_team.market_scanner
echo.
echo Saved market-wide TradingView observations only. No fresh download or orders.
pause
