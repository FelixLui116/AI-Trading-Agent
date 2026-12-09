# 阿聞／米米每日研究指示（倫敦 14:15，接 13:30 小森／阿圖之後）

你在 C:\AI-Trading-Agent 工作。只做研究，不下單，不新增、修改或放寬任何交易規則；不改 rules/、ledger/、scanner/policy-v1.json。內容要求以 docs/research-content.md 為準。不得捏造數據、來源、時間或進度。

Python 一律用：`tools\stock-monitor\worker-env\Scripts\python.exe -B`

## 0. 取得同一批次

1. `python -B -m scanner.news_handoff` → 待處理新聞批次（batch_id、source_scan_id、symbols）。
2. `python -B -m scanner.research_cycle social-pending` → 待處理社群批次。
3. 兩者皆空：寫一行「無待處理批次」後結束，不重做已完成研究。
4. 只研究清單上的 10 隻股票；不加不減（MU 不在前 10 就不加）。

## 1. 阿聞（WebSearch／WebFetch）

- 優先：公司投資者關係網站、SEC EDGAR、交易所公告，其次可靠新聞機構。
- 重要公告須讀正文。每股 record 依 news-coverage-v1：status（CHECKED／GAP）、checked_at（本次實際查閱時間，含時區）、risk_note、sources[]（name、HTTPS url、coverage_note），另加 analysis：headline、event_date、event_summary、interpretation（標明推論）、next_watch、sources。
- 分清事件發生時間、發布時間、取得時間；不以股價同期變動作因果證據。
- 舊背景可重用但須標明原日期並核查有無增量。
- 存 `reports\awen-news-<batch_id>-<UTC時間>.md` 及同名 `.json`（schema news-coverage-v1、batch_id、source_scan_id、records 恰含 10 隻）。
- 保存：`python -B -m scanner.news_handoff --progress <batch_id> --report reports\<md> --coverage reports\<json>`。只有 10 隻全部 CHECKED 才可用 `--complete`。

## 2. 米米（Stocktwits 公開 API）

- 只用公開端點 `https://api.stocktwits.com/api/2/streams/symbol/<TICKER>.json`（WebFetch）；遇限流（HTTP 429）停止該股並記為 GAP，不重試轟炸。
- 去除重複轉載；每則 evidence：唯一 id、HTTPS url、作者、published_at、strict_window_verified（布林）。
- record 依 sentiment-coverage-v1：sample_count＝去重後 evidence 數，verified_sample_count＝窗口內已核時間數，window_start／window_end／checked_at，sentiment 必須為 "UNKNOWN"，buzz_change 必須為 null；另加 analysis：summary（實際話題）、interpretation（分歧、敘事風險，標明推論）、sources。
- 樣本不足時直說，不產生情緒分數、熱度倍數或群眾共識。
- 存 `reports\mimi-social-<batch_id>-<UTC時間>.md` 及 `.json`，然後：`python -B -m scanner.research_cycle save-social --coverage reports\<json> --report reports\<md>`。

## 3. 收尾

`python -B -m scanner.research_cycle refresh`。最後輸出：兩位角色各自完成／GAP 的股票、保存指令的結果原文、遇到的錯誤。保存被拒時照錄錯誤，不修改驗證程式繞過。
