'use strict';
// Per-stock data freshness and role status. Labels come only from the saved
// data_status block (scanner/data_freshness.py); nothing here is inferred or approves trades.
const DATA_FRESHNESS={CURRENT:['當批資料','ready'],STALE:['過期資料','partial'],HISTORICAL:['歷史樣本','historical'],NO_DATA:['尚無資料','pending'],UNKNOWN:['無法判定新舊','pending']};
const DATA_RUN={NOT_STARTED:'未開始',IN_PROGRESS:'進行中',DONE:'完成',FAILED:'失敗',WAITING_DATA:'等待資料'};
const DATA_ROLES={scanner:'小森・行情',chart:'阿圖・圖表',news:'阿聞・新聞',sentiment:'米米・社群',risk:'小盾・風險',decision:'最終決策員'};
const dsEscape=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const dsTime=v=>{const t=v?new Date(v):null;return t&&Number.isFinite(t.getTime())?t.toLocaleString('en-GB',{timeZone:'Europe/London',dateStyle:'short',timeStyle:'short'})+'（倫敦）':'未提供';};
function savedDataStatus(pipeline=window.OFFICE_PIPELINE){
  const p=pipeline,d=p?.data_status;
  return d?.schema==='data-status-v1'&&d.order_authorized===false&&!!p.scanner&&d.source_scan_id===p.scanner.scan_id&&d.research_scope_sha256===p.scanner.research_scope_sha256&&d.symbols&&typeof d.symbols==='object'?d:null;
}
function dataBadge(freshness,status,extra=''){
  const [label,tone]=DATA_FRESHNESS[freshness]??DATA_FRESHNESS.UNKNOWN,run=DATA_RUN[status];
  const failed=status==='FAILED'?' failed':'';
  return `<span class="connection-status data-badge ${tone}${failed}">${dsEscape(label)}${run?' · '+dsEscape(run):''}${extra?' · '+dsEscape(extra):''}</span>`;
}
function dataRunBadge(status){
  const tone={DONE:'ready',WAITING_DATA:'partial',FAILED:'partial failed'}[status]??'pending';
  return `<span class="connection-status data-badge ${tone}">${dsEscape(DATA_RUN[status]??'未知')}</span>`;
}
function stockStatusHTML(symbol,d=savedDataStatus()){
  const s=d?.symbols?.[symbol];
  if(!s)return `<div class="data-status-strip">${dataBadge('UNKNOWN','')}<small>尚未取得這隻股票的資料新舊判定。</small></div>`;
  const chips=Object.keys(DATA_ROLES).map(role=>{const e=s.roles?.[role];return e?`<span class="data-chip"><b>${dsEscape(DATA_ROLES[role])}</b>${dataBadge(e.freshness,e.status)}</span>`:'';}).join('');
  const rows=Object.keys(DATA_ROLES).map(role=>{const e=s.roles?.[role];if(!e)return '';return `<li><b>${dsEscape(DATA_ROLES[role])}</b>：${dsEscape((DATA_FRESHNESS[e.freshness]??DATA_FRESHNESS.UNKNOWN)[0])}、${dsEscape(DATA_RUN[e.status]??'未知')}。${dsEscape(e.reason)}<br><small>來源時間 ${dsEscape(dsTime(e.source_time))} · 批次 ${dsEscape(e.batch_id??'未綁定')}</small></li>`;}).join('');
  return `<div class="data-status-strip" data-symbol="${dsEscape(symbol)}">${chips}<details class="data-status-details"><summary>資料新舊與判定依據</summary><ul>${rows}</ul></details></div>`;
}
function dataStatusLegendHTML(d=savedDataStatus()){
  if(!d)return '<div class="data-status-legend"><strong>資料新舊</strong><p>這份保存結果沒有資料新舊判定，無法標示當批或過期；請重新同步辦公室資料。</p></div>';
  const roles=Object.keys(DATA_ROLES).map(role=>{const r=d.roles?.[role];if(!r)return '';const counts=Object.entries(r.freshness_counts??{}).map(([k,n])=>(DATA_FRESHNESS[k]??DATA_FRESHNESS.UNKNOWN)[0]+' '+n).join('、');return `<span class="data-chip"><b>${dsEscape(DATA_ROLES[role])}</b>${dataRunBadge(r.status)}<small>${dsEscape(counts)}</small></span>`;}).join('');
  const fail=Object.entries(d.roles??{}).filter(([,r])=>r?.last_failure).map(([role,r])=>`<li>${dsEscape(DATA_ROLES[role])}最近一次執行失敗（${dsEscape(dsTime(r.last_failure.at))}）：${dsEscape(r.last_failure.error)}。已完成的結果保留。</li>`).join('');
  const superseded=d.superseded_by?`<p class="data-status-warning">已保存較新一輪掃描（${dsEscape(dsTime(d.superseded_by.captured_at))}）；本批完成後才換名單，所以本批行情標為過期。</p>`:'';
  return `<div class="data-status-legend"><div><strong>資料新舊 · 批次 ${dsEscape(d.batch_id)}</strong><small>判定時間 ${dsEscape(dsTime(d.evaluated_at))}</small></div>${superseded}<div class="data-status-roles">${roles}</div>${fail?`<ul class="data-status-warning">${fail}</ul>`:''}<details><summary>標示說明及判定基準</summary><ul><li><b>當批資料</b>：綁定目前批次 ${dsEscape(d.batch_id)}（掃描 ${dsEscape(d.source_scan_id)}），行情或小時線為判定時最新。</li><li><b>過期資料</b>：屬目前批次，但已有較新收市交易日、完整小時線或較新掃描。</li><li><b>歷史樣本</b>：不屬目前批次，例如上一輪研究、舊示範或固定測試樣本，只作參考。</li><li><b>無法判定新舊</b>：交易日曆未涵蓋判定時間等情況，不作猜測。</li><li>執行狀態：未開始、進行中、完成、失敗、等待資料（已交回但來源不足或指標未能計算）。</li></ul><p>最近收市交易日 ${dsEscape(d.expected_quote_date??'無法判定')}；應有最後完整小時 ${dsEscape(dsTime(d.expected_bar_end))}。判定在同步時進行，頁面停留越久，越應以判定時間為準。這些標示不改變研究結論，也不代表交易批准。</p></details></div>`;
}
function applyDataStatus(root=document){
  const d=savedDataStatus(),host=root.querySelector('#researchCycleSummary')??root.querySelector('#standaloneResearch');
  if(!host)return;
  host.querySelector('.data-status-legend')?.remove();
  const heading=host.querySelector('.module-heading');
  if(heading)heading.insertAdjacentHTML('afterend',dataStatusLegendHTML(d));else host.insertAdjacentHTML('afterbegin',dataStatusLegendHTML(d));
  const symbols=Object.keys(d?.symbols??{});
  const current=host.querySelector('.readout-main')??host;
  current.querySelectorAll('article.readout-card').forEach(card=>{
    card.querySelector('.data-status-strip')?.remove();
    const short=(card.id||'').replace(/^research-/,''),symbol=symbols.find(s=>s.split(':').pop()===short);
    const header=card.querySelector('header');
    (header??card).insertAdjacentHTML(header?'beforeend':'afterbegin',stockStatusHTML(symbol??short,d));
  });
  host.querySelectorAll(':scope > details > summary').forEach(summary=>{
    if(!/^上一輪/.test(summary.textContent)||summary.querySelector('.data-badge'))return;
    summary.insertAdjacentHTML('beforeend',' '+dataBadge('HISTORICAL','','不屬本批'));
  });
}
function activeStockFreshness(symbol){
  const p=window.OFFICE_PIPELINE,d=savedDataStatus(),a=window.ACTIVE_STOCKS;
  if(d&&a?.as_of===p.scanner.captured_at){const e=d.active50?.[symbol];return e?{label:(DATA_FRESHNESS[e.freshness]??DATA_FRESHNESS.UNKNOWN)[0],reason:e.reason}:{label:'無法判定新舊',reason:'這隻股票沒有判定紀錄。'};}
  return {label:'歷史樣本',reason:'這份排行未綁定目前研究批次，只作歷史參考。'};
}
if(typeof renderActiveStocks==='function'){
  const previousActiveStocks=renderActiveStocks;
  renderActiveStocks=function(limit){
    previousActiveStocks(limit);
    const panel=document.querySelector('#activeStocks');if(!panel)return;
    const head=panel.querySelector('thead tr');
    if(head&&!head.querySelector('[data-freshness-col]'))head.insertAdjacentHTML('beforeend','<th scope="col" data-freshness-col>資料新舊</th>');
    panel.querySelectorAll('tbody tr').forEach(row=>{const symbol=row.cells[1]?.textContent,f=activeStockFreshness(symbol);const cell=row.insertCell();cell.textContent=f.label;cell.title=f.reason;});
  };
  const pressed=document.querySelector('[data-active-limit][aria-pressed="true"]');
  renderActiveStocks(pressed?Number(pressed.dataset.activeLimit):30);
}
if(typeof renderResearchCycle==='function'){
  const previousResearchCycle=renderResearchCycle;
  renderResearchCycle=function(){previousResearchCycle();applyDataStatus();};
}
if(typeof renderTeamModules==='function'){
  const previousModules=renderTeamModules;
  renderTeamModules=function(){
    previousModules();const d=savedDataStatus();
    for(const role of ['risk','decision']){
      const host=document.querySelector('#'+role+'ModuleBody');if(!host)continue;
      const r=d?.roles?.[role],note=r?`本批 ${d.batch_id}：${DATA_RUN[r.status]??'未知'}。${r.status==='NOT_STARTED'?'尚未接入本批流程；':''}下方如有 MU 內容屬歷史樣本，不是本批結果。`:'未取得本批判定；下方如有 MU 內容屬歷史樣本。';
      host.insertAdjacentHTML('afterbegin',`<div class="data-status-strip"><b>${dsEscape(DATA_ROLES[role])}</b>${r?dataRunBadge(r.status):dataBadge('UNKNOWN','')}<small>${dsEscape(note)}</small></div>`);
    }
  };
}
if(document.querySelector('#researchCycleSummary')||document.querySelector('#standaloneResearch'))applyDataStatus();
if(typeof renderTeamModules==='function'&&document.querySelector('#riskModuleBody'))renderTeamModules();
