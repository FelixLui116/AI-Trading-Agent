"""Human-readable chart proposal report, with frozen or live saved-data input."""
from datetime import datetime, timezone
import json
from pathlib import Path

from trading_team.tradingview import ROOT, load


def render(payload, live=False):
    if payload['order_authorized'] is not False or payload['chart']['source_scan_id'] != payload['scanner']['scan_id']:
        raise ValueError('Matching read-only scanner/chart snapshots required')
    dist=ROOT/'sites/pixel-ai-office/dist'
    css=(dist/'office-ui.css').read_text(encoding='utf-8')
    component=(dist/'chart-analysis-ui.js').read_text(encoding='utf-8')
    source='<script src="office-pipeline-data.js"></script>' if live else '<script>window.OFFICE_PIPELINE = '+json.dumps(payload,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')+';</script>'
    shell='''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>阿圖 · 趨勢、支撐壓力與價位草案</title><style>'''+css+'''
:root{--card:#fff;--line:#d7e1da;--soft:#eef4ef;--ink:#263d32}body{background:#f3f6f3;color:var(--ink);font:16px system-ui;margin:32px auto;padding:0 20px;max-width:1280px}h1{font-size:28px}p{line-height:1.8}.chart-report-card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:24px;margin:20px 0}.chart-report-card select{font:inherit;padding:12px;width:100%;max-width:580px}table{width:100%;border-collapse:collapse;font-size:14px}td,th{text-align:left;padding:12px;border-bottom:1px solid var(--line);vertical-align:top}button{font:inherit;padding:10px 16px;cursor:pointer}a{color:#315d46}.chart-report-card .pipeline-table-wrap{overflow:auto}.report-top-note{border-left:4px solid #b99451;padding-left:16px}
</style><body><a href="'''+('index.html' if live else '../sites/pixel-ai-office/dist/index.html')+'''">返回辦公室</a><h1>阿圖的圖表分析與條件式價位草案</h1><p id="headline"></p><p class="report-top-note">分析使用小森交接的優先美股。局部結構與完整指標分開核對；價位草案尚未成為交易規則，沒有觸發或批准交易。較長歷史缺口、成本、風險及最新資料仍須核對。</p><section class="chart-report-card"><h2>成交額前 10 候選進度</h2><p id="counts"></p><div class="pipeline-table-wrap"><table><thead><tr><th>股票</th><th>結構分析</th><th>局部趨勢</th><th>市場結構</th><th>支撐 S1</th><th>壓力 R1</th><th>完整指標</th></tr></thead><tbody id="stockRows"></tbody></table></div></section><section class="chart-report-card"><h2>逐股圖表與方案</h2><label for="reportStock">查看股票</label><p><select id="reportStock"></select></p><div id="analysisHost"></div></section><p>價位及參數可供你審閱，但不修改現有交易規則。<a href="https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr">ATR 定義參考 Fidelity</a>；支撐壓力、確認拐點、窗口、價位帶與緩衝比例均為本系統明列的研究方法。</p>'''
    helpers='''<script>
function escapeHTML(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function pipelineNumber(v,d=2){return Number.isFinite(v)?v.toLocaleString('en-US',{maximumFractionDigits:d}):'未知';}
function scanTime(v){return v?new Date(v).toLocaleString('en-GB',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',timeZoneName:'short'}):'未提供';}
</script><script>'''+component+'''</script><script>
function drawReport(){const p=window.OFFICE_PIPELINE,s=p?.scanner,c=p?.chart;if(!s||!c||c.source_scan_id!==s.scan_id||c.research_scope_sha256!==s.research_scope_sha256){document.querySelector('#headline').textContent='等待同批次的小森與阿圖資料。';return;}const E=escapeHTML,N=pipelineNumber,a=c.analysis_counts??{};
document.querySelector('#headline').textContent='小森行情交易日 '+s.quote_dates.join('、')+'；阿圖更新 '+scanTime(c.updated_at)+'。每隻股票的資料截止另列，並非即時進場訊號。';
document.querySelector('#counts').textContent='結構／價位草案已備 '+(a.structure_available??0)+' 隻；結構待資料 '+(a.structure_waiting??0)+' 隻；未處理 '+(a.structure_pending??0)+' 隻。完整指標覆核：通過 '+c.counts.reviewed+'、待資料 '+c.counts.waiting+'、未覆核 '+c.counts.pending+'。';
document.querySelector('#stockRows').innerHTML=s.chart_queue.map(row=>{const r=c.records[row.symbol],d=r?.analysis_draft,ok=['AVAILABLE','STALE'].includes(d?.status);return '<tr>'+[row.symbol,ok?(d.status==='STALE'?'草案較舊':'草案已備'):'等待資料',ok?chartTrendNames[d.trend]:'—',ok?chartStructureNames[d.market_structure]:chartWaitReason(r),ok?N(d.supports[0]?.price):'—',ok?N(d.resistances[0]?.price):'—',r?.review?.status==='REVIEWED'?'已覆核':'等待（見下方缺口）'].map(v=>'<td>'+E(v)+'</td>').join('')+'</tr>';}).join('');
const select=document.querySelector('#reportStock'),old=select.value;select.innerHTML=s.chart_queue.map(r=>'<option value="'+E(r.symbol)+'">'+E(r.symbol)+'</option>').join('');if(s.chart_queue.some(r=>r.symbol===old))select.value=old;
const draw=()=>renderChartAnalysis(document.querySelector('#analysisHost'),c.records[select.value],select.value);select.onchange=draw;draw();}
drawReport();
</script>'''
    refresh='''<script>setInterval(()=>{if(document.hidden)return;const previous=window.OFFICE_PIPELINE,script=document.createElement('script');script.src='office-pipeline-data.js?chart='+Date.now();script.onload=()=>{if(window.OFFICE_PIPELINE?.schema==='office-pipeline-v1')drawReport();else window.OFFICE_PIPELINE=previous;script.remove();};script.onerror=()=>{window.OFFICE_PIPELINE=previous;script.remove();};document.head.appendChild(script);},60000);</script>''' if live else ''
    return shell+source+helpers+refresh+'</body></html>'


def main():
    payload=load(ROOT/'reports/office-pipeline/outbox.json')
    # This export is immutable; the office-hosted page reads current saved stages.
    stem='atu-chart-analysis-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    target=ROOT/'reports'/f'{stem}.html'
    with target.open('x',encoding='utf-8') as handle:handle.write(render(payload))
    live=render(payload,live=True)
    for folder in ('pixel-ai-office','pixel-ai-office-site'):
        (ROOT/'sites'/folder/'dist/atu-chart-report.html').write_text(live,encoding='utf-8')
    print(json.dumps({'report':str(target),'analysis_counts':payload['chart'].get('analysis_counts')}))


if __name__=='__main__':main()
