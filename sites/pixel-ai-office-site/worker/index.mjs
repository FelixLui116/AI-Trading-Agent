// This shared writer is protected by the existing owner-private Sites boundary.
// Sites dispatch consumes OAI-Sites-Authorization for unattended access.
const TYPES = {'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.json':'application/json; charset=utf-8'};
const json = (value, status=200) => new Response(JSON.stringify(value), {status,
  headers:{'content-type':'application/json; charset=utf-8','cache-control':'private, no-store'}});
const isTime = value => typeof value === 'string' && Number.isFinite(Date.parse(value));
export function validStage(value, stage) {
  if (!value || value.schema !== 'office-pipeline-v1' || value.stage !== stage || value.order_authorized !== false
      || !isTime(value.updated_at) || Date.parse(value.updated_at) > Date.now()+300000
      || typeof value.policy_sha256 !== 'string') return false;
  if (stage === 'scanner') return typeof value.scan_id === 'string' && isTime(value.captured_at)
    && value.coverage?.retrieval_completed === true && value.active50?.length === 50
    && Array.isArray(value.anomalies) && value.anomalies.length <= 15000
    && value.handoff_version === 'turnover-top10-v1' && typeof value.research_scope_sha256 === 'string'
    && Array.isArray(value.chart_queue) && value.chart_queue.length === 10
    && JSON.stringify(value.chart_queue.map(r=>r.symbol)) === JSON.stringify(value.active50.slice(0,10).map(r=>r.symbol))
    && JSON.stringify(value.news_symbols) === JSON.stringify(value.chart_queue.map(r=>r.symbol))
    && value.active50.every(r => /^(NASDAQ|NYSE|AMEX):[A-Z0-9.\-]+$/.test(r.symbol)
      && Number.isFinite(r.value) && r.value > 0);
  if (stage === 'workflow') return typeof value.source_scan_id === 'string' && typeof value.research_scope_sha256 === 'string'
    && typeof value.cycle_id === 'string' && Array.isArray(value.symbols) && value.symbols.length === 10
    && new Set(value.symbols).size === 10 && ['IN_PROGRESS','DONE','DONE_WITH_GAPS'].includes(value.status)
    && value.roles && ['chart','news','sentiment'].every(r=>Number.isInteger(value.roles[r]?.attempted)
      && value.roles[r].attempted>=0 && value.roles[r].attempted<=10
      && value.roles[r].pending===10-value.roles[r].attempted
      && Number.isInteger(value.roles[r].gaps) && value.roles[r].gaps>=0 && value.roles[r].gaps<=value.roles[r].attempted)
    && (value.status==='IN_PROGRESS' || ['chart','news','sentiment'].every(r=>value.roles[r].pending===0))
    && value.manager?.status===(value.status==='IN_PROGRESS'?'WAITING_FOR_RESEARCH':value.status==='DONE'?'READY':'READY_WITH_GAPS')
    && value.manager?.rows?.length===10 && value.manager.rows.every(r=>r.order_authorized===false)
    && JSON.stringify(value.manager.rows.map(r=>r.symbol))===JSON.stringify(value.symbols);
  if (stage === 'news' || stage === 'sentiment') return typeof value.source_scan_id === 'string' && typeof value.research_scope_sha256 === 'string'
    && typeof value.batch_id === 'string' && Array.isArray(value.symbols) && value.symbols.length === 10
    && new Set(value.symbols).size === 10 && ['PENDING','PARTIAL','CHECKED'].includes(value.status)
    && (stage !== 'news' || value.news_authority === 'reference_and_material_risk_notification_only')
    && value.records && JSON.stringify(Object.keys(value.records).sort()) === JSON.stringify([...value.symbols].sort())
    && Object.values(value.records).every(r=>['PENDING','GAP','CHECKED'].includes(r.status) && Array.isArray(r.sources))
    && (stage !== 'sentiment' || Object.values(value.records).every(r=>r.sentiment==='UNKNOWN' && r.buzz_change==null))
    && (stage !== 'sentiment' || Object.values(value.records).every(r=>r.status==='PENDING'
      || Number.isInteger(r.sample_count) && Number.isInteger(r.verified_sample_count)
      && r.verified_sample_count>=0 && r.verified_sample_count<=r.sample_count
      && (r.status!=='CHECKED' || r.verified_sample_count>0)))
    && (value.status !== 'CHECKED' || Object.values(value.records).every(r=>r.status==='CHECKED' && r.sources.length>0));
  return stage === 'chart' && typeof value.source_scan_id === 'string' && typeof value.research_scope_sha256 === 'string'
    && value.records && typeof value.records === 'object'
    && !Array.isArray(value.records) && Object.keys(value.records).length <= 10
    && Object.values(value.records).every(r => r.order_authorized === false
      && ['WAIT','REVIEWED'].includes(r.review?.status));
}
async function readStage(env, stage) {
  const object = await env.BUCKET.get(`pipeline/${stage}.json`);
  return object ? await object.json() : SEED[stage] ?? null;
}
async function snapshot(env) {
  const [scanner, chart, news, sentiment, workflow] = await Promise.all(['scanner','chart','news','sentiment','workflow'].map(s=>readStage(env,s)));
  return {schema:'office-pipeline-v1', generated_at:new Date().toISOString(), scanner, chart, news, sentiment, workflow, order_authorized:false};
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url), route = url.pathname;
    if (route === '/api/health') return json({status:env.BUCKET?'READY':'STORAGE_UNAVAILABLE',version:1},env.BUCKET?200:503);
    if (route.startsWith('/api/pipeline/')) {
      const stage = route.slice('/api/pipeline/'.length);
      if (!['scanner','chart','news','sentiment','workflow'].includes(stage)) return json({error:'Unknown stage'},404);
      if (request.method !== 'PUT') return json({error:'PUT required'},405);
      const origin = request.headers.get('origin');
      if (origin && origin !== url.origin) return json({error:'Foreign origin'},403);
      if (!request.headers.get('content-type')?.startsWith('application/json')) return json({error:'JSON required'},415);
      const body = await request.text();
      if (new TextEncoder().encode(body).length > 2*1024*1024) return json({error:'Snapshot too large'},413);
      let incoming;
      try {incoming = JSON.parse(body);} catch {return json({error:'Invalid JSON'},400);}
      if (!validStage(incoming,stage)) return json({error:'Invalid read-only stage snapshot'},422);
      if (!env.BUCKET) return json({error:'Storage unavailable'},503);
      if (stage !== 'scanner') {
        const currentScan = await readStage(env,'scanner');
        if (!currentScan || currentScan.scan_id !== incoming.source_scan_id
            || currentScan.policy_sha256 !== incoming.policy_sha256
            || currentScan.research_scope_sha256 !== incoming.research_scope_sha256) return json({error:'Scanner handoff changed'},409);
        const expected = currentScan.chart_queue.map(r=>r.symbol);
        if (['news','sentiment','workflow'].includes(stage) && JSON.stringify(incoming.symbols) !== JSON.stringify(expected)
            || Object.keys(incoming.records??{}).some(s=>!expected.includes(s))) return json({error:'Research scope changed'},409);
      }
      const key = `pipeline/${stage}.json`;
      for (let attempt=0;attempt<3;attempt++) {
        const object = await env.BUCKET.get(key);
        const previous = object ? await object.json() : null;
        if (previous && Date.parse(incoming.updated_at) < Date.parse(previous.updated_at)) return json({error:'Older snapshot rejected'},409);
        if (previous && incoming.updated_at === previous.updated_at) {
          if (JSON.stringify(previous) !== JSON.stringify(incoming)) return json({error:'Revision content differs'},409);
          return json({status:'ALREADY_SAVED',revision:previous.updated_at});
        }
        const saved = await env.BUCKET.put(key,body,{onlyIf:object?{etagMatches:object.etag}:{etagDoesNotMatch:'*'},
          httpMetadata:{contentType:'application/json'}});
        if (saved) return json({status:'SAVED',revision:incoming.updated_at});
      }
      return json({error:'Concurrent update; retry next run'},409);
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') return json({error:'Read only route'},405);
    if (route === '/api/pipeline.json' || route === '/office-pipeline-data.js' || route === '/news-handoff-data.js') {
      if (!env.BUCKET) return json({error:'Storage unavailable'},503);
      const data = await snapshot(env);
      if (route.endsWith('.json')) return json(data);
      const newsRoute = route === '/news-handoff-data.js';
      const safe = JSON.stringify(newsRoute?data.news:data).replace(/</g,'\\u003c').replace(/\u2028/g,'\\u2028').replace(/\u2029/g,'\\u2029');
      return new Response(`window.${newsRoute?'NEWS_HANDOFF':'OFFICE_PIPELINE'} = ${safe};\n`, {headers:{'content-type':'text/javascript; charset=utf-8','cache-control':'private, no-store'}});
    }
    const filename = route === '/' ? '/index.html' : route;
    const content = ASSETS[filename];
    if (content === undefined) return new Response('Not found',{status:404});
    const extension = filename.slice(filename.lastIndexOf('.'));
    return new Response(request.method === 'HEAD'?null:content, {headers:{'content-type':TYPES[extension]||'text/plain; charset=utf-8','cache-control':'private, no-cache'}});
  }
};
