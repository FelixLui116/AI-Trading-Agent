# AI 六機械人交易系統：第一版基礎

## 像素 AI 辦公室介面原型

雙擊 `run_ai_office.cmd` 在瀏覽器開啟像素辦公室，可派發示範任務、查看六位角色、暫停／加速、切換日夜配色及下載交接紀錄。任務保存在本機瀏覽器。

此介面的「真實工作台」已接入小森保存的真實掃描摘要與完整報告，以及米米的 MU 公開社群情緒試報、來源與證據 JSON。角色動作與派發示範任務仍為流程演示；網頁不直接呼叫模型、持續監控社群或串流行情。操作與接入說明見 `sites/pixel-ai-office/README.md`。

已建立六個可運行的本地 Agent 工作模組，並成功透過 TradingView MCP 擷取 MU 真實歷史小時 OHLCV，完成資料轉換及分析；尚未連接大語言模型、持續即時行情、Dashboard、下單執行器或排程。

## 美股全市場機會掃描

### 小森 Stock Monitor 工具（2026-11-23）

已安裝官方 Windows Portable v5.10.0，並加入獨立的唯讀掃描接駁。雙擊 `run_stock_monitor.cmd` 開啟原裝軟件；雙擊 `run_xiaosen_stock_monitor.cmd` 重新下載真實資料並執行小森任務。後者使用原裝選股模組的 Yahoo 資料層，另加全市場分批、官方普通股名錄、成交額榜及既有量價條件；不把原裝一年表現選股器當成異動榜。

完整說明見 `docs/stock-monitor-integration.md`。每次結果另存 `reports/xiaosen-stock-monitor-<時間>.html` 和 JSON。現已接上小森初篩 → 阿圖分批覆核 → 本機／私人網頁 Dashboard，並更新原有兩項定時任務；詳見 `docs/office-pipeline.md`。交易規則與帳本保持只讀。

機會掃描員已擴展為 TradingView 美股市場的量價異動初篩，不再限於 MU。三通道為日放量、日上漲異動及日下跌異動。本次 36 批回應去重後有 4,463 個觀察標的，並對優先 6 隻做歷史覆核；不是對全部標的完成小時線驗證。

雙擊 `run_market_scan.cmd` 查看已保存批次；不會自動下載新資料或下單。

- 操作、參數及覆蓋限制：`docs/market-scanner.md`
- 觀察設定：`scanner/policy-v1.json`
- 本次可讀報告：`reports/market-scan-20261028-verified.md`
- 同名 JSON：完整觀察名單與每項資料狀態

MU 交易規則保持不變，新的市場觀察名單沒有交易授權。

## MU TradingView 真實歷史資料

雙擊 `run_tradingview.cmd` 查看已保存資料的中文分析摘要，並非重新下載。完整操作及限制見 `docs/tradingview-data.md`；可讀報告見 `reports/MU-tradingview-20261028-summary.md`。

本次 1,000 根原始 K 線經整理後有 854 根完整小時線，保留區間內未發現預期缺線。歷史匯入模式不產生交易，也不偽造過去的資料取得時間。Windows 時區依賴記於 requirements.txt，目前環境已具備。

## 開始使用六個 Agent

雙擊 `run_demo.cmd` 查看人工資料示範。這不是 MU 真實行情或歷史回測，不會產生訂單或修改帳本。

詳細角色、資料格式及操作說明：`docs/agents.md`。

```powershell
python -m trading_team --demo
python -m unittest discover -s tests -v
```

## 使用方式

1. 目前最新版本為 `rules/draft-v0.3.json`：MU、小時指標、當日平倉及 2% 單筆風險，完整說明見 `spec/mu-pilot.md`。
2. USD 100,000 與單筆風險 2% 由你選定，其餘參數按你授權建立固定示範方案；MASD 及 DMA 的暫定解讀已寫入方案。
3. 分析模組可以讀取草稿，但沒有交易授權或執行功能，最終角色永遠不批准下單。
4. 後續接駁器、執行器與規則啟用流程尚待實作。單改狀態欄位不構成批准。

JSON 是第一版資料格式，後續可映射至 No-code 表單；目前不需要你手動編輯 JSON。

## 檔案

- `rules/draft-v0.3.json`：目前 MU 固定參數草稿，舊版本保留。
- `trading_team/`：六角色、指標、人工示範及命令列入口。
- `docs/agents.md`：六角色的功能、交接與限制。
- `tests/test_team.py`：功能與風險邊界測試。
- `ledger/account.json`：未啟用的示範模擬帳戶。
- `ledger/events.jsonl`：空白事件帳本；正式事件逐行新增，不能覆寫歷史。
- `spec/ledger-contract.md`：事件欄位、狀態及核對規則。
- `spec/acceptance.md`：後續實作驗收清單。

## 目前權限

僅分析／模擬設計；沒有實盤接駁。AI 不能自行批准規則啟用或修改風險門檻。帳戶沒有真實資金，空白帳本代表尚無訂單或成交。人工示範使用獨立記憶體帳戶。

本地 JSON 檔尚未具備存取權限隔離、防竄改或資料庫交易鎖；下列規格是後續實作要求，不能當成已完成的安全控制。
# 六角色主管

執行 `python -m trading_team --demo`，或雙擊 `run_demo.cmd`。團隊報告的 `supervisor` 欄位列出六個角色的交接、待補資料和最終決策狀態。上游出錯時，主管暫停依賴該結果的角色，其他角色繼續工作。新聞與情緒仍供參考。主管依固定流程運作。

