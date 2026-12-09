'use strict';
const chartTrendNames={UP:'上行',DOWN:'下行',MIXED:'方向混合'};
const chartStructureNames={HIGHER_HIGHS_HIGHER_LOWS:'高點、低點逐步抬高',LOWER_HIGHS_LOWER_LOWS:'高點、低點逐步降低',BREAK_BELOW_LAST_SWING_LOW:'收盤跌破最近確認低點',BREAK_ABOVE_LAST_SWING_HIGH:'收盤突破最近確認高點',MIXED_SWINGS:'高低點結構混合',INSUFFICIENT_SWINGS:'確認拐點不足'};
const chartScenarioNames={long_breakout:'向上突破觀察',short_breakdown:'向下跌破觀察',long_pullback:'回調做多觀察',short_rally:'反彈做空觀察'};
const chartLevelNames={confirmed_swing_low:'已確認波谷',confirmed_swing_high:'已確認波峰',observed_window_low:'60 小時區間低點',observed_window_high:'60 小時區間高點',observed_last_full_hour_low:'最近完整小時低點，未確認守住',observed_last_full_hour_high:'最近完整小時高點，未確認受阻'};
let selectedChartScenario='';
function chartScenarioVerdict(plan){return plan.target_basis!=='observed_chart_level'?'目標只是 2R 算術投影，尚無觀察價位支持':plan.reward_risk_before_costs<2?'近端目標不足 2R，待審閱':'近端目標達 2R，仍待成本、訊號及規則核對';}
function chartObservationPlot(draft,plan){
  const bars=draft.plot_bars??[];if(!bars.length)return '';
  const E=escapeHTML,N=pipelineNumber,W=920,H=330,left=45,right=665,top=22,bottom=286;
  const lines=[...draft.supports.map((r,i)=>({v:r.price,label:'S'+(i+1),color:'#35785b'})),...draft.resistances.map((r,i)=>({v:r.price,label:'R'+(i+1),color:'#a66a23'}))];
  if(plan)lines.push({v:plan.stop_draft,label:'停損草案',color:'#ba4545'},{v:plan.target_draft,label:plan.target_basis==='observed_chart_level'?'觀察目標':'2R 投影目標',color:'#3c687e'});
  const values=bars.flatMap(b=>[b.low,b.high]).concat(lines.map(p=>p.v),plan?.entry_zone??[]),lo=Math.min(...values),hi=Math.max(...values),pad=(hi-lo)*.05||1;
  const y=v=>bottom-(v-lo+pad)/(hi-lo+2*pad)*(bottom-top),x=i=>left+i/(bars.length-1)*(right-left);
  const labels=lines.map(p=>({...p,at:y(p.v),labelY:y(p.v)})).sort((a,b)=>a.at-b.at);
  for(let i=1;i<labels.length;i++)labels[i].labelY=Math.max(labels[i].labelY,labels[i-1].labelY+18);
  for(let i=labels.length-1;i>=0;i--)labels[i].labelY=Math.min(labels[i].labelY,i===labels.length-1?bottom:labels[i+1].labelY-18);
  let svg=`<svg class="chart-observation-plot" viewBox="0 0 ${W} ${H}" role="img" aria-label="${E(draft.symbol)} 完整小時 K 線、支撐壓力及待審閱價位草案">`;
  if(plan){const [a,b]=plan.entry_zone;svg+=`<rect x="${left}" y="${y(b)}" width="${right-left}" height="${Math.max(2,y(a)-y(b))}" fill="#598ac2" opacity=".18"/><text x="${left+8}" y="${Math.max(top+15,y(b)-5)}" fill="#315d89" font-size="14">進場觀察區 ${N(a)}–${N(b)}</text>`;}
  bars.forEach((b,i)=>{const up=b.close>=b.open,color=up?'#3b7d5c':'#bb5252';svg+=`<path d="M${x(i)} ${y(b.high)}V${y(b.low)}" stroke="${color}"/><rect x="${x(i)-3}" y="${Math.min(y(b.open),y(b.close))}" width="6" height="${Math.max(1,Math.abs(y(b.open)-y(b.close)))}" fill="${color}"/>`;});
  labels.forEach(p=>{svg+=`<path d="M${left} ${p.at}H${right}L${right+16} ${p.labelY}" stroke="${p.color}" stroke-dasharray="5 4" fill="none"/><text x="${right+23}" y="${p.labelY+5}" fill="${p.color}" font-size="15">${E(p.label)} ${N(p.v)}</text>`;});
  svg+=`<text x="${left}" y="318" font-size="14" fill="currentColor">${E(scanTime(draft.window_start))} — ${E(scanTime(draft.bar_end))} · 已保存歷史，非即時訊號</text></svg>`;
  return '<div class="chart-observation-scroll">'+svg+'</div>';
}
function chartWaitReason(record){
  const d=record?.analysis_draft,r=record?.review??{},names={GAP_IN_LOCAL_STRUCTURE_WINDOW:'最近 60 根完整小時線之內有缺線',INSUFFICIENT_LOCAL_STRUCTURE_BARS:'可用完整小時線少於 60 根（新上市或資料不足）',VERIFIABLE_CAPTURE_NOT_AVAILABLE:'找不到可核實的原始行情檔',NO_POSITIVE_LOCAL_ATR:'局部波幅為零，無法計算'};
  if(!d)return '尚未輪到這隻股票的圖表分析。';
  const why=(d.reasons??[]).map(k=>names[k]??k).join('、')||'局部歷史不足或有缺口';
  const extra=d.available_bars!=null?`；現有 ${d.available_bars} 根可用小時線`:'';
  const src=r.reasons?.includes('CHART_SOURCE_UNAVAILABLE')?`；行情來源錯誤：${r.detail??'未提供'}`:'';
  return `目前未能建立局部結構：${why}${extra}${src}。`;
}
function renderChartAnalysis(host,record,symbol){
  const d=record?.analysis_draft,E=escapeHTML,N=pipelineNumber;
  if(!d||!['AVAILABLE','STALE'].includes(d.status)){
    host.innerHTML=`<div class="chart-draft-heading"><h3>趨勢、支撐壓力及價位方案</h3><span>等待足夠資料</span></div><p>需要最近 60 根連續、已完成的正規時段完整小時線。${E(chartWaitReason(record))}</p>`;return;
  }
  if(!d.scenarios.some(p=>p.name===selectedChartScenario))selectedChartScenario=(d.scenarios.find(p=>p.trend_context==='aligned')??d.scenarios[0])?.name??'';
  const selected=d.scenarios.find(p=>p.name===selectedChartScenario);
  const levels=(rows,side)=>rows.map((r,i)=>`<div class="chart-level"><strong>${side}${i+1} · ${N(r.price)} USD</strong><span>觀察區 ${N(r.zone[0])}–${N(r.zone[1])}</span><small>${E(chartLevelNames[r.kind]??r.kind)} · ${E(scanTime(r.bar_end))}</small></div>`).join('')||'<p>沒有足夠可觀察價位</p>';
  host.innerHTML=`<div class="chart-draft-heading"><div><h3>趨勢與市場結構</h3><p>${E(symbol)} · 參考完整小時收盤 ${N(d.reference_close)} USD · ${E(scanTime(d.bar_end))}</p></div><span>${d.status==='STALE'?'資料較舊 · 只作歷史參考':'研究草案 · 待你審閱'}</span></div>${d.status==='STALE'?'<div class="chart-draft-notice">這份局部結構截至 '+E(scanTime(d.bar_end))+'，早於最新應有完整小時；數值只作歷史參考，須以新資料重建。</div>':''}${record?.split_handling?'<div class="chart-draft-notice">'+E(record.symbol)+' 在 '+E(record.split_handling.retained_from_session)+' 有拆股事件；只使用該日起的小時線，沒有自行套用復權公式。</div>':''}<div class="chart-draft-notice">以下是圖表觀察和條件式價位草案，尚未成為交易規則。局部 60 根完整小時線足夠作結構觀察；較長歷史的缺口仍會阻止原有指標覆核。</div><div class="chart-trend-grid"><div><span>局部趨勢</span><b>${E(chartTrendNames[d.trend])}</b></div><div><span>市場結構</span><b>${E(chartStructureNames[d.market_structure])}</b></div><div><span>SMA20 / SMA50</span><b>${N(d.sma20)} / ${N(d.sma50)}</b></div></div><div class="chart-level-grid"><section><h4>支撐觀察</h4>${levels(d.supports,'S')}</section><section><h4>壓力觀察</h4>${levels(d.resistances,'R')}</section></div><h3>進場區、停損、目標與失效條件</h3><label for="chartScenarioSelect">圖上顯示的條件式方案</label><select id="chartScenarioSelect">${d.scenarios.map(p=>`<option value="${E(p.name)}" ${p.name===selectedChartScenario?'selected':''}>${E(chartScenarioNames[p.name])}</option>`).join('')}</select>${chartObservationPlot(d,selected)}<div class="pipeline-table-wrap"><table class="pipeline-table"><thead><tr><th>條件式方案</th><th>進場觀察區 USD</th><th>停損草案</th><th>目標草案</th><th>成本前風險報酬</th><th>失效條件</th></tr></thead><tbody>${d.scenarios.map(p=>`<tr><td>${E(chartScenarioNames[p.name])}<br><small>${p.trend_context==='aligned'?'局部趨勢同向':'趨勢未確認或逆勢'}</small></td><td>${N(p.entry_zone[0])}–${N(p.entry_zone[1])}</td><td>${N(p.stop_draft)}</td><td>${N(p.target_draft)}<br><small>${p.target_basis==='observed_chart_level'?'已觀察圖表價位':'2R 算術投影，非觀察價位'}</small></td><td>${N(p.reward_risk_before_costs)}R<br><small>${E(chartScenarioVerdict(p))}</small></td><td>完整小時收盤${p.direction==='long'?'跌回':'升回'} ${N(p.reference_level)} ${p.direction==='long'?'以下':'以上'}；或觸及停損參考。新資料、當日時段及風險條件須重新核對。</td></tr>`).join('')}</tbody></table></div><p class="chart-analysis-footnote">價位只對上述歷史時點作研究，未判定觸發、沒有下單。風險報酬按區間最不利進場價估算，未計成本。2% 是帳戶單筆風險預算，不等於圖表固定 2% 停損距離；非 MU 股票仍須由你制定進出場規則。MU 原有草稿停損 2%、目標 4.5% 保留，本頁未取代它。</p><details><summary>方法與資料證據</summary><p>60 根連續完整小時線；SMA20／50 與 5 根前 SMA20 比較；波峰波谷需左右各 2 根確認，並檢查目前收盤有否突破最近拐點。最近完整小時高低點只是邊界參考，未確認守住或受阻。局部 ATR14 估算 ${N(d.atr14_local_estimate)}；價位帶及停損緩衝是本系統待審閱示範參數。</p><p>資料收取 ${E(scanTime(d.data_received_at))}；原始行情 ${E(d.sources[0]?.provider)}。<a href="https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr" target="_blank" rel="noopener">ATR 定義參考 Fidelity</a>；這些價位草案不是該來源的交易建議。</p></details>`;
  host.querySelector('#chartScenarioSelect').onchange=e=>{selectedChartScenario=e.target.value;renderChartAnalysis(host,record,symbol);};
}
