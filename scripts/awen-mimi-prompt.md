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

## 2. 米米（多個免費公開來源，程式蒐集）

1. 蒐集：`python -B -m scanner.social_sources collect`（若已交回但需重跑同批，加 `--rerun-active`）。程式會向 Stocktwits、Bluesky、Mastodon、Reddit、Google News RSS、Yahoo Finance RSS 各自取資料；被拒（403）不重試、不繞過，限流依 Retry-After 有上限退避，30 分鐘內重用快取。輸出 `reports\mimi-sources-*.json`。
2. 產生覆蓋檔：`python -B -m scanner.social_sources coverage --collection reports\<mimi-sources json>` → `reports\mimi-social-*.json`（證據已去重、每帖有來源、原帖時間、取得時間；sentiment 固定 UNKNOWN；各來源狀態寫入 source_status）。
3. 閱讀覆蓋檔中每股 evidence 及 media_context（媒體標題不計入社群樣本），為每股加 `analysis`：summary（實際話題）、interpretation（以「觀察：」「推論：」分開，指出分歧與敘事風險）、sources（取自 evidence／media_context 的 HTTPS 網址）。只可寫證據中確實出現的內容。不得改動 evidence、計數、status 或 source_status。
4. 寫同名 `.md`（每股：來源狀態、話題、解讀、證據連結），然後：`python -B -m scanner.research_cycle save-social --coverage reports\<json> --report reports\<md>`。
- 某來源失敗時照用其他來源；全部失敗才記為 GAP，並寫明各來源狀態，不寫「沒有可分析的內容」了事。
- 樣本不足時直說，不產生情緒分數、熱度倍數或群眾共識。

## 3. 收尾

`python -B -m scanner.research_cycle refresh`。最後輸出：兩位角色各自完成／GAP 的股票、保存指令的結果原文、遇到的錯誤。保存被拒時照錄錯誤，不修改驗證程式繞過。
