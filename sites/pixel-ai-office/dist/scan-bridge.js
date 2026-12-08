'use strict';
// Saved scan results are independent from the browser's demonstration state.
function validOfficeScan(s){
  return s&&s.schema==='office-scan-summary-v1'&&s.agent_id==='scanner'&&s.status==='completed'&&s.order_authorized===false&&s.counts&&Array.isArray(s.candidates)&&Number.isFinite(Date.parse(s.capture_end))&&s.candidates.length===s.counts.history_selected;
}
function savedScan(){return validOfficeScan(window.OFFICE_SCAN)?window.OFFICE_SCAN:null;}
function scanEscape(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function safeReportHref(value){
  const prefix='../../../reports/';
  if(typeof value!=='string'||!value.startsWith(prefix))return '';
  const filename=value.slice(prefix.length);
  if(!/^[A-Za-z0-9_%.\-]+\.(html|json)$/.test(filename))return '';
  try{if(/[<>:"/\\|?*\u0000]/.test(decodeURIComponent(filename)))return '';}catch{return '';}
  return value;
}
function scanTime(value){return value?new Date(value).toLocaleString('en-GB',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZoneName:'short'}):'未提供';}
function scannerReportLinks(){
  const s=savedScan();if(!s)return '';
  const href=safeReportHref(s.report_href);if(!href)return '';
  return `<div class="scanner-report-link"><strong>真實任務：掃描已完成</strong><small>${scanEscape(scanTime(s.capture_end))}</small><a href="${href}" target="_blank" rel="noopener">查看小森的真實報告 ↗</a></div>`;
}
function renderSavedScan(){
  const s=savedScan(),panel=document.querySelector('#realScanBody');
  if(!s){panel.innerHTML='<p class="scan-empty">尚未連接已完成的掃描報告。完成真實掃描並同步後，結果會顯示在這裡。</p>';return;}
  const c=s.counts,E=scanEscape,report=safeReportHref(s.report_href),data=safeReportHref(s.data_href);
  const ends=[...new Set(s.candidates.map(x=>x.hourly_end).filter(Boolean))];
  panel.innerHTML=`<div class="real-scan-intro"><div><h3>小森的美股量價掃描</h3><p>資料擷取 ${E(scanTime(s.capture_end))} · ${E(s.horizon)} · 多空兩者</p></div><span class="real-state">已完成${c.history_waiting?' · '+c.history_waiting+' 隻待資料':''}</span></div><div class="real-scan-stats"><div><b>${Number(c.unique_observations).toLocaleString()}</b><span>去重觀察標的</span></div><div><b>${E(c.history_selected)}</b><span>優先覆核</span></div><div><b>${E(c.history_reviewed)}</b><span>完成小時覆核</span></div><div><b>${E(c.all_three_hourly_conditions_met)} / ${E(c.history_selected)}</b><span>三項全符</span></div></div><p class="real-verdict">${c.all_three_hourly_conditions_met?'已有標的符合三項歷史條件，仍需後續研究。':'本輪優先標的尚未同時確認放量、異常波幅與動能。'} 其餘 ${Number(c.not_reviewed).toLocaleString()} 隻尚未做歷史覆核。</p><div class="real-candidate-grid">${s.candidates.map(x=>`<div class="real-candidate"><strong>${E(x.symbol)}</strong><span>${E(x.daily_background)}</span><small>${x.hourly_status==='WAIT'?'等待資料'+(x.missing_hours?' · 缺 '+E(x.missing_hours)+' 根小時線':''):x.all_three?'三項歷史條件符合':'小時條件尚未全符'}</small></div>`).join('')}</div><div class="real-scan-actions">${report?`<a class="primary" href="${report}" target="_blank" rel="noopener" id="openRealReport">查看完整報告 ↗</a>`:''}${data?`<a class="scan-secondary-link" href="${data}" target="_blank" rel="noopener">查看數據 JSON ↗</a>`:''}<button class="text-button" id="refreshScanBtn">更新已保存結果 ↻</button><span id="scanRefreshStatus" role="status"></span></div><details class="real-source-details"><summary>資料時點與工作方式</summary><p>來源：${E(s.provider)}；${E(s.pages)} 批；${s.coverage_complete?'三通道均讀至末批並通過校驗':'覆蓋不完整，詳見報告'}。分批行情不是同一瞬間的完整市場快照。</p><p>完整小時線截止：${ends.map(x=>E(scanTime(x))).join('、')||'見完整報告'}。${E(s.quote_time_status)}</p><p>這裡讀取已保存的真實結果，每分鐘檢查本機摘要更新。新掃描由聊天或每日 09:00／21:00（倫敦時間）的既有排程執行；辦公室動作與「派發示範任務」仍是示範。</p></details>`;
  document.querySelector('#refreshScanBtn').onclick=refreshSavedScan;
  const entry=document.querySelector('#realTaskEntry');
  entry.innerHTML=`<span class="real-task-mark">真實</span><div><strong>小森 · 美股數天量價異動掃描</strong><small>${E(scanTime(s.capture_end))} · 已完成 · ${E(c.history_selected)} 隻優先覆核${c.history_waiting?'／'+E(c.history_waiting)+' 隻待資料':''}</small></div>${report?`<a href="${report}" target="_blank" rel="noopener">開啟報告 ↗</a>`:''}`;
  entry.hidden=false;
}
let scanRefreshPending=false;
function refreshSavedScan(){
  if(scanRefreshPending)return;scanRefreshPending=true;
  const prior=savedScan(),script=document.createElement('script');
  const status=document.querySelector('#scanRefreshStatus');if(status)status.textContent='讀取中…';
  script.src='scan-data.js?refresh='+Date.now();
  script.onload=()=>{scanRefreshPending=false;if(!savedScan()){window.OFFICE_SCAN=prior;if(status)status.textContent='摘要無效，保留上次結果。';}else{renderSavedScan();const next=document.querySelector('#scanRefreshStatus');if(next)next.textContent='已讀取保存結果';if(typeof renderTeam==='function')renderTeam();}script.remove();};
  script.onerror=()=>{scanRefreshPending=false;if(status)status.textContent='讀取失敗，保留上次結果。';script.remove();};
  document.head.appendChild(script);
}
renderSavedScan();
setInterval(()=>{if(!document.hidden&&!window.OFFICE_UI_ACTIVE)refreshSavedScan();},60000);
