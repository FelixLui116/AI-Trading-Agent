# 六個 Agent 使用與交接規格

## 與每日十股研究流程的關係（2026-11-24 起）

本文件描述 `trading_team` 的 MU 規則核對核心。每日研究流程另由 `scanner.*` 模組執行：主管排程 mu-3 於倫敦時間 13:30（Europe/London，自動跟隨夏令／冬令時間）統一觸發，休市略過；小森先掃描美股普通股（排除 ETF、外匯及 OTC），交出估算成交額前 10 作固定批次，阿圖、阿聞、米米同時研究同一批十股，主管彙整後同步 Dashboard。詳見 `docs/parallel-research.md`、`docs/office-pipeline.md`。

十股研究交回不等於交易批准。rules/draft-v0.3.json 仍只涵蓋 MU、狀態為 draft_not_running，研究流程沒有擴展交易規則或下單權限。

規則檔內 `activation_blockers` 的文字寫於研究流程建立前，與現況有差異（目前已有只讀研究 Dashboard 及研究用排程，但仍沒有模擬執行器、交易用排程或已核實的資料授權）。規則檔未經使用者確認不作修改；該欄位繼續表示規則未啟用。

## 目前交付範圍

六個本地工作模組已可順序運行；核心使用 Python 標準函式庫，沒有額外付費套件或模型。TradingView 歷史接駁在 Windows 另需 tzdata（目前已安裝）。這是 Agent 工作流程的本地核心，未連接大語言模型，不宣稱是六個自主 AI 服務。

`trading_team` 內的新聞／社群模組只處理輸入快照中的紀錄，本身不抓取即時資料（每日十股的新聞與社群研究改由 scanner.news_handoff 及 scanner.research_cycle 交接）：新聞可去重、保留來源、按標題關鍵字初分事件；情緒可彙總已標記樣本，或做有限關鍵字估計。它們不能驗證新聞真偽、理解諷刺或偵測水軍。缺資料回 UNKNOWN，不能當成中性。後續可以在相同輸出介面加入模型，仍不能改動固定風險及決策邏輯。

## 操作

雙擊專案內 `run_demo.cmd`，便可用人工資料查看六個角色的 JSON 報告，不必修改程式。輸出是技術原型，尚無圖形介面。

命令列：

```powershell
python -m trading_team --demo
python -m trading_team --demo --output reports/my-demo.json
python -m trading_team --input my-snapshot.json --account ledger/account.json
python -m unittest discover -s tests -v
```

`--demo` 只使用程式生成的虛構數據，並使用獨立虛構帳戶，不讀寫正式帳戶餘額。這不是 MU 歷史回測。報告輸出只能存至專案 reports/ 中的新 JSON 檔，不覆寫舊報告。程式不寫入 rules/、ledger/，沒有下單或規則啟用 API，也不啟動排程。

## 分工與資料流

共同資料快照 → 資料檢查 → 機會掃描 → 圖表檢查 → 風險檢查 → 最終核對。
新聞及情緒獨立處理同一時間點的輸入，與其他角色一起列入報告；依目前規則只參考，不改變交易批准條件。

| 角色 | 目前功能 | 輸出／邊界 |
|---|---|---|
| 機會掃描員 OpportunityScanner／market_scanner | 全市場量價異動初篩、去重、RSI／MACD／DMA、優先標的小時同時段放量及波幅確認 | 觀察名單含覆蓋、未覆核及 WAIT 狀態；scanner/policy-v1.json 的波幅門檻僅用於觀察，不改 MU 交易規則 |
| 新聞分析員 NewsAnalyst | 來源時間檢查、URL 去重、標題節錄、事件關鍵字分類 | REFERENCE 或 UNKNOWN；不把分類當已核實事實 |
| 市場情緒員 SentimentAnalyst | 樣本去重、時間檢查、標記彙總、有限詞彙估計 | 樣本量、分類來源及敘事限制；沒有基準就不聲稱熱度異常 |
| 圖表分析員 ChartAnalyst | MU 固定條件逐項核對、新觸發及進場時間檢查 | CANDIDATE、NO_SIGNAL 或 WAIT；停損目標僅為參考價計算 |
| 風險管理員 RiskManager | 淨風險報酬、整數股數、成本、單筆／合計／群組風險、曝險、每日限制及借券檢查 | PASS_INDICATIVE、REJECT 或 WAIT；不能保證缺口風險，也未實作券商保證金 |
| 最終決策員 FinalDecisionMaker | 彙整固定規則狀態、行情、訊號及風險否決原因 | WAIT／REJECT；本版永遠 order_authorized=false，沒有執行器 |

交易分析流程仍僅限 MU 的固定小時動能量能策略。機會掃描及固定十股研究流程見 docs/market-scanner.md 與 docs/parallel-research.md；研究範圍擴至十股，但交易規則及權限沒有擴展，十股以外不會套用 MU 規則或產生訂單。條件字串或指標定義被改成未支援版本時，拒絕運行，不能悄悄沿用舊公式。這不是支援任意自然語言策略的規則引擎。

## 輸入快照合約

最完整的人工範本由 `trading_team/demo.py` 的 make_demo() 產生。真實接駁器須提供以下結構，不能把人工資料標記去掉後當真實行情。

- `symbol`：必須與規則一致，目前 NASDAQ:MU。
- `as_of`：含時區的決策時間；不可用系統今天取代歷史決策時間。
- `source`：來源名稱；`synthetic` 明確區分人工資料。
- `complete_history_verified`：接駁器已核對所需歷史完整性；引擎目前可檢查重複、順序、時段及 OHLCV，但尚未獨立向交易所驗證日曆或補齊歷史。
- `sessions`：以交易日期為 key，值含帶時區的 `open`、`close`；接駁器負責官方假期、提前收市及夏令時間。
- `bars`：依時間順序的完整正常時段小時線。每根含 `start`、`end`、`received_at`、`session_date`、`slot`（從 0 起）、`open`、`high`、`low`、`close`、`volume`。
- `news`：可為空；每筆含 `symbol`、`title`、`url`、`published_at`、`received_at`，可附使用者或資料商的 `event_type`。
- `social`：可為空；每筆含 `symbol`、`url`、`published_at`、`received_at`，可提供 `text` 或 `label`（positive／negative／neutral／unclassified）。
- `borrow`：空單必備；含 `symbol`、`available`、`available_shares`、`fee_per_share_for_session`、`verified_at`、`source`。數據須在規則允許時限內。

所有指標僅使用已完結且當時已收到的資料。最新完整 K 線超過規則允許的延遲會被拒絕。盤中未完成 K 線及未來新聞不應放入當前快照。

另有明確區分的歷史匯入模式：可用本次實際收到的歷史資料計算指標，但不宣稱原始收盤時已取得資料。此模式不套用即時新鮮度門檻，最終決策則固定禁止執行；詳見 `docs/tradingview-data.md`。一般模式的新鮮度規則不變。

帳戶需有 `status=initialized`、`mode=simulation_only`、`base_currency=USD`、`equity`、`day_start_equity`、`day_pnl`（含未實現）、`gross_notional`、`open_stop_risk`、`group_stop_risk`、`entries_today`、`positions`、`pending_orders`、`session_date`、`valuation_as_of`。原型不自行初始化帳戶或用示範初始資金替代真實帳況；已有掛單時保守等待，不自行預留或更改掛單。本輪單標的單部位，群組風險只查輸入總額，尚未計算多股票相關性。

## 稽核與限制

每個正常報告包含規則版本、規則 SHA-256、輸入及帳戶 SHA-256、決策時間、六個角色狀態與原因。報告產生前檢查記憶體規則雜湊未變。這可追溯內容，但不代表檔案具有防竄改或獨立權限控制。

成本檢查已發現：目前 2% 價差停損、4.5% 目標，加上示範雙邊 0.1% 滑價／價差和手續費，在參考價 USD 100 的測試下，淨報酬風險比低於 2。因此該案例會被拒絕。程式不為了製造成交而自行放寬門檻或改目標。

TradingView 真實歷史行情已完成一次擷取、轉換及 Agent 分析。下一階段仍需模擬執行器，之後才有歷史成交回測、持倉出場及損益帳本；行情尚未自動更新。現有測試只證明列出的功能案例，不代表策略獲利或可以實盤。
