'use strict';
// Saved news research remains independent of demo tasks and localStorage.
function safeNewsSourceHref(value){
  try{const u=new URL(value);return u.protocol==='https:'&&u.hostname&&!u.username&&!u.password?u.href:'';}catch{return '';}
}
function validOfficeNews(s){
  if(!s||s.schema!=='office-news-summary-v1'||s.agent_id!=='news'||s.status!=='completed'||s.order_authorized!==false||s.schedule_enabled!==false)return false;
  if(!['as_of','window_start','last_checked_at','synced_at'].every(k=>Number.isFinite(Date.parse(s[k])))||Date.parse(s.window_start)>=Date.parse(s.as_of)||Date.parse(s.last_checked_at)<Date.parse(s.as_of))return false;
  const c=s.counts;
  if(!c||!['stocks','headlines','company_verified','unconfirmed_reports'].every(k=>Number.isInteger(c[k])&&c[k]>=0)||c.stocks<1||!Number.isFinite(s.window_hours)||s.window_hours<=0)return false;
  if(!safeReportHref(s.report_href)||!safeReportHref(s.data_href)||!Array.isArray(s.events)||s.events.length!==c.stocks)return false;
  return new Set(s.events.map(e=>e?.ticker)).size===c.stocks&&s.events.every(e=>e&&['ticker','issuer','status_label','judgment','next_check'].every(k=>typeof e[k]==='string'&&e[k])&&['confirmed','risk','reported','proposal'].includes(e.tone)&&Array.isArray(e.facts)&&e.facts.length&&e.facts.every(f=>typeof f==='string')&&Array.isArray(e.sources)&&e.sources.length&&e.sources.every(x=>x&&typeof x.name==='string'&&safeNewsSourceHref(x.url)));
}
function savedNews(){return validOfficeNews(window.OFFICE_NEWS)?window.OFFICE_NEWS:null;}
function newsReportLinks(){
  const s=savedNews();if(!s)return '';
  return `<div class="scanner-report-link news-report-link"><strong>真實任務：新聞核查已完成</strong><small>新聞截止 ${scanEscape(scanTime(s.as_of))} · ${s.counts.stocks} 隻股票 · 單次研究</small><a href="${safeReportHref(s.report_href)}" target="_blank" rel="noopener">查看阿聞的新聞報告 ↗</a></div>`;
}
function renderSavedNews(){
  const s=savedNews(),panel=document.querySelector('#realNewsBody'),entry=document.querySelector('#realNewsTaskEntry');
  if(!s){panel.innerHTML='<p class="scan-empty">尚未連接可讀的新聞報告。完成研究並同步後，摘要與來源會顯示在這裡。</p>';entry.innerHTML='';entry.hidden=true;return;}
  const E=scanEscape,c=s.counts;
  panel.innerHTML=`<div class="real-scan-intro"><div><h3>阿聞的六股新聞催化劑核查</h3><p>新聞截止 ${E(scanTime(s.as_of))} · 最近 ${E(s.window_hours)} 小時 · 倫敦時間</p></div><span class="real-state news-state">已完成 · 單次查核</span></div><div class="real-scan-stats"><div><b>${c.stocks}</b><span>研究股票</span></div><div><b>${c.company_verified}</b><span>實績經公司原文核實</span></div><div><b>${c.unconfirmed_reports}</b><span>未確認交易報道</span></div><div><b>${c.headlines}</b><span>窗口內標題 · 含轉載</span></div></div><p class="real-verdict">公司公告、媒體報道及分析判斷分開列示；窗口外的持續風險另行標明。這是已保存的研究快照，最新消息須重新核查。</p><div class="news-event-grid">${s.events.map(e=>`<article class="news-event news-${e.tone}"><div class="news-event-heading"><strong>${E(e.ticker)}</strong><span>${E(e.status_label)}</span></div><small>${E(e.issuer)}</small><p>${E(e.judgment)}</p><details><summary>事實、待確認事項與來源</summary><ul>${e.facts.map(f=>`<li>${E(f)}</li>`).join('')}</ul><p><b>下一項核查：</b>${E(e.next_check)}</p>${!e.in_window?'<p>窗口外背景 · 持續風險；不是本輪新公告。</p>':''}${e.event_deadline?`<p>文件所列期限：${E(scanTime(e.event_deadline))}（報告記錄）</p>`:''}<div class="news-sources">${e.sources.map(x=>`<a href="${E(safeNewsSourceHref(x.url))}" target="_blank" rel="noopener noreferrer">${E(x.name)} ↗</a>`).join('')}</div></details></article>`).join('')}</div><div class="real-scan-actions"><a class="primary" href="${safeReportHref(s.report_href)}" target="_blank" rel="noopener" id="openNewsReport">查看完整新聞報告 ↗</a><a class="scan-secondary-link" href="${safeReportHref(s.data_href)}" target="_blank" rel="noopener">查看來源 JSON ↗</a><button class="text-button" id="refreshNewsBtn">更新已保存新聞結果 ↻</button><span id="newsRefreshStatus" role="status"></span></div><details class="real-source-details"><summary>資料時點、來源與更新方式</summary><p>搜尋窗口：${E(scanTime(s.window_start))} 至 ${E(scanTime(s.as_of))}；核查完成 ${E(scanTime(s.last_checked_at))}。${c.headlines} 是標題數，含同事件轉載，不是獨立事件數。</p><p>以公司／SEC 原文、Yahoo Finance、Investing.com 及 TradingView 新聞索引核查；部分來源只有搜尋擷取。CNBC 受讀取限制，Bloomberg 與 IBD 未取得可核實全文；完整限制見報告。</p><p>每分鐘只重讀本機已保存摘要，按鈕不執行新搜尋。新研究由聊天啟動，尚未啟動定時或持續新聞監控。</p></details>`;
  document.querySelector('#refreshNewsBtn').onclick=refreshSavedNews;
  entry.innerHTML=`<span class="real-task-mark">真實</span><div><strong>阿聞 · 六股新聞催化劑核查</strong><small>截止 ${E(scanTime(s.as_of))} · 已完成 · 單次研究 · ${c.stocks} 隻股票</small></div><a href="${safeReportHref(s.report_href)}" target="_blank" rel="noopener">開啟新聞報告 ↗</a>`;
  entry.hidden=false;
}
let newsRefreshPending=false;
function refreshSavedNews(){
  if(newsRefreshPending)return;newsRefreshPending=true;
  const prior=savedNews(),script=document.createElement('script');
  const status=document.querySelector('#newsRefreshStatus');if(status)status.textContent='讀取中…';
  script.src='news-data.js?refresh='+Date.now();
  function finish(message){newsRefreshPending=false;const next=document.querySelector('#newsRefreshStatus');if(next)next.textContent=message;script.remove();}
  script.onload=()=>{if(!savedNews()){window.OFFICE_NEWS=prior;finish('摘要無效，保留上次結果。');return;}renderSavedNews();if(typeof renderTeam==='function')renderTeam();finish('已讀取保存結果；未執行新搜尋');};
  script.onerror=()=>{window.OFFICE_NEWS=prior;finish('讀取失敗，保留上次結果。');};
  document.head.appendChild(script);
}
renderSavedNews();
setInterval(()=>{if(!document.hidden&&!window.OFFICE_UI_ACTIVE)refreshSavedNews();},60000);
