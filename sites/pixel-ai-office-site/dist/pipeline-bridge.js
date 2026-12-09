'use strict';
function validOfficePipeline(p){return !!p&&p.schema==='office-pipeline-v1'&&p.order_authorized===false&&p.scanner?.stage==='scanner'&&p.scanner.order_authorized===false&&p.scanner.active50?.length===50&&p.scanner.handoff_version==='turnover-top10-v1'&&p.scanner.chart_queue?.length===10&&JSON.stringify(p.scanner.news_symbols)===JSON.stringify(p.scanner.chart_queue.map(r=>r.symbol))&&Array.isArray(p.scanner.anomalies)&&Array.isArray(p.scanner.chart_queue)&&(!p.chart||(p.chart.stage==='chart'&&p.chart.order_authorized===false));}
function savedPipeline(){return validOfficePipeline(window.OFFICE_PIPELINE)?window.OFFICE_PIPELINE:null;}
function pipelineChart(){const p=savedPipeline();return p?.chart?.source_scan_id===p?.scanner.scan_id&&p?.chart?.policy_sha256===p?.scanner.policy_sha256&&p?.chart?.research_scope_sha256===p?.scanner.research_scope_sha256?p.chart:null;}
let pipelineAnomalyLimit=30,pipelineSelectedChart='';
function pipelineReview(symbol){if(!savedPipeline()?.scanner.chart_queue.some(r=>r.symbol===symbol))return {status:'NOT_ASSIGNED'};return pipelineChart()?.records?.[symbol]?.review??{status:'PENDING'};}
function pipelineReviewText(symbol){const r=pipelineReview(symbol);return r.status==='REVIEWED'?'已覆核':r.status==='WAIT'?'等待資料':r.status==='NOT_ASSIGNED'?'未指派（前 10 以外）':'未覆核';}
function pipelineNumber(v,d=2){return Number.isFinite(v)?v.toLocaleString('en-US',{maximumFractionDigits:d}):'未知';}
function renderPipelineScan(){
  const p=savedPipeline();if(!p)return;const s=p.scanner,c=pipelineChart(),E=escapeHTML;
  document.querySelector('#realScanBody').innerHTML=`<div class="real-scan-intro"><div><h3>量價異動榜</h3><p>獨立從 ${s.counts.eligible_common.toLocaleString()} 隻有效普通股初篩 · 行情交易日 ${E(s.quote_dates.join('、'))}</p></div><span class="real-state">觀察用途</span></div><div class="real-scan-stats"><div><b>${s.anomalies.length.toLocaleString()}</b><span>量價異動候選</span></div><div><b>${s.counts.outside_top50_anomalies.toLocaleString()}</b><span>成交額前 50 以外候選</span></div><div><b>${s.chart_queue.length}</b><span>已交阿圖排隊</span></div><div><b>${c?.counts.reviewed??0}</b><span>完成小時覆核</span></div></div><p class="real-verdict">日量比 ≥1.5 或日漲跌達 ±3% 先入觀察榜。阿圖按既有每輪最多 6 隻分批覆核，其他候選保留未覆核。日量比是 10 日均量代理；完整動能須等待已完成小時線。</p><div class="pipeline-controls"><span>顯示候選</span><button data-anomaly-limit="30" aria-pressed="${pipelineAnomalyLimit===30}">前 30</button><button data-anomaly-limit="100" aria-pressed="${pipelineAnomalyLimit===100}">前 100</button><a href="pipeline-report.html" target="_blank" rel="noopener">完整雙榜與交接</a></div><div class="pipeline-table-wrap"><table class="pipeline-table"><thead><tr><th>股票</th><th>日漲跌</th><th>日量比代理</th><th>估算成交額 USD</th><th>阿圖進度</th></tr></thead><tbody>${s.anomalies.slice(0,pipelineAnomalyLimit).map(r=>`<tr><td>${E(r.symbol)}</td><td>${pipelineNumber(r.change)}%</td><td>${pipelineNumber(r.daily_relative_volume_proxy)}×</td><td>${pipelineNumber(r.value,0)}</td><td>${pipelineReviewText(r.symbol)}</td></tr>`).join('')}</tbody></table></div><details class="real-source-details"><summary>覆蓋、時點與自動更新</summary><p>${s.coverage.raw_pages} 批、${s.counts.raw_quotes.toLocaleString()} 筆來源紀錄；有效普通股 ${s.counts.eligible_common.toLocaleString()} 隻。名錄中 ${s.coverage.directory_missing_count} 隻未出現在這輪來源，另有過期或缺欄位紀錄被排除；並非每隻上市股票均有有效資料。</p><p>來源 ${E(s.provider)}；擷取 ${E(scanTime(s.captured_at))}。分批行情非同一瞬間快照，成交額是價格乘股數估算。每天倫敦 13:30 由主管先派小森掃描，再同時派三位研究員；美股休市略過。需本機排程可執行；頁面每分鐘讀取已保存成果，不會下單。</p></details>`;
  document.querySelector('#pipelineSummary').innerHTML=`<div><strong>小森 → 固定 10 股 → 三位研究員</strong><p>小森擷取 ${E(scanTime(s.captured_at))} · 阿圖更新 ${E(scanTime(c?.updated_at))}</p></div><div class="pipeline-progress"><span>成交額榜 <b>50 隻</b></span><span>交接 <b>${s.chart_queue.length} 隻</b></span><span>已覆核 <b>${c?.counts.reviewed??0}</b></span><span>待資料 <b>${c?.counts.waiting??0}</b></span><span>未覆核 <b>${c?.counts.pending??s.chart_queue.length}</b></span></div>`;
}
function renderPipelineChart(){
  const p=savedPipeline();if(!p)return;const s=p.scanner,c=pipelineChart(),E=escapeHTML;
  if(!s.chart_queue.some(r=>r.symbol===pipelineSelectedChart))pipelineSelectedChart=s.chart_queue[0]?.symbol??'';
  const record=c?.records?.[pipelineSelectedChart],review=record?.review,m=record?.metrics;
  const gaps=review?.quality?.missing_expected_starts??record?.quality?.missing_expected_starts??[];
  const reason=gaps.length?'來源缺少 '+gaps.length+' 根完整小時線：'+gaps.join('、'):review?.status==='WAIT'?'來源尚未通過完整性或時點核對。':record?'完整小時線已核對；條件屬於歷史觀察。':'尚未輪到這隻股票，保留未覆核。';
  const momentum=review?.momentum_conditions_met;
  document.querySelector('#chartModuleBody').innerHTML=`<div class="module-heading"><div><h3>阿圖 · 候選股票覆核</h3><p>成交額榜前 10 · 與阿聞共用同批名單 · 每請求最多 6 隻，自動接續本批</p></div><span class="connection-status ${review?.status==='REVIEWED'?'ready':'pending'}">${pipelineReviewText(pipelineSelectedChart)}</span></div><label class="pipeline-select-label" for="pipelineChartSelect">查看候選股票</label><select id="pipelineChartSelect">${s.chart_queue.map(r=>`<option value="${E(r.symbol)}" ${r.symbol===pipelineSelectedChart?'selected':''}>${E(r.symbol)} · ${pipelineReviewText(r.symbol)}</option>`).join('')}</select><div class="module-callout">${E(reason)}<br>預期完整小時截止 ${E(scanTime(c?.expected_bar_end))}；實際資料截止 ${E(scanTime(record?.quality?.latest_complete_bar_end))}。</div>${record?.bars?.length?sparkline(record.bars).replace('MU 保存的最後六十根完整小時收盤走勢，非即時行情',E(pipelineSelectedChart)+' 已保存小時收盤走勢，缺口見上方'):''}<div class="risk-metrics"><div><span>RSI14</span><b>${pipelineNumber(m?.rsi)}</b></div><div><span>MACD / 訊號線</span><b>${pipelineNumber(m?.macd)} / ${pipelineNumber(m?.macd_signal)}</b></div><div><span>DMA / 參考線</span><b>${pipelineNumber(m?.dma)} / ${pipelineNumber(m?.dma_signal)}</b></div></div><p class="module-note">同時段量比 ${pipelineNumber(m?.relative_volume)}×；波幅倍數 ${pipelineNumber(review?.hourly_range_ratio)}×；動能 ${momentum?(momentum.long?'偏多條件符合':momentum.short?'偏空條件符合':'未確認'):'等待完整資料'}。缺線時指標保持未知；沒有把 MU 交易規則套用到其他股票，沒有批准交易。</p><div class="module-bottom"><a class="primary" href="atu-chart-report.html" target="_blank" rel="noopener">查看完整圖表分析</a></div>`;
  document.querySelector('#pipelineChartSelect').onchange=e=>{pipelineSelectedChart=e.target.value;renderPipelineChart();};
  if(typeof renderChartAnalysis==='function'){
    const host=document.createElement('section');host.id='chartAnalysisBody';host.className='chart-analysis-body';
    document.querySelector('#chartModuleBody .module-callout').insertAdjacentElement('afterend',host);
    if(record?.analysis_draft?.status==='AVAILABLE')document.querySelector('#chartModuleBody .history-chart')?.remove();
    renderChartAnalysis(host,record,pipelineSelectedChart);
  }
}
function pipelineNews(){const p=savedPipeline(),n=p?.news;return n?.stage==='news'&&n.order_authorized===false&&n.source_scan_id===p.scanner.scan_id&&n.research_scope_sha256===p.scanner.research_scope_sha256&&JSON.stringify(n.symbols)===JSON.stringify(p.scanner.news_symbols)?n:null;}

// 阿聞逐股：發生甚麼、為何影響、可能方向（推論）、何時追蹤、時間與來源；缺資料時寫明缺甚麼及影響。只作參考，不批准或阻止交易。
function newsSafeLinks(sources){return (sources||[]).filter(s=>{try{const u=new URL(s.url);return u.protocol==='https:'&&!u.username&&!u.password;}catch{return false;}}).slice(0,5);}
function newsTime(v){if(!v)return '未提供';if(/^\d{4}-\d{2}-\d{2}$/.test(v))return v+'（只知日期）';const d=new Date(v);return Number.isNaN(d.getTime())?String(v):d.toLocaleString('en-GB',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',timeZoneName:'short'});}
function newsAnalysisHTML(n){const E=v=>escapeHTML(v??'');if(!n)return '<p>本批新聞研究未交回：未有公司公告、SEC 文件或財報事件的核查結果，不能排除重大風險。</p>';
  const state={PENDING:'未交回',GAP:'已交回 · 有具體缺口',CHECKED:'已交回 · 有來源'}[n.status]||'未交回';
  const gap=n.gap?`<p class="news-gap"><b>缺甚麼</b> ${E(n.gap.missing)}<br><b>影響哪個結論</b> ${E(n.gap.affects)}${(n.gap.attempted||[]).length?`<br><small>已嘗試：${n.gap.attempted.map(E).join('、')}</small>`:''}</p>`:'';
  const links=newsSafeLinks(n.sources).map(s=>`<li><a href="${E(s.url)}" target="_blank" rel="noopener noreferrer">${E(s.name||'原文')}</a>${s.kind_label?` <small>${E(s.kind_label)}${s.access_label?' · '+E(s.access_label):''}</small>`:''}${s.published_at?` <small>發布 ${E(newsTime(s.published_at))}</small>`:''}</li>`).join('');
  if(n.status==='PENDING')return `<p><strong>${E(n.headline)}</strong> <small>${state}</small></p><p>${E(n.fact)}</p>`;
  return `<p><strong>${E(n.headline)}</strong> <small>${state}</small></p>
<p><b>發生甚麼</b> ${E(n.fact)}</p>
<p class="readout-inference"><b>為何影響公司</b> ${E(n.interpretation)}</p>
<p><b>可能影響方向</b> ${E(n.direction_label||'未判斷方向（推論）')}${n.direction_basis?` <small>${E(n.direction_basis)}</small>`:''}</p>
<p><b>何時值得追蹤</b> ${E(n.next_watch)}${n.watch_from?` <small>（${E(newsTime(n.watch_from))}）</small>`:''}</p>${gap}
<details><summary>時間及來源</summary><p><small>事件 ${E(newsTime(n.event_date))}${n.event_note&&n.event_note!==n.event_date?'（'+E(n.event_note)+'）':''}｜發布 ${E(newsTime(n.published_at))}｜取得 ${E(newsTime(n.retrieved_at||n.checked_at))}｜顯示為倫敦時間</small></p>${links?`<ul>${links}</ul>`:'<p><small>本股未附來源連結。</small></p>'}<p><small>${E(n.authority||'只作參考及風險提示，不批准或阻止交易')}</small></p></details>`;}
function batchNewsView(symbol){const p=savedPipeline(),w=p?.workflow;if(!w||w.source_scan_id!==p.scanner?.scan_id||w.research_scope_sha256!==p.scanner?.research_scope_sha256)return null;return w.manager?.rows?.find(r=>r.symbol===symbol)?.research?.news||null;}
function renderPipelineNews(){
  const p=savedPipeline();if(!p)return;const s=p.scanner,n=pipelineNews(),E=escapeHTML,records=Object.values(n?.records??{}),done=records.filter(r=>r.status==='CHECKED').length,gaps=records.filter(r=>r.status==='GAP').length;
  const body=`<div class="real-scan-intro"><div><h3>阿聞 · 成交額前 10 新聞分析</h3><p>與阿圖、米米同一批名單 · 行情交易日 ${E(s.quote_dates.join('、'))} · 交接 ${E(scanTime(s.captured_at))}</p></div><span class="real-state">${done}/10 有來源分析${gaps?' · '+gaps+' 隻具體缺口':''}</span></div><p class="real-verdict">每隻股票寫明發生甚麼、為何影響公司、可能方向（推論）及何時值得追蹤。新聞只作參考及風險提示，不批准或阻止交易；未交回或有缺口不代表沒有風險。</p><div class="pipeline-table-wrap"><table class="pipeline-table news-analysis-table"><thead><tr><th>排名</th><th>股票</th><th>新聞分析</th></tr></thead><tbody>${s.news_symbols.map((symbol,i)=>{const r=n?.records?.[symbol];const view=batchNewsView(symbol)||(r?{status:r.status,headline:r.analysis?.headline||(r.status==='PENDING'?'本批新聞研究未交回':'已交回'),fact:r.analysis?.what_happened||r.analysis?.event_summary||r.risk_note,interpretation:r.analysis?.why_it_matters||r.analysis?.interpretation||'未有可回查的公司影響分析。',next_watch:r.analysis?.next_watch||'',gap:r.gap,sources:r.analysis?.sources||r.sources,checked_at:r.checked_at}:null);return `<tr><td>${i+1}</td><td><strong>${E(symbol)}</strong></td><td>${newsAnalysisHTML(view)}</td></tr>`;}).join('')}</tbody></table></div>${n?.report_text?`<details><summary>本批已保存的新聞報告（原文）</summary><pre class="news-report-text">${E(n.report_text)}</pre></details>`:''}<p class="module-note">來源優先次序：SEC 文件、公司投資者關係、監管公告，其次可靠新聞；TradingView 新聞只作補充索引。</p>`;
  document.querySelector('#realNewsBody').innerHTML=body;
  document.querySelector('#newsHandoffBox').textContent='小森 → 阿圖／阿聞 · 同批成交額前 10 · '+done+'/10 新聞有來源分析';
}
const legacyPipelineConnection=officeConnection;
officeConnection=function(id){const p=savedPipeline();if(!p||!['scanner','chart','news'].includes(id))return legacyPipelineConnection(id);const s=p.scanner,c=pipelineChart();if(id==='news'){const n=pipelineNews(),done=Object.values(n?.records??{}).filter(r=>r.status==='CHECKED').length;return {id,label:n?.status==='CHECKED'?'本批新聞已查核':'前 10 待查新聞',tone:n?.status==='CHECKED'?'ready':'pending',scope:'成交額榜前 10 · 與阿圖同批',time:n?.updated_at??s.captured_at,note:`已查核 ${done}/10；重大消息只標示風險及通知，不阻止或批准開倉。`,href:'index.html#panel-news',next:'查看前 10 新聞工作'}};return id==='scanner'?{id,label:'初篩已交接',tone:'ready',scope:'美股 · 雙榜分開產生',time:s.captured_at,note:`${s.counts.eligible_common} 隻有效普通股；${s.anomalies.length} 隻異動；${s.chart_queue.length} 隻交阿圖。`,href:'pipeline-report.html',next:'查看雙榜與交接'}:{id,label:c?.counts.waiting?'覆核待資料':c?'分批覆核中':'等待候選覆核',tone:c?.counts.waiting?'partial':'pending',scope:s.chart_queue.length+' 隻候選 · 每輪最多 6 隻',time:c?.updated_at,note:`已覆核 ${c?.counts.reviewed??0}、待資料 ${c?.counts.waiting??0}、未覆核 ${c?.counts.pending??s.chart_queue.length}。`,href:'pipeline-report.html',next:'查看候選圖表'};};
const legacyPipelineHandoff=officeHandoff;
officeHandoff=function(){const old=legacyPipelineHandoff(),p=savedPipeline();if(!p)return old;const c=pipelineChart(),n=pipelineNews();old.items[0]={label:'小森 → 阿聞（同批前 10）',ok:n?.status==='CHECKED',note:n?`${Object.values(n.records).filter(r=>r.status==='CHECKED').length}/10 已查核`:'等待同批新聞交接'};old.items[2]={label:'小森 → 阿圖',ok:!!c&&c.counts.reviewed===c.queue_total,note:c?`${c.counts.reviewed}/${c.queue_total} 已覆核；${c.counts.waiting} 待資料`:'候選已交接，等待覆核'};return old;};
const legacyPipelineModules=renderTeamModules;
renderTeamModules=function(){legacyPipelineModules();if(savedPipeline()){renderPipelineChart();renderPipelineNews();}};
function applyPipeline(){
  const p=savedPipeline();if(!p)return;const s=p.scanner;
  window.ACTIVE_STOCKS={as_of:s.captured_at,scope:'有效普通股估算成交額榜',partial:s.coverage.directory_missing_count>0,quote_dates:s.quote_dates,rows:s.active50.map(r=>{const h=pipelineReview(r.symbol),m=h.metrics;return {symbol:r.symbol,name:r.description,price:r.close,volume:r.volume,value:r.value,review:h.status==='REVIEWED'?{status:'REVIEWED',bar_end:h.latest_complete_bar_end,relative_volume:m.relative_volume,volume_spike:h.hourly_volume_spike,range_ratio:h.hourly_range_ratio,abnormal_range:h.hourly_abnormal_range,momentum:h.momentum_conditions_met}:h};})};
  window.NEWS_HANDOFF=pipelineNews();
  renderActiveStocks();renderPipelineScan();officeViewSignature='';renderTeam();
  const shared=document.createElement('p');shared.className='chart-progress-summary';shared.textContent='阿圖／阿聞／米米本批名單（原成交額順序）：'+s.chart_queue.map((r,i)=>(i+1)+'. '+r.symbol.split(':').at(-1)).join(' · ');document.querySelector('#pipelineSummary').appendChild(shared);
  const analysis=pipelineChart()?.analysis_counts;
  if(analysis){
    const node=document.createElement('p');node.className='chart-progress-summary';
    node.textContent=`局部結構／價位草案：${analysis.structure_available} 隻已備、${analysis.structure_waiting} 隻待資料、${analysis.structure_pending} 隻未處理；指標覆核另列，不等於交易批准。`;
    document.querySelector('#pipelineSummary').appendChild(node);
  }
  document.querySelector('#handoffCaption').textContent=`成交額榜前 ${s.chart_queue.length} 隻已同批交阿圖及阿聞；MU 不額外加入。新聞只作參考；情緒及風險仍待對齊，最終決策保留等待。`;
}
document.addEventListener('click',e=>{const b=e.target.closest('[data-anomaly-limit]');if(b){pipelineAnomalyLimit=Number(b.dataset.anomalyLimit);renderPipelineScan();}});
applyPipeline();
