@echo off
if exist "%~dp0tools\stock-monitor\market-cache\windows-ca.pem" (
  set "REQUESTS_CA_BUNDLE=%~dp0tools\stock-monitor\market-cache\windows-ca.pem"
  set "CURL_CA_BUNDLE=%~dp0tools\stock-monitor\market-cache\windows-ca.pem"
  set "SSL_CERT_FILE=%~dp0tools\stock-monitor\market-cache\windows-ca.pem"
)
cd /d "%~dp0tools\stock-monitor\v5.10.0\stock_monitor"
start "" "stock_monitor.exe"
