@echo off
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
python -m trading_team.tradingview --capture data/raw/tradingview-MU-1h-20261028.json --human
echo.
echo Saved TradingView history only. This does not download fresh data or place orders.
pause
