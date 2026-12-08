import fs from 'node:fs';
import path from 'node:path';
import https from 'node:https';

const root = path.resolve(import.meta.dirname, '..');
const requested = process.argv[2] === '--stage' ? process.argv[3] : '';
const stages = requested==='all'?['scanner','chart','news','sentiment','workflow']:requested.split(',');
if (!stages.length || stages.some(s=>!['scanner','chart','news','sentiment','workflow'].includes(s)) || new Set(stages).size!==stages.length) throw new Error('Use --stage scanner,chart,news,sentiment,workflow or all');
let stage = stages[0];
// The task obtains service access anew through get_site. No secret is persisted.
function readHiddenInput() {
  return new Promise((resolve, reject) => {
    let value = '';
    const terminal = !!process.stdin.isTTY;
    const finish = () => {
      process.stdin.removeListener('data', onData);
      if (terminal) process.stdin.setRawMode(false);
      process.stdin.pause();
      try { resolve(JSON.parse(value.trim())); } catch { reject(new Error('Invalid service-access input')); }
    };
    const onData = chunk => {
      value += chunk;
      if (value.includes('\u0003') || value.length > 65536) return reject(new Error('Service-access input cancelled or too large'));
      if (value.includes('\n') || value.includes('\r')) finish();
    };
    if (terminal) process.stdin.setRawMode(true);
    process.stderr.write('Ready for private Site service access on stdin (input is hidden).\n');
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', onData);
    process.stdin.once('end', finish);
    process.stdin.resume();
  });
}
const access = await readHiddenInput();
const expectedOrigin = 'https://pixel-ai-trading-office.astute-comet-5818.chatgpt.site';
if (access.origin !== expectedOrigin || typeof access.token !== 'string' || !access.token) {
  throw new Error('Service access must belong to the existing private office Site');
}
const caPath = path.join(root, 'tools/stock-monitor/market-cache/windows-ca.pem');
function request(route, method = 'GET', data) {
  return new Promise((resolve, reject) => {
    const body = data ? Buffer.from(JSON.stringify(data)) : null;
    const req = https.request(new URL(route, expectedOrigin), {
      method, ca: fs.readFileSync(caPath), timeout: 30000,
      headers: {'OAI-Sites-Authorization': `Bearer ${access.token}`, 'Accept': 'application/json',
        ...(body ? {'Content-Type': 'application/json', 'Content-Length': body.length} : {})}
    }, response => {
      let text = '';
      response.setEncoding('utf8');
      response.on('data', chunk => { text += chunk; });
      response.on('end', () => {
        if (response.statusCode < 200 || response.statusCode >= 300) return reject(new Error(`Office data HTTP ${response.statusCode}`));
        try { resolve(JSON.parse(text)); } catch { reject(new Error('Office response was not JSON')); }
      });
    });
    req.on('timeout', () => req.destroy(new Error('Office upload timed out')));
    req.on('error', reject);
    req.end(body);
  });
}
try {
  const payload = JSON.parse(fs.readFileSync(path.join(root, 'reports/office-pipeline/outbox.json'), 'utf8'));
  for (stage of stages) {
  const selected = payload[stage];
  if (!selected || selected.order_authorized !== false || selected.stage !== stage) throw new Error('Missing read-only stage snapshot');
  if(stage!=='scanner' && (selected.source_scan_id!==payload.scanner.scan_id || selected.research_scope_sha256!==payload.scanner.research_scope_sha256)) {
    if(requested==='all'){console.log(JSON.stringify({stage,status:'SKIPPED_OLDER_BATCH'}));continue;}
    throw new Error('Local stage belongs to an older research batch');
  }
  const saved = await request(`/api/pipeline/${stage}`, 'PUT', selected);
  const current = await request('/api/pipeline.json');
  if (current[stage]?.updated_at !== selected.updated_at) throw new Error('Hosted readback differs from uploaded stage');
  if (stage !== 'scanner' && (current.scanner?.scan_id !== selected.source_scan_id
      || current.scanner?.research_scope_sha256 !== selected.research_scope_sha256)) throw new Error('Scanner handoff changed during hosted write');
  const receipt = {stage, status: 'VERIFIED', uploaded_at: new Date().toISOString(),
    source_updated_at: selected.updated_at, origin: expectedOrigin, revision: saved.revision};
  fs.writeFileSync(path.join(root, `reports/office-pipeline/upload-${stage}.json`), JSON.stringify(receipt, null, 2));
  console.log(JSON.stringify(receipt));
  }
} catch (error) {
  console.error(JSON.stringify({stage, status:'UPLOAD_FAILED', error: error.message, local_results_preserved:true}));
  process.exitCode = 2;
}
