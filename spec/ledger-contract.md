# 模擬帳本規格

本文件是待實作合約，不代表已有執行引擎。

## 必填事件欄位

`event_id`、`event_type`、`account_id`、`run_id`、`occurred_at`、`recorded_at`、`rule_version`、`idempotency_key`、`payload`。

時間使用含時區的 ISO 8601；內部統一 UTC，介面可顯示 Europe/London。交易所日曆另行處理，不能用介面時區代替。

涉及交易時另需 `order_id`、商品及交易所識別、買賣方向、數量、貨幣、來源、行情時間與取得時間。成交事件另記價格、合約乘數、匯率、費用、滑價假設及現金變動。拒絕事件需附具體規則與原因。

## 事件與訂單狀態

事件類型：ACCOUNT_INITIALIZED、RULE_ACTIVATED、ORDER_SUBMITTED、ORDER_REJECTED、ORDER_CANCELLED、ORDER_EXPIRED、FILL_RECORDED、VALUATION_RECORDED、RUN_FAILED、CORRECTION_RECORDED。

訂單：SUBMITTED → FILLED／CANCELLED／EXPIRED；拒絕的申請直接記 REJECTED。第一版不支援部分成交，不能假裝支援。平倉同樣需要訂單及成交事件。

## 執行要求

- 單一寫入流程；阻止重疊批次。檢查與寫入須具原子性，不能只靠先搜尋後新增防重。
- 相同 idempotency_key 只能產生一次有效結果；重試不能重複成交。
- 事件順序與帳戶快照須能一致恢復；崩潰後重播不能重複扣款。
- 日誌只能追加；錯誤以更正事件連結原事件，不直接修改。
- 拒絕、等待資料及系統失敗也需留紀錄。
- 委託建立、成交當刻都檢查適用的風險限制；未成交委託須預留風險額度。
- 帳戶初始化必須有使用者批准；不得把 proposed_initial_cash 當成已入帳。
- 淨值＝基準貨幣現金＋持倉市值；持倉由成交事件重建。匯率與估值時間必須留存。
- 資料中斷時保留最後估值並標示過期，不能默認現價或虛構平倉。
- 股票拆股、除息及外匯融資未實作前，涉及這些事件的測試需標記不支援或按已批准政策排除。
