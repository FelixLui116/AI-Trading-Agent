# 交付分析好的數據和新聞（2026-11-25）

使用者要的是逐股實質研究，不是核查狀態。沿用原固定十股、批次／來源、風險與交易規則。每日倫敦13:30，休市略過。

每股交付：數據／事實、解讀（標為推論）、具體下一項核查及來源／日期。不要用「相較前次未核實新增公告」「原帖精確時間不足」「完整圖表指標未通過」代替內容。缺口須說清楚缺甚麼，哪個結論因而不能下，與可用的局部分析分開。重複的共同限制可集中展示。

## 阿聞

news-coverage-v1 每股 record 保留原有所有證據欄位，另加 analysis：headline、event_date、event_summary、interpretation、next_watch、sources（name、HTTPS url）、checked_at（本次實際查閱時區時間）。重要公告必須讀正文，寫明事件內容、對收入／成本／治理／供給／成交條件的可能影響及尚未量化部分。只讀索引不足以完成實質分析；沒有新公告時可重用最近已核的重大背景及原時間，明示舊背景，並核查有無增量。不能把股價同期變動當作因果證據。

以既有 --progress／--complete 保存；有新正文不自動代表整體新聞覆蓋已完整，原狀態按完整覆蓋規則維持。每個來源都可回查；新聞與社群矛盾時，分清已核的事實部分和未核條款。

## 米米

sentiment-coverage-v1 每股另加 analysis：summary（實際觀察到的具體話題）、interpretation（分歧、假說及敘事風險）、sources。保留原帖、原作者、精確時間可否核實及實際查閱時間。沒有內容時直說沒有可分析的內容，不填造熱度。可用的個別觀點與不能計算整體情緒分開；整體 UNKNOWN／buzz_change=null 不變。

## 阿圖

原 scanner.office_pipeline chart 一次、節流和資料完整性門檻不變。然後只用已擷取數據，交付每股實質量價與局部圖表解讀：全日收價／升跌／成交量相對10日代理均量、局部60完整小時的走勢與最後小時行為、歷史支撐壓力及其資料截止。全日21:00收市不可混同完整小時20:30截止；後續報價已穿過的舊價位須明說需要更新，不把它稱當前壓力／支撐。缺線時仍可描述獨立完整的局部窗口，但不得宣稱完整RSI／MACD／DMA合格。

保存 reports/ 下唯一 JSON：source_scan_id、cycle_id、order_authorized=false、trade_rules_changed=false、records（恰含本批全部股票）；每股 summary、interpretation、limitations 陣列、next_watch、可回查來源／數據日期。執行 `python -B -m scanner.research_readout annotate-chart --analysis reports/<實際檔案>.json`，由共用鎖驗證批次後附加解讀，不改原始數據／覆核狀態。只讀所需指標及新變化，不把整份K線送入聊天。

## 主管

workflow.manager.rows[].research 自動整合可用數據、圖表解讀及新聞／社群 analysis；展示事實、推論、下一項研究及原始來源。每股 headline 要描述事件而非描述「已完成核查」；舊背景與本日增量分開。查清引用的公告與日期；有重大修正須修正目前解讀，保留原證據及已完成歷史檔，不能覆寫舊研究紀錄。沒有實質分析時保留空缺，不把進度交回當作研究質量合格。仍只交付研究，不批准交易。
