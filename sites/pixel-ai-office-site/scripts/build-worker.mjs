import fs from 'node:fs';
import path from 'node:path';
const root = path.resolve(import.meta.dirname,'..');
const assets = {};
for (const name of fs.readdirSync(path.join(root,'dist'))) {
  const filename = path.join(root,'dist',name);
  if (fs.statSync(filename).isFile() && /\.(html|css|js|json)$/.test(name)) assets['/'+name] = fs.readFileSync(filename,'utf8');
}
const data = assets['/office-pipeline-data.js'];
if (!data?.startsWith('window.OFFICE_PIPELINE = ')) throw new Error('Missing initial pipeline snapshot');
const seed = JSON.parse(data.slice('window.OFFICE_PIPELINE = '.length).trim().replace(/;$/,''));
const hosting = JSON.parse(fs.readFileSync(path.join(root,'.openai/hosting.json'),'utf8'));
if (hosting.static) throw new Error('Worker build must not retain static hosting config');
fs.mkdirSync(path.join(root,'dist/server'),{recursive:true});
fs.mkdirSync(path.join(root,'dist/.openai'),{recursive:true});
const code = fs.readFileSync(path.join(root,'worker/index.mjs'),'utf8')
  + '\nconst ASSETS = '+JSON.stringify(assets)+';\nconst SEED = '+JSON.stringify(seed)+';\n';
fs.writeFileSync(path.join(root,'dist/server/index.js'),code);
fs.writeFileSync(path.join(root,'dist/.openai/hosting.json'),JSON.stringify(hosting,null,2));
console.log(JSON.stringify({assets:Object.keys(assets).length,worker_bytes:Buffer.byteLength(code),seed_scan:seed.scanner.scan_id}));
