# 主管同時派工（2026-11-24 使用者要求）

本文件只調整研究協作，不改交易規則或資料完整性門檻。沿用固定十股批次、結果／缺口交齊後才換名單，以及每股來源原時間。

## 每次主管執行

1. 讀 docs/office-pipeline.md 的證據約定及已核對 Nasdaq 當年日曆，休市略過。只讀 workflow.json 的批次 ID、來源、十股及角色 pending 數；不把整份行情讀進聊天。
2. 若角色已交回本批，重用成果。仍未交齊的阿圖、阿聞、米米，以三個子 Agent 同時開始（fork_turns=none，提供這份工作指令及當前批次／來源 ID），不等待前一位完成才派下一位，不另建使用者聊天。
3. 阿圖只執行 scanner.office_pipeline chart 一次；程式內建每請求六隻及接續。阿聞依 scanner.news_handoff 回傳任務，米米依 scanner.research_cycle social-pending 回傳任務。每位只能處理本批十股，並用既有 CLI 保存各自角色成果。三位不改程式、規則、帳本或網站。
4. 新股票近 24 小時、同股只核查增量，重用原來源及原核查時間。來源缺口保留 GAP／WAIT，不當作通過或中性。已收到 429 的來源不追加重試或繞過限制。社群整體 UNKNOWN，不報無根據比例。
5. 子 Agent 的網絡工作並行；保存仍由共用鎖依序完成。若 BUSY，短暫等待最多重試兩次，不清除鎖或覆蓋他人結果。每位回覆交回數、缺口、保存檔與重大新事實即可。
6. 主管等候子 Agent 完成，執行 scanner.research_cycle refresh，核對 source_scan_id、research_scope_sha256 及 cycle_id 一致。未嘗試的股票不當交回；局部失敗不妨礙保留其他員工已保存的成果。
7. 只有主管取得既有私人 Site 的 service access，確認仍 owner-private，再執行 node scanner/upload_office_pipeline.mjs --stage all 一次。權杖只經隱藏 stdin，不交給子 Agent、不存檔、不放命令列或回覆。各階段收據須 VERIFIED，失敗如實保留本機及原雲端時間。

## 排程

依 2026-11-24 使用者最新要求，四位同事每天只執行一輪，於倫敦時間 13:30（Europe/London，自動跟隨夏令／冬令時間）由主管統一觸發；美股休市日略過。先執行小森掃描，再讓阿圖、阿聞及米米同時研究同一固定十股批次，完成後統一彙整及同步。本批未交齊不換名單。僅主管 mu-3 排程啟用；小森 automation-2、阿聞 mu、米米 mu-2 的獨立觸發均停用，避免重複工作。掃描失敗保留既有成果及原時間，可繼續既有未完成批次，不假稱產生新名單。

重大新事件、需要使用者處理或新的實質故障才通知。無變化、例行彙整、同一缺口保持安靜。研究交回不等於批准模擬或真實交易。


實質研究內容及新增 analysis 欄位依 docs/research-content.md；狀態不取代分析。

## 排程心跳與漏跑提示（2026-12-09）

每日 13:30 研究必須在使用者電腦留下執行心跳，Dashboard 頂部「每日 13:30（倫敦）研究排程」才可判斷有沒有跑。心跳只記錄執行狀態，不代表研究結論或交易批准。

在專案根目錄依序執行（Windows 可用 `tools\stock-monitor\worker-env\Scripts\python.exe` 代替 `python`）：

```powershell
python -m scanner.schedule_heartbeat start --trigger daily-1330      # 小森掃描前
python -m scanner.schedule_heartbeat beat --role 小森 --status OK      # 每位角色完成後；失敗用 FAILED，有缺口用 GAP
python -m scanner.schedule_heartbeat finish --status COMPLETED        # 全部交齊；有角色未交齊用 PARTIAL，整輪失敗用 FAILED
python -m scanner.schedule_heartbeat check                            # 中文狀態；需要注意時結束碼為 2
```

- 紀錄：`reports/schedule/heartbeats.jsonl`（只追加，不上傳 Git）；Dashboard 讀 `dist/schedule-status-data.js`。
- 判斷：以 Nasdaq 已核實日曆決定應跑日，休市與周末不算漏跑；缺當年日曆顯示「缺交易日曆」，不推算。
- 13:30 後 60 分鐘仍無 `start` → **漏跑**（電腦離線、休眠或排程未觸發）。執行中 180 分鐘無心跳 → **疑似中斷**。`FAILED` → **執行失敗**。
- Dashboard 每分鐘以瀏覽器時間重新核對，所以電腦離線期間沒有新紀錄，打開頁面時仍會顯示漏跑及近 10 日漏跑交易日。
- 雲端排程任務若連不到電腦，應在回報直接寫「電腦離線，今日排程未執行」；電腦恢復後執行 `check` 會把該日列為漏跑。
