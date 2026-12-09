# 固定十股研究交接（2026-11-24 使用者確認）

第一階段只交付十股研究摘要、缺口及待確認事項，不啟用模擬或真實交易。rules/、ledger/ 與 scanner/policy-v1.json 只讀；缺線、暖機、成本與風險門檻不放寬。

## 主管與批次

1. 小森全市場來源分批，核對官方美股普通股名錄，獨立保留估算成交額前 50 及量價異動榜，排除 ETF、外匯與 OTC。
2. 取成交額榜前 10 作本批固定名單，阿圖、阿聞、米米均研究同十隻；MU 不額外加入。
3. 本批未交齊前，新掃描只存 pending-scanner.json，保留最新一份供下一輪，不重設目前新聞、圖表、社群進度。工作台展示的是有原始時間的本批榜單，並明示下一輪是否已保存。
4. 每位員工十股都交回結果或具體資料缺口，才算「研究交回」。這不等於所有資料合格。阿圖 WAIT、新聞／社群 GAP 都保留，不當作通過或中性。
5. 三位員工交齊後，workflow.manager 彙整同批十股摘要、來源時間、缺口與下一項核查。包含缺口的研究可結束本輪，下一次成功掃描才換下一批；不會以缺口無限等待，也不會略過未嘗試的股票。
6. 完成本輪後，reports/research-cycles/ 保存不可覆寫 JSON 與 HTML；下一輪仍可查看上一輪摘要。風險輸入與交易批准尚未啟用，不阻止研究彙整。

名單與來源由 source_scan_id、research_scope_sha256 及 batch_id/cycle_id 核對。舊批成果不可覆寫新批，來源時間不能換成傳送時間。本機狀態寫入使用共同鎖；網頁只讀一致的 outbox 快照。

## 指令

- tools/stock-monitor/worker-env/Scripts/python.exe -m scanner.office_pipeline scan：新掃描；主管保留目前批次或開始下一批。
- 同上 -m scanner.office_pipeline chart：本批若已交回則重用；否則按原固定每請求最多六隻，自動接續其餘候選，最多處理本批十隻。原資料缺口節流及指標門檻保留。
- 同上 -m scanner.office_pipeline sync：重建保存摘要及主管進度，不抓行情。
- 同上 -m scanner.news_handoff：只輸出本批未交齊的新聞任務；空陣列就結束，不額外做 MU。
- 同上 -m scanner.research_cycle social-pending：只輸出本批未交齊的十股社群任務；空陣列就結束。
- 同上 -m scanner.research_cycle refresh：更新主管研究進度，不抓資料。

採 Europe/London，依 data/calendars/nasdaq-當年.json 核對交易日，缺已核對日曆時保留原成果並回報缺口，休市略過。排程以紐約時間判定年份，並同時載入上一年度日曆（如有），讓 1 月初可回看上年 12 月最後交易日；當年檔案缺失時仍直接報錯，不推算年份。2027 日曆暫依 NYSE 官方公告（2025-12-23），Nasdaq 公布後須再核對（nasdaq_official_verified=false）。依原擷取與交易日核對任務新鮮度；本批較舊時須標記，不能冒充當日即時訊號。

## 阿聞證據

新股票查最近 24 小時，其餘只查上次成功核查之後。公司 IR、SEC EDGAR 及可用 TradingView 優先；來源受限時用可核對官方來源並明列缺口，別反覆重讀同一無變化全文。重大消息只作參考及風險通知，不阻止或批准開倉。

保存唯一 reports/*.md 與 news-coverage-v1 JSON：batch_id、source_scan_id、records 恰含本批十股。每股含 status=CHECKED 或 GAP、checked_at（時區）、risk_note、sources 陣列（name、HTTPS url、coverage_note，含資料日期／可信度／限制）。GAP 可無來源，但須記錄實際嘗試及原因。

python -m scanner.news_handoff --progress <batch_id> --report reports/<實際報告>.md --coverage reports/<實際證據>.json 保存部分覆蓋。十股皆 CHECKED 且有來源，才可用 --complete；十股皆 CHECKED/GAP 時研究交回，但 GAP 不會變成已查核。

## 米米證據

米米跟同一批全部十股，先以 `python -B -m scanner.social_sources collect` 程式蒐集公開來源（Stocktwits、Bluesky、Mastodon、Reddit；另取 Google News／Yahoo Finance RSS 媒體標題作背景，不計入社群樣本），每來源獨立記錄狀態；403 不重試不繞過，429 依 Retry-After 有上限退避，30 分鐘快取。2026-12-09 實測 Reddit 對未登入程式回 403，Stocktwits 短時間連續請求會被 Cloudflare 暫拒，故每次間隔 8 秒。新股票查近 24 小時，同股可引用先前已核實來源，保留原查閱時間。無法取得來源、精確時區或足夠樣本時列 GAP；不能報情緒比例或熱度改變。第一階段整體 sentiment 固定 UNKNOWN、buzz_change=null，僅交付質性觀察與缺口，不新增交易條件。

保存唯一 reports/*.md 及 sentiment-coverage-v1 JSON：batch_id、source_scan_id、records 恰含本批十股。每股包含 news 證據的 status、checked_at、risk_note、sources，以及 window_start、window_end（時區），sample_count、verified_sample_count、sentiment=UNKNOWN、buzz_change=null、evidence 陣列。

evidence 必須去重，數量等於 sample_count；每條有唯一 id、HTTPS url、摘要、原頁時間標籤、strict_window_verified 布林。只有原文精確 published_at（時區）落在窗口內，才可標 true；true 的數量等於 verified_sample_count。零個可核時樣本必須 GAP；搜尋失敗不能當作零討論或中性。

python -m scanner.research_cycle save-social --report reports/<實際報告>.md --coverage reports/<實際證據>.json 保存本批十股社群結果。只允許同批寫入；舊批完成不能覆蓋新批。

## 排程與節省 Token

依 2026-11-24 使用者最新要求，小森、阿聞、米米、阿圖每天只執行一輪，詳 docs/parallel-research.md。只啟用主管 mu-3，於倫敦時間 13:30（Europe/London，自動跟隨夏令／冬令時間）先讓小森掃描，再同時派阿圖、阿聞、米米研究同一固定十股批次；美股休市日略過。其餘三個獨立觸發均停用。每個角色先讀小摘要／待辦，已交回本批就略過；本批交齊才換名單，主管收齊後統一彙整及同步。掃描失敗保留既有成果及原時間，可繼續既有未完成批次，不假稱取得新名單。

正常、未變與同一缺口不反覆通知，只在重大變化、需要使用者處理或新的實質故障通知。避免讀整份行情或原始 K 線進聊天；只讀有變化欄位及必要來源，回報以 200 字內加報告連結為原則。

## 私人網站同步

stage 有 scanner、chart、news、sentiment、workflow。每次先用 Sites get_site(project_id=appgprj_6afc60f3a738819184c3b96219ec85ba) 確認目前使用者 owner、只有 owner 可訪問、無群組或其他訪客。保留現有網址及權限。

啟動 node scanner/upload_office_pipeline.mjs --stage all，或只傳本角色與主管摘要（--stage chart,workflow／news,workflow／sentiment,workflow）。使用 tty:true，必要時用已授權網絡權限。看到隱藏輸入提示後只以 stdin 傳一行 JSON：origin 是同次 Site current_live_url，token 是同次 siwc_bypass_bearer_token。不得放入命令列、檔案、網址、排程、日誌或回覆。

接收端核對同批、只讀授權、單調時間與原有私隱邊界；讀回收據 upload-<stage>.json 必須 VERIFIED。上傳失敗保留本機及上一份雲端成果原時間，不得假稱已同步。資料更新不需重新發布網站，頁面開關不影響已保存結果，但本機排程需要電腦與專案可用。


實質研究內容及新增 analysis 欄位依 docs/research-content.md；狀態不取代分析。
