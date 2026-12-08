# AI 六角色交易研究團隊

私人原始碼備份，整理自 `C:\AI Trading_6_Agent`，日期 **2026-12-08**。

這套系統由主管協調六個角色，研究規則由使用者制定。**沒有實盤下單功能；AI 不會自行啟用或更改交易規則。** GitHub 只保存程式與固定測試樣本，不會自動執行本機排程。

## 目前流程

1. **小森・機會掃描員**：美股普通股全市場初篩，排除 ETF、外匯、OTC；按股價 × 成交股數排序保留成交額前 50，量價異動榜另行產生。
2. **阿聞・新聞分析員**：核查同一批成交額前 10 名的公司消息、事件與來源；新聞只供研究參考。
3. **米米・市場情緒員**：研究同一批 10 隻股票的公開討論與敘事；樣本不足時不推算整體市場情緒。
4. **阿圖・圖表分析員**：核查同一批的趨勢、支撐壓力及條件式觀察區；完整 RSI、MACD、DMA 或資料條件未通過時保留等待狀態。
5. **小盾・風險管理員**：固定規則模組檢查部位大小、損失、曝險及相關性所需資料；缺資料不構成批准。
6. **最終決策員**：整合證據與風險條件；目前沒有交易授權，不能批准下單。

主管固定批次範圍，完成本批再換名單；MU 不額外加入。原電腦設定的四位研究同事執行時間為每日倫敦時間 13:30，依交易日曆處理休市。排程及登入狀態不會隨 Git 複製，需在新環境另行設定。

## 在新電腦驗證

需要 Python（原環境為 3.14）及 Node.js（支援 `import.meta.dirname` 的版本，例如 22）。

```powershell
git clone https://github.com/FelixLui116/AI-Trading-Agent.git
cd AI-Trading-Agent
python -m pip install -r requirements.txt
python scripts/bootstrap-local.py
python -m unittest discover -s tests -v
python -m trading_team --demo
```

雙擊 `run_ai_office.cmd` 可啟動本機 Dashboard。首次啟動前先執行上述初始化。畫面內隨附的早期示範摘要及測試行情都有歷史日期，**不是最新行情或當日研究**；完整每日研究快照未上傳，相關區塊會等待資料。

## 連接真實資料

Stock Monitor 為第三方獨立軟件，安裝檔、套件環境及快取未納入 Git。使用真實全市場掃描前，依 [接駁說明](docs/stock-monitor-integration.md) 安裝官方版本與獨立工作環境，確認行情供應者可用。`run_xiaosen_stock_monitor.cmd` 仍依賴該本機安裝，單純下載本儲存庫不會自動完成安裝。

TradingView 匯入流程見 [資料說明](docs/tradingview-data.md)，管線與資料交接見 [主管流程](docs/office-pipeline.md) 及 [研究流程](docs/parallel-research.md)。資料是否即時、是否完整，要依每次來源及時間戳判定。

## 專案內容

| 路徑 | 內容 |
| --- | --- |
| `trading_team/` | 六角色、主管、指標及示範程式 |
| `scanner/` | 全市場掃描、圖表覆核、研究交接與網頁資料同步 |
| `sites/pixel-ai-office/` | 本機 Dashboard 原始碼、啟動與檢查工具 |
| `sites/pixel-ai-office-site/` | 已有網站的 Worker 與前端原始碼副本 |
| `rules/`、`spec/` | 使用者規則草稿、風險與交接規格，保持原樣 |
| `tests/` | 現有功能、資料與風險邊界測試 |
| `data/`、`reports/` | 僅保留現有測試依賴的固定歷史樣本 |
| `ledger/` | 未初始化的模擬帳戶與空白事件帳本，沒有真實帳戶資料 |

舊的建置說明保存在 [原始 README](docs/archive/original-README.md)，其中早期階段描述不代表目前狀態。

## 保存與部署界線

- 憑證、`.env`、第三方軟件、行情快取、每日研究輸出及大型建置產物未納入 Git。
- `.openai/hosting.json` 是既有網站的專案綁定設定，不是登入憑證；新網站需使用自己的綁定。
- 不會因上傳 GitHub 而改動原電腦的排程、原始資料或現有網站。
- `sites/pixel-ai-office-site/scripts/build-worker.mjs` 和 `check-worker.mjs` 需要完整有效的管線快照／outbox；空白初始化資料只供本機啟動，不可當成部署或最新研究資料。
- 帳本目前沒有啟用規則、訂單或成交。示範風險參數不代表實盤授權。

## 本次備份驗證

- Python 現有核心測試：76 項通過。
- 規則檔與原專案逐位元組相同；匯出內容未發現已知格式的存取憑證。
- 舊介面檢查 `check-office.cjs`、`check-office-ui.cjs` 會讀取完整歷史報告及有效管線快照，本備份排除這些執行產物，兩項檢查未通過；不能把它們當成無資料環境下可執行的驗收。
