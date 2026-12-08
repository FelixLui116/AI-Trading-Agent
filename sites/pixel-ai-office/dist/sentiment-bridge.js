'use strict';
// Read saved research independently of demo tasks and their localStorage state.
function validOfficeSentiment(s){
  return s&&s.schema==='office-sentiment-summary-v1'&&s.agent_id==='sentiment'&&s.status==='PARTIAL_COVERAGE'&&s.order_authorized===false&&s.continuous_monitoring===false&&s.sentiment_distribution===null&&s.buzz_anomaly===null&&typeof s.symbol==='string'&&typeof s.run_id==='string'&&Number.isFinite(Date.parse(s.window_start))&&Number.isFinite(Date.parse(s.window_end))&&Date.parse(s.window_start)<Date.parse(s.window_end)&&Number.isInteger(s.sample_count)&&s.sample_count>0&&Number.isInteger(s.strict_window_verified_count)&&s.strict_window_verified_count>=0&&s.strict_window_verified_count<=s.sample_count&&['headline','verdict','coverage_note','sentiment_note','buzz_note'].every(k=>typeof s[k]==='string'&&s[k].length>0)&&Array.isArray(s.topics)&&s.topics.length===3&&s.topics.every(t=>t&&['title','note','url'].every(k=>typeof t[k]==='string')&&safeSocialHref(t.url))&&Array.isArray(s.risks)&&s.risks.length>0&&s.risks.every(r=>typeof r==='string')&&!!safeReportHref(s.report_href)&&!!safeReportHref(s.data_href);
}
function safeSocialHref(value){
  try{const u=new URL(value);return u.protocol==='https:'&&u.hostname&&!u.username&&!u.password?u.href:'';}catch{return '';}
}
function savedSentiment(){return validOfficeSentiment(window.OFFICE_SENTIMENT)?window.OFFICE_SENTIMENT:null;}
function sentimentReportLinks(){
  const s=savedSentiment();if(!s)return '';
  return `<div class="scanner-report-link sentiment-report-link"><strong>真實任務：MU 情緒試報已保存</strong><small>截止 ${scanEscape(scanTime(s.window_end))} · 覆蓋不完整</small><a href="${safeReportHref(s.report_href)}" target="_blank" rel="noopener">查看米米的情緒試報 ↗</a></div>`;
}
function renderSavedSentiment(){
  const s=savedSentiment(),panel=document.querySelector('#realSentimentBody'),entry=document.querySelector('#realSentimentTaskEntry');
  if(!s){panel.innerHTML='<p class="scan-empty">尚未連接可讀的情緒試報。完成研究並同步後，摘要與來源會顯示在這裡。</p>';entry.innerHTML='';entry.hidden=true;return;}
  const E=scanEscape;
  panel.innerHTML=`<div class="real-scan-intro"><div><h3>米米的 MU 社群情緒試報</h3><p>${E(s.symbol)} · 最近 24 小時搜尋窗口 · 倫敦時間</p></div><span class="real-state sentiment-state">試報已保存 · 覆蓋不完整</span></div><p class="sentiment-window">${E(scanTime(s.window_start))} → ${E(scanTime(s.window_end))}</p><div class="real-scan-stats"><div><b>${s.sample_count}</b><span>代表性內容 · 非完整樣本</span></div><div><b>${s.strict_window_verified_count}</b><span>完成嚴格窗口核驗</span></div><div><b>UNKNOWN</b><span>情緒比例 · 資料不足</span></div><div><b>未確認</b><span>獨立熱度異常</span></div></div><p class="sentiment-headline">${E(s.headline)}</p><p class="real-verdict">${E(s.verdict)}</p><div class="sentiment-topic-grid">${s.topics.map(t=>`<article class="real-candidate"><strong>${E(t.title)}</strong><p>${E(t.note)}</p><a href="${E(safeSocialHref(t.url))}" target="_blank" rel="noopener noreferrer">查看討論來源 ↗</a></article>`).join('')}</div><h4 class="sentiment-risk-heading">傳聞與過熱跡象</h4><ul class="sentiment-risks">${s.risks.map(r=>`<li>${E(r)}</li>`).join('')}</ul><p class="sentiment-coverage">${E(s.coverage_note)} ${E(s.sentiment_note)}</p><div class="real-scan-actions"><a class="primary" href="${safeReportHref(s.report_href)}" target="_blank" rel="noopener" id="openSentimentReport">查看完整情緒試報 ↗</a><a class="scan-secondary-link" href="${safeReportHref(s.data_href)}" target="_blank" rel="noopener">查看證據 JSON ↗</a><button class="text-button" id="refreshSentimentBtn">更新已保存試報 ↻</button><span id="sentimentRefreshStatus" role="status"></span></div><details class="real-source-details"><summary>熱度、來源與更新方式</summary><p>${E(s.buzz_note)}</p><p>內容來自可公開讀取的 Reddit、Stocktwits 與搜尋結果；個別來源日期或時區不足，不推論全市場情緒。完整報告保留原帖、轉貼及聚合摘錄的證據差異。</p><p>每分鐘重讀本機已保存摘要；這個按鈕不執行新搜尋。新研究由聊天啟動，本頁未連接持續社群監控。</p></details>`;
  document.querySelector('#refreshSentimentBtn').onclick=refreshSavedSentiment;
  entry.innerHTML=`<span class="real-task-mark">真實</span><div><strong>米米 · MU 公開社群情緒試報</strong><small>截止 ${E(scanTime(s.window_end))} · 已保存／覆蓋不完整 · ${s.sample_count} 條代表內容</small></div><a href="${safeReportHref(s.report_href)}" target="_blank" rel="noopener">開啟試報 ↗</a>`;
  entry.hidden=false;
}
let sentimentRefreshPending=false;
function refreshSavedSentiment(){
  if(sentimentRefreshPending)return;sentimentRefreshPending=true;
  const prior=savedSentiment(),script=document.createElement('script');
  const status=document.querySelector('#sentimentRefreshStatus');if(status)status.textContent='讀取中…';
  script.src='sentiment-data.js?refresh='+Date.now();
  function finish(message){sentimentRefreshPending=false;const next=document.querySelector('#sentimentRefreshStatus');if(next)next.textContent=message;script.remove();}
  script.onload=()=>{if(!savedSentiment()){window.OFFICE_SENTIMENT=prior;finish('摘要無效，保留上次試報。');return;}renderSavedSentiment();if(typeof renderTeam==='function')renderTeam();finish('已讀取保存試報；未執行新搜尋');};
  script.onerror=()=>{window.OFFICE_SENTIMENT=prior;finish('讀取失敗，保留上次試報。');};
  document.head.appendChild(script);
}
renderSavedSentiment();
setInterval(()=>{if(!document.hidden&&!window.OFFICE_UI_ACTIVE)refreshSavedSentiment();},60000);
