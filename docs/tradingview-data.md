# TradingView MU 歷史行情接駁

## 已完成

2026-10-28 16:15:38 UTC，透過使用者已連接的 TradingView MCP get_ohlcv 取得 NASDAQ:MU 的 1,000 根 1h OHLCV。另以 Micron 關鍵字搜尋確認 NASDAQ:MU 為 Micron Technology, Inc.，未購買資料或建立外部帳戶。

原始連接回應保存在 `data/raw/tradingview-MU-1h-20261028.json`；包含請求參數、實際擷取時間、工具回應及原始 OHLCV。轉換器在 `trading_team/tradingview.py`。資料是來源回傳的真實行情，沒有用人工價格補線，但也未與另一行情商逐筆交叉核對。

## 數據結果

| 項目 | 結果 |
|---|---|
| 原始 K 線數 | 1,000 |
| 可用完整小時線 | 854 |
| 可用區間 | 2026-04-07 09:30 美東起，至 2026-10-28 11:30 美東收盤的完整 K 線 |
| 區間交易日數（含最後部分交易日） | 143 |
| 起始交易日不完整而移除 | 3 根 |
| 短於一小時的收市尾段 | 142 根，只保留在原始檔 |
| 尚未完成 | 1 根，只保留在原始檔 |
| 區間內預期完整小時線缺失 | 0 |

完整性檢查範圍為第一個保留的交易日開市，到最後一根已觀察完整小時線，不保證供應商最新或所有歷史都有覆蓋。資料源標記仍有更舊資料，本次未繼續分頁，因此不代表已取得一年或全歷史。

## 操作

雙擊 `run_tradingview.cmd` 查看中文摘要。這只重新分析已保存的這批資料，不會重新下載；如需刷新，可以在此聊天要求透過 TradingView 再擷取並另存新批次。Python 程式不能自行呼叫聊天內的 MCP，未提供無人值守行情串流。

```powershell
python -m trading_team.tradingview --capture data/raw/tradingview-MU-1h-20261028.json --human
```

保存新一組結果（prefix 不能與既有檔案相同）：

```powershell
python -m trading_team.tradingview --capture data/raw/tradingview-MU-1h-20261028.json --save-prefix MU-my-analysis
```

產生 `data/normalized/<prefix>-snapshot.json`、`reports/<prefix>-quality.json`、`reports/<prefix>-agents.json`。不覆寫舊結果；不寫入規則及交易帳本。Windows 的時區資料來自目前已安裝的 tzdata 2026.3，依賴記於 requirements.txt。

## 時間、日曆及分析模式

- 來源 t 為 UTC 秒級 K 線開盤時間；用 America/New_York 換算交易日，不能把 UTC 時刻當美東時刻。
- 用經 Nasdaq 官方網站核對的 2026 日曆，處理正常 09:30–16:00、假期、提前收市與夏令時間。其他年份拒絕猜測，須新增經核對的日曆。臨時休市及個股停牌不在靜態日曆保證內。
- 半小時收市尾段不能直接當完整小時線混入 RSI/MACD/DMA。原始資料仍保留這些尾段，將來執行器可以單獨用於收市出場回放。
- 所有 `received_at` 都是本次實際擷取時間。無法證明原始歷史每根當時何時可取得，所以沒有偽造收盤時已收到的紀錄。
- 快照明確標示 `analysis_mode=historical_import`，只用於計算歷史指標；此模式不套用即時行情的新鮮度門檻，但仍檢查未完成／未來資料，並固定加入 `HISTORICAL_IMPORT_NOT_EXECUTABLE` 否決原因。
- 一般模式的新鮮度規則保持不變。不能把歷史匯入模式作為延遲行情下單的替代路徑。
- 這不是歷史逐筆回測，也沒有報酬率、勝率或模擬成交。未初始化帳戶及未實作執行器仍維持原狀。

## 來源限制

工具回應說明為正常時段、股價僅作拆股調整；成交量是否同步作拆股調整未明。接駁器列出這項限制，不宣稱已核對公司行動或總報酬資料。

工具亦說明資料時效依使用者方案及交易所訂閱而定。尚未驗證這個帳戶的 Nasdaq 資料權限、即時／延遲狀態及是否為綜合成交量；相對成交量只能解讀為同一回傳來源的比較值，不能說成全市場量。

此批僅接 OHLCV。新聞、社群與借券未接入，角色顯示 UNKNOWN 或 WAIT 是預期結果。

## 官方參考

- Nasdaq 2026 日曆：https://nasdaqtrader.com/Trader.aspx?id=Calendar
- Nasdaq 時段：https://www.nasdaq.com/market-activity/stock-market-holiday-schedule
- TradingView K 線時間：https://www.tradingview.com/pine-script-docs/concepts/time/
- TradingView 美國資料來源差異：https://www.tradingview.com/support/solutions/43000473924-is-us-stock-market-data-free-by-default/
