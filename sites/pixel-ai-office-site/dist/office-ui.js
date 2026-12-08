'use strict';
// Unified office UI. Saved reports and backend gates remain separate from demos.
window.OFFICE_UI_ACTIVE=true;
let officeViewSignature='',officeReloadPending=false;
const agentOrder=['scanner','news','sentiment','chart','risk','decision'];
function savedTeam(){
  const s=window.OFFICE_TEAM;
  return s&&s.schema==='office-team-connections-v1'&&s.historical===true&&s.synthetic===false&&s.order_authorized===false&&s.symbol==='NASDAQ:MU'&&s.chart&&s.risk&&s.decision&&s.decision.order_authorized===false&&s.account&&Array.isArray(s.account.missing_fields)&&Number.isFinite(Date.parse(s.analysis_as_of))&&Array.isArray(s.bars)?s:null;
}
function officeConnection(id){
  const scan=typeof savedScan==='function'?savedScan():null,news=typeof savedNews==='function'?savedNews():null,social=typeof savedSentiment==='function'?savedSentiment():null,team=savedTeam();
  const missing={id,label:'待連接',tone:'pending',scope:'尚無可讀來源',time:null,note:'完成研究並同步後，成果會出現在工作台。',href:'',next:'準備研究任務'};
  if(id==='scanner'&&scan)return {id,label:'掃描已保存',tone:'ready',scope:scan.market+' · '+scan.counts.history_selected+' 隻優先覆核',time:scan.capture_end,note:scan.counts.unique_observations.toLocaleString()+' 個觀察標的；'+scan.counts.history_waiting+' 隻等待歷史資料。',href:scan.report_href,next:'查看掃描結果'};
  if(id==='news'&&news)return {id,label:'新聞已核查',tone:'ready',scope:news.counts.stocks+' 隻股票 · '+news.window_hours+' 小時窗口',time:news.as_of,note:'公司公告、媒體報道與待確認事件分開保留。',href:news.report_href,next:'查看新聞研究'};
  if(id==='sentiment'&&social)return {id,label:'覆蓋不足',tone:'partial',scope:social.symbol+' · '+social.sample_count+' 條代表內容',time:social.window_end,note:'情緒比例 UNKNOWN；'+social.strict_window_verified_count+' 條完成嚴格窗口核驗。',href:social.report_href,next:'查看情緒試報'};
  if(id==='chart'&&team)return {id,label:'歷史圖表',tone:'historical',scope:team.symbol+' · 保存的歷史分析',time:team.last_bar_end,note:'圖表模組 '+team.chart.status+'；這份行情不是今日訊號。',href:team.source_href,next:'查看圖表與條件'};
  if(id==='risk'&&team)return {id,label:'等待風險輸入',tone:'pending',scope:'模擬帳戶尚未初始化',time:team.generated_at,note:'模組 '+team.risk.status+'；尚缺候選、權益或同時點帳戶資料。',href:team.source_href,next:'查看風險缺口'};
  if(id==='decision'&&team)return {id,label:'等待交接',tone:'pending',scope:'WAIT · 未批准交易',time:team.generated_at,note:'規則仍為草稿；歷史資料、風險與研究範圍尚未滿足交接。',href:team.source_href,next:'查看最終核對'};
  return missing;
}
function officeHandoff(){
  const scan=typeof savedScan==='function'?savedScan():null,news=typeof savedNews==='function'?savedNews():null,social=typeof savedSentiment==='function'?savedSentiment():null,team=savedTeam();
  const symbols=scan?.candidates.map(x=>x.symbol.split(':').at(-1))??[];
  const newsNames=new Set(news?.events.map(x=>x.ticker)??[]);
  const covered=symbols.filter(x=>newsNames.has(x)).length;
  const sameSocial=!!social&&symbols.includes(social.symbol.split(':').at(-1));
  return {covered,total:symbols.length,sameSocial,blocked:true,items:[
    {label:'掃描 → 新聞',ok:!!symbols.length&&covered===symbols.length,note:symbols.length?`${covered}/${symbols.length} 隻名單相符`:'等待掃描名單'},
    {label:'情緒研究範圍',ok:sameSocial,note:social?(sameSocial?'股票範圍相符':social.symbol+'，與掃描名單不同'):'等待來源'},
    {label:'圖表資料時點',ok:false,note:team?'歷史 MU 資料；需更新同一標的時點':'等待圖表來源'},
    {label:'風險與規則',ok:false,note:team?.account.initialized?'需核對同時點候選與持倉':'帳戶未初始化；規則仍為草稿'}
  ]};
}
function sparkline(bars){
  const values=bars.map(b=>b.close).filter(Number.isFinite);if(values.length<2)return '';
  const lo=Math.min(...values),hi=Math.max(...values),span=hi-lo||1;
  const points=values.map((v,i)=>`${(i/(values.length-1)*700+10).toFixed(1)},${(155-(v-lo)/span*125).toFixed(1)}`).join(' ');
  return `<svg class="history-chart" viewBox="0 0 720 180" role="img" aria-label="MU 保存的最後六十根完整小時收盤走勢，非即時行情"><path d="M10 30H710M10 95H710M10 155H710" stroke="currentColor" opacity=".1" fill="none"/><polyline points="${points}" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><text x="10" y="177">${lo.toFixed(2)}–${hi.toFixed(2)} USD · 歷史範圍</text></svg>`;
}
function renderTeamModules(){
  const team=savedTeam(),E=escapeHTML;
  if(!team){for(const id of ['chart','risk','decision'])$('#'+id+'ModuleBody').innerHTML='<p class="module-empty">尚未取得可讀的本機模組狀態。請準備研究任務或更新保存結果。</p>';return;}
  const labels={rsi_band:'RSI 區間',macd_signal:'MACD 與訊號線',histogram_direction:'柱值變化',dma_signal:'DMA 與參考線',dma_zero:'DMA 零軸',price_trend:'價格與 SMA50',volume:'同時段量比'};
  const checks=Object.entries(team.chart.checks??{}).map(([dir,v])=>`<div class="condition-column"><h4>${dir==='long'?'多方條件':'空方條件'}</h4>${Object.entries(v.current??{}).map(([k,ok])=>`<div class="condition-row"><span>${E(labels[k]??k)}</span><span class="condition-result ${ok?'pass':'fail'}">${ok?'符合':'未符合'}</span></div>`).join('')}</div>`).join('');
  $('#chartModuleBody').innerHTML=`<div class="module-heading"><div><h3>阿圖的 MU 歷史圖表</h3><p>最後完整小時 ${E(scanTime(team.last_bar_end))} · ${E(team.symbol)}</p></div><span class="connection-status historical">歷史資料 · ${E(team.chart.status)}</span></div><div class="module-callout">這是已保存的真實歷史分析。價格與條件屬於上述時點，不可作為今日進場依據。</div>${sparkline(team.bars)}<div class="condition-grid">${checks}</div><div class="module-bottom"><a class="primary" href="${safeReportHref(team.source_href)}" target="_blank" rel="noopener">查看來源分析 JSON ↗</a><button class="secondary" data-ui-request="chart">準備更新圖表任務</button></div>`;
  const missingNames={equity:'已核對權益',day_start_equity:'當日初始權益',day_pnl:'當日盈虧',gross_notional:'總曝險',open_stop_risk:'開倉停損風險',group_stop_risk:'群組停損風險',entries_today:'當日進場次數',valuation_as_of:'帳戶估值時間',session_date:'帳戶交易日'};
  $('#riskModuleBody').innerHTML=`<div class="module-heading"><div><h3>小盾的風險輸入核對</h3><p>狀態讀取 ${E(scanTime(team.generated_at))} · 只讀模式</p></div><span class="connection-status pending">${E(team.risk.status)} · 待資料</span></div><div class="module-callout">尚無可執行候選，帳戶狀態為 ${E(team.account.status)}。提出的模擬資金不會當作已核對帳戶權益。</div><div class="risk-metrics"><div><span>單筆風險草稿上限</span><b>${(team.rules.per_trade_risk_fraction*100).toFixed(0)}%</b><small>規則未啟用</small></div><div><span>成本後最低風險報酬</span><b>${team.rules.minimum_net_reward_risk.toFixed(1)}×</b><small>尚未計算本次交易</small></div><div><span>部位相關性</span><b>待接入</b><small>現有核心未計算多股票相關性</small></div></div><h4>尚待提供或核對</h4><div class="missing-inputs">${team.account.missing_fields.map(k=>`<span>${E(missingNames[k]??k)}</span>`).join('')}</div><p class="module-note">需要同一時點的候選、帳戶、持倉、成本與借券資料後，才可做完整部位檢查。本頁不會初始化帳戶或調整風險門檻。</p><div class="module-bottom"><button class="primary" data-ui-request="risk">準備風險核對任務</button><a href="${safeReportHref(team.source_href)}" target="_blank" rel="noopener">查看來源狀態 ↗</a></div>`;
  const handoff=officeHandoff();
  $('#decisionModuleBody').innerHTML=`<div class="module-heading"><div><h3>老莫的交接檢查</h3><p>先對齊標的、資料時點與風險，再進行綜合核對。</p></div><span class="connection-status pending">WAIT · 未批准</span></div><div class="decision-banner"><span>◷</span><div><strong>研究彙整與交易批准分開</strong><p>主管總覽顯示本批十股研究與缺口；研究交回不等於交易批准。風險輸入與規則啟用條件也尚未滿足。</p></div></div><div class="handoff-checks">${handoff.items.map(x=>`<div><span class="check-mark ${x.ok?'ok':''}">${x.ok?'✓':'·'}</span><div><strong>${E(x.label)}</strong><p>${E(x.note)}</p></div></div>`).join('')}</div><p class="module-note">模組最終狀態 ${E(team.decision.status)}；order_authorized=false。來源有歷史資料、規則未啟用及尚無執行器等限制；本頁不提供批准下單按鈕。</p><div class="module-bottom"><button class="primary" data-ui-request="decision">準備綜合核對任務</button><a href="${safeReportHref(team.source_href)}" target="_blank" rel="noopener">查看原始核對狀態 ↗</a></div>`;
}
function renderOfficeTeam(){
  const info=agents.map(a=>officeConnection(a.id)),team=savedTeam();window.OFFICE_AGENT_CONNECTIONS=Object.fromEntries(info.map(x=>[x.id,x]));
  const signature=JSON.stringify([state.selected,window.OFFICE_SCAN?.synced_at,window.OFFICE_NEWS?.synced_at,window.OFFICE_SENTIMENT?.synced_at,team?.generated_at,window.OFFICE_PIPELINE?.scanner?.updated_at,window.OFFICE_PIPELINE?.chart?.updated_at,window.OFFICE_PIPELINE?.news?.updated_at,window.OFFICE_PIPELINE?.sentiment?.updated_at,window.OFFICE_PIPELINE?.workflow?.updated_at]);
  const demoBusy=state.paused?0:agents.filter((_,i)=>activeTask(i)).length;$('#workingCount').textContent=demoBusy;$('#waitingCount').textContent=6-demoBusy;
  if(signature===officeViewSignature)return;officeViewSignature=signature;
  const focused=document.activeElement;const restoreFocus=focused?.closest?.('#teamList')?'roster':focused?.closest?.('#workbenchAgentTabs')?'tabs':null;
  const E=escapeHTML,a=agents[state.selected],c=info[state.selected];
  $('#teamList').innerHTML=agents.map((p,i)=>`<button class="team-member ${state.selected===i?'selected':''}" data-agent="${i}" aria-pressed="${state.selected===i}"><img class="portrait" src="${portraits[i]}" alt=""><div class="member-text"><div class="member-name">${p.name}<span>0${i+1}</span></div><div class="member-job">${p.role}</div><span class="connection-status ${info[i].tone}">${E(info[i].label)}</span></div></button>`).join('');
  $('#agentDetail').innerHTML=`<div class="inspector-heading"><img src="${portraits[state.selected]}" class="inspector-portrait" alt=""><div><span class="small-label">${E(a.en)} / 0${state.selected+1}</span><h2>${E(a.name)}</h2><p>${E(a.role)}</p></div><span class="connection-status ${c.tone}">${E(c.label)}</span></div><div class="inspector-summary"><span>目前工作</span><strong>${E(c.scope)}</strong><p>${E(c.note)}</p></div><div class="inspector-data"><span>資料／狀態時點</span><time>${E(scanTime(c.time))}</time></div><div class="inspector-actions"><button class="primary full" data-ui-open="${a.id}">${E(c.next)} ↗</button><button class="secondary full" data-ui-request="${a.id}">準備新的研究任務 ＋</button></div><details class="inspector-duties"><summary>我的職責與交付</summary><ul class="duty-list">${a.duties.map(x=>`<li>${E(x)}</li>`).join('')}</ul><p>${E(a.output)}</p><p>${E(a.dependency)}</p></details><p class="inspector-footer">任務由聊天或已設定的排程執行；本頁讀取保存結果與模組狀態。</p>`;
  $('#workbenchAgentTabs').innerHTML=agents.map((p,i)=>`<button role="tab" id="agentTab-${p.id}" aria-selected="${state.selected===i}" aria-controls="panel-${p.id}" tabindex="${state.selected===i?0:-1}" data-ui-agent="${i}" class="${state.selected===i?'selected':''}">${p.name}<span class="tab-dot ${info[i].tone}"></span></button>`).join('');
  const rail = $('#employeeRail');
  if (!rail.children.length) {
    rail.innerHTML = agents.map((employee, index) => `<button type="button" class="employee-link" data-ui-open="${employee.id}" aria-controls="panel-${employee.id}" aria-label="${E(employee.name + '的工作台')}" title="${E(employee.name + ' · ' + employee.role)}"><img src="${portraits[index]}" alt=""><span>${E(employee.name)}</span></button>`).join('');
  }
  Array.from(rail.children).forEach((button, index) => {
    if (index === state.selected) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  });
  document.querySelectorAll('[data-workspace-panel]').forEach(p=>{p.hidden=p.dataset.workspacePanel!==a.id;});
  $('#workbenchSubtitle').textContent=a.name+' · '+c.scope;
  const recent=info.slice(0,3).filter(x=>x.tone!=='pending').length;
  $('#recentReportCount').textContent=String(recent).padStart(2,'0');$('#historyReportCount').textContent=team?'01':'00';
  $('#pendingRoleCount').textContent=String(info.filter(x=>x.tone==='pending').length).padStart(2,'0');
  $('#handoffLane').innerHTML=agents.map((p,i)=>`<button data-ui-agent="${i}" class="handoff-node ${state.selected===i?'selected':''}"><span>0${i+1}</span><strong>${p.name}</strong><small>${E(info[i].label)}</small></button>`).join('');
  renderTeamModules();
  const h=officeHandoff();$('#handoffCaption').textContent=`新聞與掃描名單 ${h.covered}/${h.total} 隻相符；情緒與歷史圖表的範圍、時點仍須對齊，風險與最終決策保留等待。`;
  if(restoreFocus==='roster')document.querySelector('#teamList [data-agent="'+state.selected+'"]').focus({preventScroll:true});
  if(restoreFocus==='tabs')$('#agentTab-'+a.id).focus({preventScroll:true});
}
function selectOfficeAgent(index,scroll=false){
  if(!Number.isInteger(index)||index<0||index>=agents.length)return;
  state.selected=index;persist();renderTeam();
  if(scroll){
    $('#agentTab-'+agents[index].id).focus({preventScroll:true});
    $('#workbenchSection').scrollIntoView({behavior:reduced?'instant':'smooth',block:'start'});
  }
}
function requestPrompt(id,goal){
  const a=agents.find(x=>x.id===id);if(!a)return '';
  const c=officeConnection(id);
  return `請交給「${a.name} · ${a.role}」執行一次真實研究任務。\n\n任務目標：${goal.trim()}\n目前工作範圍：${c.scope}\n現有資料時點：${scanTime(c.time)}\n\n請先核對可用資料來源與標的範圍，將資料時間、事實、推論及缺口分開列示。完成後保存可開啟的報告並同步像素辦公室。資料不足時明確等待，不用示範計時器代替真實工作。保留既有交易規則與權限，不批准交易或下單。`;
}
function openResearchRequest(id){
  const a=agents.find(x=>x.id===id);if(!a)return;
  $('#researchAgent').value=id;$('#researchGoal').value=a.task;
  $('#researchPrompt').value=requestPrompt(id,a.task);$('#researchCopyStatus').textContent='準備完成後，複製到此聊天提交。';
  $('#researchDialog').showModal();$('#researchGoal').focus();
}
function storedRequests(){try{const r=JSON.parse(localStorage.getItem('office-research-requests-v1'));return Array.isArray(r)?r.filter(x=>x&&agentOrder.includes(x.agentId)&&typeof x.goal==='string'&&typeof x.created==='string'&&Number.isFinite(Date.parse(x.created))).slice(-12):[];}catch{return [];}}
function renderResearchQueue(){
  const rows=storedRequests();$('#researchQueue').innerHTML=rows.length?rows.slice().reverse().map(r=>`<div class="research-request-row"><span class="request-dot"></span><div><strong>${escapeHTML(agents.find(x=>x.id===r.agentId).name)} · ${escapeHTML(r.goal)}</strong><small>${escapeHTML(scanTime(r.created))} · 已準備，待貼到聊天執行</small></div><button class="text-button" data-ui-request="${r.agentId}">再準備 ↗</button></div>`).join(''):'<div class="request-empty"><span>✧</span><div><strong>下一個好任務，交給對的夥伴。</strong><p>先選員工，再準備研究目標；送到聊天後才會開始真實執行。</p></div><button class="secondary" data-ui-request="scanner">準備第一個任務 ＋</button></div>';
}
async function reloadOfficeResults(){
  if(officeReloadPending)return;officeReloadPending=true;$('#officeRefreshBtn').disabled=true;$('#officeRefreshStatus').textContent='正在讀取本機保存結果…';
  const defs=[['news-handoff-data.js','NEWS_HANDOFF',()=>window.NEWS_HANDOFF===null||Array.isArray(window.NEWS_HANDOFF?.symbols)],['active-stocks-data.js','ACTIVE_STOCKS',()=>Array.isArray(window.ACTIVE_STOCKS?.rows)],['scan-data.js','OFFICE_SCAN',validOfficeScan],['news-data.js','OFFICE_NEWS',validOfficeNews],['sentiment-data.js','OFFICE_SENTIMENT',validOfficeSentiment],['team-data.js','OFFICE_TEAM',()=>!!savedTeam()]];
  if(typeof validOfficePipeline==='function')defs.push(['office-pipeline-data.js','OFFICE_PIPELINE',validOfficePipeline]);
  const results=await Promise.allSettled(defs.map(([file,key,valid])=>new Promise((resolve,reject)=>{
    const previous=window[key],script=document.createElement('script');script.src=file+'?office='+Date.now();
    script.onload=()=>{if(!valid(window[key])){window[key]=previous;script.remove();reject(new Error(file));return;}script.remove();resolve();};
    script.onerror=()=>{window[key]=previous;script.remove();reject(new Error(file));};document.head.appendChild(script);
  })));
  renderNewsHandoff();renderActiveStocks();renderSavedScan();renderSavedNews();renderSavedSentiment();officeViewSignature='';renderTeam();
  if(typeof applyPipeline==='function')applyPipeline();
  const failed=results.filter(x=>x.status==='rejected').length;$('#officeRefreshStatus').textContent=failed?`${failed} 份資料讀取失敗，保留上次結果。`:'已讀取保存結果 · 未啟動新研究';$('#officeRefreshBtn').disabled=false;officeReloadPending=false;
}
function officeNavigate(view){
  document.body.classList.remove('board-focus');document.querySelectorAll('.nav').forEach(x=>x.classList.remove('active'));
  const ids={office:'officeNav',reports:'reportsNav',tasks:'tasksNav',log:'logNav'};$('#'+ids[view])?.classList.add('active');
  const target={office:'officeTop',reports:'workbenchSection',tasks:'researchQueueSection',log:'handoffSection'}[view];$('#'+target).scrollIntoView({behavior:reduced?'instant':'smooth',block:'start'});
}
document.addEventListener('click',event=>{
  const agent=event.target.closest('[data-ui-agent]'),request=event.target.closest('[data-ui-request]'),open=event.target.closest('[data-ui-open]');
  if(agent)selectOfficeAgent(Number(agent.dataset.uiAgent));
  if(request)openResearchRequest(request.dataset.uiRequest);
  if(open)selectOfficeAgent(agentOrder.indexOf(open.dataset.uiOpen),true);
});
$('#workbenchAgentTabs').addEventListener('keydown',event=>{
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();
  const next=event.key==='Home'?0:event.key==='End'?5:(state.selected+(event.key==='ArrowRight'?1:5))%6;
  selectOfficeAgent(next);$('#agentTab-'+agents[next].id).focus();
});
$('#researchGoal').oninput=()=>{$('#researchPrompt').value=requestPrompt($('#researchAgent').value,$('#researchGoal').value);};
$('#researchAgent').onchange=()=>{const a=agents.find(x=>x.id===$('#researchAgent').value);$('#researchGoal').value=a.task;$('#researchPrompt').value=requestPrompt(a.id,a.task);};
$('#researchClose').onclick=()=>$('#researchDialog').close();
$('#researchSave').onclick=()=>{
  const goal=$('#researchGoal').value.trim();if(!goal){$('#researchCopyStatus').textContent='請先填寫任務目標。';return;}
  const requests=storedRequests();requests.push({agentId:$('#researchAgent').value,goal:goal.slice(0,400),created:new Date().toISOString()});
  try{localStorage.setItem('office-research-requests-v1',JSON.stringify(requests.slice(-12)));renderResearchQueue();$('#researchCopyStatus').textContent='已存為待送出任務，尚未執行。';}catch{$('#researchCopyStatus').textContent='瀏覽器無法保存，請直接複製任務內容。';}
};
$('#researchCopy').onclick=async()=>{
  if(!$('#researchGoal').value.trim()){$('#researchCopyStatus').textContent='請先填寫任務目標。';$('#researchGoal').focus();return;}
  $('#researchPrompt').value=requestPrompt($('#researchAgent').value,$('#researchGoal').value);
  try{await navigator.clipboard.writeText($('#researchPrompt').value);$('#researchCopyStatus').textContent='已複製。請貼到此聊天提交，才會開始真實研究。';}catch{$('#researchPrompt').focus();$('#researchPrompt').select();$('#researchCopyStatus').textContent='請按 Ctrl+C 複製選取內容，再貼到此聊天。';}
};
$('#researchAgent').innerHTML=agents.map(a=>`<option value="${a.id}">${a.name} · ${a.role}</option>`).join('');
$('#officeRefreshBtn').onclick=reloadOfficeResults;
$('#officeNav').onclick=()=>officeNavigate('office');
$('#showAllBtn').onclick=()=>$('#demoSection').scrollIntoView({behavior:'smooth'});
try{if(localStorage.getItem('office-layout-v2')!=='ready'){state.paused=true;persist();localStorage.setItem('office-layout-v2','ready');}}catch{}
renderTeam();render();renderResearchQueue();
setInterval(()=>{if(!document.hidden)reloadOfficeResults();},60000);
