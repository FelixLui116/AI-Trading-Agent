# 小森 Stock Monitor 工作工具

## 安裝與操作

2026-11-23 安裝官方 Windows Portable v5.10.0，位置為 `tools/stock-monitor/v5.10.0/stock_monitor/`。官方來源：https://github.com/StockMonitorCH/stock-monitor/releases/tag/v5.10.0 。

官方 ZIP 的 SHA256 已核對：`fb9126e06e3cdfe59524eb64dd57578ec911163ea6315242f0b5a344d72ae41f`。原裝執行檔及選股器沒有修改。執行檔完成一次不顯示視窗的啟動檢查，並非完整人工操作驗收。

- `run_stock_monitor.cmd`：開啟原裝桌面軟件。
- `run_xiaosen_stock_monitor.cmd`：下載新行情，執行小森掃描並保存 HTML／JSON 報告；需要網絡。
- `tools/stock-monitor/latest-trial.json`：最新試行報告的位置。

工作環境為專案內的 `worker-env`，獨立安裝 PyQt6，沿用本機 Python 的 yfinance 1.5.2、pandas 3.0.5 及其他既有套件。行情快取在 `tools/stock-monitor/market-cache`。憑證包結合 certifi 與 Windows 已信任憑證，保持 TLS 驗證，不修改系統信任庫。

## 真實資料流

安裝版 `_internal/screener.py` → 原生快速指數資料及 MU 一年歷史連接檢查 → 使用該模組的 yfinance 資料層 → Yahoo 美股正成交量股票分批查詢 → Nasdaq Trader 當次普通股名錄核對 → 成交額前 50 及獨立量價異動榜 → 原定每輪前 6 隻小時線覆核。

全市場分批與量價覆核由 `scanner/stock_monitor_worker.py` 補上；不是 Stock Monitor 原裝 Screener 已具備的功能。原裝快速指數資料的生成時間另列，只作軟件連接檢查，不混入全市場成交額排序。

排名只保留 NASDAQ／NYSE／AMEX、官方名錄可核對為普通股、USD 計價、正價格及成交量、最近交易日行情。排除 ETF、OTC、外匯、測試股及不符名錄種類；未取得行情的名錄股票另外列出。排序為常規時段股價 × 回報成交股數的估算，並非逐筆成交額。分批查詢不構成同一瞬間市場快照。

日放量代理使用回報成交量／Yahoo `averageDailyVolume10Day`，缺值保持未知；既有門檻仍是 1.5 倍或 ±3% 日漲跌。這個供應商代理不等於已完成的 20 日同時段小時量比。

小時線驗證沿用原有已完成完整小時線、至少 250 根暖機及前根指標、20 日同時段量比、20 小時高低波幅、RSI14、MACD12/26/9、DMA10/50/10。缺線最多兩根時，原來源逐日重取 1 小時及 30 分鐘紀錄；只有實際返回的完整一小時，或兩段完整半小時可補入，原始資料與重查檔分開保存。補不齊保持 WAIT，不估算或填造。

Yahoo 價格使用未調整 OHLCV，區間有拆股時等待核對。逐股保留報價時間、回報延遲；歷史匯入不代表當時實際可取得，也不構成新開倉觸發。

## 權限及交付

原裝試行程式沿用 `scanner/policy-v1.json`，執行前後核對觀察參數與交易規則雜湊，不改規則、不寫帳本、不下單。2026-11-23 已另加 `scanner.office_pipeline` 作小森初篩、阿圖接續及 Dashboard 同步，當時曾更新既有兩項定時任務；2026-11-24 起改為主管每天倫敦時間 13:30 統一觸發，資料流、權限及排程見 `docs/office-pipeline.md` 與 `docs/parallel-research.md`。掃描程式本身不自動觸發新聞交接；新聞、社群及圖表研究由主管在同一次 13:30 執行中派工。

每次產生新的原始批次資料夾及 HTML／JSON 報告，失敗批次與缺失狀態不會當作零結果。完整市場查詢成功也不代表所有股票都已完成小時覆核。

軟件授權為 MIT；原作者授權見專案內 `tools/stock-monitor/LICENSE.upstream.txt`。行情使用範圍另依資料供應商規定。
