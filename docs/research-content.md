# 交付分析好的數據和新聞（2026-11-25）

使用者要的是逐股實質研究，不是核查狀態。沿用原固定十股、批次／來源、風險與交易規則。每日倫敦13:30，休市略過。

每股交付：數據／事實、解讀（標為推論）、具體下一項核查及來源／日期。不要用「相較前次未核實新增公告」「原帖精確時間不足」「完整圖表指標未通過」代替內容。缺口須說清楚缺甚麼，哪個結論因而不能下，與可用的局部分析分開。重複的共同限制可集中展示。

## 阿聞

### 執行步驟（2026-12-09 更新）

1. `python -m scanner.news_handoff` 取得本批任務；`python -m scanner.news_handoff --template reports/<新檔>.json` 產生已綁定 batch_id、source_scan_id 及十股（含交易所前綴，如 `NASDAQ:NVDA`）的骨架。不得手填或保留 `__BATCH_ID__` 等佔位符；佔位符會被拒絕。
2. 逐股研究，來源優先次序：SEC 文件 → 公司投資者關係 → 監管／政府公告 → 可靠新聞；TradingView 新聞只作補充索引。
3. 保存前 `python -m scanner.news_handoff --check reports/<檔>.json` 檢查（不需本機管線，雲端研究亦可用），會逐股列出問題。
4. 以既有 `--progress`／`--complete` 保存；程式先驗證同批，再把整理後的 analysis（news-analysis-v2）寫入 news stage，同步到 Dashboard。

### 每股 record

news-coverage-v1 原有欄位不變（status、checked_at、risk_note、sources），analysis 為：

| 欄位 | 內容 |
|---|---|
| headline | 描述事件本身，不寫「已完成核查」 |
| what_happened | 發生甚麼（事實，讀過的正文／摘要） |
| why_it_matters | 為何影響公司：收入、成本、治理、供給、成交條件等，標明推論及未量化部分 |
| direction | 可能影響方向（推論）：POSITIVE／NEGATIVE／MIXED／UNCLEAR；direction_basis 寫依據 |
| next_watch、watch_from | 何時值得追蹤：具體文件、日期或條件 |
| event_at | 事件日期（YYYY-MM-DD）或含時區時間；未來事件（聽證、解禁）可填 |
| sources[] | name、HTTPS url、kind（sec_filing／company_ir／regulator／news／tradingview／other）、access（full_text／summary／index）、published_at、retrieved_at（含時區） |

規則：CHECKED 必須有上述內容及可回查來源；發布／取得時間須含時區、不可是未來、取得不可早於發布。窗口內確實沒有新公告時，用 `no_new_event: true` 並列出實際查過的 SEC／IR 來源，不等於沒有風險。

GAP 必須有 `gap`：missing（缺甚麼）、affects（影響哪個結論）、attempted（已嘗試來源）。不接受只寫「待查核」「尚未查核」「待取得」等空泛字眼。

舊格式（event_summary、interpretation、自由文字 event_date）仍可讀入；自由文字事件時間原樣保留為 event_note，方向未填時顯示「方向未明」，不自行補判斷。

新聞只作參考及風險提示，不批准或阻止交易；不能把股價同期變動當作因果證據。有新正文不自動代表整體覆蓋完整；每個來源都可回查；新聞與社群矛盾時，分清已核的事實與未核說法。

## 米米

sentiment-coverage-v1 每股另加 analysis：summary（實際觀察到的具體話題）、interpretation（分歧、假說及敘事風險）、sources。保留原帖、原作者、精確時間可否核實及實際查閱時間。沒有內容時直說沒有可分析的內容，不填造熱度。可用的個別觀點與不能計算整體情緒分開；整體 UNKNOWN／buzz_change=null 不變。

## 阿圖

原 scanner.office_pipeline chart 一次、節流和資料完整性門檻不變。然後只用已擷取數據，交付每股實質量價與局部圖表解讀：全日收價／升跌／成交量相對10日代理均量、局部60完整小時的走勢與最後小時行為、歷史支撐壓力及其資料截止。全日21:00收市不可混同完整小時20:30截止；後續報價已穿過的舊價位須明說需要更新，不把它稱當前壓力／支撐。缺線時仍可描述獨立完整的局部窗口，但不得宣稱完整RSI／MACD／DMA合格。

保存 reports/ 下唯一 JSON：source_scan_id、cycle_id、order_authorized=false、trade_rules_changed=false、records（恰含本批全部股票）；每股 summary、interpretation、limitations 陣列、next_watch、可回查來源／數據日期。執行 `python -B -m scanner.research_readout annotate-chart --analysis reports/<實際檔案>.json`，由共用鎖驗證批次後附加解讀，不改原始數據／覆核狀態。只讀所需指標及新變化，不把整份K線送入聊天。

## 主管

workflow.manager.rows[].research 自動整合可用數據、圖表解讀及新聞／社群 analysis；展示事實、推論、下一項研究及原始來源。每股 headline 要描述事件而非描述「已完成核查」；舊背景與本日增量分開。查清引用的公告與日期；有重大修正須修正目前解讀，保留原證據及已完成歷史檔，不能覆寫舊研究紀錄。沒有實質分析時保留空缺，不把進度交回當作研究質量合格。仍只交付研究，不批准交易。
